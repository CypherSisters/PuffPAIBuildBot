r"""The rescan of what a try's install steps brought in (D197; 09 follow-up 9.2). The Core does it, never Toolsmith.

Drawbridge checks a download before anything runs in it (:meth:`Trials.check`). Then install steps (``pip install``,
``npm install``) bring in dependencies Drawbridge never saw, and real-world malicious packages live there. So before
the first program of the try that is not itself an install step (the app's own code, a build, a server, an MCP
ask), :func:`before_code` scans what is new under the try folder: ``.venv``/``venv`` site-packages and every
``node_modules`` (a try that runs in a container mounts this same folder, so its dependencies are scanned here too),
with Drawbridge's code-risk rules (:mod:`..code_risk`), never running or importing any of it.

- Nothing found: the program goes on. Only files new or changed since the last scan are read; a later program scans
  again only after an install step, or when the list of installed packages changed.
- Code shaped like known malware: the try is set aside through the same hold path as a download Drawbridge holds
  (``Trials._deferred``, then the job's ONE card, :meth:`Trials.holds_ask`): the card lists package, file, line and
  the plain sentence, what was not scanned (a cap hit, files over 4 MB scanned in part) and the native programs
  that came in (named, not judged). The try ends at once: its installed dependencies go with its folder, and none of
  the app's own code ran. Her Yes binds those files' bytes: a later try of the same app goes on only when its scan
  finds the same files, byte for byte; anything else is not asked again (one card per job).
- A cap reached with nothing found holds nothing: the Core's log says how many code files were not read. (Holding
  every large dependency tree would ask about almost every big app, and a scan that cries wolf loses its use.)

Honest limit: the rules catch known shapes, not a clever new backdoor; a package can also ship code that is only
fetched or built later, or a native program that does harm (counted and named, never judged). Install steps
themselves (``pip`` building an sdist, npm install scripts unless they are off) ran before this scan.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any

from .. import code_risk
from ..toolsmith.errors import NotBuilt

logger = logging.getLogger(__name__)

#: pip subcommands, and npm, yarn and pnpm subcommands, that only install (no app code of the try runs).
_PIP = frozenset({"install", "uninstall", "download", "wheel", "list", "show", "freeze", "check", "cache", "config",
                  "index", "inspect", "debug", "hash", "help", "--version", "-v", "--help"})
_NODE = frozenset({"install", "i", "ci", "add", "update", "up", "upgrade", "uninstall", "remove", "rm", "un", "r",
                   "rebuild", "dedupe", "prune", "link", "ls", "list", "outdated", "fetch", "audit", "--version", "-v"})
_NODE_TOOLS = ("npm-cli.js", "npm", "npm.cmd", "npx-cli.js", "npx", "npx.cmd", "yarn", "yarn.js", "yarn.cmd",
               "yarn.cjs", "pnpm", "pnpm.cjs", "pnpm.cmd", "corepack")
CANT_LINE = "The check of what its install steps brought in did not finish, so nothing more runs in it."
BUSY_LINE = "This app is being added, so nothing more runs in it."


@dataclass
class DepState:
    """What the rescans of one try saw (kept on its ``TryRecord.deps``)."""
    seen: dict = field(default_factory=dict)     # rel -> (size, mtime_ns) of files read
    mark: tuple = ()                             # the installed packages' list, as last scanned
    dirty: bool = True                           # an install step ran since (the first code run always scans)
    held: list = field(default_factory=list)     # findings that hold, so far
    native: list = field(default_factory=list)   # programs and libraries that came in
    notes: list = field(default_factory=list)    # what was not scanned, latest
    cut: int = 0
    startup: dict = field(default_factory=dict)  # rel -> (size, mtime_ns) of the start-up files read (.pth ...)


def install_step(planned: Any) -> bool:
    """True when *planned* only installs: the try's own .venv made by the Core, ``python -m pip <cmd>``, or an npm,
    yarn or pnpm install (also through ``npx``). Anything else counts as code of the try."""
    kind = getattr(planned, "kind", "")
    if kind == "venv":
        return True
    if kind != "run":
        return False                                 # compose: its build and start run the app's own steps
    words = [os.path.basename(str(w)).lower() for w in getattr(planned, "argv", []) or []]
    for i, w in enumerate(words):
        if w == "-m" and i + 1 < len(words) and words[i + 1] in ("pip", "pip.__main__", "ensurepip"):
            sub = next((x for x in words[i + 2:] if not x.startswith("-") or x in _PIP), "")
            return words[i + 1] == "ensurepip" or sub in _PIP
    j = next((i for i, w in enumerate(words) if w in _NODE_TOOLS), -1)
    if j < 0:
        return False
    rest = [x for x in words[j + 1:] if not x.startswith("-") or x in _NODE]
    if words[j].startswith("npx") and rest and rest[0] in ("yarn", "pnpm", "npm"):
        rest = rest[1:]
    if words[j].startswith("yarn") and not rest:
        return True                                  # a bare ``yarn`` installs
    return bool(rest) and rest[0] in _NODE


def before_code(trials: Any, rec: Any, planned: Any) -> dict | None:
    """None: *planned* may go on. Else the reply: the try was set aside for her Yes (and ended), refused, or the
    check could not finish (fail closed: nothing more runs)."""
    if rec.folder is None:
        return None
    state = rec.deps if isinstance(rec.deps, DepState) else None
    if state is None:
        state = rec.deps = DepState()
    try:
        with trials._counted(rec) as step:
            if step:
                return {"ok": False, "said": BUSY_LINE}
            # Before every program, install steps too: a .pth or sitecustomize file an install step added runs at the
            # next Python start, the next ``python -m pip`` included, so it is read now (cheap: one folder listing).
            early = code_risk.startup_holds(rec.folder, state.startup)
            if install_step(planned) and not early:
                state.dirty = True
                return None
            mark = code_risk.dep_mark(rec.folder)
            if not early and not state.dirty and mark == state.mark:
                return None
            got = code_risk.scan_deps(rec.folder, state.seen)
            state.mark, state.dirty = mark, False
    except OSError:
        return {"ok": False, "said": CANT_LINE}
    for f in [*early, *got.held()]:
        if f not in state.held:
            state.held.append(f)
    state.native += got.native
    state.notes, state.cut = got.unscanned_lines(), got.cut
    logger.info("try %s: rescan of install steps: %d code files read, %d unchanged, %d not read (cap), %d over 4 MB, "
                "%d native, %d held, %.1fs", rec.id, got.scanned, got.known, got.cut, len(got.skipped_big),
                len(got.native), len(got.held()), got.seconds)
    if not state.held:
        return None
    return _held(trials, rec, state)


def _rels(state: DepState) -> list[str]:
    return sorted({f.rel for f in state.held})


def shown(state: DepState) -> dict:
    """The card's Drawbridge part for this hold, in the shape :func:`packages.manager.shown_verdict` gives."""
    from ..kinds import shown_name
    rels = _rels(state)
    pkgs = sorted({code_risk.package_of(r) for r in rels} - {""})
    lead = (f"Its install steps brought in code with lines Drawbridge wants you to look at ({len(rels)} "
            f"file{'s' if len(rels) != 1 else ''}).")
    said = [lead, *code_risk.card_lines(state.held, package_of=code_risk.package_of, limit=6), *state.notes]
    native = code_risk.DepScan(native=list(state.native)).native_line()
    if native:
        said.append(native)
    return {"verdict": "hold", "line": lead, "notes": [], "held": [shown_name(r) for r in rels][:20],
            "held_more": max(0, len(rels) - 20), "held_said": said[:12], "tree_sha": "", "held_code": True,
            "deps": True, "packages": pkgs[:20]}


def _held(trials: Any, rec: Any, state: DepState) -> dict | None:
    """The hold path for findings in what install steps brought in (the same as a held download's)."""
    from .trials import _held_why, hold_line
    key = (rec.build_id, rec.job_id, str(rec.cand.get("ref") or ""))
    name = str(rec.cand.get("name") or "This app")
    rels = _rels(state)
    try:
        now = trials.ports.held_fingerprints(rec.folder, rels)
    except (NotBuilt, ValueError, OSError):
        now = {}
    with trials._lock:
        approved = trials._approved.get(key)
        carded = (rec.build_id, rec.job_id) in trials._hold_cards
    if approved is not None:
        # Her Yes covers exactly the files her card showed, byte for byte, while it is still in force.
        if trials.host._consent_status(str(approved.get("consent_id") or "")) != "granted":
            with trials._lock:
                trials._approved.pop(key, None)
            return _end(trials, rec, "Your Yes for it is no longer in force, so it was not used.")
        files = approved.get("files") if isinstance(approved.get("files"), dict) else {}
        if now and all(r in files and now.get(r) == files[r] for r in rels):
            return None
        with trials._lock:
            trials._approved.pop(key, None)
        return _end(trials, rec, f"{name}: what its install steps brought in changed after your Yes, so it was not used.")
    if carded:
        return _end(trials, rec, f"{name}: {_held_why(False, code=True)}, and this job had its one card for them "
                                 "already, so it is not tried again.")
    if not now or len(now) != len(rels) or any(v.startswith("unreadable-") for v in now.values()):
        return _end(trials, rec, f"{name}: {_held_why(False, code=True)}, and those files could not be fingerprinted, "
                                 "so it was not used.")
    sh = shown(state)
    item = {"ref": key[2], "name": name, "url": str(rec.cand.get("url") or ""), "tree_sha": "", "files": now,
            "shown": sh, "cut": state.cut > 0, "tries_in": rec.cand.get("tries_in") or "native"}
    with trials._lock:
        trials._deferred.setdefault((rec.build_id, rec.job_id), {})[key[2]] = item
    said = hold_line(name, sh, trials._alone(rec.build_id, rec.job_id, key[2]))
    logger.info("try %s: set aside for the job's hold card (%d dependency file(s))", rec.id, len(now))
    got = _end(trials, rec, said)
    got["held"] = True
    return got


def _end(trials: Any, rec: Any, said: str) -> dict:
    """The try is over (nothing of the app's own code ran); its folder, with what install steps brought in, goes."""
    got = trials._mark_ended(rec, said)
    trials.end(rec)
    return got


__all__ = ["DepState", "before_code", "install_step", "shown"]
