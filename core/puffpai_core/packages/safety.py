"""Safety after install (D198): what happens AFTER an app is installed, automatically. Stop, never delete.

Stopping is safe and can be undone; removing an app stays her Yes. Three parts, one module, small hooks in the
files that use them (Steward's ``setup`` and ``start``, the Package Manager's install card and remove, the wiring).

1. **The daily known bad check** (:class:`Safety`). Once a day, and once shortly after the Core starts when a day has
   passed, every installed app whose setup brings in packages is looked up on the public known bad list (osv.dev,
   ``toolsmith_host.known_bad.check``, D195) with the names and exact versions installed (its pins, D196, its
   ``.venv`` and npm's own record of ``node_modules``; else what its files declare). Only public package names,
   versions and ecosystems leave, to ``api.osv.dev`` and nowhere else.
   **Consent**: her Yes on the app's install card, which says :data:`DAILY_LINE` when its setup installs packages
   (the card's fingerprint covers the line), or her Yes on one card for apps added before this line existed
   (:meth:`Safety.ask_older`). Each send is under its own Bridge subject (:data:`SUBJECT`), one exact-host grant
   made from that app's Yes only while its check runs and dropped after; the Bridge decides each send and writes its
   line. Her Yes taken back, or the switch in Settings off, stops the check before its next send, and the Bridge
   refuses a send whose Yes is gone. Off means nothing is sent at all.
   **What it does**: a package on the malicious list (``MAL-``): the app is marked held FIRST (so no start can race
   it), then stopped, and a card says what was found with two choices: Remove it, or Keep it stopped. There is no run
   anyway. A new high or critical known problem with a fixed version: the app keeps running, and one card says what,
   with Update (when the Package Manager can update it) or Stop. The list can't be reached: no card, one quiet status
   line saying the last check failed and when the last good one was. An unreachable list never stops an app.

2. **The scan at install** (:func:`after_setup`). When Steward's setup steps finish (install, update, repair), before
   the app first starts, what setup brought in (``.venv``, every ``node_modules``) is scanned with Drawbridge's
   code-risk rules (``zone3.code_risk.scan_deps``, D197; no new rules). A finding holds the app: it does not start, and
   the Safety block shows each package, file, line and sentence, with Remove, Keep it stopped, or Start it anyway (her
   choice binds those files' bytes; a new or changed file asks again). A hold whose files are gone (an update rolled
   back) holds nothing.

3. **The marks** (:func:`start_refusal`): ``<bot>/packages/.safety/<id>.json``, one file per app, read before every
   start: a SET of reasons (known bad, code), never one mark a later write replaces. A known bad reason goes only
   by her Remove (:func:`forget`) or an update without that package whose fresh check came back clean
   (:func:`after_setup`); a rolled-back update puts the old marks back (:func:`saved`, :func:`put_back`). A file
   that can't be read refuses the start (fail closed, that app only). Nothing here deletes an app or its files.

Honest limits (D198, 09): this catches packages already on a public list and code shaped like known malware, after
the fact. It is not a wall. A new malicious package is on no list yet; a running app can do harm before the next
check; Docker images, a linked folder's own code and anything the app downloads later are not looked up; a check
that could not reach the list says so and changes nothing; and anything that runs as the owner can rewrite these
files, as it can the pins record (D196).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import jsonfile

logger = logging.getLogger(__name__)

#: The daily check's own Bridge subject: no package, try or agent ever holds it.
SUBJECT = "core:known-bad"
HOST = "api.osv.dev"
#: The line on the install card of an app whose setup installs packages. Her Yes on that card covers the daily check.
DAILY_LINE = ("Each day BuildBot checks the names of this app's packages against a public list of known bad packages "
              "(osv.dev). Nothing about you is sent.")
#: The same, on a build plan's card (D189), for the apps its Yes adds with no card of their own (the Package Manager's
#: plan cover): only a plan card that said this covers their daily check (``Safety.yes_for``).
KEPT_DAILY_LINE = ("An app this build adds whose setup installs packages is checked each day: BuildBot checks the names "
                   "of its packages against a public list of known bad packages (osv.dev). Nothing about you is sent.")
#: The update card of an app a known bad package stopped (D198 (b)).
UPDATE_HELD_LINE = ("It is stopped: one of its packages is on the public list of known malicious packages. This update "
                    "starts it again only if that package is gone and a fresh check of its new packages finds nothing "
                    "on the list.")
REPAIR_HELD = ("A package of it is on the public list of known malicious packages, so Repair does not start it. Remove "
               "it, or update it to a version without that package.")
OLDER_TITLE = "Check these apps each day too?"
EVERY_S = 24 * 3600
RETRY_S = 6 * 3600                        # a check that could not reach the list tries again sooner, quietly
FIRST_AFTER_START_S = 120.0
SEND_TIMEOUT_S = 20.0
CANT_READ_LINE = "Its safety record can't be read, so it was not started. Remove it and add it again."
NO_RUN_ANYWAY = "There is no run anyway for an app with a package on the known bad list. Remove it, or keep it stopped."
_SAFE = re.compile(r"[^A-Za-z0-9 .,:;()'/_+@=-]")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _plain(text: Any, limit: int = 300) -> str:
    s = " ".join(_SAFE.sub(" ", str(text or "")).split())
    return s if len(s) <= limit else s[:limit - 3].rstrip() + "..."


def _problems_note(vulns: list[dict]) -> str:
    """D198: one line for an app's known high or critical problems with a fix, however many advisories: how many
    packages, one example and its fix (the full list stays in the report)."""
    pkgs = list(dict.fromkeys((str(f.get("name") or ""), str(f.get("version") or "")) for f in vulns))
    first = vulns[0] if vulns else {}
    n = len(pkgs)
    fixed = ", ".join(str(x) for x in (first.get("fixed") or [])[:2])
    return (f"{n} of its packages {'has' if n == 1 else 'have'} a known high or critical problem with a fixed version: "
            f"for example {first.get('name') or ''} {first.get('version') or ''}." + (f" Fixed in {fixed}." if fixed else ""))


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


# -- the marks: one file per app, read before every start ---------------------------------------------------------
#
# A hold is a SET of reasons, never one mark a later write replaces (the verifier's 11-12 finding: a known bad hold
# turned into a code hold, or was dropped, by an update's scan, a rollback or a start). The file:
#   {"schema": 2, "reasons": {"malicious": {...}, "code": {...}}, "allowed": {"files": {...}} | absent}
# - ``malicious`` (the daily check found a package on the known bad list): ``found`` names each package. Nothing takes
#   it away but (a) her Remove (:func:`forget`) or (b) a setup whose installed packages no longer hold any version it
#   names AND a fresh known bad check of the new ones that answered with nothing on the list (:func:`after_setup`).
#   No run anyway, ever; Repair does not start it.
# - ``code`` (the scan at install found code shaped like known malware): her Start it anyway turns it into ``allowed``
#   for exactly those bytes; the next setup's scan replaces it; a code reason whose held files are ALL gone holds
#   nothing (a changed one still holds).
# A rolled-back update puts back the exact file that belonged to the old files (:func:`saved`, :func:`put_back`).
# The one-mark form written before (``{"kind": ...}``) is still read.

REASONS = ("malicious", "code")
_MARKS = threading.RLock()                      # every read-change-write of a marks file


def _mark_path(state: Path | str, id: str) -> Path:
    return Path(state) / "packages" / ".safety" / f"{id}.json"


def _read(state: Path | str, id: str) -> dict | None:
    """``{"reasons": {...}, "allowed": {...} | None}``, or None when there is no file. ValueError when it can't be
    read (a link, not JSON, an unknown reason): the caller refuses (fail closed, that app only)."""
    path = _mark_path(state, id)
    if not os.path.lexists(path):
        return None
    try:
        if path.is_symlink():
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("unreadable") from None
    if not isinstance(data, dict):
        raise ValueError("unreadable")
    if "reasons" in data:
        reasons, allowed = data.get("reasons"), data.get("allowed")
        if not isinstance(reasons, dict) or any(k not in REASONS or not isinstance(v, dict) for k, v in reasons.items()) \
                or (allowed is not None and not isinstance(allowed, dict)):
            raise ValueError("unreadable")
        return {"reasons": dict(reasons), "allowed": allowed}
    kind = data.get("kind")                     # the one-mark form written before
    rest = {k: v for k, v in data.items() if k != "kind"}
    if kind in REASONS:
        return {"reasons": {kind: rest}, "allowed": None}
    if kind == "allowed":
        return {"reasons": {}, "allowed": rest}
    raise ValueError("unreadable")


def _put(state: Path | str, id: str, m: dict) -> None:
    """Write the marks (or take the file away when nothing is left in it)."""
    if not m.get("reasons") and not m.get("allowed"):
        _mark_path(state, id).unlink(missing_ok=True)
        return
    out: dict[str, Any] = {"schema": 2, "reasons": m.get("reasons") or {}}
    if m.get("allowed"):
        out["allowed"] = m["allowed"]
    jsonfile.write(_mark_path(state, id), out)


def _write_mark(state: Path | str, id: str, data: dict) -> None:
    """Write one mark in either form (the one-mark ``{"kind": ...}`` form is turned into its reason). Tests and probes
    use it; the Core's own writers merge (:func:`_add_reason`)."""
    if "kind" in data:
        kind = data["kind"]
        rest = {k: v for k, v in data.items() if k != "kind"}
        data = {"reasons": {kind: rest}} if kind in REASONS else {"reasons": {}, "allowed": rest}
    _put(state, id, data)


def _add_reason(state: Path | str, id: str, kind: str, reason: dict) -> None:
    """Add (or merge into) one reason, keeping every other. A file that can't be read is replaced by one holding only
    this reason: the strictest there is for a known bad package, and it still refuses the start."""
    with _MARKS:
        try:
            m = _read(state, id) or {"reasons": {}, "allowed": None}
        except ValueError:
            m = {"reasons": {}, "allowed": None}
        had = m["reasons"].get(kind)
        if kind == "malicious" and isinstance(had, dict):
            seen = {(f.get("ecosystem"), f.get("name"), f.get("version")) for f in reason.get("found") or []}
            reason = dict(reason, found=list(reason.get("found") or [])
                          + [f for f in had.get("found") or [] if isinstance(f, dict)
                             and (f.get("ecosystem"), f.get("name"), f.get("version")) not in seen],
                          lines=list(dict.fromkeys(list(reason.get("lines") or []) + list(had.get("lines") or [])))[:10])
        m["reasons"][kind] = reason
        _put(state, id, m)


def mark(state: Path | str, id: str) -> dict | None:
    """The app's safety marks as one view, or None when nothing holds it and nothing is allowed. ``kind`` is the
    strongest reason (``malicious``, then ``code``; ``allowed`` when only her Start it anyway is there); ``reasons``
    lists every one; ``line`` is the strongest one's. A file that can't be read is ``{"kind": "unreadable"}``."""
    try:
        m = _read(state, id)
    except ValueError:
        return {"kind": "unreadable", "line": CANT_READ_LINE, "lines": [], "reasons": ["unreadable"]}
    if m is None:
        return None
    reasons = m["reasons"]
    kind = next((k for k in REASONS if k in reasons), "allowed" if m.get("allowed") else None)
    if kind is None:
        return None
    top = reasons.get(kind) or m.get("allowed") or {}
    lines: list[str] = []
    for k in REASONS:
        lines += [str(x) for x in (reasons.get(k) or {}).get("lines") or []]
    return {"kind": kind, "line": str(top.get("line") or ""), "lines": lines[:10], "at": top.get("at"),
            "kept": bool(reasons) and all(r.get("kept") is True for r in reasons.values()),
            "files": (reasons.get("code") or m.get("allowed") or {}).get("files") or {},
            "reasons": [k for k in REASONS if k in reasons]}


def held(state: Path | str, id: str) -> str:
    """Why a safety mark holds *id* ("" when nothing does). No side effect: for every path that runs an installed app's
    code besides its start (its health command, run_once), and for Repair."""
    m = mark(state, id)
    if m is None or m["kind"] == "allowed":
        return ""
    return m["line"] or CANT_READ_LINE


def malicious(state: Path | str, id: str) -> bool:
    """A known bad hold (or a marks file that can't be read, which might be one): no run anyway, no Repair."""
    return (mark(state, id) or {}).get("kind") in ("malicious", "unreadable")


def saved(state: Path | str, id: str) -> str | None:
    """The marks file as it is, for an update to put back with the old files if it rolls back (None: no file)."""
    try:
        return _mark_path(state, id).read_text(encoding="utf-8") if os.path.lexists(_mark_path(state, id)) else None
    except OSError:
        return '{"unreadable": true}'           # put back as unreadable: it refuses the start, never frees it


def put_back(state: Path | str, id: str, text: str | None) -> None:
    """A rolled-back update: the marks exactly as they were with the old files (D198)."""
    with _MARKS:
        path = _mark_path(state, id)
        if text is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def forget(state: Path | str, id: str) -> None:
    """At remove (her Yes): its marks and its notes go. Nothing else. (Way (a) a known bad hold ends.)"""
    with _MARKS:
        try:
            _mark_path(state, id).unlink(missing_ok=True)
        except OSError:
            logger.warning("the safety mark of %s could not be removed", id)
    with jsonfile.LOCK:
        data = settings(state)
        changed = False
        for key in ("notes", "changed", "partial"):
            if isinstance(data.get(key), dict) and id in data[key]:
                data[key].pop(id)
                changed = True
        if changed:
            _save(state, data)


def start_refusal(state: Path | str, id: str, folder: Path | str) -> str:
    """Why *id* must not start for safety ("" when it may). Steward calls it before every start. A known bad hold
    always refuses (no run anyway). A code reason whose held files are ALL gone (not changed: gone) holds nothing any
    more and is dropped; every other reason stays. A start that may go on also drops a "changed file" note
    (:func:`note_changed`): its files are the recorded ones again."""
    with _MARKS:
        try:
            m = _read(state, id)
        except ValueError:
            return CANT_READ_LINE
        if m is not None and "code" in m["reasons"]:
            files = m["reasons"]["code"].get("files") if isinstance(m["reasons"]["code"].get("files"), dict) else {}
            if files and not any(os.path.lexists(Path(folder) / rel) for rel in files):
                m["reasons"].pop("code")
                _put(state, id, m)
    if m is None or not m["reasons"]:
        _drop_note(state, "changed", id)
        return ""
    top = m["reasons"].get("malicious") or m["reasons"].get("code") or {}
    return str(top.get("line") or CANT_READ_LINE)


# -- 2. the scan at install ---------------------------------------------------------------------------------------

SCANNING_LINE = "Checking what setup brought in..."
STILL_BAD = ("{name} stays stopped: its package {pkg} is still in this version, and it is on the public list of known "
             "malicious packages. Remove it.")
OLD_HOLD = ("{name} stays stopped: it was stopped for a package on the known bad list, and BuildBot can't tell which "
            "version that was. Remove it.")
NOT_RECHECKED = ("{name} stays stopped: the package on the known bad list is gone from this version, but its new "
                 "packages could not be checked against the list ({why}). Remove it, or update it again later.")


def _canon(eco: str, name: str) -> str:
    n = str(name or "").strip()
    return re.sub(r"[-_.]+", "-", n).lower() if eco == "PyPI" else n.lower()


def _bad_still_there(reason: dict, folder: Path, origin: Any, cwd: str) -> str | None:
    """The first package (``name version``) the known bad hold names that this folder still has, "" when none is,
    or None when the hold names none (an older hold: it can't be cleared, only removed)."""
    found = [f for f in reason.get("found") or [] if isinstance(f, dict) and f.get("name")]
    if not found:
        return None
    have = packages_of(folder, origin, cwd)
    for f in found:
        eco, name, version = str(f.get("ecosystem") or ""), _canon(str(f.get("ecosystem") or ""), f["name"]), \
            str(f.get("version") or "")
        for p in have:
            if p["ecosystem"] == eco and _canon(eco, p["name"]) == name and (not version or not p.get("version")
                                                                           or str(p["version"]) == version):
                return f"{f['name']} {version}".strip()
    return ""


def after_setup(state: Path | str, id: str, folder: Path | str, say: Callable[[str], None] | None = None, *,
                origin: Any = None, cwd: str = "", name: str = "", recheck: Callable[[str, Path], tuple] | None = None,
                doing: Callable[[str], None] | None = None) -> str:
    """After setup (install, update, repair): scan what it brought in (``.venv``, every ``node_modules``) with
    Drawbridge's code-risk rules (D197), and decide the app's holds. "" when nothing holds it; else the line that holds
    it, with its marks written. Never runs or imports what it reads.

    The code reason is this scan's (her Start it anyway still covers exactly the same bytes). A known bad hold stays
    unless this folder no longer holds any package version it names AND *recheck(id, folder)* (the daily check's
    :meth:`Safety.fresh_check`, from her Yes on this install's card) answered with nothing on the list; an unreachable
    list, a Yes taken back or no check wired keeps it. *doing* gets :data:`SCANNING_LINE` while it scans (the app's
    status line), and what the scan could not read is said in the Safety block, not only in the log."""
    from ..zone3 import code_risk
    root = Path(folder)
    shown = _plain(name or id, 80)
    try:
        with _MARKS:
            _read(state, id)
    except ValueError:
        return CANT_READ_LINE                       # never rewritten: it might be a known bad hold
    if doing is not None:
        doing(SCANNING_LINE)
    if say is not None:
        say(SCANNING_LINE)
    got = code_risk.scan_deps(root)
    found = got.held()
    if say is not None:
        say(f"safety scan of what setup brought in: {got.scanned} code files read, {got.cut} not read (cap), "
            f"{len(got.native)} native, {len(found)} held, {got.seconds:.1f}s")
    _note_partial(state, id, got.unscanned_lines())
    files = {rel: _sha(root / rel) for rel in sorted({f.rel for f in found})}
    lines = (code_risk.card_lines(found, package_of=code_risk.package_of, limit=6) + got.unscanned_lines()) if found else []

    def stays_for(bad: dict | None, cleared: bool, why: str) -> str:
        """Why a known bad hold stays ("" when it may go: way (b), with *cleared* the fresh check's answer)."""
        if bad is None:
            return ""
        still = _bad_still_there(bad, root, origin, cwd)
        if still is None:
            return OLD_HOLD.format(name=shown)
        if still:
            return STILL_BAD.format(name=shown, pkg=_plain(still, 120))
        return "" if cleared else NOT_RECHECKED.format(name=shown, why=why)

    try:
        bad = (_read(state, id) or {"reasons": {}})["reasons"].get("malicious")
    except ValueError:
        return CANT_READ_LINE
    cleared, why_not = False, "no check runs here"
    if bad is not None and stays_for(bad, True, "") == "" and recheck is not None:
        cleared, why_not = recheck(id, root)        # outside the lock: it asks the list, through the Bridge
        why_not = _plain(why_not, 200) or "it could not be checked"
    with _MARKS:
        try:
            m = _read(state, id) or {"reasons": {}, "allowed": None}
        except ValueError:
            return CANT_READ_LINE
        reasons = m["reasons"]
        if not found or (m.get("allowed") or {}).get("files") == files:
            reasons.pop("code", None)               # nothing found, or her Start it anyway covers exactly these bytes
        else:
            n = len(files)
            reasons["code"] = {"at": _now_iso(), "files": files, "lines": lines[:10],
                               "line": (f"Its setup brought in code with lines Drawbridge wants you to look at ({n} file"
                                        f"{'s' if n != 1 else ''}), so it was not started. See Safety on the Apps "
                                        "page.")}
        # Read again under the lock: a known bad hold the daily check added meanwhile is judged as it is now.
        stays = stays_for(reasons.get("malicious"), cleared, why_not)
        if reasons.get("malicious") is not None and not stays:
            reasons.pop("malicious")                # way (b): the named versions are gone and a fresh check found none
        _put(state, id, m)
    if say is not None:
        for ln in ([stays] if stays else []) + (lines[:10] if "code" in reasons else []):
            say("held: " + ln)
    if stays:
        return stays
    return str(reasons["code"]["line"]) if "code" in reasons else ""


def allow(state: Path | str, id: str) -> str:
    """Her Start it anyway on a code hold: those exact files may start. "" when done; else why not. A known bad hold
    has no run anyway, whatever else holds it too (409)."""
    with _MARKS:
        try:
            m = _read(state, id)
        except ValueError:
            return CANT_READ_LINE
        if m is None or not m["reasons"]:
            return "Nothing holds it."
        if "malicious" in m["reasons"]:
            return NO_RUN_ANYWAY
        code = m["reasons"].pop("code")
        m["allowed"] = {"at": _now_iso(), "files": code.get("files") or {}, "line": "You chose to start it anyway."}
        _put(state, id, m)
    return ""


def keep_stopped(state: Path | str, id: str) -> str:
    """Her Keep it stopped: every hold stays, the card stops asking. "" when done."""
    with _MARKS:
        try:
            m = _read(state, id)
        except ValueError:
            return "Nothing holds it."
        if m is None or not m["reasons"]:
            return "Nothing holds it."
        for r in m["reasons"].values():
            r["kept"] = True
        _put(state, id, m)
    return ""


# -- the notes and the switch: settings\safety.json -------------------------------------------------------------

def _settings_path(state: Path | str) -> Path:
    return Path(state) / "settings" / "safety.json"


def settings(state: Path | str) -> dict:
    data = jsonfile.read(_settings_path(state), {})
    return data if isinstance(data, dict) else {}


def _save(state: Path | str, data: dict) -> None:
    jsonfile.write(_settings_path(state), data)


def daily_on(state: Path | str) -> bool:
    """The switch in Settings. Not set means on: the Yes on each card is the consent, the switch takes it all back."""
    return settings(state).get("daily") is not False


def set_daily(state: Path | str, on: bool) -> None:
    with jsonfile.LOCK:
        data = settings(state)
        data["daily"] = bool(on)
        _save(state, data)


def note_changed(state: Path | str, id: str, why: str, files: dict | None = None) -> None:
    """D196's start check refused *id* for a changed file: kept for the Safety block until it starts again. *files*
    (``pins.check_start``): exactly what differs from the record, when she may keep it ("Keep this change" binds to
    it); None when she can't (a missing or unreadable record, a changed ``.buildbot`` file)."""
    with jsonfile.LOCK:
        data = settings(state)
        note: dict[str, Any] = {"at": _now_iso(), "line": _plain(why, 600)}
        if isinstance(files, dict) and files:
            note["files"] = {str(k): str(v) for k, v in files.items()}
        data.setdefault("changed", {})[id] = note
        _save(state, data)


KEPT_CHANGE = "Kept. Its files as they are now are what it starts with. Press Start."
CHANGED_AGAIN = "Its files changed again since this card was shown, so nothing was kept. Look at the card again."


def keep_change(state: Path | str, id: str, folder: Path | str) -> str:
    """Her "Keep this change" (a paired device) on a changed app: the files as they are now become its record, but
    only when what differs is exactly what her card named (nothing changed since). "" when kept; else why not. Never
    for a record that is missing or can't be read, nor a changed ``.buildbot`` file (the Core's own record)."""
    from . import pins
    note = (settings(state).get("changed") or {}).get(id)
    if not isinstance(note, dict):
        return "Nothing changed in it is waiting for you."
    if not isinstance(note.get("files"), dict) or not note["files"]:
        return "This change can't be kept: " + str(note.get("line") or "")
    got = pins.check_start(Path(state), id, Path(folder), expected=True)
    if not got["keep"] or got["files"] != note["files"]:
        return CHANGED_AGAIN
    pins.record(Path(state), id, Path(folder))
    _drop_note(state, "changed", id)
    return ""


def _note_partial(state: Path | str, id: str, lines: list[str]) -> None:
    """What the scan at install could not read (its file cap, big files, links), kept for the Safety block; gone when a
    later scan read everything."""
    with jsonfile.LOCK:
        data = settings(state)
        had = isinstance(data.get("partial"), dict) and id in data["partial"]
        if lines:
            data.setdefault("partial", {})[id] = {"at": _now_iso(), "lines": [_plain(x, 300) for x in lines[:5]]}
        elif had:
            data["partial"].pop(id)
        if lines or had:
            _save(state, data)


def _drop_note(state: Path | str, key: str, id: str) -> None:
    with jsonfile.LOCK:
        data = settings(state)
        if isinstance(data.get(key), dict) and id in data[key]:
            data[key].pop(id)
            _save(state, data)


# -- 1. the daily known bad check ---------------------------------------------------------------------------------

def _run_block(manifest: dict) -> dict | None:
    from ..steward.steward import run_block
    try:
        return run_block(manifest)
    except (AttributeError, TypeError):
        return None


def installs_packages(manifest: dict) -> bool:
    """Does this app's setup bring in packages (its own Python, pip, npm, npx or another downloader, read by
    ``pins.step_tool``)? Then its install card says :data:`DAILY_LINE`. A Docker app's images are not looked up (said
    in D198)."""
    from ..steward.steward import setup_argv
    from . import pins
    block = _run_block(manifest) if isinstance(manifest, dict) else None
    if not isinstance(block, dict) or block.get("type") != "command":
        return False
    if block.get("python") is True:
        return True
    for item in block.get("setup") or []:
        if isinstance(item, dict) and item.get("venv") is True:
            return True
        parts = setup_argv(item)
        if parts and pins.fetches(parts):          # the one reader of package steps (pip in any form, npm, npx...)
            return True
    return False


def packages_of(folder: Path | str, origin: Any = None, cwd: str = "") -> list[dict]:
    """The packages an installed app has, as ``known_bad.check`` takes them: exact installed versions first (its pins,
    its ``.venv``, npm's own record of ``node_modules``), then what its files declare that is not already named. Every
    row is ``direct: False``, so the check asks only OSV (no look-alike or how-new lookups at the registries)."""
    from ..zone3.toolsmith_host import known_bad
    from . import pins
    root = Path(folder)
    rows: list[dict] = []

    def add(eco: str, name: str, version: str) -> None:
        p = known_bad._pkg(eco, name, f"=={version}" if eco == "PyPI" else version, "installed", direct=False)
        if p:
            rows.append(p)
    try:
        got = pins.read(root, origin)
    except pins.PinsError:
        got = None
    for e in ((got or {}).get("pip") or {}).get("packages") or [] if isinstance((got or {}).get("pip"), dict) else []:
        if isinstance(e, dict) and e.get("name") and e.get("version") and not e.get("local"):
            add("PyPI", str(e["name"]), str(e["version"]))
    venv = root / ".venv"
    if venv.is_dir() and not venv.is_symlink():
        for name, version in sorted(pins._installed(venv).items()):
            add("PyPI", name, version)
    for base in dict.fromkeys(["", cwd.strip("/") if ".." not in cwd.split("/") else ""]):
        record = root / base / "node_modules" / ".package-lock.json"
        if record.is_file() and not record.is_symlink():
            try:
                found: list[dict] = []
                known_bad._lock(record.read_text(encoding="utf-8", errors="replace")[:known_bad.MAX_LOCK_BYTES],
                                "installed", found)
                rows += [dict(p, direct=False) for p in found if p.get("version")]
            except (OSError, ValueError, TypeError, AttributeError):
                pass
    try:
        declared = known_bad.collect(root)["packages"]
    except Exception:  # noqa: BLE001 - declared names are extra: the installed ones above stand
        declared = []
    named = {(p["ecosystem"], p["name"]) for p in rows}
    rows += [dict(p, direct=False) for p in declared if (p["ecosystem"], p["name"]) not in named]
    out: dict[tuple, dict] = {}
    for p in rows:
        out.setdefault((p["ecosystem"], p["name"], p["version"]), p)
    return list(out.values())[:known_bad.MAX_PACKAGES]


class Stopped(Exception):
    """Her Yes was taken back, or the switch turned off, while the check ran: nothing more is sent."""


class Safety:
    """The daily check for one Core. *http_send* is the Core's own sender (``Ports.http_send``: the Bridge decides,
    no redirect, generic User-Agent); *bridge* gives the Bridge (or None: then nothing is sent). *on_card* takes each
    card (the notices); *mark_broken(id, reason)* is Caretaker's."""

    def __init__(self, state: Path | str, registry: Any, consent: Any, steward: Any, installs: Any, *,
                 http_send: Callable[..., tuple] | None = None, bridge: Callable[[], Any] | None = None,
                 on_card: Callable[[dict], None] | None = None,
                 mark_broken: Callable[[str, str], None] | None = None) -> None:
        self.state = Path(state)
        self.registry, self.consent, self.steward, self.installs = registry, consent, steward, installs
        self.http_send, self.bridge, self.on_card, self.mark_broken = http_send, bridge, on_card, mark_broken
        self.next_at: float | None = None
        self._busy = threading.Lock()
        self._thread: threading.Thread | None = None
        self._halted = False

    # -- consent ----------------------------------------------------------------
    def _live(self, cid: Any) -> dict | None:
        try:
            return self.consent.granted(cid) if isinstance(cid, str) and cid else None
        except Exception:  # noqa: BLE001 - can't tell is no Yes
            return None

    def _plan_said_it(self, rec: dict) -> bool:
        """An install card answered by a build plan's Yes (``by: plan:<id>``, the Package Manager's plan cover) is
        covered only when that plan card, the one she answered, said :data:`KEPT_DAILY_LINE` (D198). Any other answer
        was hers on this card itself."""
        by = str(rec.get("by") or "")
        if not by.startswith("plan:"):
            return True
        try:
            plan = self.consent.get(by[5:])
        except Exception:  # noqa: BLE001 - can't tell is not covered
            return False
        if not isinstance(plan, dict) or plan.get("status") != "granted":
            return False
        covers = plan.get("covers") if isinstance(plan.get("covers"), dict) else {}
        card = covers.get("card") if isinstance(covers.get("card"), dict) else {}
        return KEPT_DAILY_LINE in [str(x) for x in card.get("lines") or []]

    def yes_for(self, row: dict) -> dict | None:
        """Her live Yes that covers the daily check of this app: its install (or update) card with :data:`DAILY_LINE`
        that she answered herself, or one a build plan answered whose own card said :data:`KEPT_DAILY_LINE`; or a card
        for older apps that lists it. Read again before every send."""
        rec = self._live(row.get("yes_record"))
        if rec is not None and (rec.get("card") or {}).get("daily_check") == DAILY_LINE and self._plan_said_it(rec):
            return rec
        for cid in settings(self.state).get("older") or []:
            rec = self._live(cid)
            card = (rec or {}).get("card") or {}
            apps = (card.get("safety_daily") or {}).get("apps") if isinstance(card.get("safety_daily"), dict) else None
            if rec is not None and card.get("lines", [None])[0] == DAILY_LINE and row.get("id") in (apps or []):
                return rec
        return None

    def apps(self) -> list[tuple[dict, Path, list[dict]]]:
        """Every installed app with packages: ``(row, folder, packages)``."""
        out = []
        for row in self.registry.list() if self.registry is not None else []:
            folder = self.installs.folder(row["id"]) if self.installs is not None else None
            if folder is None or not Path(folder).is_dir():
                continue
            try:
                manifest = self.steward.read_manifest(row["id"]) if self.steward is not None else None
            except Exception:  # noqa: BLE001 - a manifest that can't be read: its files still say what it has
                manifest = None
            from . import pins
            cwd = pins.cwd_of(_run_block(manifest) or {}) if isinstance(manifest, dict) else ""
            pkgs = packages_of(folder, row.get("origin"), cwd)
            if pkgs:
                out.append((row, Path(folder), pkgs))
        return out

    def ask_older(self) -> dict:
        """One card for the apps with packages that no Yes covers yet. ``{consent_id, card}`` or ``{line}`` (none)."""
        older = [r for r, _f, _p in self.apps() if self.yes_for(r) is None]
        if not older:
            return {"line": "Every app with packages is already checked each day, or there is none."}
        names = ", ".join(_plain(r.get("name") or r["id"], 60) for r in older[:20])
        card = {"title": OLDER_TITLE,
                "lines": [DAILY_LINE, f"The apps: {names}.",
                          "Only the names and versions of their packages are sent, to osv.dev and nowhere else. "
                          "Your No changes nothing: those apps are not checked. You can turn the daily check off in "
                          "Settings."],
                "safety_daily": {"apps": [r["id"] for r in older]}}
        cid = self.consent.request({"kind": "host", "target": SUBJECT}, card, False)
        with jsonfile.LOCK:
            data = settings(self.state)
            data["older"] = [c for c in data.get("older") or [] if self._live(c)] + [cid]
            _save(self.state, data)
        return {"consent_id": cid, "card": card}

    # -- the clock --------------------------------------------------------------
    def start(self, caretaker: Any = None, now: float | None = None) -> None:
        """At Core start: a grant a crash left goes; the first check is due shortly after start when a day has passed
        since the last one, else a day after it. *caretaker*'s tick looks at the clock."""
        self._forget_grant()
        t = time.time() if now is None else now
        last = _parse(((settings(self.state).get("last") or {}).get("at")))
        self.next_at = t + FIRST_AFTER_START_S if last is None or t - last >= EVERY_S else last + EVERY_S
        hooks = getattr(caretaker, "on_tick", None)
        if isinstance(hooks, list) and self.tick not in hooks:
            hooks.append(self.tick)

    def halt(self) -> None:
        """Core stop: no new check starts, and one running sends nothing more."""
        self._halted = True

    def tick(self, now: float | None = None) -> None:
        if self._halted or self.next_at is None or (time.time() if now is None else now) < self.next_at:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self.next_at = None
        self._thread = threading.Thread(target=self._run_quietly, name="safety-daily", daemon=True)
        self._thread.start()

    def _run_quietly(self) -> None:
        try:
            got = self.run()
        except Exception:  # noqa: BLE001 - never a crash on a clock thread; tried again later
            logger.exception("the daily known bad check stopped")
            got = {"result": "failed"}
        self.next_at = time.time() + (RETRY_S if got.get("result") == "failed" else EVERY_S)

    # -- one run ----------------------------------------------------------------
    def run(self, now: datetime | None = None) -> dict:
        """One check of every app her Yes covers. Returns the ``last`` record it saved."""
        if not self._busy.acquire(blocking=False):
            return {"result": "busy"}
        try:
            return self._run(now)
        finally:
            self._busy.release()

    def _run(self, now: datetime | None) -> dict:
        from ..zone3.toolsmith_host import known_bad
        at = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if not daily_on(self.state):
            return self._last({"at": at, "result": "off", "apps": 0})
        checked = failed = 0
        found = []
        stopped = False
        for row, folder, pkgs in self.apps():
            if self._halted or not daily_on(self.state):
                stopped = True
                break
            rec = self.yes_for(row)
            if rec is None or (mark(self.state, row["id"]) or {}).get("kind") in ("malicious", "unreadable"):
                continue                                # no Yes; or stopped already, said once (no card each day)
            try:
                report = self._check_one(row, rec, pkgs, now, known_bad)
            except Stopped:
                stopped = True
                continue                                # this app's Yes is gone; the others keep theirs
            if report.get("osv") != "answered":
                failed += 1
                continue
            checked += 1
            found += self._act(row, report)
        result = "stopped" if stopped and not (checked or failed) else "failed" if failed else \
            "found" if found else "ok"
        last = {"at": at, "result": result, "apps": checked, "failed": failed, "found": len(found)}
        return self._last(last, good=(result in ("ok", "found") and not failed))

    def _last(self, last: dict, good: bool = False) -> dict:
        with jsonfile.LOCK:
            data = settings(self.state)
            data["last"] = last
            if good:
                data["last_good"] = last["at"]
            _save(self.state, data)
        return last

    def _forget_grant(self) -> None:
        try:
            b = self.bridge() if self.bridge is not None else None
            if b is not None:
                b.forget(SUBJECT)
        except Exception:  # noqa: BLE001 - logged; a grant whose Yes is gone allows nothing anyway
            logger.warning("the daily check's Bridge grant could not be dropped")

    def _check_one(self, row: dict, rec: dict, pkgs: list[dict], now: datetime | None, known_bad: Any) -> dict:
        """One app: its own exact-host grant from its own Yes, only while its check runs. Only names, versions and
        ecosystems are in the body (``known_bad._query``)."""
        b = self.bridge() if self.bridge is not None else None
        if b is None or self.http_send is None:
            return {"osv": "unreachable"}
        cid = str(rec.get("consent_id") or "")
        taken_back: list[bool] = []

        def send(method: str, url: str, body: bytes | None, max_bytes: int) -> tuple[int, bytes]:
            parts = urllib.parse.urlsplit(url)
            if parts.scheme != "https" or parts.hostname != HOST:
                raise PermissionError("not the known bad list")
            if self._halted or not daily_on(self.state) or self._live(cid) is None:
                taken_back.append(True)
                raise Stopped()
            headers = {"Accept": "application/json", **({"Content-Type": "application/json"} if body is not None else {})}
            status, _h, data = self.http_send(method, url, subject=SUBJECT, headers=headers, body=body,
                                              max_bytes=max_bytes, timeout=SEND_TIMEOUT_S, phase="run")
            return int(status), bytes(data)
        self._forget_grant()
        try:
            live = self._live(cid)
            if live is None:
                raise Stopped()
            b.policy.add_grant(SUBJECT, HOST, 443, phase="run", consent=live, schemes=["https"])
            report = known_bad.check(pkgs, send=send, now=now)
        except Stopped:
            raise
        except Exception:  # noqa: BLE001 - a grant or a check that can't run: "could not check", never a stop
            logger.exception("the daily check of %s could not run", row.get("id"))
            report = {"osv": "unreachable"}
        finally:
            self._forget_grant()
        if taken_back:
            raise Stopped()
        return report

    def fresh_check(self, id: str, folder: Path | str) -> tuple[bool, str]:
        """D198 (b): the known bad check of a held app's NEW packages, right after its update's setup, under the same
        Yes, switch and Bridge as the daily one. ``(True, "")`` only when the list answered and named nothing
        malicious (no packages at all: nothing to name); else ``(False, why)``: off, no Yes, unreachable, busy, or
        found again (then that is added to its hold)."""
        from ..zone3.toolsmith_host import known_bad
        from . import pins
        row = self.registry.get(id) if self.registry is not None else None
        if row is None:
            return False, "it is not installed"
        if self._halted or not daily_on(self.state):
            return False, "the daily known bad check is off"
        rec = self.yes_for(row)
        if rec is None:
            return False, "no Yes of yours covers checking its packages"
        try:
            manifest = self.steward.read_manifest(id) if self.steward is not None else None
        except Exception:  # noqa: BLE001 - its files still say what it has
            manifest = None
        cwd = pins.cwd_of(_run_block(manifest) or {}) if isinstance(manifest, dict) else ""
        pkgs = packages_of(folder, row.get("origin"), cwd)
        if not pkgs:
            return True, ""
        if not self._busy.acquire(timeout=120):
            return False, "another check was running"
        try:
            report = self._check_one(row, rec, pkgs, None, known_bad)
        except Stopped:
            return False, "your Yes was taken back or the check was turned off"
        finally:
            self._busy.release()
        if report.get("osv") != "answered":
            return False, "the list could not be reached"
        bad = [f for f in report.get("findings") or [] if f.get("kind") == "malicious" and f.get("level") == "refuse"]
        if bad:
            self._stop_malicious(row, bad, str(report.get("checked_at") or _now_iso())[:10])
            return False, "a package of the new version is on the list too"
        return True, ""

    def _act(self, row: dict, report: dict) -> list[dict]:
        id = row["id"]
        day = str(report.get("checked_at") or _now_iso())[:10]
        bad = [f for f in report.get("findings") or [] if f.get("kind") == "malicious" and f.get("level") == "refuse"]
        if bad:
            self._stop_malicious(row, bad, day)
            return bad
        vulns = [f for f in report.get("findings") or [] if f.get("kind") == "vulnerable"
                 and f.get("rating") in ("high", "critical") and f.get("fixed")]
        if vulns:
            self._note_vulns(row, vulns, day)
        else:
            _drop_note(self.state, "notes", id)          # nothing any more (it was updated): the note goes
        return vulns

    def _stop_malicious(self, row: dict, bad: list[dict], day: str) -> None:
        id, name = row["id"], _plain(row.get("name") or row["id"], 80)
        lines = [_plain(f"The package {f['name']} {f.get('version') or ''} ({f['ecosystem']}) is on the public list "
                        f"of known malicious packages ({f['id']}). Found on {day}.", 300) for f in bad[:10]]
        line = (f"{name} was stopped: one of its packages is on the public list of known malicious packages. It will "
                "not start again. Remove it, or keep it stopped.")
        # The mark first, so a start in between can't run it; then the stop. Added to any other hold, never in place.
        found = [{"ecosystem": str(f.get("ecosystem") or ""), "name": str(f.get("name") or ""),
                  "version": str(f.get("version") or ""), "id": str(f.get("id") or "")} for f in bad[:50]]
        _add_reason(self.state, id, "malicious", {"at": _now_iso(), "line": line, "lines": lines, "found": found})
        try:
            if self.steward is not None:
                self.steward.stop(id, "a package of it is on the known bad list", status=None)
        except Exception:  # noqa: BLE001 - the mark still stops every later start; said on the card
            logger.exception("%s could not be stopped", id)
        if self.mark_broken is not None:
            self.mark_broken(id, line)
        elif self.registry is not None and self.registry.get(id) is not None:
            self.registry.update(id, status="broken")
        self._card({"kind": "known_bad", "package": id, "line": line, "lines": lines,
                    "buttons": ["remove", "keep_stopped"]})

    def _note_vulns(self, row: dict, vulns: list[dict], day: str) -> None:
        from . import pins
        id = row["id"]
        keys = sorted({str(f.get("key") or "") for f in vulns})
        with jsonfile.LOCK:
            data = settings(self.state)
            had = set(((data.get("notes") or {}).get(id) or {}).get("keys") or [])
            can_update = not pins.pinned_origin(row.get("origin"))
            lines = [_plain(_problems_note(vulns), 300) + f" Found on {day}."]   # one line for the app (D198)
            data.setdefault("notes", {})[id] = {"at": _now_iso(), "keys": keys, "lines": lines, "can_update": can_update}
            _save(self.state, data)
        if set(keys) <= had:
            return                                      # said before: no card again
        name = _plain(row.get("name") or id, 80)
        line = (f"{name} has a known high or critical problem in one of its packages, with a fixed version. It keeps "
                + ("running. Update it, or stop it." if can_update else
                   "running. Its packages are pinned to what Toolsmith tried, so it can't be updated here: stop it, or "
                   "remove it and let Toolsmith find it again."))
        self._card({"kind": "known_bad_problem", "package": id, "line": line, "lines": lines,
                    "buttons": ["update", "stop"] if can_update else ["stop"]})

    def _card(self, card: dict) -> None:
        if self.steward is not None:
            try:
                self.steward.say(card["package"], card["line"])
            except Exception:  # noqa: BLE001
                pass
        if self.on_card is not None:
            try:
                self.on_card(card)
            except Exception:  # noqa: BLE001 - the Safety block still shows it
                logger.exception("a safety card was not posted")

    # -- what the Safety block shows ----------------------------------------------
    def status(self) -> dict:
        return status(self.state, self.registry, self)


def _parse(value: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() if value else None
    except ValueError:
        return None


def daily_line(state: Path | str, running: bool) -> str:
    """The Safety block's one line about the daily check. Unknown says unknown; never "all clear"."""
    data = settings(state)
    last = data.get("last") if isinstance(data.get("last"), dict) else None
    good = str(data.get("last_good") or "")[:10]
    if not daily_on(state):
        return "The daily known bad check is off, so your apps are not checked against the list."
    if not running:
        return "The daily known bad check is not running in this BuildBot, so it is unknown whether your apps are on the list."
    if last is None:
        return "Not checked yet, so it is unknown whether your apps are on the known bad list. The first check comes soon."
    day = str(last.get("at") or "")[:10]
    if last.get("result") == "failed":
        return (f"The last check, on {day}, could not reach the known bad list (osv.dev). "
                + (f"The last good check was on {good}." if good else "There has been no good check yet."))
    if last.get("result") == "stopped":
        return f"The last check, on {day}, stopped when your Yes was taken back or the check was turned off."
    if last.get("result") == "off":
        return f"On {day} the daily check was off, so nothing was checked."
    n = int(last.get("apps") or 0)
    if n == 0:
        return f"On {day} no app was checked: no Yes covers any app with packages yet."
    what = f"{n} app{'s' if n != 1 else ''}"
    if last.get("result") == "found":
        return f"Last checked on {day} ({what}). It found something: see below."
    return (f"Last checked on {day} ({what}): none of their packages were on the known bad list that day. "
            "That list names only packages already reported.")


def status(state: Path | str, registry: Any, safety: Safety | None) -> dict:
    """``GET /v1/safety``: the daily check, the apps stopped by a safety check and why, the notes, and the apps no Yes
    covers yet. Plain words; an app's name from the Registry."""
    data = settings(state)
    names = {r["id"]: r.get("name") or r["id"] for r in (registry.list() if registry is not None else [])}
    held = []
    folder = Path(state) / "packages" / ".safety"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        id = path.stem
        m = mark(state, id) or {}
        if m.get("kind") in (None, "allowed") or id not in names:
            continue
        kind = m.get("kind")
        # Start it anyway only when a code hold is ALL that holds it: never past a known bad package (D198).
        choices = ["remove"] + ([] if m.get("kept") else ["keep_stopped"]) + (["start_anyway"] if kind == "code" else [])
        held.append({"id": id, "name": names[id], "kind": kind, "reasons": m.get("reasons") or [kind],
                     "line": str(m.get("line") or ""),
                     "lines": [str(x) for x in m.get("lines") or []][:10], "at": m.get("at"), "kept": bool(m.get("kept")),
                     "choices": choices})
    notes = [{"id": id, "name": names[id], "lines": n.get("lines") or [], "at": n.get("at"),
              "choices": (["update", "stop"] if n.get("can_update") else ["stop"])}
             for id, n in sorted((data.get("notes") or {}).items()) if id in names and isinstance(n, dict)]
    changed = [{"id": id, "name": names[id], "line": n.get("line") or "", "at": n.get("at"),
                "files": sorted(n["files"])[:20] if isinstance(n.get("files"), dict) else [],
                "choices": ["remove"] + (["keep_change"] if isinstance(n.get("files"), dict) and n["files"] else []),
                "repair": "BuildBot keeps no spare copy of its files, so it can't put them back. Remove it and add it "
                          "again, or update it."}
               for id, n in sorted((data.get("changed") or {}).items()) if id in names and isinstance(n, dict)]
    partial = [{"id": id, "name": names[id], "at": n.get("at"),
                "line": "The safety scan of what its setup brought in did not read everything:",
                "lines": [str(x) for x in n.get("lines") or []][:5]}
               for id, n in sorted((data.get("partial") or {}).items()) if id in names and isinstance(n, dict)]
    older: list | None = None              # no check running here: which apps it covers is unknown
    if safety is not None:
        try:
            older = [{"id": r["id"], "name": r.get("name") or r["id"]} for r, _f, _p in safety.apps()
                     if safety.yes_for(r) is None]
        except Exception:  # noqa: BLE001 - unknown: said as unknown below
            older = None
    return {"daily": {"on": daily_on(state), "running": safety is not None, "last": data.get("last"),
                      "last_good": data.get("last_good"), "line": daily_line(state, safety is not None)},
            "held": held, "notes": notes, "changed": changed, "partial": partial, "older": older,
            "older_line": ("It could not be told which apps the daily check covers." if older is None else
                           "" if not older else "Not checked each day yet (added before this check, or no Yes covers "
                           "them): " + ", ".join(_plain(o["name"], 60) for o in older[:20]) + ".")}


__all__ = ["DAILY_LINE", "HOST", "KEPT_DAILY_LINE", "NO_RUN_ANYWAY", "REPAIR_HELD", "SCANNING_LINE", "SUBJECT",
           "Safety", "UPDATE_HELD_LINE", "after_setup", "allow", "daily_on", "forget", "held", "installs_packages",
           "keep_change", "keep_stopped", "malicious", "mark", "note_changed", "packages_of", "put_back", "saved",
           "set_daily", "settings", "start_refusal", "status"]
