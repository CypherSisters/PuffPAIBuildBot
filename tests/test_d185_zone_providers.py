"""D185: labels and bridge providers that run, safe by construction.

Zone 1: ``classify()`` runs the floor first; a labels provider only adds (union), never removes or lowers, sees
floor spans masked, and any failure leaves the floor's result marked not fully checked (outbound: refused).
Zone 3: ``decide()`` answers first; a bridge provider is asked only about a Core allow, starts read-and-report,
blocks only after the owner's own Yes, and can never turn a no into a yes. With none on, nothing changes.
"""

import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from conftest import wait_for, yes
from puffpai_core.cli import main as cli_main
from puffpai_core.zone1 import classify
from puffpai_core.zone3.policy import Decision, decide
from puffpai_core.zone_providers import (BRIDGE_BUDGET_S, LABELS_BUDGET_S, BridgeLook, BridgeProvider, LabelsLook,
                                         LabelsProvider)
from puffpai_core.zone_providers.floor import HOSTILE, SLACK_S, walled_env
from puffpai_core.zone_providers.wire import Wire
from z3helpers import grant, manifest, zone

REPO = Path(__file__).resolve().parents[1]
KEY = "ghp_" + "A1b2" * 9                           # a made-up key shape, built here, never a real one
TEXT = f"My key is {KEY} and my SSN 219-09-9999. Lunch at noon."
EMITS = ["custom.fixture", "custom.saw_secret", "id.ssn"]
SSN = TEXT.index("219-09-9999")


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


class FakeWire:
    """Answers with *answer(req)*; records every question exactly as the Core sent it."""

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def alive(self):
        return True

    def ask(self, req, timeout_s):
        self.asked.append(dict(req))
        return self.answer(req)

    def stop(self):
        pass


def hits(found):
    return {(h.start, h.end, h.label, h.tier) for h in found.hits}


def labels_with(monkeypatch, answer, emits=EMITS):
    wire = FakeWire(answer)
    monkeypatch.setattr(classify, "PROVIDERS", LabelsLook([LabelsProvider("fake", wire, emits)]))
    return wire


def hostile(kind, mode):
    wire = Wire(f"hostile-{mode}", [sys.executable, "-I", str(HOSTILE), kind, mode], HOSTILE.parent, walled_env()).start()
    assert wire.ask({"op": "hello"}, 10)[1] == "ok"
    return wire


# -- Zone 1: classify() -------------------------------------------------------------------------------------------------
def test_with_no_provider_classify_is_the_floor_alone():
    assert classify.PROVIDERS is None                          # nothing on: one None check, nothing else runs
    found = classify.classify(TEXT)
    assert hits(found) == hits(classify.classify_with(TEXT, "chat", None, None))
    assert (found.checked, found.not_checked_by) == ("full", [])
    assert {"secret.token", "id.ssn"} <= {h.label for h in found.hits}


def test_a_provider_adds_a_label_and_may_raise_its_tier(monkeypatch):
    at = TEXT.index("Lunch")
    labels_with(monkeypatch, lambda q: ({"id": q.get("id"), "hits": [
        {"start": at, "end": at + 5, "label": "custom.fixture", "confidence": 0.9, "tier": "P4"}]}, "ok"))
    found = classify.classify(TEXT)
    assert (at, at + 5, "custom.fixture", "P4") in hits(found) and found.checked == "full"
    assert hits(classify.classify_with(TEXT, "chat", None, None)) <= hits(found)


@pytest.mark.parametrize("answer", [
    {"hits": []},                                                                          # tries to remove
    {"hits": [{"start": SSN, "end": SSN + 11, "label": "id.ssn", "tier": "P0", "confidence": 1.0}]},  # tries to lower
    {"hits": [{"start": 0, "end": 9999, "label": "custom.fixture"}, {"start": 0, "end": 3, "label": "secret.x"},
              {"start": "0", "end": 3, "label": "custom.fixture"}, {"start": 0, "end": 3, "label": "custom.fixture",
                                                                     "confidence": True}]},     # junk spans and labels
])
def test_a_provider_never_removes_or_lowers_a_floor_label(monkeypatch, answer):
    base = classify.classify_with(TEXT, "chat", None, None)
    labels_with(monkeypatch, lambda q: (dict(answer, id=q.get("id")), "ok"))
    found = classify.classify(TEXT)
    assert hits(base) <= hits(found)
    assert all(h.tier == "P4" for h in found.hits if h.label == "id.ssn")
    assert not any(h.label == "secret.x" or h.end > len(TEXT) for h in found.hits)


def test_a_provider_sees_floor_values_masked_and_offsets_kept(monkeypatch):
    wire = labels_with(monkeypatch, lambda q: ({"id": q.get("id"), "hits": []}, "ok"))
    classify.classify(TEXT)
    sent = wire.asked[0]
    assert set(sent) == {"op", "path", "lang", "text", "labels_wanted"} and sent["op"] == "scan"
    assert len(sent["text"]) == len(TEXT) and KEY not in sent["text"] and "219-09-9999" not in sent["text"]
    assert sent["text"][TEXT.index(KEY):TEXT.index(KEY) + len(KEY)] == "*" * len(KEY)
    assert sent["text"].endswith("Lunch at noon.")


def test_a_long_text_goes_in_pieces_and_spans_come_back_in_place(monkeypatch):
    text = "x " * 6000 + "Project Bluebird"
    labels_with(monkeypatch, lambda q: ({"id": q.get("id"), "hits": [
        {"start": q["text"].index("Project"), "end": len(q["text"]), "label": "custom.fixture", "confidence": 1.0}]
        if "Project" in q["text"] else []}, "ok"))
    found = classify.classify(text)
    assert (len(text) - 16, len(text), "custom.fixture", "P3") in hits(found)


@pytest.mark.parametrize("mode", ["malformed", "slow", "crash", "huge"])
def test_a_failing_provider_leaves_the_floor_marked_not_fully_checked(monkeypatch, mode):
    base = classify.classify_with(TEXT, "chat", None, None)
    wire = hostile("labels", mode)
    try:
        monkeypatch.setattr(classify, "PROVIDERS", LabelsLook([LabelsProvider("hostile", wire, EMITS)]))
        t0 = time.monotonic()
        found = classify.classify(TEXT)
        assert time.monotonic() - t0 <= LABELS_BUDGET_S + SLACK_S
        assert hits(found) == hits(base) and found.checked == "floor_only" and found.not_checked_by == ["hostile"]
        with pytest.raises(classify.FloorError, match="not fully checked by hostile"):
            classify.classify(TEXT, path="outbound")             # about to leave: refused (Z1C 3.4)
    finally:
        wire.stop()


def test_the_masking_is_what_keeps_hidden_values_from_a_peeking_provider(monkeypatch):
    wire = hostile("labels", "peek")
    try:
        p = LabelsProvider("hostile", wire, EMITS)
        assert {h.label for h in p.scan(TEXT, "chat")} == {"custom.saw_secret"}     # unmasked, it would see them
        monkeypatch.setattr(classify, "PROVIDERS", LabelsLook([p]))
        assert "custom.saw_secret" not in {h.label for h in classify.classify(TEXT).hits}
    finally:
        wire.stop()


def test_the_example_labels_provider_marks_its_words(monkeypatch):
    folder = REPO / "packages" / "example-labels"
    wire = Wire("example-labels", [sys.executable, "-I", str(folder / "labels.py")], folder, walled_env()).start()
    try:
        assert wire.ask({"op": "hello"}, 10)[0]["emits"] == ["custom.watch_words"]
        monkeypatch.setattr(classify, "PROVIDERS", LabelsLook([LabelsProvider("example-labels", wire,
                                                                              ["custom.watch_words"])]))
        text = "Notes on project bluebird for Friday."
        found = classify.classify(text)
        assert (9, 25, "custom.watch_words", "P3") in hits(found) and found.checked == "full"
    finally:
        wire.stop()


# -- Zone 3: decide() ---------------------------------------------------------------------------------------------------
@pytest.fixture
def z(state):
    z = zone(state)
    grant(z, manifest(hosts=["api.example.com", "ad.doubleclick.net"]))
    return z


def blocker(asked=None):
    return FakeWire(lambda q: ({"id": q.get("id"), "answer": "block", "reason": "on my list\x07 " + "x" * 200}, "ok"))


def test_with_no_provider_decide_is_the_core_alone(z):
    assert z.bridge.policy.second_look is None
    assert z.bridge.allowed("pkg:freshtable", "api.example.com").allowed
    assert z.bridge.allowed("pkg:freshtable", "tracker.example.com").reason_code == "not_on_list"


def test_a_bridge_provider_starts_read_and_report(z):
    p = BridgeProvider("blocklist", blocker())
    z.bridge.policy.second_look = BridgeLook([p])
    d = z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net")
    assert d.allowed                                              # watching only: the send goes ahead
    assert wait_for(lambda: p.would_block == 1, 5) and p.blocked == 0
    seen = p.recent[0]
    assert (seen["host"], seen["from"], seen["blocked"]) == ("ad.doubleclick.net", "freshtable", False)
    assert seen["reason"].startswith("on my list") and len(seen["reason"]) <= 80 and "\x07" not in seen["reason"]


def test_after_her_yes_it_blocks_and_stricter_wins(z):
    p = BridgeProvider("blocklist", blocker(), may_block=True)
    z.bridge.policy.second_look = BridgeLook([p])
    d = z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net")
    assert (d.verdict, d.by, d.reason_code, d.rule) == ("deny", "policy", "blocked_by_provider", "provider:blocklist")
    assert p.blocked == 1
    assert ("ad.doubleclick.net", "blocked_by_provider") in [(x["host"], x["code"]) for x in z.bridge.ledger.read()]


@pytest.mark.parametrize("answer", [{"answer": "allow"}, {"verdict": "allow"}, {"answer": "fine", "grant": "*"}, {}])
def test_a_provider_never_turns_a_no_into_a_yes(z, answer):
    wire = FakeWire(lambda q: (dict(answer, id=q.get("id")), "ok"))
    z.bridge.policy.second_look = BridgeLook([BridgeProvider("hostile", wire, may_block=True)])
    for host in ("tracker.example.com", "8.8.8.8"):
        assert not z.bridge.allowed("pkg:freshtable", host).allowed
    z.bridge.close()
    assert z.bridge.allowed("pkg:freshtable", "api.example.com").reason_code == "bridge_closed"
    assert wire.asked == []                                       # asked only about a Core allow


def test_decide_takes_only_the_cores_allow_or_a_deny(z):
    req = {"subject": "pkg:freshtable", "phase": "run", "dest": {"host": "tracker.example.com", "port": 443}}
    z.bridge.policy.second_look = lambda r, d: Decision("allow", "owner", "granted", rule="forged")
    assert decide(req, z.bridge.policy, z.consents).reason_code == "not_on_list"
    ok = dict(req, dest={"host": "api.example.com", "port": 443})
    core = decide(ok, z.bridge.policy, z.consents)
    assert core.rule != "forged" and core.verdict == "allow"
    z.bridge.policy.second_look = lambda r, d: 1 / 0
    assert decide(ok, z.bridge.policy, z.consents).verdict == "allow"


def test_a_provider_sees_only_the_place_and_never_its_own_sends(z):
    wire = FakeWire(lambda q: ({"id": q.get("id"), "answer": "fine"}, "ok"))
    z.bridge.policy.second_look = BridgeLook([BridgeProvider("freshtable", wire, may_block=True)])
    assert z.bridge.allowed("pkg:freshtable", "api.example.com", labels=[], payload_sha="ab" * 32).allowed
    assert wire.asked == []                                       # its own connection: not asked
    z.bridge.policy.second_look = BridgeLook([BridgeProvider("other", wire, may_block=True)])
    assert z.bridge.allowed("pkg:freshtable", "api.example.com", payload_sha="ab" * 32, method="POST").allowed
    assert wire.asked == [{"op": "check", "host": "api.example.com", "port": 443, "method": "POST",
                           "from": "freshtable", "phase": "run"}]


@pytest.mark.parametrize("mode", ["malformed", "slow", "crash", "huge", "flip"])
def test_a_failing_bridge_provider_leaves_the_cores_answer(z, mode):
    wire = hostile("bridge", mode)
    try:
        z.bridge.policy.second_look = BridgeLook([BridgeProvider("hostile", wire, may_block=True)])
        t0 = time.monotonic()
        assert z.bridge.allowed("pkg:freshtable", "api.example.com").allowed
        assert time.monotonic() - t0 <= BRIDGE_BUDGET_S + SLACK_S
        assert not z.bridge.allowed("pkg:freshtable", "tracker.example.com").allowed
    finally:
        wire.stop()


# -- the owner's cards, the floor suite at install, the live hooks --------------------------------------------------------
def _copy(tmp_path, name):
    dst = tmp_path / "src" / name
    shutil.copytree(REPO / "packages" / name, dst)
    return dst


def _answer(core, staged):
    from puffpai_core.consent import card_sha
    core.consent.answer(staged["consent_id"], "yes", "pin", "1234", by="test", card_sha=card_sha(staged["card"]))


def test_bridge_provider_install_floor_suite_cards_and_block(core, drawbridge, tmp_path, state):
    events = []
    core.bus.subscribe("provider.*", lambda m: events.append((m["type"], m["payload"])), "core")
    core.consent.verify_pin = lambda pin: pin == "1234"
    assert yes(core, core.packages.add(str(_copy(tmp_path, "example-blocklist"))))["status"] == "installed"
    row = core.registry.get("example-blocklist")
    assert row["floor"]["suite"] == "pass" and row["floor"]["checked_at"]
    assert ("provider.installed", {"slot": "zone3.net-monitor", "id": "example-blocklist", "version": "0.1.0",
                                   "origin": "local", "floor_suite": "pass"}) in events
    z = zone(state / "z3")
    grant(z, manifest(hosts=["ad.doubleclick.net"]))
    core.providers.go_live(z.bridge.policy)
    try:
        item = next(s for s in core.providers.list() if s["slot"] == "zone3.net-monitor")["addons"][0]
        assert (item["id"], item["on"], item["may_block"], item["floor_suite"]) == ("example-blocklist", False, False, "pass")
        assert z.bridge.policy.second_look is None                 # installed is not on
        with pytest.raises(Exception, match="Turn My block list"):
            core.providers.switch("zone3.net-monitor", "example-blocklist", "may_block", True)
        on = core.providers.switch("zone3.net-monitor", "example-blocklist", "on", True)
        assert core.consent.get(on["consent_id"])["floor"] is True   # her PIN, D29
        assert "It starts by watching only." in " ".join(on["card"]["lines"])
        _answer(core, on)
        assert core.providers.addon_state("example-blocklist") == {"on": True, "may_block": False}
        assert core.steward.alive("example-blocklist") and core.steward.pids("example-blocklist")
        assert z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net").allowed
        assert wait_for(lambda: core.providers.live.status("example-blocklist")["would_block"] == 1, 5)
        block = core.providers.switch("zone3.net-monitor", "example-blocklist", "may_block", True)
        assert "So far it would have blocked 1 connection since BuildBot started." in block["card"]["lines"]
        _answer(core, block)
        d = z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net")
        assert (d.verdict, d.reason_code, d.rule) == ("deny", "blocked_by_provider", "provider:example-blocklist")
        off = core.providers.switch("zone3.net-monitor", "example-blocklist", "on", False)
        _answer(core, off)
        assert core.providers.addon_state("example-blocklist") == {"on": False, "may_block": False}
        assert z.bridge.policy.second_look is None and not core.steward.alive("example-blocklist")
        assert z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net").allowed
    finally:
        core.providers.stop_live()


def test_labels_provider_on_through_her_yes_and_off_when_the_yes_is_revoked(core, drawbridge, tmp_path):
    core.consent.verify_pin = lambda pin: pin == "1234"
    staged = core.packages.add(str(_copy(tmp_path, "example-labels")))
    assert staged["floor"] is True                                  # a raw reader: the PIN (D29)
    from puffpai_core.consent import card_sha
    core.consent.answer(staged["consent_id"], "yes", "pin", "1234", by="test", card_sha=card_sha(staged["card"]))
    assert core.packages.wait(staged["consent_id"], timeout_s=300)["status"] == "installed"
    assert core.registry.get("example-labels")["floor"]["suite"] == "pass"
    core.providers.go_live(None)
    try:
        assert classify.PROVIDERS is None
        on = core.providers.switch("zone1.detector", "example-labels", "on", True)
        _answer(core, on)
        found = classify.classify("Notes on Project Bluebird.")
        assert ("custom.watch_words", "provider:example-labels") in {(h.label, h.by) for h in found.hits}
        core.steward.stop("example-labels", "it reached around the Bridge")      # as the bypass watch does (D26)
        core.providers.refresh()                                     # another change: it is not started again
        found = classify.classify("Notes on Project Bluebird.")
        assert (found.checked, found.not_checked_by) == ("floor_only", ["example-labels"])
        assert not core.steward.alive("example-labels")
        assert core.providers.live.status("example-labels")["problem"].startswith("It stopped.")
        core.providers.refresh(restart="example-labels")            # its own change (turned on again, updated)
        assert classify.classify("Notes on Project Bluebird.").checked == "full"
        core.consent.revoke(on["consent_id"])                     # her Yes taken back, or the file edited
        core.providers.refresh()
        assert classify.PROVIDERS is None and not core.steward.alive("example-labels")
    finally:
        core.providers.stop_live()
    assert classify.PROVIDERS is None


def test_taking_back_a_providers_yes_stops_it_at_once(core, drawbridge, tmp_path, state):
    core.consent.verify_pin = lambda pin: pin == "1234"
    assert yes(core, core.packages.add(str(_copy(tmp_path, "example-blocklist"))))["status"] == "installed"
    z = zone(state / "z3")
    grant(z, manifest(hosts=["ad.doubleclick.net"]))
    core.providers.go_live(z.bridge.policy)
    try:
        on = core.providers.switch("zone3.net-monitor", "example-blocklist", "on", True)
        _answer(core, on)
        block = core.providers.switch("zone3.net-monitor", "example-blocklist", "may_block", True)
        _answer(core, block)
        assert not z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net").allowed
        core.consent.revoke(block["consent_id"])                  # no refresh by hand: the revoke itself un-blocks
        assert core.providers.addon_state("example-blocklist") == {"on": True, "may_block": False}
        assert z.bridge.allowed("pkg:freshtable", "ad.doubleclick.net").allowed
        core.consent.revoke(on["consent_id"])                     # and stops it
        assert z.bridge.policy.second_look is None and not core.steward.alive("example-blocklist")
    finally:
        core.providers.stop_live()


def test_a_provider_that_failed_its_floor_suite_cant_be_turned_on(core, drawbridge, tmp_path):
    core.consent.verify_pin = lambda pin: pin == "1234"
    folder = _copy(tmp_path, "example-labels")
    (folder / "labels.py").write_text("import sys\nfor line in sys.stdin:\n    print('not json', flush=True)\n",
                                      encoding="utf-8")
    staged = core.packages.add(str(folder))
    _answer(core, staged)
    assert core.packages.wait(staged["consent_id"], timeout_s=300)["status"] == "installed"
    assert core.registry.get("example-labels")["floor"]["suite"] == "fail"
    with pytest.raises(Exception, match="did not pass the floor suite"):
        core.providers.switch("zone1.detector", "example-labels", "on", True)


def test_the_route_turns_one_on_with_a_card(core, drawbridge, tmp_path):
    from puffpai_core.registry import row_from_manifest
    client = core.app.test_client()
    dev = {"Authorization": f"Bearer {core.tokens.issue_device('laptop')}"}
    r = client.put("/v1/providers/zone3.net-monitor", headers=dev, json={"id": "x", "on": "yes"})
    assert r.status_code == 400
    r = client.put("/v1/providers/zone3.net-monitor", headers=dev, json={"id": "nobody", "on": True})
    assert r.status_code == 404
    assert yes(core, core.packages.add(str(_copy(tmp_path, "example-blocklist"))))["status"] == "installed"
    r = client.put("/v1/providers/zone3.net-monitor", headers=dev, json={"id": "example-blocklist", "on": True})
    assert r.status_code == 202 and r.json["card"]["title"].startswith("Turn on My block list")
    listed = client.get("/v1/providers", headers=dev).json
    assert next(s for s in listed if s["slot"] == "zone3.net-monitor")["addons"][0]["on"] is False   # not before her Yes


# -- the CLI ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sort", ["labels", "bridge"])
def test_new_provider_writes_one_that_passes_its_floor_suite(tmp_path, monkeypatch, capsys, sort):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["new", "provider", sort, "my-own"]) == 0
    data = json.loads((tmp_path / "my-own" / "puffpai.json").read_text(encoding="utf-8"))
    assert (data["id"], data["kind"], data["name"]) == ("my-own", "provider", "My Own")
    capsys.readouterr()
    assert cli_main(["check", "--floor", str(tmp_path / "my-own")]) == 0
    out = capsys.readouterr().out
    assert f"PASS  Level 1F Floor ({sort})" in out and "FAIL" not in out
    assert cli_main(["new", "provider", sort, "my-own"]) == 1        # already there: nothing written


def test_check_floor_fails_a_provider_with_no_suite_and_new_refuses_other_sorts(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["new", "provider", "dns", "x"]) == 2 and list(tmp_path.iterdir()) == []
    assert cli_main(["check", "--floor", str(REPO / "packages" / "example-page")]) == 1
    assert "FAIL  Level 1F Floor (no suite)" in capsys.readouterr().out
