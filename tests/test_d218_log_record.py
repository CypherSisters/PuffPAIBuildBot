"""D218: the audit log and the record of what left say when lines were cut from the end or the file is gone.

Each chained log keeps a sealed head (``<name>.head``, a MAC under the machine key). These tests attack the log and
its head the ways a verifier would, check every state and its words, the crash rules (a crash is finished, never an
alarm; a forged line is never taken for one), rotation (no older part is ever dropped unseen), threads, the API,
the cards and safe mode, and the CLI."""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from puffpai_core.zone3 import chain as chain_mod
from puffpai_core.zone3.chain import GENESIS, ChainLog, _canon, check_file, line_hash, verify, words
from puffpai_core.zone3.vault_anchor import AUDIT
from z3helpers import zone


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


class Crash(BaseException):
    """A hard stop in the middle of a write (not an Exception, so nothing on the way swallows it)."""


def logs(state: Path) -> Path:
    return state / "logs"


def make(state: Path, n: int = 5, name: str = "audit.jsonl", **kw) -> tuple[ChainLog, list]:
    told: list = []
    log = ChainLog(logs(state) / name, on_tamper=told.append, **kw)
    for i in range(n):
        log.append({"actor": "owner", "action": "x", "i": i})
    return log, told


def reopen(state: Path, name: str = "audit.jsonl", **kw) -> tuple[ChainLog, list]:
    told: list = []
    return ChainLog(logs(state) / name, on_tamper=told.append, **kw), told


def keep_lines(path: Path, k: int) -> None:
    lines = path.read_text(encoding="ascii").splitlines()[:k]
    path.write_text("".join(x + "\n" for x in lines), encoding="ascii", newline="\n")


def forge_line(path: Path, record: dict) -> None:
    """A line that links (plain SHA-256, no key needed), appended by something that is not the Core."""
    last = json.loads(path.read_text(encoding="ascii").splitlines()[-1])
    line = dict(record, n=last["n"] + 1, prev=last["h"])
    line["h"] = line_hash(line)
    with open(path, "a", encoding="ascii", newline="\n") as fh:
        fh.write(_canon(line) + "\n")


def asides(state: Path, stem: str = "audit") -> list[Path]:
    return sorted(logs(state).glob(f"{stem}.damaged-*.jsonl"))


# -- the states and their words ---------------------------------------------------------------------------------
def test_a_new_log_is_whole_and_empty(state):
    log, told = make(state, 0)
    c = log.status()
    assert (c["state"], c["status"], c["line"], c["count"]) == ("whole", "Whole", "No lines yet.", 0)
    assert check_file(log.path, log.anchor)["state"] == "whole" and not told


def test_whole_means_the_links_and_the_sealed_length_agree(state):
    log, told = make(state, 5)
    c = log.status()
    assert (c["state"], c["count"], c["recorded"]) == ("whole", 5, 5)
    assert c["line"] == "Every line links to the one before it, and the log is as long as BuildBot's record says."
    assert check_file(log.path, log.anchor)["state"] == "whole" and not told


@pytest.mark.parametrize("cut", [1, 3])
def test_lines_cut_from_the_end_show_while_the_core_runs(state, cut):
    log, told = make(state, 5)
    keep_lines(log.path, 5 - cut)
    assert verify(log.path) == (True, 0), "the links alone can't see it: the reason for D218"
    c = log.status()
    want = "1 line is" if cut == 1 else f"{cut} lines are"
    assert c["state"] == "cut_short" and c["missing"] == cut
    assert c["status"] == f"Cut short: {cut} line{'s' if cut > 1 else ''} missing"
    assert c["line"].startswith(f"The log is shorter than it should be: {want} missing from the end.")
    assert c["kept_as"] and (logs(state) / c["kept_as"]).exists(), "the cut file is kept, never deleted"
    assert len(told) == 1 and told[0]["state"] == "cut_short"
    first = json.loads(log.path.read_text(encoding="ascii").splitlines()[0])
    assert first["event"] == "chain_restarted" and first["state"] == "cut_short" and first["missing"] == cut
    again = log.status()                                   # said until the Core stops; ONE notice
    assert again["state"] == "cut_short" and again["missing"] == cut and len(told) == 1
    log.append({"action": "after"})
    assert log.status()["state"] == "cut_short" and len(told) == 1


def test_a_deleted_file_shows_while_the_core_runs(state):
    log, told = make(state, 5)
    log.path.unlink()
    c = log.status()
    assert (c["state"], c["status"]) == ("missing", "File is gone")
    assert c["line"] == "The log file is gone. It had 5 lines. BuildBot started a new log."
    assert len(told) == 1


def test_a_deleted_head_shows_while_the_core_runs(state):
    log, told = make(state, 5)
    log.head_path.unlink()
    c = log.status()
    assert (c["state"], c["status"]) == ("no_record", "Can't tell")
    assert c["line"].startswith("BuildBot can't tell whether lines were cut from the end, because its own record of "
                                "the log is missing or was changed.")
    assert len(told) == 1


def test_both_deleted_show_while_the_core_runs(state):
    log, told = make(state, 5)
    log.path.unlink()
    log.head_path.unlink()
    c = log.status()
    assert c["state"] == "missing" and c["recorded"] == 5 and len(told) == 1


def test_a_changed_line_says_its_number(state):
    log, told = make(state, 5)
    lines = log.path.read_text(encoding="ascii").splitlines()
    edited = json.loads(lines[2])
    edited["action"] = "y"
    lines[2] = _canon(edited)
    log.path.write_text("".join(x + "\n" for x in lines), encoding="ascii", newline="\n")
    c = log.status()
    assert (c["state"], c["at"], c["status"]) == ("changed", 3, "Changed at line 3")
    assert c["line"].startswith("The log was changed at line 3: it no longer links to the line before it.")


def test_a_forged_line_appended_is_longer_never_whole(state):
    log, told = make(state, 5)
    forge_line(log.path, {"actor": "owner", "action": "fake"})
    c = log.status()
    assert (c["state"], c["extra"], c["status"]) == ("longer", 1, "Longer than BuildBot's record")
    assert c["line"].startswith("The log has 1 line more than BuildBot's record. BuildBot did not write it.")


@pytest.mark.parametrize("attack", ["cut_last", "cut_three", "delete_file", "delete_head", "forge_line", "edit_count",
                                    "half_head", "other_head", "garbage_head"])
def test_at_start_every_attack_is_found_and_said(state, attack):
    log, _ = make(state, 5)
    other, _ = make(state, 5, name="outside.jsonl")
    del log, other
    path, head = logs(state) / "audit.jsonl", logs(state) / "audit.jsonl.head"
    want = {"cut_last": ("cut_short", 1), "cut_three": ("cut_short", 3), "delete_file": ("missing", None),
            "delete_head": ("no_record", None), "forge_line": ("longer", None), "edit_count": ("no_record", None),
            "half_head": ("no_record", None), "other_head": ("no_record", None), "garbage_head": ("no_record", None)}
    if attack == "cut_last":
        keep_lines(path, 4)
    elif attack == "cut_three":
        keep_lines(path, 2)
    elif attack == "delete_file":
        path.unlink()
    elif attack == "delete_head":
        head.unlink()
    elif attack == "forge_line":
        forge_line(path, {"actor": "owner", "action": "fake"})
    elif attack == "edit_count":
        h = json.loads(head.read_text(encoding="ascii"))
        h["n"] = 3                                          # the MAC is left as it was
        head.write_text(json.dumps(h), encoding="ascii")
    elif attack == "half_head":
        head.write_text(head.read_text(encoding="ascii")[:20], encoding="ascii")
    elif attack == "other_head":
        shutil.copyfile(logs(state) / "outside.jsonl.head", head)   # a head for another log: its name is in the MAC
    elif attack == "garbage_head":
        head.write_text("[1, 2]", encoding="ascii")
    offline = check_file(path, ChainLog(logs(state) / "probe.jsonl").anchor)    # read only, before the Core starts
    assert offline["state"] == want[attack][0], offline
    again, told = reopen(state)
    c = again.status()
    assert c["state"] == want[attack][0], c
    if want[attack][1]:
        assert c["missing"] == want[attack][1]
    assert len(told) == 1 and c["restarted"]


def test_the_offline_check_never_writes(state):
    log, _ = make(state, 5)
    keep_lines(log.path, 3)
    before = {p.name: p.read_bytes() for p in logs(state).iterdir()}
    c = check_file(log.path, log.anchor)
    assert c["state"] == "cut_short" and c["missing"] == 2
    assert {p.name: p.read_bytes() for p in logs(state).iterdir()} == before


def test_no_machine_key_is_cant_tell_never_whole(state):
    from conftest import FakeMachine
    from puffpai_core.anchor import Anchor
    a = Anchor(state / "nokey" / "anchor.key", FakeMachine(ok=False))
    log = ChainLog(logs(state) / "audit.jsonl", anchor=a)
    log.append({"action": "x"})
    c = log.status()
    assert (c["state"], c["status"]) == ("cant_tell", "Can't tell")
    assert c["line"] == "BuildBot can't check this log, because it can't read its own key on this computer."


# -- a crash is finished, never an alarm; a forged line never passes as one ---------------------------------------
def crash_between_line_and_head(log: ChainLog) -> None:
    real = log._write_seal

    def seal(nxt=None):
        if nxt is None:
            raise Crash()
        return real(nxt)
    log._write_seal = seal
    with pytest.raises(Crash):
        log.append({"actor": "owner", "action": "last"})


def test_a_crash_between_a_line_and_its_head_is_finished_at_start(state):
    log, _ = make(state, 5)
    crash_between_line_and_head(log)
    assert len(log.path.read_text(encoding="ascii").splitlines()) == 6
    assert json.loads(log.head_path.read_text(encoding="ascii"))["n"] == 5
    again, told = reopen(state)
    c = again.status()
    assert c["state"] == "whole" and not told and not asides(state)
    lines = [json.loads(x) for x in again.path.read_text(encoding="ascii").splitlines()]
    assert lines[5]["action"] == "last" and lines[6]["event"] == "chain_head_repaired" and lines[6]["line"] == 6
    assert again.repaired == {"n": 6, "from": {"n": 5, "h": lines[4]["h"]}}


def test_a_forged_line_after_a_crash_is_not_taken_for_the_crashed_one(state):
    log, _ = make(state, 5)
    crash_between_line_and_head(log)
    keep_lines(log.path, 5)                                  # the real line taken away ...
    forge_line(log.path, {"actor": "owner", "action": "forged"})   # ... and another put in its place
    again, told = reopen(state)
    assert again.status()["state"] in ("longer", "cut_short") and len(told) == 1


def test_a_forged_line_with_no_crash_is_never_repaired(state):
    log, _ = make(state, 5)
    del log
    forge_line(logs(state) / "audit.jsonl", {"actor": "owner", "action": "forged"})
    again, told = reopen(state)
    assert again.repaired is None and again.status()["state"] == "longer" and len(told) == 1


def test_a_crash_before_the_line_leaves_a_whole_log(state):
    log, _ = make(state, 5)
    log._write_seal(nxt="f" * 64)                             # the head says what was about to be written ...
    del log                                                   # ... and the Core stopped before writing it
    again, told = reopen(state)
    assert again.status()["state"] == "whole" and again._n == 5 and not told


def test_a_half_written_head_file_never_replaces_the_head(state):
    log, _ = make(state, 5)
    (logs(state) / "audit.jsonl.head.tmp").write_text('{"n": 9', encoding="ascii")   # a crash while writing the next
    del log
    again, told = reopen(state)
    assert again.status()["state"] == "whole" and not told


# -- rotation: every older part is kept and linked ------------------------------------------------------------------
def test_rotation_keeps_every_older_part_and_links_them(state):
    log, told = make(state, 60, max_bytes=1500)
    parts = sorted(logs(state).glob("audit.[0-9]*.jsonl"))
    assert len(parts) >= 3, parts
    total = sum(len(p.read_text(encoding="ascii").splitlines()) for p in parts) + log.head()[1]
    rotated = sum(1 for p in parts + [log.path] for x in p.read_text(encoding="ascii").splitlines()
                  if '"chain_rotated"' in x)
    assert total == 60 + rotated, "no line was dropped"
    assert log.status()["state"] == "whole" and not told
    again, told2 = reopen(state, max_bytes=1500)
    assert again.status()["state"] == "whole" and not told2


def test_an_older_part_deleted_or_cut_is_found(state):
    log, _ = make(state, 60, max_bytes=1500)
    parts = sorted(logs(state).glob("audit.[0-9]*.jsonl"), key=lambda p: int(p.name.split(".")[1]))
    newest, oldest = parts[-1], parts[0]
    keep_lines(newest, len(newest.read_text(encoding="ascii").splitlines()) - 1)
    c = log.status()                                          # live: by its hash
    assert c["state"] == "cut_short" and c["segment"] == newest.name
    assert c["line"].startswith(f"The older part of the log ({newest.name}) was cut short or changed.")
    assert f"BuildBot kept the newer part as {c['kept_as']} and started a new log." in c["line"]
    log2, _ = make(state, 0, name="other.jsonl")
    del log, log2
    for p in logs(state).glob("audit*"):
        p.unlink()
    log, _ = make(state, 60, max_bytes=1500)
    oldest = sorted(logs(state).glob("audit.[0-9]*.jsonl"), key=lambda p: int(p.name.split(".")[1]))[0]
    oldest.unlink()
    del log
    again, told = reopen(state, max_bytes=1500)               # at start: by its link
    c = again.status()
    assert c["state"] == "missing" and c["segment"] == oldest.name and len(told) == 1
    assert c["line"].startswith(f"The older part of the log ({oldest.name}) is gone.")


def test_a_log_rotated_before_d218_reopens_whole(state):
    path = logs(state) / "audit.jsonl"
    log, _ = make(state, 3)
    del log
    shutil.move(str(path), str(logs(state) / "audit.1.jsonl"))
    old = [json.loads(x) for x in (logs(state) / "audit.1.jsonl").read_text(encoding="ascii").splitlines()]
    first = {"event": "chain_rotated", "from_n": old[-1]["n"], "from_h": old[-1]["h"], "t": "2026-11-01T00:00:00.000Z",
             "n": 1, "prev": GENESIS}                          # the old line: no "segment"
    first["h"] = line_hash(first)
    path.write_text(_canon(first) + "\n", encoding="ascii", newline="\n")
    probe = ChainLog(logs(state) / "probe.jsonl")
    head = {"n": 1, "h": first["h"], "mac": probe.anchor.mac("chain", f"audit.jsonl:1:{first['h']}")}
    (logs(state) / "audit.jsonl.head").write_text(_canon(head), encoding="ascii")
    again, told = reopen(state)
    assert again.status()["state"] == "whole" and not told


def test_a_stop_in_the_middle_of_a_rotation_is_finished(state):
    log, _ = make(state, 4)
    del log
    shutil.move(str(logs(state) / "audit.jsonl"), str(logs(state) / "audit.1.jsonl"))   # moved, first line not yet written
    again, told = reopen(state)
    c = again.status()
    assert c["state"] == "whole" and not told
    first = json.loads(again.path.read_text(encoding="ascii").splitlines()[0])
    assert first["event"] == "chain_rotated" and first["segment"] == "audit.1.jsonl" and first["from_n"] == 4


# -- threads, the clock, size ---------------------------------------------------------------------------------------
def test_hammering_appends_and_checks_from_threads_never_alarms(state):
    log, told = make(state, 0, max_bytes=20000)
    errors: list = []

    def write(k):
        try:
            for i in range(150):
                log.append({"actor": "owner", "action": "t", "k": k, "i": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def look():
        try:
            for _ in range(150):
                if log.status()["state"] != "whole":
                    errors.append("not whole")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
    threads = [threading.Thread(target=write, args=(k,)) for k in range(6)] + [threading.Thread(target=look) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert not errors and not told and log.status()["state"] == "whole"
    again, told2 = reopen(state, max_bytes=20000)
    assert again.status()["state"] == "whole" and not told2


def test_a_clock_change_changes_nothing(state, monkeypatch):
    log, told = make(state, 2)
    monkeypatch.setattr(chain_mod, "now", lambda: "1999-01-01T00:00:00.000Z")
    log.append({"action": "back"})
    monkeypatch.setattr(chain_mod, "now", lambda: "2099-01-01T00:00:00.000Z")
    log.append({"action": "ahead"})
    assert log.status()["state"] == "whole" and not told

    class Frozen:                                             # two restarts in the same clock tick never share a file
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2026, 1, 1, tzinfo=tz)
    monkeypatch.setattr(chain_mod, "datetime", Frozen)
    keep_lines(log.path, 1)
    log.status()
    keep_lines(log.path, 0)
    log.path.write_text("junk\n", encoding="ascii")
    log.status()
    assert len(asides(state)) == 2


def test_the_check_is_quick_on_a_full_size_log(state):
    probe = ChainLog(logs(state) / "probe.jsonl")
    path, prev = logs(state) / "audit.jsonl", GENESIS
    with open(path, "w", encoding="ascii", newline="\n") as fh:     # about 8 MB, where it rotates, written as the Core does
        for i in range(1, 40001):
            line = {"actor": "drawbridge", "action": "check_package", "package": "freshtable", "i": i,
                    "t": "2026-11-14T00:00:00.000Z", "n": i, "prev": prev}
            line["h"] = prev = line_hash(line)
            fh.write(_canon(line) + "\n")
    head = {"n": 40000, "h": prev, "mac": probe.anchor.mac("chain", f"audit.jsonl:40000:{prev}")}
    (logs(state) / "audit.jsonl.head").write_text(_canon(head), encoding="ascii")
    log, told = reopen(state)
    assert not told and path.stat().st_size > 7_000_000
    t0 = time.perf_counter()
    for _ in range(5):
        assert log.status()["state"] == "whole"
    assert (time.perf_counter() - t0) / 5 < 0.5


# -- the vault's copy at start: a crash is not a rollback; a rollback is said --------------------------------------
def test_a_crash_with_the_vault_one_line_behind_is_no_card(state):
    z = zone(state)
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    real = z.vault._put

    def put(name, value):
        if name == AUDIT and value.get("n") == 4:
            raise Crash()                                     # the Core stopped before the vault heard line 4
        return real(name, value)
    z.vault._put = put
    with pytest.raises(Crash):
        z.audit.append({"actor": "owner", "action": "x", "i": 3})
    z.stop()
    z2 = zone(state)
    assert not [c for c in z2.cards if c["kind"] in ("audit_damaged", "vault_mismatch")], z2.cards
    assert z2.log_check("audit")["state"] == "whole"
    assert z2.vault.pending.get(AUDIT, {}).get("n") in (None, 4)


def test_a_crash_before_the_head_and_the_vault_is_no_card(state):
    z = zone(state)
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    crash_between_line_and_head(z.audit)
    z.stop()
    z2 = zone(state)
    assert not [c for c in z2.cards if c["kind"] in ("audit_damaged", "vault_mismatch")], z2.cards
    assert z2.log_check("audit")["state"] == "whole"


def test_a_rollback_of_the_log_and_its_head_is_said_from_the_vaults_copy(state):
    z = zone(state)
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    saved = {p.name: p.read_bytes() for p in (logs(state) / "audit.jsonl", logs(state) / "audit.jsonl.head")}
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "y", "i": i})
    z.stop()
    for name, data in saved.items():
        (logs(state) / name).write_bytes(data)                # an older copy of both, each genuinely sealed once
    z2 = zone(state)
    assert not [c for c in z2.cards if c["kind"] == "audit_damaged"], "the file and its head agree on their own"
    c = z2.log_check("audit")
    assert (c["state"], c.get("source"), c["missing"]) == ("cut_short", "vault", 3), c
    assert c["status"] == "Cut short: 3 lines missing"
    assert c["line"] == ("The log is shorter than the copy of its record in your vault: 3 lines are missing. "
                         "An old copy may have been put back.")
    assert any(card["kind"] == "vault_mismatch" for card in z2.cards)


def test_both_files_deleted_while_stopped_are_said_from_the_vaults_copy(state):
    z = zone(state)
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    z.stop()
    (logs(state) / "audit.jsonl").unlink()
    (logs(state) / "audit.jsonl.head").unlink()
    alone, told = reopen(state)
    assert alone.status()["state"] == "whole" and not told, "the two files alone look like a new log: the limit"
    del alone
    z2 = zone(state)
    c = z2.log_check("audit")
    assert (c["state"], c.get("source"), c["missing"]) == ("cut_short", "vault", 3), c
    assert any(card["kind"] == "vault_mismatch" for card in z2.cards)


def test_a_full_rollback_with_the_pending_file_too_is_not_seen(state):
    """The honest limit: something that puts back older copies of the log, its head AND the pending file (each
    genuinely sealed once) is not seen at start. Said in D218 and on the page."""
    z = zone(state)
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    files = [logs(state) / "audit.jsonl", logs(state) / "audit.jsonl.head", state / "settings" / "bridge" / "vault_pending.json"]
    saved = {p: p.read_bytes() for p in files}
    for i in range(3):
        z.audit.append({"actor": "owner", "action": "y", "i": i})
    z.stop()
    for p, data in saved.items():
        p.write_bytes(data)
    z2 = zone(state)
    assert z2.log_check("audit")["state"] == "whole"          # NOT detected: the limit, pinned so a change shows


def test_a_live_rollback_is_seen_by_the_cores_memory(state):
    log, told = make(state, 3)
    saved = {p: p.read_bytes() for p in (log.path, log.head_path)}
    for i in range(3):
        log.append({"action": "y", "i": i})
    for p, data in saved.items():
        p.write_bytes(data)
    c = log.status()
    assert c["state"] == "cut_short" and c["missing"] == 3 and len(told) == 1


# -- cards, safe mode and the API ------------------------------------------------------------------------------------
def test_the_card_says_what_was_found_and_closes_the_bridge(state):
    z = zone(state)
    for i in range(4):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    z.bridge.open()
    keep_lines(z.audit.path, 2)
    assert z.log_check("audit")["state"] == "cut_short"
    z.log_check("audit")
    cards = [c for c in z.cards if c["kind"] == "audit_damaged"]
    assert len(cards) == 1, "one notice when it first becomes not whole"
    assert "The log is shorter than it should be: 2 lines are missing from the end." in cards[0]["line"]
    assert z.bridge.policy.fresh().state == "closed"


def test_the_outside_log_card_says_what_was_found(state):
    z = zone(state)
    z.bridge.ledger.record("core:test", host="api.example.com", outcome="refused", code="bridge_closed")
    z.bridge.ledger.record("core:test", host="api.example.com", outcome="refused", code="bridge_closed")
    z.bridge.ledger.path.unlink()
    c = z.log_check("outside")
    assert (c["state"], c["status"]) == ("missing", "File is gone")
    cards = [x for x in z.cards if x["kind"] == "ledger_damaged"]
    assert len(cards) == 1 and "The log file is gone. It had 2 lines." in cards[0]["line"]


@pytest.fixture
def started(state, drawbridge):
    from puffpai_core.api import create_app
    from puffpai_core.api.app import start_core, stop_core, wire_core
    app = create_app(state, port=18419)
    core = app.extensions["puffpai"]
    core.app = app
    core.proxy_port = 0
    wire_core(core)
    terminal = start_core(core)
    yield core
    stop_core(core, terminal)
    core.caretaker.stop()
    core.steward.stop_all(remember=False)


def test_a_cut_audit_log_puts_the_bot_in_safe_mode_like_a_broken_one(started):
    core = started
    c = core.app.test_client()
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    body = c.get("/v1/audit", headers=owner).json
    assert body["chain_ok"] is True and body["check"]["state"] == "whole" and body["check"]["status"] == "Whole"
    assert c.get("/v1/bridge", headers=owner).json["ledger_check"]["state"] == "whole"
    for i in range(4):
        core.zone3.audit.append({"actor": "owner", "action": "x", "i": i})
    keep_lines(core.zone3.audit.path, 1)
    assert not core.caretaker.in_safe_mode
    body = c.get("/v1/audit", headers=owner).json
    assert body["chain_ok"] is False and body["bad_line"] == 0
    assert body["check"]["state"] == "cut_short" and body["check"]["status"].startswith("Cut short: ")
    assert core.caretaker.in_safe_mode
    c.get("/v1/audit", headers=owner)
    titles = [n["title"] for n in core.notices.list()]
    assert titles.count("The audit log was changed") == 1


def test_the_api_keeps_its_old_fields(state):
    from puffpai_core.api import create_app
    app = create_app(state)
    core = app.extensions["puffpai"]
    c = app.test_client()
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    body = c.get("/v1/audit", headers=owner).json
    assert set(body) >= {"chain_ok", "bad_line", "lines", "check"}
    assert set(body["check"]) >= {"state", "status", "line", "count", "recorded", "missing", "extra", "at", "kept_as"}
    pkg = {"Authorization": "Bearer " + core.tokens.issue_package_token("freshtable")}
    assert c.get("/v1/audit", headers=pkg).status_code == 403


# -- the CLI ---------------------------------------------------------------------------------------------------------
def test_cli_audit_with_no_core_checks_the_files_and_writes_nothing(state, capsys):
    from puffpai_core import cli
    z = zone(state)                       # a bot as the Core leaves it: both logs and the vault's pending record (r2, item 4)
    for i in range(4):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    for _ in range(2):
        z.bridge.ledger.record("core:test", host="api.example.com", outcome="refused", code="bridge_closed")
    z.stop()
    log = z.audit
    assert cli.main(["audit"]) == 0
    out = capsys.readouterr().out
    assert "Audit log: Whole. Every line links to the one before it" in out
    assert "Record of what left your computer: Whole." in out and "owner x" in out
    keep_lines(log.path, 2)
    before = {p.name: p.read_bytes() for p in logs(state).iterdir()}
    assert cli.main(["audit"]) == 1
    out = capsys.readouterr().out
    assert "Audit log: Cut short: 2 lines missing. The log is shorter than it should be: 2 lines are missing from the end." in out
    assert {p.name: p.read_bytes() for p in logs(state).iterdir()} == before
    assert out.isascii()


def test_cli_audit_through_the_running_core(monkeypatch, capsys):
    from puffpai_core import cli
    check = {"state": "missing", "status": "File is gone", "line": "The log file is gone. It had 3 lines."}
    answers = {"/v1/audit?limit=20": {"check": check, "lines": [{"t": "2026-11-14T10:00:00.000Z", "actor": "owner",
                                                                 "action": "network_on"}]},
               "/v1/bridge": {"ledger_check": {"state": "whole", "status": "Whole", "line": "No lines yet."}}}
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 1, "token": "t"})
    monkeypatch.setattr(cli, "_call", lambda _i, _m, p, _b=None: (200, answers[p]))
    assert cli.main(["audit"]) == 1
    out = capsys.readouterr().out
    assert "Audit log: File is gone. The log file is gone. It had 3 lines." in out
    assert "Record of what left your computer: Whole. No lines yet." in out and "2026-11-14 10:00:00  owner network_on" in out


def test_words_never_say_whole_for_anything_else():
    for state in ("changed", "cut_short", "longer", "missing", "no_record", "cant_tell", "bogus"):
        status, line = words({"state": state, "missing": 2, "extra": 1, "at": 4, "recorded": 9})
        assert status != "Whole" and chr(0x2014) not in line and line.isascii()


def test_drawbridge_promises_only_the_pin():
    from puffpai_core.zone3 import drawbridge
    src = Path(drawbridge.__file__).read_text(encoding="utf-8")
    assert "Windows Hello" not in src and "This changes your network, so it needs your PIN." in src
