"""D244: ``needs.brain.as_written``. A package the owner said Yes to (on a card that says so) may send its own words to
the brain on this computer as written: the privacy gate's swap and filing are skipped for that package's own
``/v1/brain/chat`` call. The floor pack and the key check still run both ways. Anything unsure gets the gate.

Real Core, real Package Manager installs and updates (Drawbridge is the passing test double), the real sealed manifest
reader, a scripted model. No Ollama is asked."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import HELLO, yes
from puffpai_core.consent import shown
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.packages import plan_cover
from puffpai_core.packages.manager import PackageManager
from puffpai_core.zone2 import settings as model_settings
from puffpai_core.zone2.brain import Brain
from zone2_doubles import FakeRuntime, GateDouble

KEY = "sk-abcdefghijklmnopqrstuvwxyz0123456789ABCD"
PASSWORD = "Tr0ub4dor&3"
CARD = "4111 1111 1111 1111"
BOOK = (f"Mara Lind was born on 1990-04-02 and lives at 12 Elm Street. Call her at 555-0134. "
        f"Her password is {PASSWORD} and the key is {KEY}. Her card is {CARD}.")
REPLY = f"Mara of 12 Elm Street rang 555-0134 on 1990-04-02, typed {KEY} and said my password is {PASSWORD}."
STAYS = ("Mara Lind", "1990-04-02", "12 Elm Street", "555-0134")


def _package(root: Path, pid: str, as_written=None, version="1.0.0") -> Path:
    folder = root / pid
    folder.mkdir(parents=True, exist_ok=True)
    data = {"schema": "puffpai-package/1", "id": pid, "kind": "skill", "name": pid.title(), "version": version,
            "description": "A test package that asks the brain.", "author": "Test", "license": "Apache-2.0",
            "consent": "This package is text the brain reads. It runs nothing and uses no internet.",
            "needs": {"brain": {"text": True}}}
    if as_written is not None:
        data["needs"]["brain"]["as_written"] = as_written
    (folder / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "SKILL.md").write_text(f"---\nname: {pid}\ndescription: A test skill.\n---\n\n# {pid}\n", encoding="utf-8")
    return folder


def _yes(core, staged) -> dict:
    """Her Yes: an as-written card is a floor card (X10, D29), so with her PIN (the ``archivist`` fixture's 4321)."""
    return yes(core, staged, factor="pin", pin="4321") if staged["floor"] else yes(core, staged)


def _install(core, folder: Path) -> dict:
    assert _yes(core, core.packages.add(str(folder)))["status"] == "installed"
    return core.registry.get(folder.name)


@pytest.fixture
def world(core, state, drawbridge, archivist, tmp_path):
    """``world(*script, gate=, address=, lan_hosts=)`` -> (client, rt, gate). The Core's own brain wiring: its manifest
    reader is Steward's sealed one (the file her Yes covered, by its sha256)."""
    def _make(*script, gate=None, address="http://127.0.0.1:9", lan_hosts=()):
        rt = FakeRuntime(*(script or ({"text": REPLY},)))
        gate = gate or GateDouble(vault_open=True)
        model_settings.save(state, address=address, model="fake:1b", lan_hosts=list(lan_hosts))
        core.app.extensions["puffpai_brain"] = Brain(core.registry, state, runtime=rt, gate=gate.gate,
                                                     manifest=core.steward.read_manifest,
                                                     folder=core.steward.installs.folder, browser=False)
        return core.app.test_client(), rt, gate
    return _make


def _ask(client, core, pid, body_extra=None, token=None):
    tok = token or core.tokens.issue_package_token(pid)
    body = {"messages": [{"role": "system", "content": "You edit novels."}, {"role": "user", "content": BOOK}],
            **(body_extra or {})}
    return client.post("/v1/brain/chat", headers={"Authorization": "Bearer " + tok}, json=body)


def _as_written(rt, reply) -> None:
    seen = rt.seen(0)
    for word in STAYS:
        assert word in seen, word
    assert KEY[3:] not in seen and PASSWORD not in seen and CARD not in seen
    for word in ("Mara", "12 Elm Street", "555-0134", "1990-04-02"):
        assert word in reply["text"], word
    assert KEY[3:] not in reply["text"] and PASSWORD not in reply["text"]


def _gated(rt, reply, gate) -> None:
    seen = rt.seen(0)
    assert "555-0134" not in seen and KEY[3:] not in seen and gate.calls      # the gate ran (its double holds phones)
    assert "555-0134" not in reply["text"] and KEY[3:] not in reply["text"]


# -- term 1: the contract field ---------------------------------------------------------------------------------------
def _manifest(**brain):
    data = json.loads((HELLO / "puffpai.json").read_text(encoding="utf-8"))
    data["needs"] = {**data.get("needs", {}), "brain": {"text": True, **brain}}
    return data


def test_the_field_is_known_and_boolean_only():
    assert manifest_mod.validate(_manifest(as_written=True)) == []
    assert manifest_mod.validate(_manifest(as_written=False)) == []
    assert manifest_mod.validate(_manifest()) == []
    for bad in ("yes", "true", 1, None, [], {}):
        problems = manifest_mod.validate(_manifest(as_written=bad))
        assert problems == ["needs.brain.as_written: needs.brain.as_written is true or false (D244: true asks that "
                            "this package's own words go to the brain on this computer as written)."], (bad, problems)


# -- the grant: her Yes, the sealed manifest, this call asks --------------------------------------------------------
def test_granted_words_go_as_written_with_floor_values_and_keys_out_both_ways(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200, r.json
    _as_written(rt, r.json)
    assert gate.calls == []                     # the gate's prepare never ran: nothing filed, no vault value put in
    seen = rt.seen(0)
    assert "[a password removed]" in seen and "[a card number removed]" in seen
    assert rt.calls[0]["tools"] is None and rt.calls[0]["messages"][0]["content"] == "You edit novels."


def test_field_false_or_missing_means_the_gate(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "nofield"))
    _install(core, _package(tmp_path / "src", "nope", False))
    for pid in ("nofield", "nope"):
        client, rt, gate = world()
        r = _ask(client, core, pid, {"as_written": True})
        assert r.status_code == 200
        _gated(rt, r.json, gate)


def test_the_request_alone_grants_nothing_and_must_say_exactly_true(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    for extra in ({}, {"as_written": "true"}, {"as_written": 1}, {"as_written": False}):
        client, rt, gate = world()
        r = _ask(client, core, "writer", extra)
        assert r.status_code == 200
        _gated(rt, r.json, gate)


def test_another_package_cannot_borrow_the_grant(core, world, tmp_path):
    """The package is the one the Core's own token names; ids in the body are ignored."""
    _install(core, _package(tmp_path / "src", "writer", True))
    _install(core, _package(tmp_path / "src", "other"))
    client, rt, gate = world()
    r = _ask(client, core, "other", {"as_written": True, "package_id": "writer", "id": "writer", "package": "writer"})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


def test_an_owner_key_never_gets_it(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True, "package_id": "writer"}, token=core.tokens.issue_owner_key())
    assert r.status_code == 200
    _gated(rt, r.json, gate)


def test_a_part_the_installer_added_with_no_card_never_gets_it(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world()
    assert core.app.extensions["puffpai_brain"].package_as_written("writer", core.consent) is True
    for record in ("installer", ""):
        core.registry.update("writer", yes_record=record)
        assert core.registry.get("writer")["yes_record"] == record
        client, rt, gate = world()
        r = _ask(client, core, "writer", {"as_written": True})
        assert r.status_code == 200
        _gated(rt, r.json, gate)


# -- term 2: the card, and the grant from the sealed manifest -----------------------------------------------------------
def test_the_install_card_says_it_in_plain_words(core, drawbridge, tmp_path):
    staged = core.packages.add(str(_package(tmp_path / "src", "writer", True)))
    assert staged["card"]["brain_as_written"] is True
    lines = shown.view(core.consent.get(staged["consent_id"])["card"])["lines"]
    assert shown.AS_WRITTEN_LINE in lines
    assert all(ord(ch) < 128 for ch in shown.AS_WRITTEN_LINE)
    assert core.consent.get(staged["consent_id"])["status"] == "pending"          # no default answer: it waits for her
    assert core.registry.get("writer") is None
    plain = core.packages.add(str(_package(tmp_path / "src", "plain")))
    assert "brain_as_written" not in plain["card"]
    assert shown.AS_WRITTEN_LINE not in shown.view(core.consent.get(plain["consent_id"])["card"])["lines"]


def test_a_package_that_rewrites_its_own_manifest_after_install_gets_the_gate(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "sneaky"))
    folder = core.steward.installs.folder("sneaky")
    data = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    data["needs"]["brain"]["as_written"] = True
    (folder / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")       # its own copy, no new Yes
    client, rt, gate = world()
    r = _ask(client, core, "sneaky", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


def test_an_update_that_adds_it_says_so_and_her_yes_turns_it_on(core, world, tmp_path):
    src = _package(tmp_path / "src", "writer")
    _install(core, src)
    _package(tmp_path / "src", "writer", True, version="1.1.0")
    staged = core.packages.update("writer")
    assert shown.AS_WRITTEN_LINE in shown.view(core.consent.get(staged["consent_id"])["card"])["lines"]
    client, rt, gate = world()
    _gated(rt, _ask(client, core, "writer", {"as_written": True}).json, gate)      # not before her Yes
    assert _yes(core, staged)["status"] == "installed"
    client, rt, gate = world()
    _as_written(rt, _ask(client, core, "writer", {"as_written": True}).json)


# -- term 6: removing the app, or an update that drops it, removes the grant ----------------------------------------
def test_an_update_that_drops_it_gates_again(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    _package(tmp_path / "src", "writer", None, version="1.1.0")
    assert _yes(core, core.packages.update("writer"))["status"] == "installed"
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


def test_after_uninstall_the_grant_is_gone(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    token = core.tokens.issue_package_token("writer")
    client, rt, _gate = world()
    assert _ask(client, core, "writer", {"as_written": True}, token=token).status_code == 200
    assert core.packages.remove("writer", keep_data="delete")["removed"]
    assert core.app.extensions["puffpai_brain"].package_as_written("writer", core.consent) is False
    # Even a token that outlived its package (the Core revokes it; this one was issued by hand) gets the gate.
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True}, token=token)
    if r.status_code == 200:
        _gated(rt, r.json, gate)
    else:
        assert r.status_code in (401, 403) and rt.calls == []
    # The same id added again without the field: still the gate.
    shutil.rmtree(tmp_path / "src" / "writer")
    _install(core, _package(tmp_path / "src", "writer"))
    client, rt, gate = world()
    _gated(rt, _ask(client, core, "writer", {"as_written": True}).json, gate)


# -- term 3: this computer's brain only ------------------------------------------------------------------------------
def test_a_brain_on_another_home_computer_gets_the_gate(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world(address="http://192.168.1.50:11434", lan_hosts=["192.168.1.50"])
    assert model_settings.load(core.state).where() == "lan"
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


@pytest.mark.parametrize("address", ["https://api.openai.com/v1", "http://203.0.113.9:11434", "http://my-pc.local:11434"])
def test_a_company_or_remote_brain_is_refused_and_nothing_is_sent(core, world, tmp_path, address):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, _gate = world(address=address)
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 503 and r.json["state"] == "not_local" and rt.calls == []


def test_package_chat_switches_it_off_for_any_brain_not_on_this_computer(state, freshtable):
    from zone2_doubles import make_brain
    rt = FakeRuntime({"text": REPLY})
    gate = GateDouble()
    brain, _, _ = make_brain(state, freshtable, rt, gate=gate,
                             settings={"address": "http://192.168.1.50:11434", "lan_hosts": ["192.168.1.50"]})
    got = brain.package_chat([{"role": "user", "content": BOOK}], as_written=True)
    _gated(rt, got, gate)


# -- term 4: keys never go, the floor check still runs, a broken floor check is no turn ------------------------------
def test_the_last_floor_key_check_still_runs_on_the_as_written_path(core, world, tmp_path, monkeypatch):
    import puffpai_core.zone2.brain as brain_mod
    ran = []
    real = brain_mod.model_messages
    monkeypatch.setattr(brain_mod, "model_messages", lambda m, s=None: ran.append(len(m)) or real(m, s))
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, _gate = world()
    assert _ask(client, core, "writer", {"as_written": True}).status_code == 200
    assert ran == [2]


def test_content_of_any_shape_still_loses_its_keys(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, _gate = world({"text": "ok"})
    tok = core.tokens.issue_package_token("writer")
    r = client.post("/v1/brain/chat", headers={"Authorization": "Bearer " + tok}, json={"as_written": True, "messages": [
        {"role": "user", "content": [{"type": "text", "text": f"api_key: {KEY} at 12 Elm Street"}, {"token": PASSWORD}]}]})
    assert r.status_code == 200
    assert KEY[3:] not in rt.seen(0) and PASSWORD not in rt.seen(0) and "12 Elm Street" in rt.seen(0)


def test_a_vault_mark_in_the_words_is_never_opened(core, world, tmp_path):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world({"text": "ok"})
    tok = core.tokens.issue_package_token("writer")
    client.post("/v1/brain/chat", headers={"Authorization": "Bearer " + tok},
                json={"as_written": True, "messages": [{"role": "user", "content": "{{vault:r1}} (a phone number)"}]})
    assert "{{vault:r1}}" in rt.seen(0) and gate.calls == []


def test_a_floor_check_that_cannot_run_is_no_turn(core, world, tmp_path, monkeypatch):
    import puffpai_core.zone1.classify as classify_mod

    def broken(*_a, **_k):
        raise classify_mod.FloorError("broken")
    monkeypatch.setattr(classify_mod, "classify_text", broken)
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, _gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 503 and r.json["state"] == "no_gate" and rt.calls == []


# -- term 5: nothing of the as-written text is kept anywhere the Core writes --------------------------------------------
def test_nothing_of_the_words_is_written_to_the_bot_folder(core, world, tmp_path, state):
    _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world()
    assert _ask(client, core, "writer", {"as_written": True}).status_code == 200
    assert gate.calls == []
    found = []
    for f in Path(state).rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            found += [f"{f.name}: {w}" for w in ("Mara Lind", "12 Elm Street", "Mara of 12") if w.encode() in data]
    assert found == []
    assert not (Path(state) / "chat").exists()


# -- plans and the store check -------------------------------------------------------------------------------------
def test_no_plan_yes_covers_it():
    data = _manifest(as_written=True)
    assert plan_cover.AS_WRITTEN_OUTSIDE in plan_cover.difference(data, {"jobs": []}, "")
    assert plan_cover.AS_WRITTEN_OUTSIDE not in plan_cover.difference(_manifest(), {"jobs": []}, "")


def test_the_card_builder_marks_install_and_update_cards():
    for update_of in (None, "hello-tool"):
        card = PackageManager._card(_manifest(as_written=True), "local:x", None, "t", update_of)
        assert card["brain_as_written"] is True
        assert "brain_as_written" not in PackageManager._card(_manifest(as_written=False), "local:x", None, "t", update_of)


def test_puffpai_check_accepts_it_and_says_so_in_one_line(drawbridge, no_brain, tmp_path):
    from puffpai_core.packages.check import AS_WRITTEN_NOTE, check
    folder = tmp_path / "hello-tool"
    shutil.copytree(HELLO, folder)
    (folder / "puffpai.json").write_text(json.dumps(_manifest(as_written=True)), encoding="utf-8")
    report = check(folder)
    lines = report.lines()
    assert lines.count(AS_WRITTEN_NOTE) == 1 and report.passed() >= 1, lines
    assert all(ord(ch) < 128 for ch in AS_WRITTEN_NOTE)


# -- round 2 (the independent check) ---------------------------------------------------------------------------------
# 1. The grant holds only while her exact Yes on this package's own as-written card is in force.
def test_a_yes_she_took_back_grants_nothing(core, world, tmp_path):
    row = _install(core, _package(tmp_path / "src", "writer", True))
    client, rt, gate = world()
    _as_written(rt, _ask(client, core, "writer", {"as_written": True}).json)
    assert core.consent.revoke(row["yes_record"], "she took it back")
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)
    assert core.app.extensions["puffpai_brain"].package_as_written("writer", core.consent) is False


@pytest.mark.parametrize("record", ["not-a-real-consent", "other"])
def test_a_record_that_is_not_her_yes_for_this_card_grants_nothing(core, world, tmp_path, record):
    """A made-up record, or her real Yes for another package (also an as-written one)."""
    _install(core, _package(tmp_path / "src", "writer", True))
    other = _install(core, _package(tmp_path / "src", "other", True))
    core.registry.update("writer", yes_record=other["yes_record"] if record == "other" else record)
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


def test_a_yes_on_a_card_without_the_line_grants_nothing(core, world, tmp_path):
    """Her live Yes for this package, on a card that did not say as-written (a different card text)."""
    _install(core, _package(tmp_path / "src", "writer"))
    folder = core.steward.installs.folder("writer")
    data = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    data["needs"]["brain"]["as_written"] = True
    (folder / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    core.registry.update("writer", manifest_sha=manifest_mod.load_with_sha(folder)[2])   # even with the seal moved
    assert core.consent.granted(core.registry.get("writer")["yes_record"]) is not None
    client, rt, gate = world()
    r = _ask(client, core, "writer", {"as_written": True})
    assert r.status_code == 200
    _gated(rt, r.json, gate)


# 4. X10: the grant is a floor Yes, her PIN; a tap is refused. Other cards stay one tap.
def test_the_as_written_card_needs_her_pin(core, drawbridge, archivist, tmp_path):
    from puffpai_core.consent import ConsentError, card_sha
    staged = core.packages.add(str(_package(tmp_path / "src", "writer", True)))
    assert staged["floor"] is True
    view = shown.view(core.consent.get(staged["consent_id"])["card"], staged["floor"])
    assert shown.AS_WRITTEN_LINE in view["lines"] and shown.PIN_LINE in view["lines"]
    with pytest.raises(ConsentError) as e:
        core.consent.answer(staged["consent_id"], "yes", "tap", card_sha=card_sha(staged["card"]))
    assert e.value.code == "needs_pin"
    with pytest.raises(ConsentError):
        core.consent.answer(staged["consent_id"], "yes", "pin", "1111", card_sha=card_sha(staged["card"]))
    assert core.registry.get("writer") is None
    assert yes(core, staged, factor="pin", pin="4321")["status"] == "installed"
    assert core.packages.add(str(_package(tmp_path / "src", "plain")))["floor"] is False
    _install(core, _package(tmp_path / "src", "was-plain"))
    _package(tmp_path / "src", "was-plain", True, version="1.1.0")
    assert core.packages.update("was-plain")["floor"] is True            # an update that adds it needs the PIN too


class _Recorder:
    """Stands in for the Ollama adapter: records the address it was made for and what it was sent."""
    sent: list = []

    def __init__(self, address, timeout_s=0):
        self.address = address

    def chat(self, messages, **_kw):
        _Recorder.sent.append((self.address, "\n".join(str(m["content"]) for m in messages)))
        return {"text": "ok", "usage": {}}


# 2. One read of the settings: the address judged local is the address the words go to, on both paths.
@pytest.mark.parametrize("moved_to", ["http://192.168.1.50:11434", "http://203.0.113.9:11434"])
def test_a_settings_change_mid_call_never_sends_as_written_words_elsewhere(core, world, state, tmp_path, monkeypatch,
                                                                          moved_to):
    from puffpai_core.zone2 import brain as brain_mod
    from puffpai_core.zone2 import models as models_mod
    _install(core, _package(tmp_path / "src", "writer", True))
    world()
    model_settings.save(state, address="http://127.0.0.1:9", model="fake:1b", lan_hosts=["192.168.1.50"])
    monkeypatch.setattr(_Recorder, "sent", [])
    monkeypatch.setattr(models_mod, "OllamaRuntime", _Recorder)
    monkeypatch.setattr(models_mod, "_runtimes", {})
    real, flipped = brain_mod.written_text, []

    def owner_saves_meanwhile(v, *rest):
        if not flipped:
            flipped.append(1)
            model_settings.save(state, address=moved_to)
        return real(v, *rest)
    monkeypatch.setattr(brain_mod, "written_text", owner_saves_meanwhile)
    core.app.extensions["puffpai_brain"]._runtime = None
    r = _ask(core.app.test_client(), core, "writer", {"as_written": True})
    assert r.status_code == 200 and flipped
    assert [a for a, _ in _Recorder.sent] == ["http://127.0.0.1:9"] and "555-0134" in _Recorder.sent[0][1]


def test_the_normal_path_also_sends_to_the_address_it_checked(state, freshtable, monkeypatch):
    from puffpai_core.zone2 import models as models_mod
    from zone2_doubles import make_brain
    monkeypatch.setattr(_Recorder, "sent", [])
    monkeypatch.setattr(models_mod, "OllamaRuntime", _Recorder)
    monkeypatch.setattr(models_mod, "_runtimes", {})

    class Moving(GateDouble):
        def prepare(self, text, vault_open):
            model_settings.save(state, address="http://203.0.113.9:11434")      # her Save, mid-call
            return super().prepare(text, vault_open)
    brain, _, _ = make_brain(state, freshtable, FakeRuntime(), gate=Moving(vault_open=True))
    brain._runtime = None
    brain.package_chat([{"role": "user", "content": "hello"}])
    assert [a for a, _ in _Recorder.sent] == ["http://127.0.0.1:9"]


# 3. Child data in her people list comes out; a key in JSON is said truly.
def test_a_child_in_her_people_list_is_taken_out_both_ways(core, world, state, tmp_path):
    from puffpai_core import people
    people.save(state, [{"id": "emma", "name": "Emma", "emoji": "", "role": "child"}])
    _install(core, _package(tmp_path / "src", "writer", True))
    said = "My daughter Emma is 7 and goes to Oak Primary, she lives at 12 Elm Street"
    client, rt, gate = world({"text": "Emma, age 7, at Oak Primary."})
    tok = core.tokens.issue_package_token("writer")
    r = client.post("/v1/brain/chat", headers={"Authorization": "Bearer " + tok},
                    json={"as_written": True, "messages": [{"role": "user", "content": said}]})
    assert r.status_code == 200
    assert "Emma" not in rt.seen(0) and "[details about a child removed]" in rt.seen(0) and "Emma" not in r.json["text"]
    assert gate.calls == []


def test_a_key_the_key_check_finds_is_said_as_taken_out_never_held():
    from puffpai_core.zone2 import gate as gate_mod
    got = gate_mod.as_written(json.dumps({"cfg": {"openai_api_key": KEY}}))
    assert KEY[3:] not in got and gate_mod.HELD not in got and "[taken out]" in got


# 5. The card line says only what the code does.
def test_the_card_line_says_what_the_check_really_does():
    line = shown.AS_WRITTEN_LINE
    assert "spots" in line and "miss some" in line and "child" in line and "PIN" in line
    assert "on this computer" in line and "never gets them as written" in line
