"""D212, round two of an independent verifier: a Core that stops hard in the middle of her Stop; a card taken for a build's
by the shape of its target; Your turn steps left open; a plan Yes refused during the stop left granted. Each case is pinned
as it reproduced it, with fakes, and one with real Docker (skipped where Docker does not answer)."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from puffpai_core.packages import manifest
from puffpai_core.zone3 import docker_labels
from puffpai_core.zone3.toolsmith_host import settings as settings_mod
from puffpai_core.zone3.toolsmith_host import store, try_box
from puffpai_core.zone3.toolsmith_host.service import ToolsmithHost
from test_i18e_check_again import _started, _world
from test_t11_d212_stop_build import Bridge, _unstarted, _waiting_card, _wire
from toolsmith_fakes import World


def _half(w, b, **extra):
    """Her Stop with only its first write landed (the mark), then the Core stopped hard."""
    now = settings_mod.now()
    w.host.store.change(b["id"], lambda x: x.update(stopped={"by": "owner", "at": now, "started": True, "apps": [],
                                                             "library": 0, "done": False, **extra}))


def _second(tmp_path, state, monkeypatch):
    w2 = World(tmp_path / "second", state)
    _wire(w2, Bridge(), monkeypatch)
    return w2


# -- 1. a stop the Core did not finish runs to its end ------------------------------------------------------------------
@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("where", ["after the mark", "after tries ended", "after cards closed"])
def test_a_stop_cut_off_by_a_hard_stop_finishes_at_the_next_start(tmp_path, state, monkeypatch, where):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("building", "planned"))
    again_card = w.ports.consent_request("package", store.bridge_target(b["id"]), {"build": b["id"], "again": ["x"]})
    _half(w, b)
    if where != "after the mark":
        w.host.store.change(b["id"], lambda x: x["jobs"][0]["run"].update(state="held", line="Stopped by you."))
    if where == "after cards closed":
        w.ports.consent.expire(again_card)
    w2 = _second(tmp_path, state, monkeypatch)
    w2.ports.consent = w.ports.consent                                 # the same consent store, read by the new Core
    assert b["id"] in w2.host.settle_after_restart()
    after = w2.host.store.read(b["id"])
    assert after["stopped"]["done"] is True
    assert [(j["run"]["state"], j["run"].get("line")) for j in after["jobs"]] == [("held", "Stopped by you."), ("held", "Stopped by you.")]
    assert w2.ports.consent_state(again_card)["status"] != "pending"
    summary = next(x for x in w2.host.status()["builds"] if x["id"] == b["id"])
    assert not any(j["status"].startswith("building") for j in summary["jobs"])
    # after it, it is a stopped build like any other: Check again goes on with it
    got = w2.host.again(b["id"])
    assert got["again"]["state"] in ("started", "asking")


def test_her_press_finishes_a_stop_that_was_cut_off(tmp_path, state, monkeypatch):
    """Verifier's case: with the mark only, Stop said "already ended" and Check again was refused."""
    w = _world(tmp_path, state)
    b, cid = _started(w, ("building", "planned"))
    now = settings_mod.now()   # the verifier wrote the mark with no "done" at all: that is not finished either
    w.host.store.change(b["id"], lambda x: x.update(stopped={"by": "owner", "at": now, "started": True, "apps": [], "library": 0}))
    w2 = _second(tmp_path, state, monkeypatch)
    assert w2.host._stoppable(w2.host.store.read(b["id"])) is True
    got = w2.host.stop_by_owner(b["id"])
    assert got["stopped"] is True and got["build"]["stopped"]["done"] is True
    assert [j["run"]["state"] for j in got["build"]["jobs"]] == ["held", "held"]
    assert w2.host.stop_by_owner(b["id"])["stopped"] is False          # done now: a second press changes nothing


# -- 1. try boxes: by their labels, the build's at Stop, every one at Core start -------------------------------------
class FakeDocker:
    def __init__(self, listed):
        self.listed, self.calls = listed, []

    def __call__(self, args, **kw):
        self.calls.append(list(args[1:]))
        joined = " ".join(args[1:])
        out = ""
        for kind, names in self.listed.items():
            if joined.startswith(kind) and "--format" in args:   # D217: rows as the format asks; an ID is its name here
                from d217_docker_fake import render
                out = "\n".join(render(args[-1], {"ID": n, "Names": n, "Name": n},
                                       {"com.puffpai.role": 'gate' if n.endswith(('-gate', '-in')) else 'try'})
                                for n in names)
        return subprocess.CompletedProcess(args, 0, out, "")


def test_the_try_box_labels_name_the_build():
    got = docker_labels.labels("mybot", "noter", "try", trying=True, build="20261113-010101-aaaaaa")
    assert got[docker_labels.BUILD] == "20261113-010101-aaaaaa"
    assert docker_labels.BUILD not in docker_labels.labels("mybot", "noter", "app")          # an app's box: never


def test_core_start_removes_every_try_box_of_this_bot_by_label_and_never_an_apps(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    d = FakeDocker({"ps": ["ppbox-noter-gate", "ppbox-noter-c1"], "network": ["ppbox-noter-in"], "volume": ["ppbox-noter-venv"]})
    w.ports.box_engine = lambda: ""
    w.ports.box_runner = d
    w.host.settle_after_restart()
    assert w.host.box_sweep.wait(20)                                       # it runs in the background
    from puffpai_core import install_id
    lists = [c for c in d.calls if "--format" in c]
    assert lists and all(f"label={docker_labels.TRY}=1" in " ".join(c) for c in lists)
    assert all(f"label={docker_labels.BOT}={state.name}" in " ".join(c) for c in lists)
    assert all(f"label={docker_labels.INSTALL}={install_id.get(state)}" in " ".join(c) for c in lists)   # round three
    assert not any(f"{docker_labels.BUILD}=" in " ".join(c) for c in lists)             # at start: every try box is left over
    removed = [c for c in d.calls if "--format" not in c]
    assert ["rm", "-f", "ppbox-noter-gate"] in removed and ["network", "rm", "ppbox-noter-in"] in removed
    assert ["volume", "rm", "-f", "ppbox-noter-venv"] in removed
    assert not any("role=app" in " ".join(c) for c in d.calls)


def test_a_stop_removes_that_builds_boxes_by_its_label(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("building",))
    _wire(w, Bridge(), monkeypatch)
    d = FakeDocker({})
    w.ports.box_engine = lambda: ""
    w.ports.box_runner = d
    w.host.stop_by_owner(b["id"])
    lists = [" ".join(c) for c in d.calls if "--format" in c]
    assert lists and all(f"label={docker_labels.BUILD}={b['id']}" in c for c in lists)
    from puffpai_core import install_id
    assert all(f"label={docker_labels.INSTALL}={install_id.get(state)}" in c for c in lists)


def test_no_docker_answering_sweeps_nothing(tmp_path, state):
    w = _world(tmp_path, state)
    d = FakeDocker({})
    w.ports.box_engine = lambda: "Docker is not running."
    w.ports.box_runner = d
    assert w.host.sweep_try_boxes() == [] and d.calls == []


# -- 2. a card is a build's only by the full build id it carries ------------------------------------------------------
def test_a_package_named_like_a_build_is_never_taken_for_one():
    bid = "20261113-010101-abc123"
    pkg_card = {"scope": {"kind": "package", "target": "toolsmith-build-abc123"}, "covers": {}, "card": {"title": "Add My Tool?"}}
    assert ToolsmithHost.card_of_build(pkg_card, bid) is False
    assert ToolsmithHost.card_of_build({"scope": {"target": "toolsmith-build-abc123.holds-0"}, "card": {}}, bid) is False
    other = {"scope": {"target": "toolsmith-build-abc123"}, "covers": {"build": "20261112-090909-abc123"}}
    assert ToolsmithHost.card_of_build(other, bid) is False                    # the same six characters, another build
    assert ToolsmithHost.card_of_build({"covers": {"build": bid}}, bid)
    assert ToolsmithHost.card_of_build({"covers": {"of_build": bid}}, bid)
    assert ToolsmithHost.card_of_build({"card": {"for_build": bid}}, bid)
    assert ToolsmithHost.card_of_build({"card": {"plan": {"build": bid}}}, bid)


def test_the_manifest_check_refuses_a_build_shaped_id():
    m = {"schema": "puffpai-package/1", "id": "toolsmith-build-abc123", "kind": "tool", "name": "x", "version": "1.0.0",
         "description": "d", "author": "a", "license": "MIT"}
    said = manifest.validate(m)
    assert "The id 'toolsmith-build-abc123' has the shape BuildBot gives its own builds (toolsmith-build-...), so no " \
           "package may use it. Pick another id." in said
    assert not any("shape BuildBot gives" in p for p in manifest.validate({**m, "id": "toolsmith-helper"}))


def test_a_hold_card_and_a_setup_card_carry_the_full_build_id():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "core" / "puffpai_core" / "zone3" / "toolsmith_host"
    assert 'card["for_build"] = build_id' in (root / "trials.py").read_text(encoding="utf-8")
    assert 'shown["for_build"] = str(rec.build_id)' in (root / "setup_programs.py").read_text(encoding="utf-8")


# -- 3. Your turn steps of the build close -----------------------------------------------------------------------------
def test_her_stop_closes_the_builds_your_turn_steps_and_no_other(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("building", "planned"))
    other, _ = _started(w, ("building",))
    checklist = w.app.extensions["puffpai.checklist"]
    w.ports.checklist = checklist
    step = {"id": "reach", "kind": "confirm", "title": "Let Toolsmith reach outside X's folder", "why": "a try asked", "text": "x"}
    mine = [checklist.add(dict(step, id=f"s{n}"), "toolsmith", [f"job:{b['jobs'][n]['id']}"], trust="core",
                          raised_by="toolsmith")["id"] for n in (0, 1)]
    theirs = checklist.add(dict(step, id="t0"), "toolsmith", [f"job:{other['jobs'][0]['id']}"], trust="core",
                           raised_by="toolsmith")["id"]
    _wire(w, Bridge(), monkeypatch)
    w.host.stop_by_owner(b["id"])
    for sid in mine:
        row = checklist.get(sid)
        assert row["state"] == "skipped" and row["closed_by"] == "Stopped by you"
        assert checklist.done(sid)[1]["state"] == "skipped"                 # pressing a leftover one does nothing
    assert checklist.get(theirs)["state"] == "open"


# -- 4. a plan Yes refused during the stop is taken back in the store --------------------------------------------------
def test_a_plan_yes_refused_during_the_stop_is_taken_back(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b = _unstarted(w)
    cid = _waiting_card(w, b)
    _wire(w, Bridge(), monkeypatch)
    real = w.host._stop_store_adds

    def her_yes_now(bid):
        real(bid)
        w.ports.consent.say_yes(cid)
        with pytest.raises(PermissionError):
            w.host.start(bid, cid)
    monkeypatch.setattr(w.host, "_stop_store_adds", her_yes_now)
    w.host.stop_by_owner(b["id"])
    assert w.ports.consent_state(cid)["status"] == "revoked"
    assert w.ports.consent.notes[cid] == "Stopped by you, so this card is closed."
    assert w.runner.runs == []


def test_the_core_store_keeps_the_reason_with_a_revoke(state):
    from puffpai_core.consent.store import ConsentStore
    s = ConsentStore(state / "consent.db")
    card = s.ask("package", "toolsmith-build-abc123", {"build": "x"})
    s.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])
    assert s.revoke(card["consent_id"], note="Stopped by you, so this card is closed.")
    rec = s.get(card["consent_id"])
    assert rec["status"] == "revoked" and rec["note"] == "Stopped by you, so this card is closed."


# -- 1, for real: Docker -----------------------------------------------------------------------------------------------
def _left(prefix):
    out = {}
    for kind, args in (("containers", ["ps", "-a", "--format", "{{.Names}}"]), ("networks", ["network", "ls", "--format", "{{.Name}}"]),
                       ("volumes", ["volume", "ls", "--format", "{{.Name}}"])):
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
        out[kind] = [n for n in r.stdout.split() if n.startswith(prefix)]
    return out


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_hard_stop_mid_stop_with_a_real_docker_box(tmp_path, monkeypatch):
    if try_box.engine():
        pytest.skip("Docker is not answering here")
    from test_d193_try_box import URL
    state = tmp_path / f"d212bot-{__import__('secrets').token_hex(4)}"     # its own bot name (round three)
    w = World(tmp_path, state)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("print('hi')\n")
    w.ports.fixture_repo = repo
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": URL}
    w.ports.box_engine = lambda: ""
    try:
        st = w.host.settings()
        job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What did I note?"}
        b = w.host.store.create("notes", [job], st)
        w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
            {"name": "d212rtwo", "full_name": "example/d212rtwo", "runtime": "python", "source": "github"}]}}]}, {**st, "box": True}, "")
        w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
        b = w.host.store.read(b["id"])
        t = w.host.trials.open(b["id"], b["jobs"][0]["id"], "github:example/d212rtwo")
        rec = w.host.trials.get(b["id"], t["try_id"])
        assert w.host.trials.download(rec)["ok"]
        w.host.trials.check(rec)
        assert rec.box is not None and rec.box.is_up
        prefix = rec.box.prefix
        py = r".venv\Scripts\python" if sys.platform == "win32" else ".venv/bin/python"
        assert w.host.trials.run(rec, {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]}).get("ok")
        assert w.host.trials.write(rec, "wait.py", "import time\ntime.sleep(600)\n").get("ok")
        w.host.trials.start(rec, {"program": py, "args": ["wait.py"]})
        w.host.store.change(b["id"], lambda x: [j["run"].update(state="building") for j in x["jobs"]])
        time.sleep(2)
        assert _left(prefix)["containers"], "nothing ran in the box"
        _half(w, b)
        w.host.trials._tries.clear()                                      # a hard stop ends nothing
        w2 = World(tmp_path / "second", state)
        w2.ports.box_engine = lambda: ""
        assert b["id"] in w2.host.settle_after_restart()
        assert w2.host.box_sweep.wait(30)
        assert _left(prefix) == {"containers": [], "networks": [], "volumes": []}
        after = w2.host.store.read(b["id"])
        assert after["stopped"]["done"] is True and [j["run"]["state"] for j in after["jobs"]] == ["held"]
    finally:
        left = _left("ppbox-d212rtwo")
        for n in left["containers"]:
            subprocess.run(["docker", "rm", "-f", n], capture_output=True)
        for n in left["networks"]:
            subprocess.run(["docker", "network", "rm", n], capture_output=True)
        for n in left["volumes"]:
            subprocess.run(["docker", "volume", "rm", "-f", n], capture_output=True)
        w.host.stop(timeout=10)
