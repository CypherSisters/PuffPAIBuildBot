"""A hash-chained JSONL log: the Bridge ledger and the audit log (X14, 09 section 3, D218).

Each line carries ``n`` (its number), ``prev`` (the hash of the line before)
and ``h`` (the SHA-256 of the line without ``h``). The first line of a file
has ``n == 1`` and ``prev == GENESIS``; each next line has ``n + 1`` and the
last ``h``. :func:`verify` walks a whole file by those rules, so a line changed
or cut in the middle shows. It can't see lines cut from the end, or a deleted
file: only the sealed head can.

**The sealed head.** Beside the log the writer keeps ``<name>.head`` =
``{n, h, mac}``, the MAC under the machine key (:mod:`..anchor`, the key in
``<state>/settings/anchor.key``; it works while the vault is locked). The name
of the log is inside the MAC, so a head copied from another log fails. Before
each line it writes ``{n, h, next, mac}`` (``next``: the hash of the line about
to be written), then the line, then ``{n + 1, h', mac}``. So a crash between a
line and its head is told apart from a forged line: at start, a file exactly
one line past its head whose newest line is the sealed ``next`` gets its head
finished, with a ``chain_head_repaired`` line. Anything else that differs is
reported, never repaired.

:meth:`ChainLog.status` (D218) is what the owner sees: the file against the
writer's memory (a running hash of every byte it wrote, so it is fast), the
sealed head against that memory, and the older parts of the log. Its states:
``whole``, ``changed`` (at line N), ``cut_short`` (N lines missing, when known),
``longer`` (lines BuildBot did not write), ``missing`` (the file is gone),
``no_record`` (the sealed head is missing or does not check) and ``cant_tell``
(no machine key). At start the same is judged against the sealed head.

On a problem, found at start, by :meth:`status` or before an append, the
damaged file is moved aside (``<name>.damaged-<time>.jsonl``, never deleted),
a new file starts with a ``chain_restarted`` line naming the damaged file's
hash and the state, ``on_tamper`` is called once (the Core's card, the Bridge
closes, safe mode), and :meth:`status` keeps saying what was found until the
Core stops. Past ``max_bytes`` the file rotates to ``<name>.<k>.jsonl`` (k one
more than the highest kept; none is ever overwritten) and the new file starts
with a ``chain_rotated`` line naming the old file and its last ``n`` and ``h``.
Every older part is read in full (each line's hash, number and link, and its
link to the next part) at start and by ``puffpai audit`` with no Core. While
the Core runs, the newest older part is checked by the hash of all its bytes,
and each part is read in full again when its size, its time or its last line
changes; an edit that keeps all three is found at the next start.

A last line that lost only its newline is mended (the newline written) before
the next line, when it is the line the start check found whole; the head is
flushed to disk before it replaces the old one, and each line after it is
written. A file another program holds open is "can't tell": nothing is moved
and nothing is told, and the check runs again at the next look.

Honest limits: this detects, it does not prevent. Anything that can read the
machine key (a program running as the owner, written to target PuffPAI) can
rewrite a log and its sealed head together; the vault's copy of each head
(:mod:`.vault_anchor`, D54) catches that at the next unlock, for lines written
while the vault was open. Putting back an older log with its older head is not
seen by this file alone: only the vault copy (or the Core's memory, while it
runs) can see it. No machine key: nothing can be sealed or checked, and
``on_tamper`` hears ``no_machine_key`` once. Lines hold names and codes, never values.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import anchor as _anchor

GENESIS = "0" * 64
MAX_BYTES = 8 * 1024 * 1024
STATES = ("whole", "changed", "cut_short", "longer", "missing", "no_record", "cant_tell")


def _canon(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def line_hash(line: dict) -> str:
    body = {k: v for k, v in line.items() if k != "h"}
    return hashlib.sha256(_canon(body).encode("ascii")).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


_EMPTY = {"ok": True, "bad": 0, "n": 0, "h": GENESIS, "prev": GENESIS, "at_h": None, "first": None}


def _walk(path: Path, at: int = 0) -> dict:
    """One pass over a file by the chain rules: ``{ok, bad, n, h, prev, at_h, first}``. ``prev``: the newest line's
    ``prev``; ``at_h``: the hash of line *at* (None when the file has fewer lines); ``first``: the first line."""
    prev, n, last_prev, at_h, first = GENESIS, 0, GENESIS, None, None
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for i, raw in enumerate(fh, 1):
            try:
                line = json.loads(raw)
            except ValueError:
                return dict(_EMPTY, ok=False, bad=i)
            if not isinstance(line, dict) or line.get("h") != line_hash(line):
                return dict(_EMPTY, ok=False, bad=i)
            if line.get("prev") != prev or line.get("n") != n + 1 or isinstance(line.get("n"), bool):
                return dict(_EMPTY, ok=False, bad=i)
            last_prev, prev, n = prev, line["h"], line["n"]
            if n == at:
                at_h = prev
            if i == 1:
                first = line
    return {"ok": True, "bad": 0, "n": n, "h": prev, "prev": last_prev, "at_h": at_h, "first": first}


def verify(path: Path | str) -> tuple[bool, int]:
    """``(ok, bad_line_number)``: the links only. A missing or empty file is ok. The first line must be ``n == 1`` with
    ``prev == GENESIS``; ``bad_line_number`` is 1-based. Lines cut from the end, or a deleted file, pass here: use
    :meth:`ChainLog.status` (the sealed head) for those."""
    p = Path(path)
    if not p.exists():
        return True, 0
    w = _walk(p)
    return w["ok"], w["bad"]


def _classify(exists: bool, w: dict, ref_n: int, ref_h: str) -> dict | None:
    """A file (*w*, from :func:`_walk` with ``at=ref_n``) against a record of ``ref_n`` lines ending in ``ref_h``.
    None when they agree."""
    if not exists:
        return {"state": "missing", "recorded": ref_n} if ref_n > 0 else None
    if not w["ok"]:
        return {"state": "changed", "at": w["bad"], "recorded": ref_n}
    n, h = w["n"], w["h"]
    if (n, h) == (ref_n, ref_h):
        return None
    if n < ref_n:
        return {"state": "cut_short", "missing": ref_n - n, "count": n, "recorded": ref_n}
    if n > ref_n and (w["at_h"] if ref_n else GENESIS) == ref_h:
        return {"state": "longer", "extra": n - ref_n, "count": n, "recorded": ref_n}
    # as many lines or more, but the newest line BuildBot wrote is not where it was: cut, then lines put in its place
    return {"state": "cut_short", "missing": None, "count": n, "recorded": ref_n}


def judge(path: Path | str, ref_n: int, ref_h: str) -> dict | None:
    """The file at *path* against a record of ``ref_n`` lines ending in ``ref_h``: None, or a problem with its state."""
    p = Path(path)
    exists = p.exists()
    return _classify(exists, _walk(p, at=ref_n) if exists else _EMPTY, ref_n, ref_h)


def _lines(n: int) -> str:
    return f"{n} line" if n == 1 else f"{n} lines"


def words(c: dict) -> tuple[str, str]:
    """``(status, line)``: a check (:meth:`ChainLog.status`) in the owner's words. Short, plain and only what is known."""
    state, seg = c.get("state"), c.get("segment") or ""
    if state == "whole":
        return "Whole", ("Every line links to the one before it, and the log is as long as BuildBot's record says."
                         if c.get("count") else "No lines yet.")
    if c.get("source") == "vault":
        m = c.get("missing")
        if m:
            return f"Cut short: {_lines(m)} missing", (f"The log is shorter than the copy of its record in your vault: "
                                                        f"{_lines(m)} {'is' if m == 1 else 'are'} missing. An old copy may have been put back.")
        return "Doesn't match your vault", ("The log does not match the copy of its record in your vault. "
                                            "An old copy may have been put back.")
    if state == "cant_tell":
        if c.get("why") == "seal_unwritten":
            return "Can't tell", "BuildBot couldn't save its record of this log just now. It tries again with the next line."
        if c.get("why") == "unreadable":
            return "Can't tell", "BuildBot can't read this log file."
        return "Can't tell", "BuildBot can't check this log, because it can't read its own key on this computer."
    if seg:
        if state == "missing":
            status, line = "File is gone", f"The older part of the log ({seg}) is gone."
        elif state == "changed" and c.get("at"):
            status, line = f"Changed at line {c['at']}", f"The older part of the log ({seg}) was changed at line {c['at']}."
        else:
            status, line = "Cut short", f"The older part of the log ({seg}) was cut short or changed."
    elif state == "changed":
        at = c.get("at") or 0
        status, line = (f"Changed at line {at}", f"The log was changed at line {at}: it no longer links to the line before it."
                        ) if at else ("Changed", "The log was changed after BuildBot wrote it.")
    elif state == "cut_short":
        m = c.get("missing")
        status, line = (f"Cut short: {_lines(m)} missing",
                        f"The log is shorter than it should be: {_lines(m)} {'is' if m == 1 else 'are'} missing from the end."
                        ) if m else ("Cut short", "The log's newest line is not the one BuildBot wrote last, so lines were "
                                                  "cut from the end or replaced.")
    elif state == "longer":
        x = c.get("extra") or 0
        status, line = "Longer than BuildBot's record", f"The log has {_lines(x)} more than BuildBot's record. BuildBot did not write {'it' if x == 1 else 'them'}."
    elif state == "missing":
        status, line = "File is gone", f"The log file is gone. It had {_lines(int(c.get('recorded') or 0))}."
    else:  # no_record, or anything unknown: never "whole"
        status, line = "Can't tell", ("BuildBot can't tell whether lines were cut from the end, because its own record "
                                      "of the log is missing or was changed.")
    if c.get("kept_as") and seg:
        line += f" BuildBot kept the newer part as {c['kept_as']} and started a new log."
    elif c.get("kept_as"):
        line += f" BuildBot kept that file as {c['kept_as']} and started a new log."
    elif c.get("restarted"):
        line += " BuildBot started a new log."
    return status, line


def tamper_words(note: dict) -> str:
    """What a start check, :meth:`ChainLog.status` or an append found (an ``on_tamper`` note), as the sentences for its
    card with a space after them; "" when the note has no state."""
    if note.get("state") not in STATES:
        return ""
    return words(dict(note, kept_as=note.get("aside") or None, restarted=True))[1] + " "


def _last_raw(path: Path) -> bytes | None:
    """The bytes of the last line of *path*, without its newline, or None (empty or missing)."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return None
    if size == 0:
        return None
    with open(path, "rb") as fh:
        step = 4096
        data = b""
        pos = size
        while pos > 0:
            take = min(step, pos)
            pos -= take
            fh.seek(pos)
            data = fh.read(take) + data
            body = data.rstrip(b"\n")
            if b"\n" in body or pos == 0:
                return body.rsplit(b"\n", 1)[-1]
            step *= 2
    return None


def _last_line(path: Path) -> dict | None:
    """The last JSON line of *path*, or None (empty or missing). Raises ValueError on junk."""
    raw = _last_raw(path)
    return None if raw is None else json.loads(raw.decode("ascii"))


def _first_line(path: Path) -> dict | None:
    """The first JSON line of *path*, or None. A file another program holds open raises PermissionError (D218: said
    as "Can't tell", never as a changed file)."""
    try:
        with open(path, "r", encoding="ascii", errors="replace") as fh:
            raw = fh.readline()
    except PermissionError:
        raise
    except OSError:
        return None
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def _read_seal(head_path: Path) -> dict | None:
    """The sealed head as written, None when there is none, ``{"bad": True}`` when it is not a head. A head another
    program holds open raises PermissionError: that is "can't read", never "changed"."""
    try:
        got = json.loads(head_path.read_text(encoding="ascii"))
    except FileNotFoundError:
        return None
    except PermissionError:
        raise
    except (OSError, ValueError):
        return {"bad": True}
    return got if isinstance(got, dict) else {"bad": True}


def _seal_text(name: str, n: int, h: str, nxt: str | None = None) -> str:
    return f"{name}:{n}:{h}" + (f":next:{nxt}" if nxt is not None else "")


def _seal_good(anchor: Any, name: str, seal: dict | None) -> bool:
    """True only for a head of the right shape whose MAC, made for the log called *name*, checks."""
    if not isinstance(seal, dict) or seal.get("bad"):
        return False
    n, h, nxt = seal.get("n"), seal.get("h"), seal.get("next")
    if not isinstance(n, int) or isinstance(n, bool) or n < 0 or not isinstance(h, str) \
            or not (nxt is None or isinstance(nxt, str)):
        return False
    return anchor.check("chain", _seal_text(name, n, h, nxt), seal.get("mac"))


def _segment_re(path: Path) -> re.Pattern:
    return re.compile(r"^" + re.escape(path.stem) + r"\.(\d{1,9})" + re.escape(path.suffix) + r"$")


def _segments(path: Path) -> list[tuple[int, Path]]:
    """The older parts kept beside *path*, oldest first."""
    pat = _segment_re(path)
    return sorted((int(m.group(1)), p) for p in path.parent.iterdir() if (m := pat.match(p.name)))


def _part_key(path: Path) -> tuple[int, int, str]:
    """What a running Core remembers of an older part it read whole: its size, its time and the hash of its last line."""
    st = path.stat()
    return st.st_size, st.st_mtime_ns, hashlib.sha256(_last_raw(path) or b"").hexdigest()


def _links_back(path: Path, first: dict | None, known: dict | None = None) -> tuple[dict | None, Path | None]:
    """The older parts of the log at *path*, newest first: each must be there, link whole (every line's hash, number
    and link recomputed) and end in the line the next part's first ``chain_rotated`` line names. ``(problem, the
    newest older part)``. A line from before D218 names no part: it means ``<name>.1``, and nothing older is followed.

    *known*: a running Core's memory (part name -> :func:`_part_key` when it was last read whole). A part whose size,
    time and last line are what it remembers is not read again (only its link is checked); every part read whole is put
    in it. None (at start, and for ``puffpai audit`` with no Core): every part is read whole."""
    seen: set[str] = set()
    newest: Path | None = None
    while first and first.get("event") == "chain_rotated":
        seg = first.get("segment")
        if seg is None:
            older = path.with_name(path.stem + ".1" + path.suffix)
        elif isinstance(seg, str) and _segment_re(path).match(seg) and seg not in seen:
            older = path.with_name(seg)
        else:
            return {"state": "changed", "segment": str(seg)[:80], "why": "rotated_cut"}, newest
        seen.add(older.name)
        if not older.exists():
            return {"state": "missing", "segment": older.name, "why": "rotated_cut"}, newest
        key = _part_key(older) if known is not None else None      # taken before the read: a change during it is read again
        if key is not None and known.get(older.name) == key:
            try:
                last = _last_line(older)
            except ValueError:
                last = None
            end = (last.get("n"), last.get("h")) if isinstance(last, dict) else None
            nxt = _first_line(older)
        else:
            w = _walk(older)
            if not w["ok"]:
                return {"state": "changed", "at": w["bad"], "segment": older.name, "why": "rotated_cut"}, newest
            end, nxt = ((w["n"], w["h"]) if w["n"] else None), w["first"]
        if end is None or end != (first.get("from_n"), first.get("from_h")):
            return {"state": "cut_short", "segment": older.name, "why": "rotated_cut"}, newest
        if key is not None:
            known[older.name] = key
        if newest is None:
            newest = older
        if seg is None:
            break
        first = nxt
        if first is None:
            return {"state": "changed", "at": 1, "segment": older.name, "why": "rotated_cut"}, newest
    return None, newest


def _rotation_cut_off(path: Path, sn: int, sh: str) -> Path | None:
    """The log is gone or empty and the newest older part ends, whole, in the sealed head: a stop in the middle of a
    rotation. That older part, else None."""
    segs = _segments(path)
    if not segs:
        return None
    older = segs[-1][1]
    try:
        last = _last_line(older)
    except ValueError:
        return None
    if last is None or (last.get("n"), last.get("h")) != (sn, sh) or not verify(older)[0]:
        return None
    return older


def _examine(path: Path, anchor: Any, known: dict | None = None) -> tuple[dict | None, dict]:
    """The log at *path* against its sealed head, and every older part read whole, reading only. ``(problem, got)``:
    *problem* is None when it is whole or when a crash left exactly what a crash leaves (then ``got`` has ``repaired``
    or ``resume`` for the Core to finish); ``got`` also has ``walk`` (the file by the chain rules), ``seal`` and
    ``older`` (the newest older part). *known*: filled with each older part read whole (:func:`_links_back`). A file
    another program holds open raises PermissionError."""
    seal = _read_seal(path.with_name(path.name + ".head")) if anchor is not None and anchor.available else None
    good = anchor is not None and _seal_good(anchor, path.name, seal)
    exists = path.exists()
    w = _walk(path, at=seal["n"] if good else 0) if exists else _EMPTY
    got: dict[str, Any] = {"walk": w, "seal": seal if good else None}
    if not w["ok"]:
        return {"why": "verify_failed", "line": w["bad"], "state": "changed", "at": w["bad"]}, got
    if anchor is None or not anchor.available:
        return {"why": "no_machine_key"}, got
    if seal is None:
        return (None if w["n"] == 0 else {"why": "no_sealed_head", "state": "no_record"}), got
    if not good:
        return {"why": "seal_damaged", "state": "no_record"}, got
    sn, sh, first = seal["n"], seal["h"], w["first"]
    if (w["n"], w["h"]) == (sn, sh):
        pass
    elif w["n"] == 0 and sn > 0 and (resume := _rotation_cut_off(path, sn, sh)) is not None:
        got["resume"] = resume                                        # stopped between moving the file and its first line
    elif isinstance(seal.get("next"), str) and w["n"] == sn + 1 and w["h"] == seal["next"]:
        got["repaired"] = {"n": w["n"], "from": {"n": sn, "h": sh}}  # stopped between a line and its head
    elif w["n"] == 1 and first and first.get("event") == "chain_rotated" \
            and (first.get("from_n"), first.get("from_h")) == (sn, sh):
        got["repaired"] = {"n": 1, "from": {"n": sn, "h": sh}}       # stopped right after a rotation's first line
    else:
        found = _classify(exists, w, sn, sh) or {"state": "changed", "at": 0}
        return dict(found, why="file_missing" if found["state"] == "missing" else "head_mismatch",
                    sealed_n=sn, file_n=w["n"]), got
    problem, got["older"] = _links_back(path, first, known)
    return problem, got


def _vouched(got: dict) -> list[dict]:
    """After a start check that passed (*got* from :func:`_examine`): every ``{n, h}`` the vault may last have heard for
    this log. Where it stands, one line before (a stop between a line and the vault hearing it), and where it stood
    before a crash or a rotation the Core finishes at start."""
    w = got["walk"]
    out = [{"n": w["n"], "h": w["h"]}]
    if w["n"] > 0:
        out.append({"n": w["n"] - 1, "h": w["prev"]})
    if got.get("repaired"):
        out.append(dict(got["repaired"]["from"]))
    if got.get("resume") is not None:
        last = _last_line(got["resume"]) or {}
        out.append({"n": last.get("n"), "h": last.get("h")})
    return out


def _file_sha(path: Path) -> bytes | None:
    """The SHA-256 of a file's bytes, read in pieces; None when it is not there."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except FileNotFoundError:
        return None
    return h.digest()


class ChainLog:
    """One chained log file. Thread-safe; one writer per file (the Core; a command run with no Core holds the bot's
    lock, so two processes never write one log).

    ``anchor``: the machine-key MAC for the sealed head (default: the bot folder's, for a file at
    ``<state>/logs/<name>``). ``seal(head, n)``: the vault copy (lane L3), called after each line.
    """

    def __init__(self, path: Path | str, *, on_tamper: Callable[[dict], None] | None = None,
                 seal: Callable[[str, int], None] | None = None, max_bytes: int = MAX_BYTES,
                 anchor: _anchor.Anchor | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.head_path = self.path.with_name(self.path.name + ".head")
        # <state>/logs/<name> -> the bot folder's anchor; a log anywhere else keeps its key beside it
        base = self.path.parent.parent if self.path.parent.name == "logs" else self.path.parent
        self.anchor = anchor or _anchor.for_state(base)
        self.on_tamper = on_tamper
        self.seal = seal
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self.write_lock = self._lock           # D151: held across a line and its seal; the unlock check reads under it
        self.tampered: list[dict] = []
        self.found: dict | None = None         # D218: the newest problem found while this Core runs
        self.repaired: dict | None = None      # a crash between a line and its sealed head, finished at start
        self.vouched: list[dict] = []          # what the vault may last have heard, as this log's start found it
        self._seal_ok = True
        self._digest = hashlib.sha256()
        self._stat: tuple | None = None
        self._head, self._n, self._prev = GENESIS, 0, GENESIS
        self._older: tuple[Path, bytes] | None = None      # the newest older part, and the hash it was checked at
        self._parts: dict[str, tuple] = {}                 # each older part read whole: its size, time and last line
        self._resume: Path | None = None
        self._unread = False                               # the start check could not read a file: done at the next look
        note = self._begin()
        if note is not None:
            self._tell(note)

    def _begin(self) -> dict | None:
        """The start check and what follows from it; the note to tell, if any. A file another program holds open can't
        be read: nothing is moved and nothing is told, and the check runs again at the next status or line."""
        note = None
        try:
            problem = self._start_check()
            if problem is None or problem.get("why") == "no_machine_key":
                self._rehash()
                self._end_line()
            if problem is None:
                self._started()
            elif problem.get("why") == "no_machine_key":
                self.tampered.append(problem)
                note = problem
            else:
                note = self._restart(problem)
        except PermissionError:
            self._unread = True
            return None
        self._unread = False
        return note

    # -- the sealed head ---------------------------------------------------------
    def _read_seal(self) -> dict | None:
        return _read_seal(self.head_path)

    def _seal_good(self, seal: dict | None) -> bool:
        return _seal_good(self.anchor, self.path.name, seal)

    def _write_seal(self, nxt: str | None = None) -> bool:
        """The sealed head for the line count now; with *nxt*, the hash of the line about to be written too. False when
        it could not be put in place (it is tried again at the next line and at the next check)."""
        if not self.anchor.available:
            return False
        body: dict[str, Any] = {"n": self._n, "h": self._head,
                                "mac": self.anchor.mac("chain", _seal_text(self.path.name, self._n, self._head, nxt))}
        if nxt is not None:
            body["next"] = nxt
        tmp = self.head_path.with_name(self.head_path.name + ".tmp")
        try:
            with open(tmp, "w", encoding="ascii", newline="\n") as fh:
                fh.write(_canon(body))
                fh.flush()
                os.fsync(fh.fileno())          # on the disk before it replaces the head: a power cut leaves one or the other
            for _ in range(10):
                try:
                    os.replace(tmp, self.head_path)
                    self._seal_ok = True
                    return True
                except PermissionError:        # Windows: a reader has it open
                    time.sleep(0.02)
        except OSError:
            pass
        self._seal_ok = False
        return False

    # -- the start check --------------------------------------------------------
    def _start_check(self) -> dict | None:
        """None when the file is whole and matches its sealed head (a crash between a line and its head is finished
        later, in :meth:`_started`); else the problem, with its state."""
        # every older part read whole; a start held up by a file another program had open keeps the parts it read whole
        if not self._unread:
            self._parts = {}
        problem, got = _examine(self.path, self.anchor, self._parts)
        w = got["walk"]
        if w["ok"]:
            self._head, self._n, self._prev = w["h"], w["n"], w["prev"]
        self.repaired, self._resume = got.get("repaired"), got.get("resume")
        if problem is None:
            self.vouched = _vouched(got)
            if got.get("older") is not None:
                self._older = (got["older"], _file_sha(got["older"]) or b"")
        return problem

    def _end_line(self) -> None:
        """A last line that lost only its newline (a stop in the middle of a write, an editor): when it is the line the
        start check just found whole (its hash, its number, its link, or the sealed ``next``), the newline is written
        first, so the next line is never glued onto it. Anything else is left as it is, and was reported."""
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return
        if size == 0 or self._n == 0:
            return
        with open(self.path, "rb") as fh:
            fh.seek(size - 1)
            if fh.read(1) == b"\n":
                return
        try:
            last = _last_line(self.path)
        except ValueError:
            return
        if not isinstance(last, dict) or last.get("h") != self._head or last.get("n") != self._n \
                or line_hash(last) != last["h"]:
            return
        with open(self.path, "ab") as fh:
            fh.write(b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._digest.update(b"\n")
        self._stat = self._file_stat()

    def _started(self) -> None:
        """After a start check that passed: the finishing of an interrupted write or rotation."""
        if self.repaired:
            self._write_seal()
            if self.seal is not None:
                try:
                    self.seal(self._head, self._n)
                except Exception:  # noqa: BLE001 - sealing is evidence, never a reason to stop
                    pass
            self._write_line({"event": "chain_head_repaired", "line": self.repaired["n"], "t": now()})
        if self._resume is not None:
            last = _last_line(self._resume) or {}
            older, self._resume = self._resume, None
            self._older = (older, _file_sha(older) or b"")
            self._write_line({"event": "chain_rotated", "from_n": last.get("n"), "from_h": last.get("h"),
                              "segment": older.name, "t": now()}, intent=False)

    def _file_stat(self) -> tuple | None:
        try:
            st = self.path.stat()
            return (st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            return None

    def _rehash(self) -> None:
        """Running hash and stat from the file as it is now (after a check passed)."""
        self._digest = hashlib.sha256(self.path.read_bytes() if self.path.exists() else b"")
        self._stat = self._file_stat()

    def _intact(self) -> bool:
        try:
            last = _last_line(self.path)
        except (ValueError, OSError):
            return False
        if (last["h"] if last else GENESIS) != self._head or (int(last["n"]) if last else 0) != self._n:
            return False                       # a cut or an edit of the last line, even with its time put back
        if last is not None and line_hash(last) != last["h"]:
            return False
        if self._file_stat() == self._stat:
            return True
        try:
            now_bytes = self.path.read_bytes() if self.path.exists() else b""
        except OSError:
            return False
        if hashlib.sha256(now_bytes).digest() != self._digest.digest():
            return False
        self._stat = self._file_stat()          # touched, not changed
        return True

    def _file_problem(self) -> dict | None:
        """The file against the writer's memory, by its whole bytes; the problem with its state, else None."""
        got = _file_sha(self.path)
        if got is None:
            return {"state": "missing", "recorded": self._n, "why": "file_missing"} if self._n > 0 else None
        if got == self._digest.digest():
            return None
        found = judge(self.path, self._n, self._head) or {"state": "changed", "at": 0}
        return dict(found, why="head_mismatch")

    # -- reading ------------------------------------------------------------
    def head(self) -> tuple[str, int]:
        with self._lock:
            return self._head, self._n

    def status(self) -> dict:
        """D218: the log as the owner should see it: ``{state, status, line, count, recorded, missing, extra, at,
        segment, kept_as}``. A problem found here is handled as one found before an append (moved aside, a new log,
        ``on_tamper`` once) and is said until the Core stops."""
        note = None
        with self._lock:
            soft = None
            try:
                if self._unread:
                    note = self._begin()
                if self._unread:
                    soft = {"state": "cant_tell", "why": "unreadable"}
                else:
                    found, soft = self._check()
                    note = note or found
            except PermissionError:            # another program holds a file open: can't tell; nothing moved, no notice
                soft = {"state": "cant_tell", "why": "unreadable"}
            c = dict(self.found) if self.found is not None else (soft or {"state": "whole"})
            out = {"state": c.get("state") if c.get("state") in STATES else "no_record",
                   "count": self._n, "recorded": c.get("recorded", self._n), "missing": c.get("missing"),
                   "extra": c.get("extra"), "at": c.get("at"), "segment": c.get("segment"),
                   "kept_as": c.get("aside") or None, "why": c.get("why")}
            if self.found is not None:
                out["restarted"] = True
        if note is not None:
            self._tell(note)
        out["status"], out["line"] = words(out)
        return out

    def _check(self) -> tuple[dict | None, dict | None]:
        """For :meth:`status`, under the lock: ``(note, soft)``. *note*: a problem found and handled (moved aside, a new
        log); *soft*: a "can't tell" that moves nothing."""
        if not self.anchor.available:
            return None, {"state": "cant_tell", "why": "no_machine_key"}
        problem = self._file_problem()
        if problem is None:
            if not self._seal_ok and not self._write_seal():
                return None, {"state": "cant_tell", "why": "seal_unwritten"}
            seal = self._read_seal()
            if seal is None and self._n == 0:
                pass                           # a new log: nothing written yet, nothing sealed yet
            elif not self._seal_good(seal) or (seal["n"], seal["h"]) != (self._n, self._head):
                problem = {"state": "no_record", "why": "no_sealed_head" if seal is None else "seal_damaged"}
        if problem is None and self._older is not None:
            older, digest = self._older        # the newest older part: by the hash of all its bytes
            if _file_sha(older) != digest:
                problem = judge_older(older)
        if problem is None:                    # every older part: read again whole when its size, time or last line changed
            problem = _links_back(self.path, _first_line(self.path), self._parts)[0]
        return (self._restart(problem) if problem is not None else None), None

    def read(self, limit: int = 200) -> list[dict]:
        """The newest *limit* lines, newest first. Never raises."""
        return read_lines(self.path, limit)

    # -- writing ------------------------------------------------------------
    def _write_line(self, line: dict, *, intent: bool = True) -> None:
        line["n"] = self._n + 1
        line["prev"] = self._head
        line["h"] = line_hash(line)
        text = _canon(line) + "\n"
        if intent:
            self._write_seal(nxt=line["h"])    # a crash after the line below is then told apart from a forged line
        with open(self.path, "a", encoding="ascii", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())              # on the disk before the head says it is there
        self._digest.update(text.encode("ascii"))
        self._stat = self._file_stat()
        self._prev = self._head
        self._head, self._n = line["h"], line["n"]
        self._write_seal()
        if self.seal is not None:
            try:
                self.seal(self._head, self._n)   # every line, restarts and rotations too (D54)
            except Exception:  # noqa: BLE001 - sealing is evidence, never a reason to drop a line
                pass

    def append(self, record: dict[str, Any]) -> str:
        """Append one record (names and codes only). Returns the line hash."""
        note = None
        with self._lock:
            if self._unread:
                note = self._begin()
                if self._unread:               # never a line onto a file the start check could not read
                    raise PermissionError(f"{self.path.name} is held open by another program")
            if note is None and not self._intact():
                found = judge(self.path, self._n, self._head) or {"state": "changed", "at": 0}
                note = self._restart(dict(found, why="head_mismatch"))
            line = {k: v for k, v in record.items() if k not in ("n", "prev", "h")}
            line.setdefault("t", now())
            text_len = len(_canon(line)) + 200
            self._rotate_if_needed(text_len)
            self._write_line(line)
            head = self._head
        if note is not None:
            self._tell(note)
        return head

    def _rotate_if_needed(self, adding: int) -> bool:
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return False
        if size + adding <= self.max_bytes:
            return False
        k = max((i for i, _p in _segments(self.path)), default=0) + 1
        old = self.path.with_name(f"{self.path.stem}.{k}{self.path.suffix}")     # never one already kept
        for _ in range(5):
            try:
                os.replace(self.path, old)
                break
            except PermissionError:        # Windows: a reader has it open
                time.sleep(0.05)
        else:
            return False
        self._older = (old, self._digest.digest())
        from_h, from_n = self._head, self._n
        self._head, self._n = GENESIS, 0
        self._digest = hashlib.sha256()
        self._stat = None
        # No "next" in the head for this line: until it is written the head names the old file's end, which is what a
        # start after a crash here looks for.
        self._write_line({"event": "chain_rotated", "from_n": from_n, "from_h": from_h, "segment": old.name, "t": now()},
                         intent=False)
        return True

    def _tell(self, note: dict) -> None:
        if self.on_tamper is not None:
            try:
                self.on_tamper(note)
            except Exception:  # noqa: BLE001
                pass

    def _restart(self, info: dict) -> dict:
        """Move a damaged file aside, never delete it, and start a new chain."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        aside = self.path.with_name(f"{self.path.stem}.damaged-{stamp}{self.path.suffix}")
        while aside.exists():              # a clock set back: never over a file kept before
            aside = aside.with_name(aside.stem + "x" + aside.suffix)
        file_sha = ""
        if self.path.exists():
            file_sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
            os.replace(self.path, aside)
        self._head, self._n = GENESIS, 0
        self._digest = hashlib.sha256()
        self._stat = None
        self._older = None                 # the older parts stay where they are; the new log does not name them
        said = {k: info[k] for k in ("state", "missing", "extra", "at", "recorded") if isinstance(info.get(k), (int, str))
                and not isinstance(info.get(k), bool)}
        self._write_line({"event": "chain_restarted", "why": str(info.get("why", "unknown")),
                          "damaged_sha": file_sha or GENESIS, "t": now(), **said})
        note = dict(info, aside=aside.name if file_sha else "")
        self.tampered.append(note)
        self.found = note
        return note


def read_lines(path: Path | str, limit: int = 200) -> list[dict]:
    """The newest *limit* lines of a log file, newest first. Never raises."""
    try:
        with open(path, "r", encoding="ascii", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    out = []
    for raw in reversed(lines[-max(1, min(int(limit), 2000)):]):
        try:
            got = json.loads(raw)
        except ValueError:
            continue
        if isinstance(got, dict):
            out.append(got)
    return out


def judge_older(path: Path) -> dict:
    """An older part whose bytes changed since it was checked: what changed, for :func:`words`."""
    if not path.exists():
        return {"state": "missing", "segment": path.name, "why": "rotated_cut"}
    ok, bad = verify(path)
    if not ok:
        return {"state": "changed", "at": bad, "segment": path.name, "why": "rotated_cut"}
    return {"state": "cut_short", "segment": path.name, "why": "rotated_cut"}


def check_file(path: Path | str, anchor: _anchor.Anchor | None) -> dict:
    """Read only, for a command run while the Core is stopped: the log at *path* against its sealed head, and every
    older part read whole, as the Core's start check says it (``{state, status, line, ...}``). Never writes, never
    moves a file. Also ``vouched`` and ``now`` (for :func:`.vault_anchor.check_stopped`): what the vault may last have
    heard, and ``{n, h}`` of the file as the Core would leave it after its start (``h`` None when it would add a line)."""
    p = Path(path)
    out: dict[str, Any] = {"state": "whole", "count": 0, "recorded": None, "missing": None, "extra": None, "at": None,
                           "segment": None, "kept_as": None, "why": None, "vouched": [], "now": None}
    try:
        problem, got = _examine(p, anchor)
        if problem is None:
            w = got["walk"]
            out["vouched"] = _vouched(got)
            out["now"] = {"n": w["n"], "h": w["h"]} if not (got.get("repaired") or got.get("resume")) \
                else {"n": 1 if got.get("resume") is not None else w["n"] + 1, "h": None}
    except OSError:
        problem, got = {"state": "cant_tell", "why": "unreadable"}, {"walk": _EMPTY, "seal": None}
    out["count"] = got["walk"]["n"]
    if got.get("seal"):
        out["recorded"] = got["seal"]["n"]
    if problem is not None and problem.get("why") == "no_machine_key" and out["count"] == 0 \
            and not p.with_name(p.name + ".head").exists():
        problem = None                                  # a new bot: no key yet, and nothing written to check
    if problem is not None:
        out.update({k: v for k, v in problem.items() if k in out})
        if problem.get("why") == "no_machine_key":
            out["state"] = "cant_tell"
    out["status"], out["line"] = words(out)
    return out


__all__ = ["ChainLog", "GENESIS", "STATES", "check_file", "judge", "line_hash", "now", "tamper_words", "verify", "words"]
