"""D218, second round: the verifier's six findings.

1. An edit inside ANY older part of a rotated log is found (every part read in full at start and by ``puffpai audit``
   with no Core; while the Core runs, a part is read again when its size, time or last line changes).
2, 3. A last line that lost only its newline is mended before the next write, never glued onto.
4. ``puffpai audit`` with no Core reads the vault's pending record too, as the Core's start check does, and writes
   nothing.
5. The head is flushed to disk before it replaces the old one, and every line after it is written.
6. A log another program holds open says "Can't tell": nothing is moved, no card, no safe mode."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from puffpai_core.zone3 import chain as chain_mod
from puffpai_core.zone3.chain import ChainLog, _canon, check_file, line_hash, verify
from z3helpers import zone


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


class Crash(BaseException):
    """A hard stop in the middle of a write."""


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


def asides(state: Path, stem: str = "audit") -> list[Path]:
    return sorted(logs(state).glob(f"{stem}.damaged-*.jsonl"))


def parts(state: Path, stem: str = "audit") -> list[Path]:
    return sorted(logs(state).glob(f"{stem}.[0-9]*.jsonl"), key=lambda p: int(p.name.split(".")[1]))


def edit_line(path: Path, index: int, **changes) -> None:
    """Change fields of one line and keep its ``h``, as an editor would."""
    lines = path.read_text(encoding="ascii").splitlines()
    d = json.loads(lines[index])
    d.update(changes)
    lines[index] = _canon(d)
    path.write_text("".join(x + "\n" for x in lines), encoding="ascii", newline="\n")


def snap(root: Path) -> dict:
    """Every file under *root*: name, size, time and SHA-256."""
    out = {}
    for p in sorted(root.rglob("*")):
        s = p.stat()
        out[str(p.relative_to(root))] = (s.st_size, s.st_mtime_ns,
                                         hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir")
    return out


# -- 1. every older part is read in full -----------------------------------------------------------------------------
@pytest.mark.parametrize("which", ["oldest", "middle", "newest"])
@pytest.mark.parametrize("where", ["last", "inside"])
def test_an_edit_inside_any_older_part_is_found_at_start_and_offline(state, which, where):
    log, _ = make(state, 40, max_bytes=1500)
    ps = parts(state)
    assert len(ps) >= 4, ps
    target = {"oldest": ps[0], "middle": ps[len(ps) // 2], "newest": ps[-1]}[which]
    k = len(target.read_text(encoding="ascii").splitlines())
    index = k - 1 if where == "last" else 1
    edit_line(target, index, action="EVIL")
    assert verify(target) == (False, index + 1)
    del log
    offline = check_file(logs(state) / "audit.jsonl", ChainLog(logs(state) / "probe.jsonl").anchor)
    assert (offline["state"], offline["segment"], offline["at"]) == ("changed", target.name, index + 1), offline
    assert offline["status"] == f"Changed at line {index + 1}"
    again, told = reopen(state, max_bytes=1500)
    assert len(told) == 1 and (told[0]["state"], told[0]["segment"], told[0]["at"]) == ("changed", target.name, index + 1)
    c = again.status()
    assert c["state"] == "changed" and c["segment"] == target.name


@pytest.mark.parametrize("which", ["oldest", "middle"])
def test_an_edit_inside_an_older_part_is_found_while_the_core_runs(state, which):
    log, told = make(state, 40, max_bytes=1500)
    assert log.status()["state"] == "whole" and not told
    ps = parts(state)
    target = ps[0] if which == "oldest" else ps[len(ps) // 2]
    edit_line(target, 2, action="EVIL")
    c = log.status()
    assert (c["state"], c["segment"], c["at"]) == ("changed", target.name, 3), c
    assert len(told) == 1


def test_live_reads_do_not_read_unchanged_older_parts_again(state, monkeypatch):
    log, _ = make(state, 40, max_bytes=1500)
    log.status()
    walked: list = []
    real = chain_mod._walk

    def spy(path, at=0):
        walked.append(Path(path).name)
        return real(path, at)
    monkeypatch.setattr(chain_mod, "_walk", spy)
    for _ in range(3):
        assert log.status()["state"] == "whole"
    assert not [n for n in walked if n != "audit.jsonl"], walked


def test_an_edit_keeping_size_time_and_last_line_is_found_at_the_next_start(state):
    """The honest limit of a live read, pinned: an older part is read again while the Core runs only when its size, its
    time or its last line changes. An edit that keeps all three is found at the next start (and by puffpai audit with
    no Core)."""
    log, told = make(state, 40, max_bytes=1500)
    log.status()
    target = parts(state)[0]
    st = target.stat()
    raw = target.read_bytes()
    edited = raw.replace(b'"i":1,', b'"i":7,', 1)
    assert edited != raw and len(edited) == len(raw)
    target.write_bytes(edited)
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert log.status()["state"] == "whole" and not told       # NOT seen live: the limit
    del log
    offline = check_file(logs(state) / "audit.jsonl", ChainLog(logs(state) / "probe.jsonl").anchor)
    assert offline["state"] == "changed" and offline["segment"] == target.name
    again, told2 = reopen(state, max_bytes=1500)
    assert again.status()["state"] == "changed" and len(told2) == 1


# -- 2, 3. a lost newline is mended, never glued onto ------------------------------------------------------------
def test_a_log_whose_last_newline_was_lost_is_mended_before_the_next_line(state):
    log, _ = make(state, 5)
    del log
    p = logs(state) / "audit.jsonl"
    p.write_bytes(p.read_bytes()[:-1])
    again, told = reopen(state)
    assert again.status()["state"] == "whole" and not told
    again.append({"action": "after"})
    assert verify(p) == (True, 0) and p.read_bytes().endswith(b"\n")
    assert again.status()["state"] == "whole"
    del again
    third, told3 = reopen(state)
    assert not told3 and third.status()["state"] == "whole" and third.head()[1] == 6


def crash_losing_the_newline(log: ChainLog) -> None:
    """The line about to be written reaches the file without its newline, then the Core stops."""
    line = {"actor": "owner", "action": "crashing", "t": chain_mod.now(), "n": log._n + 1, "prev": log._head}
    line["h"] = line_hash(line)
    log._write_seal(nxt=line["h"])
    with open(log.path, "a", encoding="ascii", newline="\n") as fh:
        fh.write(_canon(line))


def test_a_crash_that_lost_only_the_newline_is_finished_cleanly(state):
    log, _ = make(state, 3)
    crash_losing_the_newline(log)
    del log
    again, told = reopen(state)
    assert again.repaired is not None and not told
    p = logs(state) / "audit.jsonl"
    assert verify(p) == (True, 0), "the repair line must not be glued onto the crashed one"
    events = [x.get("event") or x.get("action") for x in chain_mod.read_lines(p)][::-1]
    assert events[-2:] == ["crashing", "chain_head_repaired"]
    assert again.status()["state"] == "whole"
    del again
    third, told3 = reopen(state)
    assert not told3 and third.status()["state"] == "whole"


def test_a_lost_newline_with_no_machine_key_is_mended_too(state):
    from conftest import FakeMachine
    from puffpai_core.anchor import Anchor
    a = Anchor(state / "nokey" / "anchor.key", FakeMachine(ok=False))
    log = ChainLog(logs(state) / "audit.jsonl", anchor=a)
    for i in range(3):
        log.append({"action": "x", "i": i})
    del log
    p = logs(state) / "audit.jsonl"
    p.write_bytes(p.read_bytes()[:-1])
    again = ChainLog(p, anchor=a)
    again.append({"action": "after"})
    assert verify(p) == (True, 0)


@pytest.mark.parametrize("how", ["torn", "edited"])
def test_a_last_line_that_does_not_check_is_reported_not_mended(state, how):
    log, _ = make(state, 4)
    del log
    p = logs(state) / "audit.jsonl"
    raw = p.read_bytes()
    if how == "torn":
        damaged = raw[:-30]                                     # half a line, no newline
    else:
        lines = raw.decode("ascii").splitlines()
        d = json.loads(lines[-1])
        d["action"] = "EVIL"
        damaged = ("".join(x + "\n" for x in lines[:-1]) + _canon(d)).encode("ascii")
    p.write_bytes(damaged)
    again, told = reopen(state)
    assert len(told) == 1 and told[0]["state"] == "changed" and told[0]["at"] == 4
    kept = asides(state)
    assert len(kept) == 1 and kept[0].read_bytes() == damaged, "kept as found: no newline added"


# -- 4. puffpai audit with no Core reads the pending record ---------------------------------------------------------
def _bot(state: Path, audit: int = 3, outside: int = 2):
    z = zone(state)
    for i in range(audit):
        z.audit.append({"actor": "owner", "action": "x", "i": i})
    for _ in range(outside):
        z.bridge.ledger.record("core:test", host="api.example.com", outcome="refused", code="bridge_closed")
    return z


def _offline(state: Path, capsys) -> tuple[int, dict, str]:
    from puffpai_core import cli
    before = snap(state)
    rc = cli.main(["audit"])
    out = capsys.readouterr().out
    assert snap(state) == before, "the offline check wrote something"
    lines = {}
    for x in out.splitlines():
        for name in ("Audit log", "Record of what left your computer"):
            if x.startswith(name + ": "):
                lines[name] = x[len(name) + 2:]
    return rc, lines, out


def test_cli_offline_both_files_deleted_says_cut_short_like_the_core(state, capsys):
    z = _bot(state)
    z.stop()
    (logs(state) / "audit.jsonl").unlink()
    (logs(state) / "audit.jsonl.head").unlink()
    rc, said, _ = _offline(state, capsys)
    assert rc == 1
    assert said["Audit log"] == ("Cut short: 3 lines missing. The log is shorter than the copy of its record in your "
                                 "vault: 3 lines are missing. An old copy may have been put back.")
    assert said["Record of what left your computer"].startswith("Whole.")
    z2 = zone(state)
    c = z2.log_check("audit")
    assert said["Audit log"] == f"{c['status']}. {c['line']}"


def test_cli_offline_a_rollback_of_the_log_and_its_head_says_cut_short_like_the_core(state, capsys):
    z = _bot(state)
    saved = {p: p.read_bytes() for p in (logs(state) / "outside.jsonl", logs(state) / "outside.jsonl.head")}
    for _ in range(3):
        z.bridge.ledger.record("core:test", host="api.example.com", outcome="refused", code="bridge_closed")
    z.stop()
    for p, data in saved.items():
        p.write_bytes(data)
    rc, said, _ = _offline(state, capsys)
    assert rc == 1
    assert said["Record of what left your computer"].startswith("Cut short: 3 lines missing. ")
    assert said["Audit log"].startswith("Whole.")
    z2 = zone(state)
    c = z2.log_check("outside")
    assert said["Record of what left your computer"] == f"{c['status']}. {c['line']}"


def test_cli_offline_a_crash_with_the_vault_one_line_behind_is_whole_like_the_core(state, capsys):
    from puffpai_core.zone3.vault_anchor import AUDIT
    z = _bot(state)
    real = z.vault._put

    def put(name, value):
        if name == AUDIT and value.get("n") == 4:
            raise Crash()
        return real(name, value)
    z.vault._put = put
    with pytest.raises(Crash):
        z.audit.append({"actor": "owner", "action": "x", "i": 3})
    z.stop()
    rc, said, _ = _offline(state, capsys)
    assert rc == 0 and said["Audit log"].startswith("Whole."), said


@pytest.mark.parametrize("how", ["deleted", "damaged", "other_key"])
def test_cli_offline_an_unreadable_pending_record_is_cant_tell_never_whole(state, capsys, how):
    z = _bot(state)
    z.stop()
    pending = state / "settings" / "bridge" / "vault_pending.json"
    assert pending.exists()
    if how == "deleted":
        pending.unlink()
    elif how == "damaged":
        pending.write_text(pending.read_text(encoding="utf-8")[:-5], encoding="utf-8")
    else:
        body = json.loads(pending.read_text(encoding="utf-8"))
        body["mac"] = "0" * 64
        pending.write_text(json.dumps(body), encoding="utf-8")
    rc, said, _ = _offline(state, capsys)
    assert rc == 1
    for name in ("Audit log", "Record of what left your computer"):
        assert said[name].startswith("Can't tell. "), said
        assert not said[name].startswith("Whole")
    z2 = zone(state)
    assert z2.log_check("audit")["status"] == "Can't tell", "the running Core says the same"


def test_cli_offline_a_new_bot_with_no_pending_record_is_whole(state, capsys):
    z = zone(state)
    z.stop()
    rc, said, _ = _offline(state, capsys)
    assert rc == 0 and said["Audit log"] == "Whole. No lines yet."


def test_cli_offline_writes_nothing_in_any_state(state, capsys):
    z = _bot(state)
    z.stop()
    p = logs(state) / "audit.jsonl"
    for change in (lambda: None, lambda: p.write_bytes(p.read_bytes()[:-1]),
                   lambda: (logs(state) / "audit.jsonl.head").unlink(),
                   lambda: (state / "settings" / "bridge" / "vault_pending.json").unlink()):
        change()
        _offline(state, capsys)                                 # asserts nothing changed


# -- 5. the head and each line reach the disk ----------------------------------------------------------------------
@pytest.mark.parametrize("name", ["audit.jsonl", "outside.jsonl"])
def test_each_line_and_each_head_are_flushed_to_disk(state, monkeypatch, name):
    log, _ = make(state, 2, name=name)
    events: list = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(chain_mod.os, "fsync", lambda fd: (events.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(chain_mod.os, "replace",
                        lambda a, b: (events.append("replace " + Path(b).name), real_replace(a, b))[1])
    log.append({"action": "y"})
    head = name + ".head"
    assert events == ["fsync", f"replace {head}", "fsync", "fsync", f"replace {head}"], events


# -- 6. a file another program holds open -------------------------------------------------------------------------
def _deny_open(names: set[str]) -> pytest.MonkeyPatch:
    """Any open of these files (by name) fails the way Windows fails a file held with no sharing, until ``.undo()``.
    Its own MonkeyPatch, so letting go never undoes the test's fake machine key."""
    import builtins
    import io
    import pathlib
    real_open, real_io_open = builtins.open, io.open

    def guard(f):
        def opener(file, *a, **k):
            if isinstance(file, (str, os.PathLike)) and Path(file).name in names:
                raise PermissionError(13, "The process cannot access the file because it is being used by another process", str(file))
            return f(file, *a, **k)
        return opener
    mp = pytest.MonkeyPatch()
    mp.setattr(chain_mod, "open", guard(real_open), raising=False)
    mp.setattr(pathlib.Path, "open", lambda self, *a, **k: guard(real_io_open)(self, *a, **k))
    return mp


@pytest.mark.parametrize("held", ["audit.jsonl", "audit.jsonl.head", "audit.1.jsonl"])
def test_a_held_file_is_cant_tell_while_the_core_runs(state, held):
    log, told = make(state, 40, max_bytes=1500)
    assert log.status()["state"] == "whole"
    if held == "audit.1.jsonl":
        os.utime(parts(state)[0], ns=(1, 1))                    # so the live read looks at it again
    held_open = _deny_open({held})
    c = log.status()
    assert (c["state"], c["status"], c["why"]) == ("cant_tell", "Can't tell", "unreadable"), c
    assert c["line"] == "BuildBot can't read this log file."
    assert not told and not asides(state) and log.found is None
    held_open.undo()
    assert log.status()["state"] == "whole" and not told


def test_a_held_file_at_start_is_cant_tell_and_checked_once_it_is_free(state):
    log, _ = make(state, 5)
    del log
    held_open = _deny_open({"audit.jsonl"})
    again, told = reopen(state)
    c = again.status()
    assert (c["state"], c["why"]) == ("cant_tell", "unreadable") and not told and not asides(state)
    held_open.undo()
    assert again.status()["state"] == "whole" and not told and again.head()[1] == 5
    again.append({"action": "after"})
    del again
    third, told3 = reopen(state)
    assert third.status()["state"] == "whole" and not told3 and third.head()[1] == 6


def test_an_older_part_held_at_start_is_cant_tell_then_read_whole(state):
    log, _ = make(state, 40, max_bytes=1500)
    del log
    oldest = parts(state)[0]
    held_open = _deny_open({oldest.name})
    again, told = reopen(state, max_bytes=1500)
    assert again.status()["state"] == "cant_tell" and not told and not asides(state)
    with pytest.raises(PermissionError):
        again.append({"action": "not onto a file the start check could not read"})
    held_open.undo()
    edit_line(oldest, 1, action="EVIL")                         # changed while it was held: still read whole
    c = again.status()
    assert (c["state"], c["segment"], c["at"]) == ("changed", oldest.name, 2) and len(told) == 1


def test_a_held_file_found_cut_once_it_is_free_is_still_said(state):
    log, _ = make(state, 5)
    del log
    p = logs(state) / "audit.jsonl"
    p.write_bytes(b"".join(x + b"\n" for x in p.read_bytes().splitlines()[:3]))
    held_open = _deny_open({"audit.jsonl"})
    again, told = reopen(state)
    assert again.status()["state"] == "cant_tell" and not told
    held_open.undo()
    c = again.status()
    assert c["state"] == "cut_short" and c["missing"] == 2 and len(told) == 1


def test_a_held_audit_log_at_core_start_is_no_safe_mode(state):
    z = _bot(state)
    z.stop()
    held_open = _deny_open({"audit.jsonl"})
    z2 = zone(state)                                            # no exception
    c = z2.log_check("audit")
    assert c["status"] == "Can't tell" and c["why"] == "unreadable"
    assert not [x for x in z2.cards if x["kind"] == "audit_damaged"], z2.cards
    assert not asides(state)
    held_open.undo()
    assert z2.log_check("audit")["state"] == "whole"


@pytest.mark.skipif(sys.platform != "win32", reason="a real Windows lock with no sharing")
def test_a_real_windows_lock_is_cant_tell(state):
    import ctypes
    from ctypes import wintypes
    log, told = make(state, 5)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    h = k32.CreateFileW(str(log.path), 0x80000000, 0, None, 3, 0x80, None)   # read, no sharing, open existing
    assert h not in (None, ctypes.c_void_p(-1).value)
    try:
        c = log.status()
        assert (c["state"], c["why"]) == ("cant_tell", "unreadable") and not told and not asides(state)
        del log
        again, told2 = reopen(state)
        assert again.status()["state"] == "cant_tell" and not told2
        assert check_file(again.path, again.anchor)["state"] == "cant_tell"
    finally:
        k32.CloseHandle(h)
    assert again.status()["state"] == "whole" and not told2
