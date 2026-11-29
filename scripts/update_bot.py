"""BuildBot's updater (D247): bring a BuildBot folder that is already installed to a newer build, in place, keeping
every bot that uses it (vault and PIN, apps, linked folders, consent cards, program keys, settings, chats).

Owners never run this file by hand: update.ps1 (Windows, and "Update BuildBot.cmd") and update.sh (Linux, Mac) run it
with the .venv Python of the folder being updated, with -I, so nothing in that folder's old code is imported. Only the
standard library is used, and only two things from the old folder: its .venv Python and, when something holds a bot's
lock, its own "puffpai shutdown".

    update_bot.py --target <BuildBot folder>                                         the latest: GitHub's zip of main
                                                                                     (LATEST) into update-backups, then
                                                                                     the zip way with it
    update_bot.py --target <BuildBot folder> --source <new build folder or .zip>     the zip way
    update_bot.py --target <BuildBot folder> --git-branch <name> --git-commit <sha>  the git way (update.sh fetched it;
                                                                                     this file only reads git, never
                                                                                     writes inside .git)
    update_bot.py --target <BuildBot folder> --back                                  undo the last update
    add --dry-run to show every step and change nothing; --start to start the bot at the end

Order: (a) both builds, refusing an older one; (b) stop every bot that uses the folder and hold each bot's lock;
(c) back up each bot's files the new code may change; (d) stage the new code beside the old, then swap; (e) pip only
when the Python parts differ; (f) the new "puffpai update" for each bot; (g) launchers; (h) what happened. One Yes,
with no default answer, before (b). A failure in (d) to (f) goes back by itself.

Crash safety: the whole run holds one lock on the folder (update-backups/updater.lock). Before the first change the
record (update-backups/<stamp>/record.json) holds the whole plan, and the folder gets "Go back.cmd" (go-back.sh) and
a copy of this file, so a way back exists at every moment. Going back is worked out from that plan and what is on the
disk, never from the old code, so it works on a folder that can't start. Every run of the updater, from any copy,
first finishes going back from an update that did not finish (always back, to the build before it), and only then
does anything else. A bot counts as stopped when its lock is free and nothing answers on its port.

ASCII only in what it prints. Never prints, opens or logs a PIN, a key, the vault or chat text: the backup is a byte
copy.

Test hooks (not for owners): PUFFPAI_UPDATE_FAIL_AT=swap|pip|update makes that step fail;
PUFFPAI_UPDATE_KILL_AT=update:<n> or back:<n> ends this process at the n-th step boundary, as a crash would;
PUFFPAI_UPDATE_SHOW_POINTS=1 prints each step boundary with its number.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import locale
import os
import re
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10 or older: BuildBot needs 3.11, so the folder is not one this can update
    tomllib = None

WINDOWS = os.name == "nt"
MARKER = "BUILD.json"
MARKER_MAX = 64 * 1024
UNMARKED = {"name": "test16 or older", "number": 16, "top": None}
BACKUPS = "update-backups"
STAGING = ".update-staging-"
RECORD = "record.json"
TARGET_LOCK = "updater.lock"
SELF_COPY = "update_bot.py"
GO_BACK = "Go back.cmd" if WINDOWS else "go-back.sh"
LOCK_NAME, LOCK_AT = "core.lock", 1 << 20           # corelock.py: the byte a running Core holds
DEFAULT_PORT = 8420                                 # botports.DEFAULT: a bot with no ports.json
#: Never part of a build: what the installer, the updater, git and Python put in a code folder. Kept as they are.
NOT_BUILD = frozenset({
    ".venv", "venv", "bots", ".git", BACKUPS, "install-log.txt", ".install-tmp", "__pycache__", ".pytest_cache",
    "Start BuildBot.cmd", "Stop BuildBot.cmd", "Chat with BuildBot.cmd", "Sign in a browser.cmd",
    "Open BuildBot window.cmd", "Open BuildBot window on another computer.cmd", "puffpai.cmd", "puffpai",
    "start-buildbot.sh", "stop-buildbot.sh", "chat-buildbot.sh", "signin-buildbot.sh", "open-buildbot-window.sh"})
BOT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
PACKAGE_ID = re.compile(r"^[a-z][a-z0-9-]{1,39}$")      # packages/manager.py _PACKAGE_ID (D55)
BUILD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
#: Windows device names: the part before the first dot, trailing spaces gone, any case (digits include superscripts).
DEVICE = re.compile(r"^(con|prn|aux|nul|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])$")
BAD_CHARS = re.compile(r'[\x00-\x1f<>"|?*]')
MAX_ZIP_FILES, MAX_ZIP_BYTES = 50_000, 4 << 30
#: The one place the latest build comes from: GitHub's zip of the main branch of the public repo.
LATEST = "https://github.com/CypherSisters/PuffPAIBuildBot/archive/refs/heads/main.zip"
GITHUB = ("github.com", "codeload.github.com", "objects.githubusercontent.com")   # where GitHub sends that download
DOWNLOADED = "latest-buildbot.zip"                                               # in update-backups, for one run
NOT_RUNNING = "is not running"                       # cli.NOT_RUNNING: "BuildBot is not running, so there is nothing to stop."
#: A record in one of these states is finished; any other state is an update that did not finish.
FINISHED = ("done", "restored", "rolled-back", "cancelled", "set-aside")
#: From these states on, the code folder may be half swapped, so a bot started meanwhile may have changed its files.
SWAP_BEGUN = ("swapping", "swapped", "installing", "updating-bots", "done")


class Stop(Exception):
    """The run stops here, with these plain words. Nothing was changed unless the words say so."""


def say(line: str = "") -> None:
    print(line, flush=True)


def plain_output() -> None:
    """A path with letters the console can't show never stops the updater: they print as \\x.. instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


_points = {"update": 0, "back": 0}


def point(phase: str, label: str) -> None:
    """A step boundary. The test hook PUFFPAI_UPDATE_KILL_AT=<phase>:<n> ends the process at the n-th, as a crash."""
    _points[phase] += 1
    if os.environ.get("PUFFPAI_UPDATE_SHOW_POINTS"):
        say(f"POINT {phase}:{_points[phase]} {label}")
    if os.environ.get("PUFFPAI_UPDATE_KILL_AT", "") == f"{phase}:{_points[phase]}":
        say(f"TEST HOOK: killed at {phase} point {_points[phase]} ({label})")
        os._exit(9)


def fail_at(step: str) -> None:
    if os.environ.get("PUFFPAI_UPDATE_FAIL_AT", "") == step:
        raise RuntimeError(f"test hook: a failure made on purpose at the {step} step")


def command_line(argv: list[str]) -> str:
    """A command she can paste as it is, with every path quoted."""
    return subprocess.list2cmdline(argv) if WINDOWS else shlex.join(argv)


# -- small file helpers -------------------------------------------------------------------------------------------
def lp(path: Path | str) -> str:
    """A path Windows reads past 260 characters (bots keep apps with their own .venv)."""
    s = os.path.abspath(str(path))
    if WINDOWS and not s.startswith("\\\\?\\"):
        s = "\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s
    return s


def is_link(path: Path | str) -> bool:
    """A symlink or a junction (a name-surrogate reparse point), never followed here."""
    try:
        st = os.lstat(lp(path))
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & 0x20000000)


def exists(path: Path | str) -> bool:
    try:
        os.lstat(lp(path))
        return True
    except OSError:
        return False


def regular(path: Path | str) -> bool:
    """A plain file (not a folder, a link, a pipe or a device, which could hang a read)."""
    try:
        return stat.S_ISREG(os.lstat(lp(path)).st_mode)
    except OSError:
        return False


def under_any(rel: str, roots: list[str]) -> bool:
    return any(rel == r or rel.startswith(r + "/") for r in roots)


def digest(path: Path | str) -> str:
    """A build file's fingerprint in the shipped lists: SHA-256 with Windows line ends read as plain ones, so a
    checkout that wrote CRLF matches the build."""
    with open(lp(path), "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(lp(path), "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def hash_tree(root: Path, names: list[str], skip: list[str] | tuple = ()) -> dict[str, str]:
    """Every file under these top-level names of *root*: relative path -> SHA-256 (a link: its target, as 'link:').
    Paths under *skip* (her own) are left out and never entered."""
    out: dict[str, str] = {}
    for name in names:
        if not exists(root / name) or under_any(name, list(skip)):
            continue
        for rel, _, link in files_under(root / name, prune=lambda r, n=name: under_any(f"{n}/{r.rstrip('/')}", list(skip))):
            full = f"{name}/{rel}" if rel else name
            if full.endswith("/"):
                continue
            out[full] = ("link:" + os.readlink(root / full)) if link else sha256_file(root / full)
    return out


def tree_problems(root: Path, want: dict[str, str]) -> list[str]:
    """What differs from *want*: files missing or with other bytes. Files that are there besides are not counted
    (Python writes its __pycache__ the moment the code runs)."""
    bad = []
    for rel, digest in sorted(want.items()):
        path = root / rel
        if not exists(path):
            bad.append(f"{rel} is missing")
        elif digest.startswith("link:"):
            if not is_link(path) or "link:" + os.readlink(path) != digest:
                bad.append(f"{rel} is not the same link")
        elif not regular(path) or sha256_file(path) != digest:
            bad.append(f"{rel} has other bytes")
    return bad


def _link_stop(path: Path | str) -> Stop:
    return Stop(f"There is a link or junction at {path}. On Windows the updater never follows or copies links, so it "
                "stopped. Nothing was changed.")


def files_under(root: Path, prune=lambda rel: False) -> list[tuple[str, int, bool]]:
    """Every file under *root* as (relative path with /, size, is a link), and every empty folder as (path/, 0, False).
    Links are never followed: on Linux and Mac (a .venv has them) they are listed as links, on Windows they stop it.
    *prune(rel)* true: that path is left out and never entered."""
    out: list[tuple[str, int, bool]] = []

    def walk(folder: str, rel: str) -> None:
        with os.scandir(folder) as it:
            entries = list(it)
        if not entries and rel:
            out.append((rel, 0, False))
        for e in entries:
            r = f"{rel}{e.name}"
            if prune(r):
                continue
            if is_link(e.path):
                if WINDOWS:
                    raise _link_stop(Path(root) / r)
                out.append((r, 0, True))
            elif e.is_dir(follow_symlinks=False):
                walk(e.path, r + "/")
            else:
                out.append((r, e.stat(follow_symlinks=False).st_size, False))

    if is_link(root):
        if WINDOWS:
            raise _link_stop(root)
        return [("", 0, True)]
    if os.path.isdir(lp(root)):
        walk(lp(root), "")
    elif exists(root):
        out.append(("", os.lstat(lp(root)).st_size, False))
    return out


def size_of(root: Path) -> int:
    return sum(n for _, n, _ in files_under(root))


def copy_tree(src: Path, dst: Path, skip=lambda rel: False) -> None:
    """A byte copy of a file or folder (a link is copied as the same link, never followed). Nothing is opened or read
    but to copy it."""
    for rel, _, link in files_under(src):
        if rel and skip(rel):
            continue
        s, d = (Path(src) / rel, Path(dst) / rel) if rel else (Path(src), Path(dst))
        if rel.endswith("/"):
            os.makedirs(lp(d), exist_ok=True)
            continue
        os.makedirs(lp(d.parent), exist_ok=True)
        if link:
            os.symlink(os.readlink(s), d)
        else:
            shutil.copy2(lp(s), lp(d))
    if os.path.isdir(lp(src)) and not is_link(src):
        os.makedirs(lp(dst), exist_ok=True)


def remove(path: Path) -> None:
    def again(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if not exists(path):
        return
    if is_link(path) or not os.path.isdir(lp(path)):
        os.rmdir(lp(path)) if os.path.isdir(lp(path)) else os.remove(lp(path))
        return
    shutil.rmtree(lp(path), onerror=again)


def move(src: Path, dst: Path) -> None:
    """A rename on the same disk. A virus scanner can hold a file for a moment: it tries again for a few seconds."""
    if exists(dst):
        raise OSError(f"{dst} is there already")
    os.makedirs(lp(Path(dst).parent), exist_ok=True)
    for attempt in range(12):
        try:
            os.rename(lp(src), lp(dst))
            return
        except OSError:
            if attempt == 11:
                raise
            time.sleep(0.5)


def shown_path(name: object) -> str:
    s = str(name or "")
    return s[8:] if s.startswith("\\\\?\\UNC\\") else s[4:] if s.startswith("\\\\?\\") else s


def plain_error(exc: BaseException) -> str:
    """Words for what stopped a step, never a raw WinError: a file or folder in use is said as that."""
    if isinstance(exc, KeyboardInterrupt):
        return "you pressed Ctrl+C"
    if isinstance(exc, OSError):
        where = shown_path(exc.filename) or "a file"
        if getattr(exc, "winerror", None) in (5, 32, 33) or exc.errno in (13, 16, 26):
            return (f"{where} is in use (a window or a program has it open, for example a command window whose folder "
                    "is inside it), so it could not be moved")
        return f"{where} could not be used ({exc.strerror or 'the system said no'})"
    return str(exc).rstrip(".")


PROBE = "in-use-check.json"


def can_rename(target: Path, paths: list[Path], phase: str) -> None:
    """C: every file or folder the next renames move can be renamed now: each is renamed to a name beside it and
    straight back. A command window whose folder is inside one, or a program holding a file in it, makes that fail on
    Windows. Raises Stop naming the first that can't, with nothing changed. A journal in update-backups says which
    rename is out, so a crash between the two is put right by the next run (finish_probe)."""
    journal = target / BACKUPS / PROBE
    first = True
    for path in paths:
        if not exists(path):
            continue
        aside = unique(Path(f"{path}.in-use-check"))
        write_json(journal, {"from": str(path), "to": str(aside)})
        try:
            os.rename(lp(path), lp(aside))
        except OSError:
            _drop(journal)
            raise Stop(f"{shown_path(path)} is in use: a window or a program has it open (a command window whose folder "
                       "is inside it counts). Close it, then run this again. Nothing was changed.") from None
        if first:
            point(phase, "in-use check")
            first = False
        for attempt in range(40):
            try:
                os.rename(lp(aside), lp(path))
                break
            except OSError:
                if attempt == 39:
                    raise Stop(f"{shown_path(path)} was renamed to {shown_path(aside)} for a moment to check it is not in "
                               "use, and it could not be renamed back. The next run of the updater renames it back "
                               "first. Nothing else was changed.") from None
                time.sleep(0.25)
        _drop(journal)


def finish_probe(target: Path) -> None:
    """A run stopped between the two renames of can_rename: the name goes back first."""
    journal = target / BACKUPS / PROBE
    _drop(target / BACKUPS / (PROBE + ".tmp"))       # a stop while the journal was being written
    if not exists(journal):
        return
    try:
        data = read_json(journal)
        src, dst = Path(data["from"]), Path(data["to"])
    except (OSError, ValueError, KeyError, TypeError):
        _drop(journal)
        return
    if exists(dst) and not exists(src):
        move(dst, src)
        say(f"{shown_path(src)} had its name changed for a moment by a run that stopped; it has its name back.")
    _drop(journal)


def _drop(path: Path) -> None:
    try:
        os.remove(lp(path))
    except OSError:
        pass


def unique(path: Path) -> Path:
    """*path*, or *path*-2, -3, ... : the first that is not there."""
    got, n = Path(path), 2
    while exists(got):
        got = Path(f"{path}-{n}")
        n += 1
    return got


def mb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{max(n / 1e6, 0.1):.1f} MB"


def read_text_any(path: Path) -> str:
    """A small text file pip, Windows or the installer wrote: UTF-8, else this computer's own code page."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8", locale.getpreferredencoding(False), "mbcs" if WINDOWS else "latin-1", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1")


# -- builds ---------------------------------------------------------------------------------------------------------
def marker_from(text: str | None) -> dict | None:
    """A BUILD.json's fields (None given: no file, so test16 or older), or None when it can't be used."""
    if text is None:
        return dict(UNMARKED)
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001 - bad JSON or nesting too deep
        return None
    if not isinstance(data, dict):
        return None
    name, number, top = data.get("name"), data.get("number"), data.get("top")
    if not isinstance(name, str) or not BUILD_NAME.match(name) or type(number) is not int or not 1 <= number <= 1_000_000:
        return None
    if top is not None and not (isinstance(top, list) and all(isinstance(t, str) and t and "/" not in t and "\\" not in t
                                                              and t not in (".", "..") for t in top)):
        return None
    return {"name": name, "number": number, "top": top}


def marker_text(folder: Path) -> str | None:
    """The text of a folder's BUILD.json, None when there is none. Raises ValueError when it is there but can't be
    read (a folder, too big, not UTF-8, no permission)."""
    path = Path(folder) / MARKER
    if not exists(path):
        return None
    if not regular(path):
        raise ValueError("not a plain file")
    try:
        with open(lp(path), "rb") as fh:
            raw = fh.read(MARKER_MAX + 1)
        if len(raw) > MARKER_MAX:
            raise ValueError("too big")
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(str(exc)) from None


def tree_marker(folder: Path) -> dict | None:
    """A folder's build: test16 or older when it has no BUILD.json, None when its BUILD.json can't be read."""
    try:
        return marker_from(marker_text(folder))
    except ValueError:
        return None


def words(build: dict | None) -> str:
    if not build:
        return "a build that can't be read"
    if build["number"] == UNMARKED["number"] and build["name"] == UNMARKED["name"]:
        return "test16 or older (it has no build marker)"
    return f"{build['name']} (build {build['number']})"


def same_build(a: dict | None, b: dict | None) -> bool:
    return bool(a and b and (a["name"], a["number"]) == (b["name"], b["number"]))


def compare(old: dict, new: dict) -> str | None:
    """Why going from *old* to *new* is refused, or None."""
    if new["name"] == UNMARKED["name"] and new["number"] == UNMARKED["number"]:
        return ("The new build does not say which build it is (it has no BUILD.json), so the updater can't tell that it "
                "is newer. Nothing was changed.")
    if new["number"] < old["number"]:
        return (f"The new build, {words(new)}, is older than the one you have, {words(old)}. The updater never goes to "
                "an older build. To undo your last update, use --back. Nothing was changed.")
    if new["number"] == old["number"]:
        return f"You already have the latest BuildBot, {words(new)}. Nothing was changed."
    return None


def pyproject_parts(text: str | None) -> dict | None:
    """What decides the editable install: the build system, the project table and setuptools' own table."""
    if text is None or tomllib is None:
        return None
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, TypeError):
        return None
    return {"build-system": data.get("build-system"), "project": data.get("project"),
            "setuptools": (data.get("tool") or {}).get("setuptools")}


def is_build_tree(folder: Path) -> bool:
    try:
        parts = pyproject_parts((Path(folder) / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return False
    return bool(parts and (parts["project"] or {}).get("name") == "puffpai-core"
                and (Path(folder) / "core" / "puffpai_core" / "cli.py").is_file())


def not_build(name: str) -> bool:
    return (name in NOT_BUILD or name.endswith(".command") or name.endswith(".egg-info") or name.startswith(".update-"))


def junk(rel: str) -> bool:
    """What Python and pip make inside a code folder (its caches and pip's notes): never anyone's work. A .pyc outside
    __pycache__ is not junk: Python would import it."""
    parts = rel.strip("/").split("/")
    return any(p in ("__pycache__", ".pytest_cache") or p.endswith(".egg-info") for p in parts)


def bare_pyc(rel: str) -> bool:
    return rel.endswith(".pyc") and "__pycache__" not in rel.split("/")


def venv_python(target: Path) -> Path:
    return target / ".venv" / ("Scripts/python.exe" if WINDOWS else "bin/python")


def puffpai_exe(target: Path) -> Path:
    return target / ".venv" / ("Scripts/puffpai.exe" if WINDOWS else "bin/puffpai")


def editable_points_here(target: Path) -> bool:
    """The .venv's editable install of BuildBot is a plain path to <target>/core, so new files there are used as they
    are. pip writes that .pth in this computer's code page on Windows, so it is read either way."""
    venv = target / ".venv"
    found = list(venv.glob("Lib/site-packages/__editable__.puffpai_core-*.pth")) + \
        list(venv.glob("lib/python3*/site-packages/__editable__.puffpai_core-*.pth"))
    want = os.path.normcase(os.path.realpath(target / "core"))
    for pth in found:
        try:
            lines = read_text_any(pth).splitlines()
        except OSError:
            continue
        if any(os.path.normcase(os.path.realpath(line.strip())) == want for line in lines if line.strip()):
            return True
    return False


# -- the zip way: refuse anything that would land outside the staging folder -----------------------------------------
def sha256_of(path: Path) -> str:
    return sha256_file(path)


def device_name(part: str) -> bool:
    return bool(DEVICE.match(part.split(".", 1)[0].rstrip(" ").casefold()))


def zip_entry_problem(info: zipfile.ZipInfo) -> str | None:
    """Why one entry can't be unpacked, or None. Names keep their own spelling in the message, never a file's content."""
    raw = info.filename
    name = raw.replace("\\", "/")
    if "\x00" in name or not name.strip("/"):
        return f"{raw!r}: an empty or broken name"
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return f"{raw}: a full path, which would land outside the folder it is unpacked in"
    parts = name.rstrip("/").split("/")
    if any(p == ".." for p in parts):
        return f"{raw}: '..' would land outside the folder it is unpacked in"
    if ":" in name:
        return f"{raw}: a ':' in a name (a drive letter or a hidden Windows stream)"
    if any(p in ("", ".") or device_name(p) or p != p.rstrip(". ") or BAD_CHARS.search(p) for p in parts):
        return f"{raw!r}: a name Windows reads as another file or a device, or can't hold"
    mode = (info.external_attr >> 16) & 0xFFFF
    if stat.S_ISLNK(mode):
        return f"{raw}: a link, which could point anywhere"
    if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):       # 0: a zip that keeps only permissions
        return f"{raw}: not a plain file or folder"
    return None


def zip_plan(path: Path) -> tuple[str, list[str], list[zipfile.ZipInfo]]:
    """Check every entry first. Returns (the folder inside the zip that holds the build, problems, its entries)."""
    problems: list[str] = []
    seen: dict[str, str] = {}
    total = 0
    with zipfile.ZipFile(lp(path)) as zf:
        infos = zf.infolist()
    if len(infos) > MAX_ZIP_FILES:
        problems.append(f"it holds {len(infos)} entries, more than a BuildBot build ({MAX_ZIP_FILES} at most)")
    for info in infos:
        why = zip_entry_problem(info)
        if why:
            problems.append(why)
            continue
        fold = info.filename.replace("\\", "/").rstrip("/").casefold()
        if fold in seen and not info.is_dir():
            problems.append(f"{info.filename}: two entries with the same name ({seen[fold]})")
        seen[fold] = info.filename
        total += info.file_size
    if total > MAX_ZIP_BYTES:
        problems.append(f"it unpacks to {mb(total)}, far more than a BuildBot build")
    names = {i.filename.replace("\\", "/") for i in infos}
    root = ""
    if "pyproject.toml" not in names:
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) == 1 and f"{next(iter(tops))}/pyproject.toml" in names:
            root = next(iter(tops)) + "/"
        elif not problems:
            problems.append("it does not hold a BuildBot build (no pyproject.toml at its top)")
    return root, problems, infos


def zip_read(path: Path, member: str) -> str | None:
    with zipfile.ZipFile(lp(path)) as zf:
        try:
            info = zf.getinfo(member)
        except KeyError:
            return None
        if info.file_size > MARKER_MAX * 16:
            return None
        try:
            return zf.read(info).decode("utf-8")
        except UnicodeDecodeError:
            return None


class GitHubOnly(urllib.request.HTTPRedirectHandler):
    """GitHub answers LATEST with a redirect to its own download host: followed only to GitHub, only over HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if url.scheme != "https" or url.hostname not in GITHUB:
            raise urllib.error.URLError(f"the download was sent on to {url.hostname or newurl}, which is not GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_latest(dest: Path) -> None:
    """LATEST into *dest*: HTTPS with the certificate checked, GitHub's hosts only, at most MAX_ZIP_BYTES."""
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()), GitHubOnly)
    got = 0
    with opener.open(LATEST, timeout=60) as resp, open(lp(dest), "wb") as out:
        for block in iter(lambda: resp.read(1 << 20), b""):
            got += len(block)
            if got > MAX_ZIP_BYTES:
                raise ValueError(f"the download is bigger than {mb(MAX_ZIP_BYTES)}, far more than a BuildBot build")
            out.write(block)


def get_latest(target: Path) -> Path:
    """No new build named, in the BuildBot folder itself: GitHub's zip of the latest build, into update-backups. Nothing
    in it runs here; it then goes the zip way like any zip (every entry checked, the plan, one Yes)."""
    dest = target / BACKUPS / DOWNLOADED
    part = dest.with_name(DOWNLOADED + ".part")
    page = LATEST.split("/archive/", 1)[0]
    say(f"Getting the latest BuildBot from {page} over HTTPS (the download: {LATEST}).")
    try:
        fetch_latest(part)
        os.replace(lp(part), lp(dest))
    except (OSError, http.client.HTTPException, ValueError) as exc:
        _drop(part)
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        why = (f"GitHub answered {exc.code} {exc.reason}" if isinstance(exc, urllib.error.HTTPError) else
               "this computer could not check GitHub's certificate, so the connection was not trusted"
               if isinstance(reason, ssl.SSLCertVerificationError) or "certificate" in str(reason).lower() else
               "the secure connection to GitHub did not work" if isinstance(reason, ssl.SSLError) else
               str(reason) if isinstance(exc, urllib.error.URLError) else
               getattr(exc, "strerror", None) or str(exc) or type(exc).__name__)
        offline = ('drop that zip on "Update BuildBot.cmd" in this folder' if WINDOWS else
                   "in this folder type ./update.sh --from <that zip>")
        raise Stop(f"The download did not work ({why}), so nothing was changed. To update without the internet: on any "
                   f"computer, open {page}, choose Code, then Download ZIP; bring the zip here and {offline}.") from None
    return dest


def drop_download(target: Path) -> None:
    """The downloaded zip and its part never outlive their use: gone at the start of a run and once an update is checked."""
    _drop(target / BACKUPS / DOWNLOADED)
    _drop(target / BACKUPS / (DOWNLOADED + ".part"))


def unpack(path: Path, root: str, infos: list[zipfile.ZipInfo], staging: Path) -> None:
    """Unpack the build (only what is under *root*, nothing of NOT_BUILD) into *staging*, checking each path again."""
    base = os.path.normcase(os.path.abspath(staging))
    with zipfile.ZipFile(lp(path)) as zf:
        for i, info in enumerate(infos):
            if i == len(infos) // 2:
                point("update", "half unpacked")
            name = info.filename.replace("\\", "/")
            if not name.startswith(root):
                continue
            rel = name[len(root):].rstrip("/")
            if not rel or not_build(rel.split("/", 1)[0]) or junk(rel):
                continue
            dest = os.path.abspath(os.path.join(staging, *rel.split("/")))
            if os.path.commonpath([base, os.path.normcase(dest)]) != base:
                raise Stop(f"{info.filename} would land outside the staging folder, so nothing was changed.")
            if info.is_dir():
                os.makedirs(lp(dest), exist_ok=True)
                continue
            os.makedirs(lp(os.path.dirname(dest)), exist_ok=True)
            with zf.open(info) as src, open(lp(dest), "wb") as out:
                shutil.copyfileobj(src, out)
            if not WINDOWS:
                os.chmod(dest, 0o755 if (info.external_attr >> 16) & 0o111 else 0o644)


# -- bots -----------------------------------------------------------------------------------------------------------
def data_root(env: dict) -> Path:
    """paths.data_root, the same rule."""
    moved = env.get("PUFFPAI_HOME", "").strip()
    if os.path.isabs(moved):
        return Path(moved)
    if WINDOWS:
        return Path(env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")) / "PuffPAI"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PuffPAI"
    xdg = env.get("XDG_DATA_HOME", "").strip()
    return (Path(xdg) if os.path.isabs(xdg) else Path.home() / ".local" / "share") / "puffpai"


def launcher_says(folder: Path) -> dict | None:
    """The bot a launcher folder starts: {name, home}. Read from Start BuildBot.cmd or start-buildbot.sh."""
    got: dict[str, str] = {}
    cmd, sh = folder / "Start BuildBot.cmd", folder / "start-buildbot.sh"
    if cmd.is_file():
        for line in read_text_any(cmd).splitlines():
            m = re.match(r'^set "(PUFFPAI_BOT|PUFFPAI_HOME)=(.*)"$', line.strip())
            if m:
                got.setdefault(m.group(1), m.group(2))
    elif sh.is_file():
        for line in read_text_any(sh).splitlines():
            if not line.startswith("export "):
                continue
            try:
                words_ = shlex.split(line[len("export "):])
            except ValueError:
                continue
            for w in words_:
                k, _, v = w.partition("=")
                if k in ("PUFFPAI_BOT", "PUFFPAI_HOME"):
                    got.setdefault(k, v)
    if "PUFFPAI_BOT" not in got:
        return None
    return {"name": got["PUFFPAI_BOT"], "home": got.get("PUFFPAI_HOME", ""), "launchers": str(folder)}


def bot_env(bot: dict) -> dict:
    """The environment its launcher gives BuildBot."""
    env = dict(os.environ)
    env["PUFFPAI_BOT"] = bot["name"]
    env.pop("PUFFPAI_STATE", None)
    if bot.get("home"):
        env["PUFFPAI_HOME"] = bot["home"]
    return env


def find_bots(target: Path, named: list[str]) -> list[dict]:
    """Every bot that uses this code folder (D129: launchers next to it, and in bots/<name>/), and any named."""
    found: list[dict] = []
    folders = [target] + (sorted(p for p in (target / "bots").iterdir() if p.is_dir()) if (target / "bots").is_dir() else [])
    for folder in folders:
        bot = launcher_says(folder)
        if bot and all(b["name"] != bot["name"] for b in found):
            found.append(bot)
    for name in named:
        if all(b["name"] != name for b in found):
            found.append({"name": name, "home": "", "launchers": ""})
    for bot in found:
        if not BOT_NAME.match(bot["name"]) or ".." in bot["name"]:
            raise Stop(f"A launcher names a bot '{bot['name']}', which can't be a bot name. Nothing was changed.")
        bot["dir"] = str(data_root(bot_env(bot)) / bot["name"])
    return found


class FileLock:
    """An OS lock on one byte of a file: let go by the OS when this process ends, even when it is killed."""

    def __init__(self, path: Path, at: int, note: dict | None = None) -> None:
        self.path, self.at, self.note, self.fd = Path(path), at, note, None

    def take(self, wait_s: float = 0.0) -> bool:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
        fd = os.open(lp(self.path), flags, 0o600)
        end = time.monotonic() + wait_s
        while True:
            try:
                os.lseek(fd, self.at, os.SEEK_SET)
                if WINDOWS:
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    os.close(fd)
                    return False
                time.sleep(0.25)
        self.prior = None
        if self.note is not None:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                self.prior = os.read(fd, 1 << 16)         # put back on release: the file is left as it was found
                os.lseek(fd, 0, os.SEEK_SET)
                os.ftruncate(fd, 0)
                os.write(fd, json.dumps(self.note).encode())
            except OSError:
                pass
        self.fd = fd
        return True

    def release(self) -> None:
        if self.fd is None:
            return
        if getattr(self, "prior", None) is not None:      # still held while the old words go back
            try:
                os.lseek(self.fd, 0, os.SEEK_SET)
                os.ftruncate(self.fd, 0)
                os.write(self.fd, self.prior)
            except OSError:
                pass
        try:
            os.lseek(self.fd, self.at, os.SEEK_SET)
            if WINDOWS:
                import msvcrt
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(self.fd)
        self.fd = None


class FolderLock(FileLock):
    """The one-updater-per-folder lock. A run that made update-backups and changed nothing removes it again (see
    run), so on Linux and Mac a lock is held only when the file locked is still the one at that path."""

    def take(self, wait_s: float = 0.0) -> bool:
        end = time.monotonic() + wait_s
        for _ in range(4):
            if not super().take(max(0.0, end - time.monotonic())):
                return False
            if WINDOWS:
                return True                          # an open file can't be removed there
            try:
                if os.fstat(self.fd).st_ino == os.stat(lp(self.path)).st_ino:
                    return True
            except OSError:
                pass
            self.release()                           # it was removed meanwhile: take the one at the path now
        return False

    def release_and_tidy(self, made: bool) -> None:
        """Let go; when this run made update-backups and it holds nothing but this lock, remove both, so a run that
        changed nothing leaves nothing."""
        folder = self.path.parent
        alone = False
        try:
            alone = made and os.listdir(lp(folder)) == [self.path.name]
        except OSError:
            pass
        if alone and not WINDOWS:
            try:
                os.unlink(lp(self.path))             # still held: a run waiting on it re-checks the path (take)
            except OSError:
                alone = False
        self.release()
        if alone:
            try:
                if WINDOWS:
                    os.unlink(lp(self.path))         # fails while another updater has it open: then it stays
                os.rmdir(lp(folder))
            except OSError:
                pass


class BotLock(FileLock):
    """This bot's lock (corelock.py), held while its code is swapped, so nothing starts it then. What a start reads in
    it: "another puffpai command is changing this bot"."""

    def __init__(self, bot_dir: Path) -> None:
        super().__init__(Path(bot_dir) / LOCK_NAME, LOCK_AT,
                         {"kind": "tool", "pid": os.getpid(), "started": time.time(), "port": 0})


def bot_port(bot_dir: Path) -> int:
    """The Core's port from the bot's settings/ports.json (botports), else the default."""
    try:
        if not regular(Path(bot_dir) / "settings" / "ports.json"):
            return DEFAULT_PORT
        with open(lp(Path(bot_dir) / "settings" / "ports.json"), "rb") as fh:
            port = json.loads(fh.read(4096).decode("utf-8")).get("port")
        return port if type(port) is int and 1024 <= port <= 65535 else DEFAULT_PORT
    except Exception:  # noqa: BLE001 - no file or a damaged one: the default, as botports.read
        return DEFAULT_PORT


def port_answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def pip_line(target: Path) -> str:
    return command_line([str(venv_python(target)), "-m", "pip", "install", "-e", str(target)])


def pip_install(target: Path) -> int:
    """``pip install -e <target>`` into its own .venv: only when the Python parts differ (it downloads)."""
    try:
        return subprocess.run([str(venv_python(target)), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                               "-e", str(target)]).returncode
    except OSError:
        return 1


def run_puffpai(target: Path, bot: dict, args: list[str], capture: bool) -> tuple[int, str]:
    """The folder's own puffpai, for one bot, as its launcher runs it."""
    exe = puffpai_exe(target)
    if not exe.is_file():
        return 127, f"{exe} is not there"
    try:
        got = subprocess.run([str(exe), *args], env=bot_env(bot), cwd=str(target), timeout=900,
                             capture_output=capture, text=True, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"{type(exc).__name__}"
    return got.returncode, ((got.stdout or "") + (got.stderr or "")) if capture else ""


def stop_all(target: Path, bots: list[dict]) -> list[BotLock]:
    """Every bot stopped and its lock held, or none held (and Stop says why)."""
    locks: list[BotLock] = []
    try:
        for bot in bots:
            locks.append(stop_bot(target, bot))
    except BaseException:
        for lock in locks:
            lock.release()
        raise
    return locks


def stop_bot(target: Path, bot: dict) -> BotLock:
    """Stopped means: its lock is free (so this run holds it) and nothing answers on its port. Only when something holds
    its lock is the folder's own "puffpai shutdown" asked; a folder that can't start never runs a bot."""
    bot_dir = Path(bot["dir"])
    port = bot_port(bot_dir)
    lock = BotLock(bot_dir)
    if lock.take(wait_s=1):
        if not port_answers(port):
            say(f"  {bot['name']}: it was not running.")
            return lock
        lock.release()
        raise Stop(f"Something answers on port {port}, the port of BuildBot ({bot['name']}). If BuildBot runs, close its "
                   "window; if another program uses that port, close it. Then run the updater again. Nothing was changed.")
    code, out = run_puffpai(target, bot, ["shutdown"], capture=True)
    last = " ".join(line.strip() for line in out.splitlines() if line.strip())[:600]
    if lock.take(wait_s=15) and not port_answers(port):
        say(f"  {bot['name']}: stopped.")
        return lock
    lock.release()
    if code != 0 and NOT_RUNNING not in out:
        raise Stop(f"BuildBot ({bot['name']}) could not be stopped, so nothing was changed. It said: {last or 'nothing'}")
    raise Stop(f"BuildBot ({bot['name']}) still holds its folder after its stop, so nothing was changed. Close its "
               "window, then run the updater again.")


# -- programs running from this folder that no known bot accounts for ----------------------------------------------
def processes() -> list[dict] | None:
    """Every process this user can see, as {pid, ppid, exe, cmd, cwd}; None when the list can't be had."""
    if WINDOWS:
        ps = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; @(Get-CimInstance Win32_Process | Select-Object "
              "ProcessId, ParentProcessId, ExecutablePath, CommandLine) | ConvertTo-Json -Compress -Depth 2")
        try:
            got = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                                 timeout=120)
            data = json.loads(got.stdout.decode("utf-8", errors="replace") or "null")
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        data = [data] if isinstance(data, dict) else data
        if not isinstance(data, list) or not data:
            return None
        return [{"pid": d.get("ProcessId"), "ppid": d.get("ParentProcessId"), "exe": d.get("ExecutablePath") or "",
                 "cmd": d.get("CommandLine") or "", "cwd": ""} for d in data if isinstance(d, dict)]
    out: list[dict] = []
    if os.path.isdir("/proc"):
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            base = f"/proc/{name}"
            try:
                with open(f"{base}/cmdline", "rb") as fh:
                    cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
                with open(f"{base}/stat", "rb") as fh:
                    ppid = int(fh.read().decode("utf-8", "replace").rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
            links = []
            for part in ("exe", "cwd"):
                try:
                    links.append(os.readlink(f"{base}/{part}"))
                except OSError:
                    links.append("")
            out.append({"pid": int(name), "ppid": ppid, "exe": links[0], "cmd": cmd, "cwd": links[1]})
        return out or None
    try:                                             # a Mac: no /proc
        got = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,command="], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in got.stdout.splitlines():
        bits = line.split(None, 2)
        if len(bits) >= 2 and bits[0].isdigit() and bits[1].isdigit():
            out.append({"pid": int(bits[0]), "ppid": int(bits[1]), "exe": "", "cmd": bits[2] if len(bits) > 2 else "",
                        "cwd": ""})
    return out or None


INTERPRETER = re.compile(r"^(python[\d.]*|pythonw|py|node)(\.exe)?$", re.IGNORECASE)


def split_command(cmd: str) -> list[str]:
    """A command line in words, quotes taken off (Windows and POSIX alike, enough to find the program and its script)."""
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in re.finditer(r'"([^"]*)"|(\S+)', cmd or "")]


def from_here(proc: dict, target: Path) -> bool:
    """The process truly runs from this code folder: its program is under it (its .venv), or its command's own program
    or the script an interpreter runs is. A folder named elsewhere on the command line (a shell, an editor) or only
    its working folder does not count, and a process that can't be read counts as not from here."""
    t = os.path.normcase(os.path.abspath(target)).rstrip("\\/")

    def under(path: str) -> bool:
        if not path or not os.path.isabs(path):
            return False
        f = os.path.normcase(os.path.abspath(path))
        return f == t or f.startswith(t + os.sep)

    words_ = split_command(proc.get("cmd") or "")
    if under(proc.get("exe") or "") or (words_ and under(words_[0])):
        return True
    program = os.path.basename(proc.get("exe") or (words_[0] if words_ else ""))
    if INTERPRETER.match(program):
        for word in words_[1:]:
            if word in ("-c", "-m"):
                return False                             # code or a module by name: no file of its own
            if not word.startswith("-"):
                return under(word)
    return False


def lock_holder(bot_dir: Path) -> int | None:
    """None when nothing holds this bot's lock; else the pid its lock file names (0 when it names none). A probe:
    nothing is written."""
    path = Path(bot_dir) / LOCK_NAME
    if not regular(path):
        return None
    probe = FileLock(path, LOCK_AT)
    try:
        if probe.take(wait_s=0.3):
            probe.release()
            return None
    except OSError:
        return 0
    try:
        with open(lp(path), "rb") as fh:
            pid = json.loads(fh.read(4096).decode("utf-8", "replace").strip() or "{}").get("pid")
        return pid if type(pid) is int else 0
    except (OSError, ValueError, AttributeError):
        return 0


def describe(proc: dict | None, pid: int) -> str:
    """A process in plain words: its id and its program. Its command line is never shown (it could hold a key)."""
    prog = (proc or {}).get("exe") or ((proc or {}).get("cmd") or "").split(" ")[0].strip('"') or "a program"
    return f"process {pid} ({prog})"


#: puffpai commands that are a Core of their own; any other puffpai program (the chat Start BuildBot.cmd opens, the
#: window) is a client, closed once its Core has stopped.
CORE_COMMANDS = ("serve", "setup")


def puffpai_command(proc: dict) -> str | None:
    """The puffpai command a process runs ("start", "chat", "serve", "" for none), or None when it is not puffpai."""
    words_ = split_command(proc.get("cmd") or "")
    for i, word in enumerate(words_):
        base = os.path.basename(word).lower()
        if base in ("puffpai", "puffpai.exe") or "puffpai_core" in word:
            return next((w for w in words_[i + 1:] if not w.startswith("-")), "")
    if os.path.basename(proc.get("exe") or "").lower() in ("puffpai", "puffpai.exe"):
        return next((w for w in words_[1:] if not w.startswith("-")), "")
    return None


def is_client(proc: dict) -> bool:
    command = puffpai_command(proc)
    return command is not None and command not in CORE_COMMANDS


def running_here(target: Path, bots: list[dict], before_stop: bool) -> tuple[list[str], list[dict]]:
    """(why to stop, BuildBot clients to close). Before the known bots stop, their Cores with the launcher and .venv
    programs above them, and what they started, are theirs; a Core of a bot the updater does not know (it holds a bot
    lock) or any other program from here is a reason to stop; BuildBot's own clients (chat, window) are closed after
    the stop. After the stop, everything from here but this updater and its parents is a reason to stop."""
    procs = processes()
    if procs is None:
        raise Stop("The updater could not list the programs running on this computer, so it can't tell that nothing "
                   "runs from this BuildBot folder. Nothing was changed.")
    by = {p["pid"]: p for p in procs if isinstance(p.get("pid"), int)}
    mine, pid = set(), os.getpid()
    while pid in by and pid not in mine:
        mine.add(pid)
        pid = by[pid].get("ppid")
    mine.add(os.getpid())

    def chain(core: int) -> set[int]:
        """A Core and the programs from this folder above it (its .venv python, puffpai.exe)."""
        out, pid = {core}, by.get(core, {}).get("ppid")
        while pid in by and pid not in out and from_here(by[pid], target):
            out.add(pid)
            pid = by[pid].get("ppid")
        return out

    known: set[int] = set()
    if before_stop:
        for bot in bots:
            core = lock_holder(Path(bot["dir"]))
            if core:
                known |= chain(core)
    strangers: dict[int, str] = {}                      # Cores of bots the updater does not know, by pid
    roots = {data_root(dict(os.environ))} | {data_root(bot_env(b)) for b in bots}
    ours = {os.path.normcase(os.path.abspath(b["dir"])) for b in bots}
    for root in sorted(roots):
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if not d.is_dir() or os.path.normcase(os.path.abspath(d)) in ours:
                continue
            holder = lock_holder(d)
            if holder and holder in by and from_here(by[holder], target):
                for pid in chain(holder):
                    strangers[pid] = str(d)

    def accounted(p: dict) -> bool:
        if p["pid"] in mine:
            return True
        seen, q = set(), p
        while q is not None and q["pid"] not in seen and q["pid"] not in mine:
            if q["pid"] in known:
                return True
            seen.add(q["pid"])
            q = by.get(q.get("ppid"))
        return False

    found = [p for p in procs if from_here(p, target) and not accounted(p)]
    reasons, clients = [], []
    for p in found:
        if p["pid"] in strangers:
            reasons.append(f"{describe(p, p['pid'])} runs from this BuildBot folder for the bot folder "
                           f"{strangers[p['pid']]}, a bot the updater does not know how to stop")
        elif before_stop and is_client(p):
            clients.append(p)
        else:
            reasons.append(f"{describe(p, p['pid'])} runs from this BuildBot folder, and it is not a bot the updater "
                           "knows how to stop")
    return reasons, clients


def nothing_else_runs(target: Path, bots: list[dict], before_stop: bool) -> list[dict]:
    """Stop, changing nothing, when a program runs from this folder that the stop step can't account for (see
    running_here). Returns BuildBot's own clients to close after the stop."""
    reasons, clients = running_here(target, bots, before_stop)
    if reasons:
        raise Stop("These would keep running while their code is replaced, so nothing was changed: "
                   + "; ".join(reasons) + ". Close them (or stop that bot with its own Stop launcher), then run the "
                   "updater again.")
    return clients


def close_clients(target: Path, bots: list[dict]) -> None:
    """After the known bots stopped: BuildBot's own chat and window programs from this folder are closed (they talk only
    to a Core, which is gone), then the list is taken again and anything left stops the update."""
    _, clients = running_here(target, bots, before_stop=True)
    for p in clients:
        try:
            os.kill(p["pid"], 15)
            say(f"  Closed BuildBot's {puffpai_command(p) or 'chat'} program ({describe(p, p['pid'])}).")
        except OSError:
            pass
    if clients:
        time.sleep(1.5)
    nothing_else_runs(target, bots, before_stop=False)


# -- the backup of a bot's own files ---------------------------------------------------------------------------------
def bot_parts(bot_dir: Path, builtins: set[str]) -> dict:
    """What the new code may rewrite in a bot's folder, so what is backed up: everything but its cache, its books and
    downloads (data/knowledge), apps that did not come with BuildBot and their data (an update never touches them),
    the lock, and older backups. Databases (registry, consent, tokens, the knowledge index), settings, the vault,
    chats, logs, BuildBot's own apps (packages/<id> and data/<id>, which "puffpai update" rewrites) and what the
    Core keeps beside them (packages/.started, each app's start record, and packages/installs.json) are in it."""
    saved, top, seen = [], [], {"packages": [], "data": []}
    for e in sorted(os.listdir(lp(bot_dir))):
        top.append(e)
        if e in ("cache", BACKUPS, LOCK_NAME) or e.endswith(".tmp"):
            continue
        if e in ("packages", "data") and os.path.isdir(lp(bot_dir / e)) and not is_link(bot_dir / e):
            for child in sorted(os.listdir(lp(bot_dir / e))):
                seen[e].append(child)
                if child in (".staging", "knowledge"):
                    continue
                if PACKAGE_ID.match(child) and child not in builtins and os.path.isdir(lp(bot_dir / e / child)):
                    continue                         # an app that did not come with BuildBot; .started and the like stay in
                saved.append(f"{e}/{child}")
            continue
        saved.append(e)
    size = sum(size_of(bot_dir / rel) for rel in saved)
    return {"saved": saved, "top": top, "seen": seen, "size": size}


def builtin_ids(*trees: Path) -> set[str]:
    out: set[str] = set()
    for tree in trees:
        packages = Path(tree) / "packages"
        if packages.is_dir():
            out |= {p.name for p in packages.iterdir() if (p / "puffpai.json").is_file()}
    return out


# -- the record of one update ---------------------------------------------------------------------------------------
class Record:
    """``<target>/update-backups/<stamp>/record.json``: the whole plan, written before the first change, and how far it
    got, written after every step. Going back reads only this and the disk."""

    def __init__(self, folder: Path, data: dict) -> None:
        self.folder, self.data = Path(folder), data
        self.pending: dict = {}         # worked out before her Yes, written only once going back really starts
        self.helpers_before: dict = {}  # what the way-back helpers were before this run wrote them

    def save(self) -> None:
        tmp = self.folder / (RECORD + ".tmp")
        with open(lp(tmp), "w", encoding="utf-8") as fh:
            fh.write(json.dumps(self.data, indent=1))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(lp(tmp), lp(self.folder / RECORD))

    def status(self, status: str) -> None:
        self.data["status"] = status
        self.save()

    def moved(self, src: Path, dst: Path) -> None:
        """One rename of the swap. The plan already names it, so going back finds it from the disk alone."""
        move(src, dst)
        self.data["renames"] = self.data.get("renames", 0) + 1
        self.save()


def records(target: Path) -> list[Record]:
    """Every update's record here, newest first."""
    base = target / BACKUPS
    out: list[Record] = []
    if not base.is_dir():
        return out
    for folder in sorted((p for p in base.iterdir() if (p / RECORD).is_file()), key=lambda p: p.name, reverse=True):
        try:
            data = json.loads((folder / RECORD).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("status"), str):
            out.append(Record(folder, data))
    return out


def unfinished(target: Path) -> Record | None:
    return next((r for r in records(target) if r.data["status"] not in FINISHED), None)


def back_helper(target: Path) -> Path:
    return target / BACKUPS / GO_BACK


def back_hint(target: Path) -> str:
    """How to go back, in words that are true now: the helpers are written before the first change. A folder name
    with a % in it is changed by cmd before a .cmd can run, so then the PowerShell line is given."""
    helper = back_helper(target)
    if WINDOWS and "%" in str(target):
        return "in PowerShell: " + command_line(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                                 str(target / BACKUPS / "go-back.ps1")])
    return f'double-click "{helper.name}" in {helper.parent}' if WINDOWS else f"run {shlex.quote(str(helper))}"


def helper_files(target: Path) -> list[Path]:
    base = target / BACKUPS
    return [base / SELF_COPY, back_helper(target)] + ([base / "go-back.ps1"] if WINDOWS else [])


def write_back_helper(target: Path) -> dict:
    """A copy of this updater and a way to run it, kept in update-backups, which the swap never touches: the way back
    exists whatever state the code is in. The newest updater that ran here is the one kept. Returns what each of those
    files held before (None: it was not there), so a run that changes nothing can put them back."""
    before: dict = {}
    for f in helper_files(target):
        try:
            before[str(f)] = Path(lp(f)).read_bytes() if regular(f) else None
        except OSError:
            before[str(f)] = None
    base = target / BACKUPS
    me = Path(os.path.abspath(__file__))
    copy = base / SELF_COPY
    if os.path.normcase(str(me)) != os.path.normcase(os.path.abspath(copy)):
        tmp = base / (SELF_COPY + ".tmp")
        shutil.copyfile(lp(me), lp(tmp))
        os.replace(lp(tmp), lp(copy))
    if WINDOWS:
        text = ("@echo off\r\n"
                "rem Written by the BuildBot updater (D247). Double-click it to put back the BuildBot and the bot files from\r\n"
                "rem before the last update, or to finish putting back an update that stopped in the middle.\r\n"
                '"%~dp0..\\.venv\\Scripts\\python.exe" -I -B "%~dp0update_bot.py" --target "%~dp0.." --back --pause\r\n')
    else:
        text = ("#!/usr/bin/env bash\n"
                "# Written by the BuildBot updater (D247). Run it to put back the BuildBot and the bot files from before the\n"
                "# last update, or to finish putting back an update that stopped in the middle.\n"
                'HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
                'exec "$HERE/../.venv/bin/python" -I -B "$HERE/update_bot.py" --target "$HERE/.." --back "$@"\n')
    helper = back_helper(target)
    with open(lp(helper), "w", encoding="ascii", newline="") as fh:
        fh.write(text)
    if WINDOWS:                                          # for a folder whose name cmd would change (a % in it)
        with open(lp(base / "go-back.ps1"), "w", encoding="ascii", newline="") as fh:
            fh.write("# Written by the BuildBot updater (D247): the same as Go back.cmd, for PowerShell.\r\n"
                     "$here = Split-Path -Parent $MyInvocation.MyCommand.Path\r\n"
                     "& (Join-Path $here '..\\.venv\\Scripts\\python.exe') -I -B (Join-Path $here 'update_bot.py') "
                     "--target (Join-Path $here '..') --back --pause\r\n"
                     "exit $LASTEXITCODE\r\n")
    if not WINDOWS:
        os.chmod(helper, 0o755)
    return before


def put_helpers_back(before: dict) -> None:
    """The way-back helpers as they were before this run (a file this run made goes again)."""
    for name, data in before.items():
        try:
            if data is None:
                _drop(Path(name))
            else:
                tmp = Path(name + ".tmp")
                with open(lp(tmp), "wb") as fh:
                    fh.write(data)
                os.replace(lp(tmp), lp(name))
        except OSError:
            pass


# -- git: read only ---------------------------------------------------------------------------------------------------
# The updater never writes inside .git. In a clone, git is only where the new build comes from: the commit update.sh
# (update.ps1) fetched is read out with read-only commands (rev-parse, show, ls-tree, archive, merge-base), then it is
# the same swap as a zip. At the end it prints the lines she can type to make git show the build the files are; until
# then git shows what it showed before. Her commits, branches, HEAD and index are never touched.
READ_ONLY_GIT = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}


def _git(target: Path, args: tuple[str, ...]) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "--no-optional-locks", "-C", str(target), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=READ_ONLY_GIT)


def git(target: Path, *args: str, check: bool = True) -> str:
    got = _git(target, args)
    if check and got.returncode != 0:
        raise Stop(f"git {args[0]} did not work: {(got.stderr or got.stdout).strip()[:800]}")
    return got.stdout


def git_show(target: Path, commit: str, path: str) -> str | None:
    got = subprocess.run(["git", "--no-optional-locks", "-C", str(target), "show", f"{commit}:{path}"],
                         capture_output=True, env=READ_ONLY_GIT)
    return got.stdout.decode("utf-8", errors="replace") if got.returncode == 0 else None


def plain_url(url: str) -> str:
    """An address with any user name or token taken out: never printed."""
    return re.sub(r"(?<=://)[^/@\s]*@", "", url.strip())


def git_lines(target: Path, *args: str) -> list[str]:
    """A git listing run with -z, so names with spaces or other letters come through as they are."""
    got = subprocess.run(["git", "--no-optional-locks", "-C", str(target), *args], capture_output=True,
                         env=READ_ONLY_GIT)
    if got.returncode != 0:
        raise Stop(f"git {args[0]} did not work: {got.stderr.decode('utf-8', 'replace').strip()[:800]}")
    return [x for x in got.stdout.decode("utf-8", "replace").split("\0") if x]


def ref_tip(target: Path, ref: str) -> str:
    return git(target, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip() if ref else ""


def head_state(target: Path) -> tuple[str, str]:
    """(the ref HEAD names, "" when detached; the commit HEAD is)."""
    return (git(target, "symbolic-ref", "--quiet", "HEAD", check=False).strip(),
            git(target, "rev-parse", "--verify", "--quiet", "HEAD", check=False).strip())


def is_ancestor(target: Path, older: str, newer: str) -> bool:
    return _git(target, ("merge-base", "--is-ancestor", older, newer)).returncode == 0


def free_branch(target: Path, name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name.replace(UNMARKED["name"], "test16")).strip("-.") or "buildbot"
    got, n = name, 2
    while ref_tip(target, f"refs/heads/{got}"):
        got, n = f"{name}-{n}", n + 1
    return got


def lines_to_type(target: Path, commit: str, branch: str, build: dict) -> tuple[list[str], str]:
    """The lines that make git show *commit* (the build the files are) on *branch*, changing no file in the folder,
    and (the second value) the name of a branch the first line makes to keep where git is now, or "".
    They never leave a commit without a branch: when HEAD is on no branch, the first line puts a new branch there;
    a branch of hers is only ever moved forward (her commits stay on it), and one that holds commits the build does
    not have is left as it is while a new branch name is used. Empty: git shows that commit already."""
    t = str(target)
    sym, cur = head_state(target)
    keep, kept = [], ""
    if not sym and cur and cur != commit:            # on no branch: keep where she is first, under a new name
        kept = free_branch(target, f"my-work-{cur[:12]}")
        keep = [f'git -C "{t}" branch {kept} {cur}']
    if not branch:                                   # HEAD was not on a branch when the update started
        if not sym and cur == commit:
            return [], ""
        return keep + [f'git -C "{t}" update-ref --no-deref HEAD {commit}', f'git -C "{t}" reset -q'], kept
    name, tip = branch, ref_tip(target, f"refs/heads/{branch}")
    if tip and tip != commit and not is_ancestor(target, tip, commit):
        name, tip = free_branch(target, f"buildbot-{build['name']}"), ""
    if sym == f"refs/heads/{name}" and cur == commit:
        return [], ""
    lines = []
    if not tip:
        lines.append(f'git -C "{t}" branch {name} {commit}')
    elif tip != commit:
        lines.append(f'git -C "{t}" update-ref refs/heads/{name} {commit} {tip}')
    if sym != f"refs/heads/{name}":
        lines.append(f'git -C "{t}" symbolic-ref HEAD refs/heads/{name}')
    return keep + lines + [f'git -C "{t}" reset -q'], kept


def say_git_lines(target: Path, rec: "Record", forward: bool) -> None:
    """For a clone, at the end of an update or a going back: git was not changed; the lines she can type, or none."""
    g = rec.data.get("git")
    if not g or not (target / ".git").exists():
        return
    build = rec.data["to"] if forward else rec.data["from"]
    try:
        commit, branch = (g["commit"], g["branch"]) if forward else (g["head"], g.get("branch_before") or "")
        lines, kept = lines_to_type(target, commit, branch, build) if COMMIT.match(commit or "") else (None, "")
        sym, cur = head_state(target)
    except (Stop, OSError, KeyError, TypeError):
        lines, kept, sym, cur = None, "", "", ""
    shown = f"{sym.replace('refs/heads/', '', 1) or 'commit'} {cur[:12]}".strip()
    if lines is None:
        say("  git: git was left exactly as it was, and nothing is wrong with that: your bot works, and your commits and "
            "branches are as they were. The updater prints no lines to type here, because it can't tell from git which "
            "commit to show (for example the branch git was on when the update started is gone).")
    elif not lines:
        say(f"  git: the updater did not change git. git shows {shown}, which is {words(build)}, the same as the files.")
    else:
        say(f"  git: the updater did not change git, so your commits and branches are as they were. git still shows "
            f"{shown} (and lists BuildBot's files as changed) until you type these lines in a terminal. They change no "
            "file in the folder, only what git shows, and they leave no commit of yours without a branch:")
        if kept:
            say(f"  (git is on no branch now, at commit {cur[:12]}. The first line keeps that commit on a new branch, "
                f"{kept}, before anything else.)")
        for line in lines:
            say(f"    {line}")
        say("  Or leave git as it is: your bot works either way.")


# -- her own files: one rule, both ways -----------------------------------------------------------------------------
# A file or folder of hers at a path the build being put in place does not own stays where it is: it moves along
# with the swap and back. One at a path that build owns is a collision: nothing is changed, and it is named.
LISTS = "scripts/build-files"


def dirs_of(files) -> set[str]:
    out = set()
    for f in files:
        parts = f.split("/")
        for i in range(1, len(parts)):
            out.add("/".join(parts[:i]))
    return out


def owner_walk(target: Path, tops: list[str], have: dict, owns: set[str]) -> dict:
    """Her items in *tops* of *target*, against the build in place (*have*: path -> digest or None) and the build coming
    (*owns*). Returns {mine, collide, edited, edited_kept, pyc}: her files and folders (a folder none of whose paths a
    build has goes as one), those at a path the coming build owns, build files she changed at a path the coming build
    owns (a collision too) or does not own (they would go with the old code), and bare .pyc files."""
    known = set(have) | owns
    known_dirs = dirs_of(known)
    out = {"mine": [], "collide": [], "edited": [], "edited_kept": [], "pyc": []}

    def walk(rel: str) -> None:
        path = target / rel
        if under_any(rel, [LISTS]) and is_build_list(path):
            return                                   # a build's own list is BuildBot's; anything else there is hers
        if rel in have:
            if is_link(path) or os.path.isdir(lp(path)):
                out["collide" if rel in owns else "mine"].append(rel)
            elif have[rel] is not None and rel != MARKER and digest(path) not in have[rel]:
                out["edited" if rel in owns else "edited_kept"].append(rel)
            return
        if rel in known_dirs and os.path.isdir(lp(path)) and not is_link(path):
            for name in sorted(os.listdir(lp(path))):
                walk(f"{rel}/{name}")
            return
        if junk(rel):
            return
        if bare_pyc(rel):
            out["pyc"].append(rel)
            return
        out["collide" if (rel in owns or rel in dirs_of(owns)) else "mine"].append(rel)

    for top in tops:
        if exists(target / top):
            walk(top)
    return out


def is_build_list(path: Path) -> bool:
    """A file in scripts/build-files that is a build's file list, as cut_build.py writes it: <name>.json holding that
    name and its files. Anything else in that folder (hers) follows the one rule."""
    if path.suffix != ".json" or not regular(path) or os.lstat(lp(path)).st_size > (64 << 20):
        return False
    try:
        data = json.loads(Path(lp(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("name") == path.stem and isinstance(data.get("files"), dict)


def lists_in(place) -> list[str]:
    """The texts of the shipped build lists in a folder, a zip (zip, root) or a git commit (target, commit)."""
    out = []
    try:
        if isinstance(place, Path):
            for f in sorted((place / LISTS).glob("*.json")) if (place / LISTS).is_dir() else []:
                out.append(f.read_text(encoding="utf-8"))
        elif place[0] == "zip":
            _, zpath, root = place
            with zipfile.ZipFile(lp(zpath)) as zf:
                names = [i.filename for i in zf.infolist() if i.filename.startswith(f"{root}{LISTS}/")
                         and i.filename.endswith(".json")]
            out += [t for t in (zip_read(zpath, n) for n in names) if t]
        else:
            _, target, commit = place
            for rel in git_lines(target, "ls-tree", "-r", "--name-only", "-z", commit, "--", LISTS):
                text = git_show(target, commit, rel)
                if text:
                    out.append(text)
    except (OSError, ValueError, zipfile.BadZipFile, Stop):
        pass
    return out


def build_lists(places: list) -> dict[str, dict]:
    """Every shipped build list found in *places*, by build name: {name: {path: (digest, ...)}}."""
    got: dict[str, dict] = {}
    for place in places:
        for text in lists_in(place):
            try:
                data = json.loads(text)
            except ValueError:
                continue
            if not isinstance(data, dict) or not isinstance(data.get("files"), dict) or not BUILD_NAME.match(
                    str(data.get("name", ""))):
                continue
            files = got.setdefault(data["name"], {})
            for rel, d in data["files"].items():
                ds = d if isinstance(d, list) else [d]
                files[rel] = tuple(sorted(set(files.get(rel, ())) | {x for x in ds if isinstance(x, str)}))
    return got


def build_list(name: str, places: list) -> dict | None:
    """Build *name*'s list from *places*, or None."""
    return build_lists(places).get(name) or None


def build_owns(files) -> set[str]:
    """A build owns its files and its own lists folder."""
    return set(files)


# -- the plan -------------------------------------------------------------------------------------------------------
class Plan:
    pass


def ask_yes(question: str) -> bool:
    """One question with no default: only yes or no counts. No answer to read (no terminal) is a No."""
    while True:
        try:
            answer = input(question + " Type yes or no: ").strip().lower()
        except EOFError:
            return False
        if answer in ("yes", "y"):
            return True
        if answer in ("no", "n"):
            return False
        say("  Please type yes or no.")


def start_line(target: Path, bots: list[dict]) -> str:
    first = Path(bots[0]["launchers"] or target) if bots else target
    return (f'double-click "Start BuildBot.cmd" in {first}' if WINDOWS else f"run {shlex.quote(str(first / 'start-buildbot.sh'))}")


def fingerprint(target: Path) -> list:
    """What decides the plan, read again after her Yes: if it changed, the plan she saw is not what would happen."""
    try:
        marker = marker_text(target)
    except ValueError:
        marker = "unreadable"
    return [marker, [(r.folder.name, r.data.get("status")) for r in records(target)]]


def looks_like_bot_folder(target: Path) -> bool:
    return venv_python(target).is_file() and (is_build_tree(target) or (target / BACKUPS).is_dir())


def make_plan(args: argparse.Namespace, target: Path) -> Plan:
    p = Plan()
    p.target = target
    p.stamp = time.strftime("%Y%m%d-%H%M%S")
    n = 2
    while exists(p.target / BACKUPS / p.stamp):            # two updates in one second never share a backup
        p.stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{n}"
        n += 1
    if not is_build_tree(p.target):
        raise Stop(f"{p.target} is not a BuildBot folder (no BuildBot pyproject.toml and core folder there). Give the "
                   "folder you installed BuildBot in: the one with Start BuildBot.cmd or start-buildbot.sh in it.")
    if not venv_python(p.target).is_file():
        raise Stop(f"{p.target} has no .venv, so BuildBot was not installed there with its installer. Nothing was changed.")
    p.old = tree_marker(p.target)
    if p.old is None:
        raise Stop(f"This BuildBot folder's {MARKER} is there but can't be read, so the updater can't tell which build "
                   "it has, and it never risks going to an older one. Nothing was changed.")
    p.git = bool(args.git_branch)
    p.source_zip = None
    p.sha = ""
    if p.git:
        plan_git(p, args)
    else:
        plan_source(p, args)
    why = compare(p.old, p.new) or getattr(p, "no_list", None)
    if why:
        raise Stop(why)
    plan_owner_files(p)
    p.bots = find_bots(p.target, args.bot or [])
    if not p.bots:
        raise Stop("No bot uses this BuildBot folder (no Start BuildBot.cmd or start-buildbot.sh here or in bots). "
                   "Name yours with --bot <name>. Nothing was changed.")
    for bot in p.bots:
        if not Path(bot["dir"]).is_dir():
            raise Stop(f"The bot {bot['name']} that a launcher in {bot['launchers'] or p.target} starts has no folder "
                       f"at {bot['dir']}. Nothing was changed. If that bot is gone, remove its launchers, then run the "
                       "updater again.")
    p.builtins = builtin_ids(p.target) | p.new_builtins
    for bot in p.bots:
        bot.update(bot_parts(Path(bot["dir"]), p.builtins))
        bot["backup"] = str(Path(bot["dir"]) / BACKUPS / p.stamp)
        if exists(bot["backup"]):
            raise Stop(f"{bot['backup']} is there already. Wait a second and run the updater again. Nothing was changed.")
    p.need_pip = pyproject_parts(p.new_pyproject) != pyproject_parts(p.old_pyproject) \
        or not editable_points_here(p.target)
    installer = "install.ps1" if WINDOWS else "install.sh"
    p.launchers_same = _norm(p.new_installer) == _norm(_read(p.target / installer))
    p.backup = p.target / BACKUPS / p.stamp
    room(p)
    p.clients = nothing_else_runs(p.target, p.bots, before_stop=True)
    return p


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _norm(text: str | None) -> str | None:
    return None if text is None else text.replace("\r\n", "\n")


def plan_source(p: Plan, args: argparse.Namespace) -> None:
    if not args.source:
        raise Stop("Name the new build: the folder you unpacked it in, or its .zip.")
    src = Path(os.path.abspath(args.source))
    if src.is_file() and zipfile.is_zipfile(lp(src)):
        p.source_zip = src
        p.sha = sha256_of(src)
        try:
            root, problems, infos = zip_plan(src)
        except (zipfile.BadZipFile, OSError) as exc:
            raise Stop(f"That zip can't be read ({exc}), so nothing was changed.") from None
        if problems:
            shown = "; ".join(problems[:5]) + (f"; and {len(problems) - 5} more" if len(problems) > 5 else "")
            raise Stop(f"That zip can't be used, so nothing was changed: {shown}.")
        p.zip_root, p.zip_infos = root, infos
        text = zip_read(src, root + MARKER)
        there = root + MARKER in {i.filename.replace("\\", "/") for i in infos}
        new = marker_from(text) if (text is not None or not there) else None      # there but unreadable: refused
        p.new_pyproject = zip_read(src, root + "pyproject.toml")
        p.new_installer = zip_read(src, root + ("install.ps1" if WINDOWS else "install.sh"))
        p.new_files = {rel for rel in (i.filename.replace("\\", "/")[len(root):] for i in infos
                                       if not i.is_dir() and i.filename.replace("\\", "/").startswith(root))
                       if rel and not not_build(rel.split("/", 1)[0]) and not junk(rel)}
        if not (root + "core/puffpai_core/cli.py") in {i.filename.replace("\\", "/") for i in infos}:
            raise Stop("That zip does not hold a BuildBot build (no core/puffpai_core). Nothing was changed.")
        p.new_size = sum(i.file_size for i in infos)
        p.list_places = [("zip", src, root)]
    elif src.is_dir():
        if os.path.normcase(str(src)) == os.path.normcase(str(p.target)):
            raise Stop("The new build and the folder to update are the same folder. Give the folder you unpacked the "
                       "new build in, or its .zip, and the BuildBot folder you have now. Nothing was changed.")
        for a, b in ((src, p.target), (p.target, src)):
            if os.path.normcase(str(b)).startswith(os.path.normcase(str(a)).rstrip("\\/") + os.sep):
                raise Stop(f"{b} is inside {a}. Unpack the new build somewhere else, then run it again. Nothing was "
                           "changed.")
        if not is_build_tree(src):
            raise Stop(f"{src} does not hold a BuildBot build (no BuildBot pyproject.toml and core folder). Nothing was "
                       "changed.")
        new = tree_marker(src)
        p.new_pyproject = _read(src / "pyproject.toml")
        p.new_installer = _read(src / ("install.ps1" if WINDOWS else "install.sh"))
        p.new_files = set()
        p.new_size = 0
        for name in os.listdir(lp(src)):
            if not_build(name):
                continue
            for rel, n, _ in files_under(src / name):
                full = f"{name}/{rel}" if rel else name
                if not junk(full) and not full.endswith("/"):
                    p.new_files.add(full)
                    p.new_size += n
        p.list_places = [src]
    else:
        raise Stop(f"{src} is not a folder or a .zip file that can be read. Nothing was changed.")
    if new is None:
        raise Stop("The new build's BUILD.json can't be read, so the updater can't tell which build it is. Nothing "
                   "was changed.")
    p.source = src
    p.new = new
    p.new_top = sorted({f.split("/", 1)[0] for f in p.new_files})
    p.new_builtins = {f.split("/")[1] for f in p.new_files if f.startswith("packages/") and f.count("/") == 2
                      and f.endswith("/puffpai.json")}
    p.old_pyproject = _read(p.target / "pyproject.toml")
    plan_old_have(p)


def plan_old_have(p: Plan) -> None:
    """B: which files in the folder are BuildBot's, judged by the shipped file lists only, never by git: the old build's
    list (in this folder, else in the new build), and every earlier build's too, since an update with a smaller zip
    leaves the files it does not have where they were. The same for the zip way and the git way."""
    lists = build_lists([p.target] + p.list_places)
    name = "test16" if p.old["name"] == UNMARKED["name"] else p.old["name"]
    p.no_list = None if name in lists else (
        f"This folder is {words(p.old)}, and neither it nor the new build has a list of that build's files, so the "
        "updater can't tell your own files from BuildBot's. Nothing was changed.")
    have: dict[str, tuple] = {}
    for files in lists.values():
        for rel, ds in files.items():
            have[rel] = tuple(sorted(set(have.get(rel, ())) | set(ds)))
    # A path is BuildBot's when the old build's own list has it, or when the file there is byte for byte one an earlier
    # build shipped (left by a smaller zip). A file at a path only another build had, with bytes no build shipped, is hers.
    own = lists.get(name, {})
    p.old_have = {}
    for rel, ds in have.items():
        path = p.target / rel
        if rel in own:
            p.old_have[rel] = ds
        elif exists(path) and regular(path):
            try:
                if digest(path) in ds:
                    p.old_have[rel] = ds
            except OSError:
                pass


def plan_git(p: Plan, args: argparse.Namespace) -> None:
    branch, commit = args.git_branch, args.git_commit or ""
    if not BRANCH.match(branch) or ".." in branch or branch.endswith((".lock", "/")):
        raise Stop(f"'{branch}' can't be a branch name. Nothing was changed.")
    if not COMMIT.match(commit):
        raise Stop("The updater was not given the commit the branch points to. Run update.sh (or update.ps1) with "
                   "--branch, not this file. Nothing was changed.")
    top = git(p.target, "rev-parse", "--show-toplevel").strip()
    if os.path.normcase(os.path.realpath(top)) != os.path.normcase(os.path.realpath(p.target)):
        raise Stop(f"{p.target} is not the top of a git clone. Nothing was changed.")
    if ref_tip(p.target, f"refs/remotes/origin/{branch}") != commit:
        raise Stop(f"origin/{branch} is not the commit the updater was given. Run it again. Nothing was changed.")
    # Only for the lines she can type at the end: where git is now. Nothing here decides which files are hers.
    sym, p.head = head_state(p.target)
    p.branch_before = sym.replace("refs/heads/", "", 1) if sym.startswith("refs/heads/") else ""
    p.branch = branch
    p.commit = commit
    p.origin = plain_url(git(p.target, "remote", "get-url", "origin", check=False))
    text = git_show(p.target, commit, MARKER)
    new = marker_from(text) if text is not None else None
    if new is None:
        raise Stop("The new build's BUILD.json is missing or can't be read, so the updater can't tell which build it "
                   "is. Nothing was changed.")
    p.new = new
    p.new_pyproject = git_show(p.target, commit, "pyproject.toml")
    p.new_installer = git_show(p.target, commit, "install.ps1" if WINDOWS else "install.sh")
    p.old_pyproject = _read(p.target / "pyproject.toml")
    p.new_files, p.new_size = set(), 0
    for line in git_lines(p.target, "ls-tree", "-r", "-l", "-z", commit):
        meta, _, rel = line.partition("\t")
        if rel and not not_build(rel.split("/", 1)[0]) and not junk(rel):
            p.new_files.add(rel)
            size = meta.split()[-1]
            p.new_size += int(size) if size.isdigit() else 0
    p.new_top = sorted({f.split("/", 1)[0] for f in p.new_files})
    p.new_builtins = {f.split("/")[1] for f in p.new_files if f.startswith("packages/") and f.count("/") == 2
                      and f.endswith("/puffpai.json")}
    p.list_places = [("git", p.target, commit)]
    plan_old_have(p)


def plan_owner_files(p: Plan) -> None:
    """E and F: her own items stay where they are; a collision with the new build, a changed BuildBot file the new build
    replaces, or a bare .pyc stops it before any change. Top-level folders of the old build that the new build does not
    have move with the old code into the backup."""
    old_top = sorted({f.split("/", 1)[0] for f in p.old_have})
    tops = sorted(set(p.new_top) | {t for t in old_top if exists(p.target / t)})
    got = owner_walk(p.target, tops, p.old_have, build_owns(p.new_files))
    edited, kept_edits = sorted(got["edited"]), sorted(got["edited_kept"])
    problems = []
    if got["collide"]:
        problems.append("these of yours are at paths the new build has files of its own: " + ", ".join(got["collide"][:20]))
    if edited:
        problems.append("you changed these BuildBot files, and the new build has its own: " + ", ".join(edited[:20]))
    if kept_edits:
        problems.append("you changed these BuildBot files, which the new build no longer has: " + ", ".join(kept_edits[:20]))
    if got["pyc"]:
        problems.append("these compiled Python files sit outside __pycache__, where Python would run them: "
                        + ", ".join(got["pyc"][:20]))
    if problems:
        raise Stop("Nothing was changed, because " + "; and ".join(problems) + ". Move them out of the BuildBot folder (or "
                   "undo your changes), then run the updater again.")
    p.carry = got["mine"]
    carried_tops = {c.split("/", 1)[0] for c in p.carry}
    p.stale_top = sorted(t for t in old_top if t not in p.new_top and exists(p.target / t) and not not_build(t))
    p.swap_tops = sorted(set(p.new_top) | (carried_tops & set(p.stale_top)))
    p.stale_only = [t for t in p.stale_top if t not in p.swap_tops]


def room(p: Plan) -> None:
    """Enough free space for the staged build and every bot's backup, with room to spare."""
    need: dict[int, list] = {}                              # by disk: [a folder on it, bytes]
    for path, n in [(p.target, p.new_size)] + [(Path(b["dir"]), b["size"]) for b in p.bots]:
        got = need.setdefault(os.stat(path).st_dev, [path, 0])
        got[1] += n
    for probe, n in need.values():
        free = shutil.disk_usage(probe).free
        if free < n + (500 << 20):
            raise Stop(f"There is not enough free space at {probe}: the update needs about {mb(n + (500 << 20))} and "
                       f"{mb(free)} is free. Nothing was changed.")


def show_plan(p: Plan, args: argparse.Namespace) -> None:
    say("")
    say("BuildBot update")
    say(f"This updates the BuildBot in {p.target}, in place. Your bots keep their vault and PIN, apps, linked folders, "
        "Yes cards, program keys, settings and chats. Nothing leaves your computer without your consent.")
    if args.dry_run:
        say("(Practice run: it shows each step and changes nothing.)")
    say("")
    say(f"Your BuildBot now: {words(p.old)}")
    if p.git:
        say(f"The new build:     {words(p.new)}, branch {p.branch} at commit {p.commit[:12]} from origin "
            f"({p.origin or 'its address is not set'})")
    else:
        say(f"The new build:     {words(p.new)}, from {p.source}")
        if p.source_zip:
            say(f"  SHA-256 of that zip: {p.sha}")
            if not getattr(args, "latest", False):
                say("  Compare it with the one you were given. If they differ, answer no.")
    say("Bots that use this folder: " + ", ".join(f"{b['name']} ({b['dir']})" for b in p.bots))
    say("")
    say("What happens, in this order:")
    say(f"  0. Write the plan, a copy of this updater and {GO_BACK} into {p.target / BACKUPS}, before anything else. If "
        "the update stops in the middle (even a crash or a power cut), the next run of the updater, from any copy, or "
        f"{GO_BACK}, first puts the folder back to {words(p.old)}.")
    say("  1. Stop BuildBot (" + ", ".join(b["name"] for b in p.bots) + ") with its own stop command and check that it has "
        "really stopped (its lock is free and nothing answers on its port).")
    if p.clients:
        say("     Then these BuildBot programs from this folder are closed (they only talk to BuildBot, which is then "
            "stopped): " + "; ".join(f"{describe(c, c['pid'])}, its {puffpai_command(c) or 'chat'}" for c in p.clients) + ".")
    say("     If anything else still runs from this folder then, nothing is changed.")
    total = sum(b["size"] for b in p.bots)
    say(f"  2. Back up the files of your bot that the new build may change: its databases, settings, vault, chats, "
        f"logs and BuildBot's own apps. About {mb(total)}, to:")
    for b in p.bots:
        say(f"       {b['backup']}")
    say("     Your books, downloads and models, your linked folders, and apps that did not come with BuildBot are not "
        "copied (an update does not change them). The backup is a plain copy: nothing in it is opened or read.")
    source = (f"git writes commit {p.commit[:12]} out as a zip into the backup folder; it is checked like any zip and put"
              if p.git else "put the new code")
    say(f"  3. {source[0].upper() + source[1:]} beside the old code ({mb(p.new_size)}), then the two are swapped. The old "
        f"code moves to {p.backup / 'code'}. Kept as they are: .venv, your launchers, bots, and anything else that is "
        "not in a BuildBot folder.")
    if p.carry:
        lead = ("This one of yours inside BuildBot folders stays where it is (it moves" if len(p.carry) == 1 else
                f"These {len(p.carry)} of yours inside BuildBot folders stay where they are (they move")
        say(f"     {lead} with the swap, and back again if you go back): " + ", ".join(p.carry[:20]) + (" ..." if len(p.carry) > 20 else ""))
    if p.stale_top:
        say("     The old build has these folders, the new one does not: " + ", ".join(p.stale_top) + ". They move with "
            "the old code into the backup (your own files in them stay where they are), and come back if you go back.")
    if p.git:
        say("     git is not changed: the new commit is only read from it. Your commits, branches and what git shows stay "
            "as they are; at the end you get the lines to type if you want git to show the new build.")
    if p.need_pip:
        say("  4. Python parts: the new build needs different ones, so pip downloads them from the Python package "
            "library (pypi.org) into .venv.")
    else:
        say("  4. Python parts: the new build needs the same ones as the old, so nothing is downloaded.")
    say("  5. Bring BuildBot's own apps in each bot up to the new code (puffpai update). An app whose settings change "
        "shows its card here and waits for your Yes.")
    if p.launchers_same:
        say("  6. Launchers: the new installer writes them the same way, so they stay as they are.")
    else:
        say("  6. Launchers: the new installer is different. Your launchers are kept as they are; they still start "
            "your bot.")
    say("  7. Say where the backup is. " + ("BuildBot is started after." if args.start else
                                            "BuildBot is not started (it says how)."))
    say(f"If anything fails in steps 3 to 5, the folder goes back to {words(p.old)} by itself, and it says so.")
    say("")


def start_record(p: Plan) -> Record:
    """The first change: the backup folder (made new, never reused), the whole plan in its record, and the way back."""
    os.makedirs(lp(p.target / BACKUPS), exist_ok=True)
    try:
        os.mkdir(lp(p.backup))
    except FileExistsError:
        raise Stop(f"{p.backup} is there already, so nothing was changed. Run the updater again.") from None
    data = {"status": "planned", "from": {k: p.old[k] for k in ("name", "number")},
            "to": {k: p.new[k] for k in ("name", "number")},
            "mode": "git" if p.git else ("zip" if p.source_zip else "folder"), "pip": False, "bots_touched": False,
            "staging": str(p.target / f"{STAGING}{p.stamp}"), "swap": None, "stale": list(p.stale_only),
            "carry": list(p.carry), "out": [],
            "bots": [{**{k: b[k] for k in ("name", "home", "launchers", "dir", "backup", "saved", "top", "seen")},
                      "backed_up": False, "restored": False} for b in p.bots]}
    if p.git:
        data["git"] = {"head": p.head, "branch_before": p.branch_before, "branch": p.branch, "commit": p.commit}
    rec = Record(p.backup, data)
    rec.save()
    rec.helpers_before = write_back_helper(p.target)
    return rec


def update(args: argparse.Namespace, target: Path) -> int:
    seen = fingerprint(target)
    p = make_plan(args, target)
    show_plan(p, args)
    if args.dry_run:
        say("Practice run done. Nothing was changed.")
        return 0
    if not ask_yes(f"Update {p.target} to {p.new['name']}?"):
        say("Nothing was changed.")
        return 1
    if fingerprint(p.target) != seen:
        raise Stop("This folder changed while the question waited (another update, a git command or a new build "
                   "marker), so the plan you saw is not what would happen. Nothing was changed. Run the updater again.")
    nothing_else_runs(p.target, p.bots, before_stop=True)
    rec = start_record(p)
    say("")
    say(f"If this stops in the middle, the way back is ready: {back_hint(p.target)} (or run the updater again).")
    point("update", "plan written")
    say("")
    say("Step 1 of 7: stopping BuildBot.")
    locks: list[BotLock] = []
    try:
        for bot in p.bots:
            locks.append(stop_bot(p.target, bot))
            point("update", f"{bot['name']} stopped")
        close_clients(p.target, p.bots)
        can_rename(p.target, forward_paths(p), "update")      # C: a folder in use is found before anything moves
        rec.status("backing-up")
        say("")
        say("Step 2 of 7: backing up your bot's files.")
        for bot, kept in zip(p.bots, rec.data["bots"]):
            try:
                kept["made_parent"] = not exists(Path(bot["backup"]).parent)
                rec.save()
                os.makedirs(lp(Path(bot["backup"]).parent), exist_ok=True)
                os.mkdir(lp(bot["backup"]))                    # made new: an older backup is never written over
            except FileExistsError:
                raise Stop(f"{bot['backup']} is there already, so nothing was changed.") from None
            try:
                for rel in bot["saved"]:
                    copy_tree(Path(bot["dir"]) / rel, Path(bot["backup"]) / "files" / rel)
            except (OSError, Stop) as exc:
                why = str(exc) if isinstance(exc, Stop) else (exc.strerror or str(exc))
                raise Stop(f"The backup of {bot['name']} did not work ({why}), so nothing was changed.") from None
            kept["backed_up"] = True
            rec.save()
            say(f"  {bot['name']}: {mb(bot['size'])} in {bot['backup']}")
            point("update", f"{bot['name']} backed up")
    except BaseException:                            # nothing was changed: no half backup is left behind
        for lock in locks:
            lock.release()
        cancel(rec)
        raise
    try:
        swap(p, rec)
        say("")
        say("Step 4 of 7: Python parts.")
        if p.need_pip:
            say("  pip downloads what the new build needs. This takes a minute or two.")
            rec.data["pip"] = True
            rec.status("installing")
            code = pip_install(p.target)
            if code != 0:
                raise RuntimeError(f"pip did not work (code {code}); the lines above say why")
        else:
            say("  The same as before, so nothing was downloaded.")
        fail_at("pip")
        point("update", "python parts")
        for lock in locks:
            lock.release()
        locks = []
        say("")
        say("Step 5 of 7: BuildBot's own apps in each bot (puffpai update).")
        rec.data["bots_touched"] = True                # from here a bot's own files may change
        rec.status("updating-bots")
        point("update", "bots may change")
        for bot in p.bots:
            code, out = run_puffpai(p.target, bot, ["where"], capture=True)
            if code != 0 or f"build:       {p.new['name']} (" not in out:
                raise RuntimeError(f"the new code did not start for {bot['name']} ({out.strip()[:600] or code})")
            say(f"  {bot['name']}:")
            code, _ = run_puffpai(p.target, bot, ["update"], capture=False)
            fail_at("update")
            if code != 0:
                raise RuntimeError(f"puffpai update for {bot['name']} did not finish (code {code}); the lines above say why")
            point("update", f"{bot['name']} updated")
        checked = check_tree(p.target, rec, forward=True)
    except BaseException as exc:
        say("")
        say(f"The update stopped: {plain_error(exc)}.")
        say(f"Putting the folder back to {words(p.old)}.")
        for lock in locks:
            lock.release()
        return go_back(rec, p.target, recovering=False)
    rec.status("done")
    point("update", "done")
    drop_export(rec)
    drop_download(p.target)
    say("")
    say("Step 6 of 7: launchers.")
    say("  Kept as they are." if p.launchers_same else
        "  Kept as they are. The new installer is different; they still start your bot.")
    say("")
    say("Step 7 of 7: done.")
    say(f"This BuildBot folder is now {words(p.new)}: all {checked} of its files were checked.")
    say(f"The old code is in {p.backup / 'code'}.")
    for bot in p.bots:
        say(f"{bot['name']}: kept. Its backup is in {bot['backup']}.")
    if p.git:
        say_git_lines(p.target, rec, forward=True)
    say(f"To go back to {words(p.old)}: {back_hint(p.target)}.")
    if args.start:
        say("Starting BuildBot.")
        return run_puffpai(p.target, p.bots[0], ["app"], capture=False)[0]
    say(f"To start BuildBot: {start_line(p.target, p.bots)}")
    return 0


def forward_paths(p: Plan) -> list[Path]:
    """What the swap renames in the folder: her items it moves along, then each top-level name that goes out."""
    return [p.target / rel for rel in p.carry] + [p.target / n for n in sorted(set(p.swap_tops) | set(p.stale_only))]


def back_paths(target: Path, rec: Record) -> list[Path]:
    """What going back renames, from the plan and the disk (as code_back does)."""
    code, staging = rec.folder / "code", Path(rec.data["staging"])
    out = [code / n for n in rec.data.get("stale") or [] if exists(code / n) and not exists(target / n)]
    for item in rec.data.get("swap") or []:
        name = item["name"]
        if item["old_had"] and not exists(code / name):
            continue
        out += [target / name] + ([code / name] if item["old_had"] else [])
    out += [staging / rel for rel in list(rec.data.get("carry") or [])
            + list(rec.data.get("carry_back") or rec.pending.get("carry_back") or [])]
    return out + [staging]


def cancel(rec: Record) -> None:
    """Stopped before the code was touched: everything this run wrote goes again, so a refusal leaves nothing: the half
    backups (copies) and a bot's update-backups folder this run made, the record's folder, and the way-back helpers
    as they were (none, if this run made them)."""
    for kept in rec.data["bots"]:
        if exists(kept["backup"]):
            remove(Path(kept["backup"]))
        parent = Path(kept["backup"]).parent
        if kept.get("made_parent") and exists(parent):
            try:
                os.rmdir(lp(parent))                    # only when empty
            except OSError:
                pass
    remove(rec.folder)
    put_helpers_back(rec.helpers_before)


def swap(p: Plan, rec: Record) -> None:
    """Step 3, the same for a zip, a folder and git: the new code staged beside the old, the file lists of both written
    down, her own items moved along, then the swap by renames. git is not touched here."""
    say("")
    say("Step 3 of 7: putting the new code beside the old, then swapping them.")
    staging = Path(rec.data["staging"])
    rec.status("staging")
    os.makedirs(lp(staging))
    point("update", "staging made")
    if p.git:
        export = rec.folder / "export.zip"
        git(p.target, "archive", "--format=zip", "-o", str(export), p.commit)
        point("update", "git export written")
        root, problems, infos = zip_plan(export)
        if problems:
            raise RuntimeError("git's export of the new commit did not pass the zip checks: " + "; ".join(problems[:3]))
        unpack(export, root, infos, staging)
    elif p.source_zip:
        unpack(p.source_zip, p.zip_root, p.zip_infos, staging)
    else:
        for name in sorted(os.listdir(lp(p.source))):
            if not not_build(name):
                copy_tree(p.source / name, staging / name, skip=lambda rel, n=name: junk(f"{n}/{rel}"))
    if not same_build(tree_marker(staging), p.new) or not is_build_tree(staging):
        raise RuntimeError("the new code did not come out whole")
    point("update", "new code unpacked")
    carry = list(p.carry)
    names = sorted(set(os.listdir(lp(staging))) | set(p.swap_tops))
    write_json(rec.folder / "new-files.json", hash_tree(staging, sorted(os.listdir(lp(staging)))))
    swap_list = [{"name": name, "old_had": exists(p.target / name)} for name in names]
    try:                                             # C again, right before the first rename: still free?
        can_rename(p.target, forward_paths(p), "update")
    except Stop as exc:
        raise RuntimeError(str(exc).replace(" Nothing was changed.", "")) from None
    write_json(rec.folder / "old-files.json",
               hash_tree(p.target, [x["name"] for x in swap_list if x["old_had"]] + list(p.stale_only), skip=carry))
    # The whole swap is written down before its first rename: going back needs only this and the disk.
    rec.data["swap"] = swap_list
    rec.status("swapping")
    point("update", "file lists written")
    for rel in carry:                                # hers: moved into the new code, so they stay where they were
        os.makedirs(lp((staging / rel).parent), exist_ok=True)
        rec.moved(p.target / rel, staging / rel)
        point("update", f"yours {rel} moved along")
    code = p.backup / "code"
    for i, item in enumerate(swap_list):
        name = item["name"]
        if item["old_had"]:
            rec.moved(p.target / name, code / name)
            rec.data["out"].append(name)
            rec.save()
            point("update", f"old {name} out")
        if exists(staging / name):
            rec.moved(staging / name, p.target / name)
            point("update", f"new {name} in")
        if i == 2:
            fail_at("swap")
    for name in p.stale_only:
        rec.moved(p.target / name, code / name)
        rec.data["out"].append(name)
        rec.save()
        point("update", f"stale {name} out")
    os.rmdir(lp(staging))
    rec.status("swapped")
    check_tree(p.target, rec, forward=True)
    say("  Swapped, and every file checked. The old code is in " + str(code) + ".")


def drop_export(rec: Record) -> None:
    """git's zip of the new commit is only a copy of what git keeps: it goes once the folder was checked."""
    export = rec.folder / "export.zip"
    if exists(export):
        try:
            os.remove(lp(export))
        except OSError:
            pass


def write_json(path: Path, data: object) -> None:
    tmp = Path(str(path) + ".tmp")
    with open(lp(tmp), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(lp(tmp), lp(path))


def read_json(path: Path) -> object:
    with open(lp(path), "r", encoding="utf-8") as fh:
        return json.loads(fh.read())


def read_list(path: Path) -> dict | None:
    """One of the backup's file lists, or None when it is missing, damaged or empty."""
    try:
        data = read_json(path) if regular(path) else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data and all(isinstance(v, str) for v in data.values()) else None


def check_tree(target: Path, rec: Record, forward: bool) -> int:
    """Every file of the build this run says is here, present with its own bytes (the lists written before the swap),
    nothing else in the swapped folders but her own items in the record (and Python's caches), no bare .pyc, and the
    marker. A list that is missing or empty fails. Before the first rename nothing was moved, so going back from there
    checks the marker only. Raises RuntimeError with what differs. Returns how many files were checked."""
    want_build = rec.data["to"] if forward else rec.data["from"]
    lists = rec.folder / ("new-files.json" if forward else "old-files.json")
    swapped = rec.data.get("swap")
    bad: list[str] = []
    want: dict = {}
    if swapped is not None or forward:
        want = read_list(lists) or {}
        if not want:
            raise RuntimeError(f"the list of the files of {words(want_build)} ({lists}) is missing or empty, so the "
                               "folder can't be checked")
        bad = tree_problems(target, want)
        names = [x["name"] for x in swapped or [] if forward or x["old_had"]] + ([] if forward else list(rec.data.get("stale") or []))
        mine = list(rec.data.get("carry") or []) + list(rec.data.get("carry_back") or [])
        for name in names:
            if not exists(target / name) or under_any(name, mine):
                continue
            for rel, _, _ in files_under(target / name, prune=lambda r, n=name: under_any(f"{n}/{r.rstrip('/')}", mine)):
                full = f"{name}/{rel}" if rel else name
                if not full.endswith("/") and full not in want and not junk(full):
                    bad.append(f"{full} is there but is not part of {words(want_build)} and not one of your own files")
    if not same_build(tree_marker(target), want_build):
        bad.insert(0, f"its build marker says {words(tree_marker(target))}, not {words(want_build)}")
    if bad:
        raise RuntimeError(f"the folder is not {words(want_build)}: " + "; ".join(bad[:5])
                           + (f"; and {len(bad) - 5} more" if len(bad) > 5 else ""))
    return len(want)


# -- going back -----------------------------------------------------------------------------------------------------
def code_back(target: Path, rec: Record) -> None:
    """The old code back in place, worked out from the plan and the disk alone, so it is right after a crash at any
    point and safe to run again. Her own items go back where they were. The newer code goes into the backup folder
    (never deleted). git is not touched here."""
    code, staging = rec.folder / "code", Path(rec.data["staging"])
    for name in reversed(rec.data.get("stale") or []):
        if exists(code / name) and not exists(target / name):
            move(code / name, target / name)
            point("back", f"stale {name} back")
    for item in reversed(rec.data.get("swap") or []):
        name = item["name"]
        t, c, s = target / name, code / name, staging / name
        if item["old_had"] and not exists(c):
            continue                                     # the old one never moved
        if exists(t):
            if exists(s):
                raise Stop(f"Both {t} and {s} are there, so the updater can't tell which is the newer code. Move one of "
                           "them away, then run the updater again: it goes on from here.")
            move(t, s)
            point("back", f"new {name} out")
        if item["old_had"]:
            move(c, t)
            point("back", f"old {name} back")
    for rel in reversed(list(rec.data.get("carry") or []) + list(rec.data.get("carry_back") or [])):
        if exists(staging / rel) and not exists(target / rel):
            os.makedirs(lp((target / rel).parent), exist_ok=True)
            move(staging / rel, target / rel)
            point("back", f"yours {rel} back")
    if exists(staging):
        move(staging, unique(rec.folder / "newer-code"))


def restore_bot(kept: dict) -> Path:
    """A bot's backed-up files back in place. What is there now moves aside (never deleted) into a new after-update
    folder in that backup, so running it again after a stop in the middle loses nothing either."""
    bot_dir, backup = Path(kept["dir"]), Path(kept["backup"])
    aside = unique(backup / "after-update")
    saved = set(kept["saved"])
    for e in sorted(os.listdir(lp(bot_dir))):
        if e in (BACKUPS, LOCK_NAME, "cache"):
            continue
        if e in ("packages", "data") and e in kept["top"] and os.path.isdir(lp(bot_dir / e)):
            for child in sorted(os.listdir(lp(bot_dir / e))):
                if f"{e}/{child}" in saved or child not in kept["seen"][e]:
                    move(bot_dir / e / child, aside / e / child)
            continue
        if e in saved or e not in kept["top"]:
            move(bot_dir / e, aside / e)
    for rel in kept["saved"]:
        if exists(backup / "files" / rel):
            copy_tree(backup / "files" / rel, bot_dir / rel)
    return aside


def go_back(rec: Record, target: Path, recovering: bool) -> int:
    """Back to the build before this record's update. Everything that could refuse was checked before this is called
    (before_going_back); from here it finishes: bots stopped by their lock and port, the code from the plan and the
    disk, pip if it ran, each bot's files from its backup, every file checked, the record closed, then git last."""
    before = rec.data["from"]
    prev = rec.data["status"]
    as_it_was = Path(lp(rec.folder / RECORD)).read_bytes()      # a refusal below puts the record back byte for byte

    def refused() -> None:
        tmp = rec.folder / (RECORD + ".tmp")
        with open(lp(tmp), "wb") as fh:
            fh.write(as_it_was)
        os.replace(lp(tmp), lp(rec.folder / RECORD))
        rec.data = json.loads(as_it_was.decode("utf-8"))

    if prev not in ("going-back",):
        rec.data["was"] = prev
    rec.status("going-back")
    point("back", "going back")
    bots = rec.data["bots"]
    try:
        locks = stop_all(target, [{**b} for b in bots])
    except Stop as exc:
        refused()
        say(str(exc).replace(", so nothing was changed", "").replace(" Nothing was changed.", ""))
        say(f"This run moved no file. When BuildBot is closed, run the updater again or {back_hint(target)}: it puts "
            f"the folder back to {words(before)}.")
        return 1
    try:
        can_rename(target, back_paths(target, rec), "back")     # C: before the first file moves
    except Stop as exc:
        for lock in locks:
            lock.release()
        refused()                                        # nothing moved: the record is as it was, byte for byte
        say(str(exc).replace(" Nothing was changed.", ""))
        say(f"Nothing was moved. Then run the updater again or {back_hint(target)}.")
        return 1
    if "old_files" in rec.pending:                       # worked out before her Yes; written now that it really starts
        write_json(rec.folder / "old-files.json", rec.pending["old_files"])
    if "carry_back" in rec.pending:
        rec.data["carry_back"] = rec.pending["carry_back"]
        rec.save()
    try:
        code_back(target, rec)
        point("back", "code back")
        say("  The old code was moved back; every file is checked before anything is said done.")
        if rec.data.get("pip"):
            say("  pip puts the old build's Python parts back.")
            if pip_install(target) != 0:
                say(f"  pip did not finish. Run it again when this computer is online: {pip_line(target)}")
        # A bot's files can have changed only once the code was being swapped (a bot started on a half swapped folder
        # rewrites them) or "puffpai update" ran. Before that, putting them back would only undo her own use since.
        restore = rec.data.get("bots_touched") or (recovering and rec.data.get("was") in SWAP_BEGUN)
        for kept in bots:
            if not kept.get("backed_up"):
                if exists(kept["backup"]):
                    remove(Path(kept["backup"]))     # a half copy, never used: the bot's files were not touched
                continue
            if restore and not kept.get("restored"):
                aside = restore_bot(kept)
                kept["restored"] = True
                rec.save()
                say(f"  {kept['name']}: its files are back" + (f". What was there is in {aside}." if exists(aside) else "."))
                point("back", f"{kept['name']} restored")
    except BaseException as exc:
        say(f"Going back stopped: {plain_error(exc)}.")
        say(f"The record stays open. The next run of the updater, or {back_hint(target)}, goes on from here.")
        return 1
    finally:
        for lock in locks:
            lock.release()
    try:
        checked = check_tree(target, rec, forward=False)
    except RuntimeError as exc:
        say(f"It is not back as it was: {exc}. The backup is in {rec.folder}. The record stays open; the next run of the "
            f"updater, or {back_hint(target)}, tries again.")
        return 1
    rec.status("restored" if rec.data.get("was") == "done" else "rolled-back")      # only a finished update is undone
    point("back", "finished")
    drop_export(rec)
    say(f"Everything is back as it was, on {words(before)}: all {checked} of its files were checked. The backup stays "
        f"in {rec.folder} and in each bot's {BACKUPS} folder.")
    if rec.data.get("mode") == "git":
        say_git_lines(target, rec, forward=False)
    return 1 if not recovering else 0


def rebuild_old_list(target: Path, rec: Record, olds: list[str], carry: list[str]) -> tuple[dict | None, list[str]]:
    """D: the old build's file list made again from the old code in the backup, and that code checked against the list
    of that build the newer build ships (never against itself). Returns (the list, []) or (None, what is wrong)."""
    code, before = rec.folder / "code", rec.data["from"]
    name = "test16" if before["name"] == UNMARKED["name"] else before["name"]
    places = [x for x in (target, Path(rec.data["staging"]), rec.folder / "newer-code") if exists(x)]
    lists = build_lists(places)                  # shipped with the newer build: the backup is never its own judge
    own = lists.get(name)
    if not own:
        return None, [f"no list of the files of {words(before)} is there to check it against"]
    shipped: dict[str, set] = {}
    for files in lists.values():
        for rel, ds in files.items():
            shipped.setdefault(rel, set()).update(ds)
    bad, found = [], set()
    for n in olds:
        base = code / n if exists(code / n) else target / n
        if not exists(base):
            continue
        for rel, _, link in files_under(base, prune=lambda r, n=n: under_any(f"{n}/{r.rstrip('/')}", carry)):
            full = f"{n}/{rel}" if rel else n
            if full.endswith("/") or junk(full) or under_any(full, carry):
                continue
            path = base / rel if rel else base
            if under_any(full, [LISTS]) and is_build_list(path):
                found.add(full)
                continue
            d = "link" if link else digest(path)
            found.add(full)
            if full in own and d not in own[full]:
                bad.append(f"{full} is not the file {words(before)} shipped")
            elif full not in own and d not in shipped.get(full, ()):
                bad.append(f"{full} is not a file of {words(before)}")
    for rel in sorted(own):
        if rel.split("/", 1)[0] in olds and rel not in found and not under_any(rel, carry):
            bad.append(f"{rel} is missing")
    if bad:
        return None, bad
    rebuilt: dict[str, str] = {}
    for n in olds:
        rebuilt.update(hash_tree(code if exists(code / n) else target, [n], skip=carry))
    return (rebuilt or None), ([] if rebuilt else [f"the old code is not in {code}"])


def before_going_back(target: Path, rec: Record, finished: bool, args: argparse.Namespace) -> bool:
    """B: everything that could stop going back is checked here, before the first file moves. Returns False when the
    record was set aside (D) instead. A program from this folder that no known bot accounts for stops it. For a
    finished update: her changes to the newer build's files and her new items at paths the old build owns stop it;
    her other new items are written into the record and stay where they are. A missing or damaged list is made again
    from the old code in the backup; a damaged backup is said plainly, and the record can be set aside."""
    nothing_else_runs(target, rec.data["bots"], before_stop=True)
    swapped = rec.data.get("swap")
    if swapped is None:
        return True                                   # no file was moved: nothing more to check
    code = rec.folder / "code"
    olds = [x["name"] for x in swapped if x["old_had"]] + list(rec.data.get("stale") or [])
    carry = list(rec.data.get("carry") or [])
    old_list = read_list(rec.folder / "old-files.json")
    new_list = read_list(rec.folder / "new-files.json")

    def first_bad(base: Path, name: str, wanted: dict) -> str | None:
        """The first file the list names under top-level *name* that is not in *base* (that name's copy) with its
        bytes, or None."""
        for rel, want in sorted(wanted.items()):
            if rel != name and not rel.startswith(name + "/"):
                continue
            path = base if rel == name else base / rel[len(name) + 1:]
            if not exists(path):
                return f"{rel} is missing"
            if not want.startswith("link:") and (not regular(path) or sha256_file(path) != want):
                return f"{rel} has other bytes"
        return None

    damaged: list[str] = []
    for n in olds:                                   # the old copy of each name: in the backup, or still in place
        c, t = code / n, target / n
        if old_list:
            bad = first_bad(c, n, old_list) if exists(c) else first_bad(t, n, old_list) if exists(t) else f"{n} is missing"
            if bad:
                damaged.append(bad)
        elif not exists(c) and n in (rec.data.get("out") or []) and new_list and exists(t) and not first_bad(t, n, new_list):
            damaged.append(f"{n} is gone")          # no list, and what is in place is the newer copy: the old is gone
    rebuilt = None
    if not damaged and not old_list:
        rebuilt, problems = rebuild_old_list(target, rec, olds, carry)
        damaged += problems
    if damaged:
        say(f"The backup of the old code in {code} is damaged or incomplete ({'; '.join(damaged[:3])}"
            f"{'; and more' if len(damaged) > 3 else ''}), so the folder can't be put back to {words(rec.data['from'])} "
            "from it. Nothing was changed.")
        if args.dry_run or not ask_yes("Set this update record aside, so that the updater can run again (the backup "
                                       "stays where it is, nothing is deleted)?"):
            say("Nothing was changed.")
            raise Stop("The record was left as it is.")
        rec.status("set-aside")
        say(f"Set aside: {rec.folder} is kept as it is. Run the updater again to update.")
        return False
    if rebuilt is not None:
        rec.pending["old_files"] = rebuilt
        say(f"The list of the old build's files is missing or damaged. Each of the {len(rebuilt)} files of the old code in "
            f"{code} matches the list of {words(rec.data['from'])} that the newer build ships, so the list is made "
            "again from them when going back starts.")
    if not finished:
        return True
    have = read_list(rec.folder / "new-files.json")
    if have is None:
        have = {rel: None for rel in (build_list(rec.data["to"]["name"], [target]) or {})}
        if not have:
            raise Stop(f"The list of the files of {words(rec.data['to'])} is missing, so the updater can't tell your own "
                       "files made since the update from BuildBot's. Nothing was changed.")
        say("The list of the newer build's files was missing; the list that build ships was used instead.")
    owns = set(rec.pending.get("old_files") or read_list(rec.folder / "old-files.json") or {})
    tops = sorted({x["name"] for x in swapped})
    got = owner_walk(target, tops, {k: None for k in have}, owns)
    edited = [rel for rel, d in have.items() if d and exists(target / rel) and regular(target / rel)
              and sha256_file(target / rel) != d]
    problems = []
    if got["collide"]:
        problems.append(f"these of yours are at paths {words(rec.data['from'])} has files of its own: "
                        + ", ".join(got["collide"][:20]))
    if edited:
        problems.append("you changed these BuildBot files since the update: " + ", ".join(edited[:20]))
    if got["pyc"]:
        problems.append("these compiled Python files sit outside __pycache__: " + ", ".join(got["pyc"][:20]))
    if problems:
        raise Stop("Nothing was changed, because " + "; and ".join(problems) + ". Move them out of the BuildBot folder "
                   "(or undo your changes), then go back again.")
    after = [m for m in got["mine"] if not under_any(m, carry)]
    rec.pending["carry_back"] = after                # written only when going back starts (her "no" writes nothing)
    if after:
        say("These of yours, made since the update, stay where they are: " + ", ".join(after[:20])
            + (" ..." if len(after) > 20 else ""))
    return True


def recover(target: Path, rec: Record, args: argparse.Namespace) -> int:
    """An update that did not finish: it is always put back to the build before it, first."""
    say("")
    say("BuildBot: an update did not finish")
    say(f"An update of {target} to {words(rec.data['to'])} ({rec.folder.name}) did not finish: it stopped while "
        f"'{rec.data.get('was', rec.data['status'])}'. Before anything else, the updater puts this folder back to "
        f"{words(rec.data['from'])}, as it was before that update, and puts back each bot's files from its backup "
        "(what is there now moves aside, nothing is deleted). Then it stops; run it again to update.")
    if not before_going_back(target, rec, finished=False, args=args):
        return 1
    if args.dry_run:
        say("Practice run done. Nothing was changed.")
        return 0
    if not ask_yes("Put it back now?"):
        say(f"Nothing was changed. The folder is not {words(rec.data['from'])} or {words(rec.data['to'])} yet, so "
            "BuildBot may not start until it is put back.")
        return 1
    say("")
    code = go_back(rec, target, recovering=True)
    if code == 0:
        say(f"To start BuildBot: {start_line(target, rec.data['bots'])}")
    return code


def back(args: argparse.Namespace, target: Path) -> int:
    """--back: undo the last update that finished."""
    seen = fingerprint(target)
    rec = next((r for r in records(target) if r.data["status"] not in ("cancelled", "rolled-back", "set-aside")), None)
    if rec is None:
        raise Stop(f"There is no update to undo in {target} (no {BACKUPS} folder with a record). Nothing was changed.")
    if rec.data["status"] == "restored":
        raise Stop(f"The last update here ({rec.folder.name}) was already undone. Nothing was changed.")
    now, to, before = tree_marker(target), rec.data["to"], rec.data["from"]
    if not same_build(now, to):
        raise Stop(f"This folder is {words(now)}, not {words(to)}, which the last update brought. Nothing was changed.")
    say("")
    say("BuildBot: going back")
    if args.dry_run:
        say("(Practice run: it shows each step and changes nothing.)")
    say(f"This puts {target} back to {words(before)}, the build before the update of {rec.folder.name}.")
    if not before_going_back(target, rec, finished=True, args=args):
        return 1
    say("What happens, in this order:")
    say("  1. Stop BuildBot (" + ", ".join(b["name"] for b in rec.data["bots"]) + ") and check it has really stopped.")
    say(f"  2. Swap the code back: the old code comes back from {rec.folder / 'code'}, the newer code moves into "
        f"{rec.folder}. Your own files in BuildBot's folders stay where they are.")
    if rec.data.get("pip"):
        say("  3. pip puts the old build's Python parts back (it downloads from pypi.org).")
    say("  " + ("4" if rec.data.get("pip") else "3") + ". Each bot's files come back from its backup. What is there "
        "now, with anything changed since the update (new chats, new vault items), moves to after-update in that "
        "backup: nothing is deleted.")
    for b in rec.data["bots"]:
        say(f"       {b['name']}: {b['backup']}")
    if rec.data.get("mode") == "git":
        say("  git is not changed. At the end you get the lines to type if git does not show this build then.")
    say("")
    if args.dry_run:
        say("Practice run done. Nothing was changed.")
        return 0
    if not ask_yes(f"Go back to {before['name']}?"):
        say("Nothing was changed.")
        return 1
    if fingerprint(target) != seen:
        raise Stop("This folder changed while the question waited, so nothing was changed. Run it again.")
    say("")
    code = go_back(rec, target, recovering=True)
    if code == 0:
        say(f"To start BuildBot: {start_line(target, rec.data['bots'])}")
    return code


def main(argv: list[str] | None = None) -> int:
    plain_output()
    ap = argparse.ArgumentParser(prog="update_bot.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", required=True, help="the BuildBot folder to update (the one with .venv in it)")
    ap.add_argument("--source", help="the new build: the folder you unpacked it in, or its .zip")
    ap.add_argument("--git-branch", help="the git way: the branch on origin")
    ap.add_argument("--git-commit", help="the git way: the commit origin/<branch> names (update.sh fetched it)")
    ap.add_argument("--bot", action="append", help="a bot that uses this folder but has no launcher here (repeat it)")
    ap.add_argument("--back", action="store_true", help="undo the last update")
    ap.add_argument("--dry-run", action="store_true", help="show every step and change nothing")
    ap.add_argument("--start", action="store_true", help="start BuildBot when the update is done")
    ap.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)      # Go back.cmd: keep the window open
    args = ap.parse_args(argv)
    try:
        return run(args)
    except Stop as exc:
        say("")
        say(str(exc))
        return 1
    except KeyboardInterrupt:
        say("")
        say("Stopped (Ctrl+C).")
        return 1
    except OSError as exc:                       # never a raw WinError: what is left is said in words
        say("")
        say(f"The updater stopped: {plain_error(exc)}. If an update or a going back was under way, the next run of the "
            "updater (or Go back.cmd, go-back.sh on Linux and Mac) goes on from where it stopped.")
        return 1
    finally:
        if args.pause and sys.stdin.isatty():
            try:
                input("Press Enter to close this window.")
            except EOFError:
                pass


def run(args: argparse.Namespace) -> int:
    target = Path(os.path.abspath(args.target))
    if not target.is_dir() or not looks_like_bot_folder(target):
        raise Stop(f"{target} is not a BuildBot folder (no .venv and BuildBot code there). Give the folder you installed "
                   "BuildBot in: the one with Start BuildBot.cmd or start-buildbot.sh in it. Nothing was changed.")
    args.latest = not (args.source or args.git_branch or args.back)     # nothing named: the latest from GitHub
    lock, made = None, False
    if not args.dry_run or args.latest:       # one updater at a time for this folder, from planning to the end
        made = not exists(target / BACKUPS)
        os.makedirs(lp(target / BACKUPS), exist_ok=True)
        lock = FolderLock(target / BACKUPS / TARGET_LOCK, 0)
        if not lock.take(wait_s=0.5):
            raise Stop("Another updater is working on this BuildBot folder right now. Let it finish, then run this "
                       "again. Nothing was changed.")
    try:
        if lock is not None:                  # a run that was killed may have left its download
            drop_download(target)
        if not args.dry_run:
            finish_probe(target)
        rec = unfinished(target)
        if rec is not None:
            return recover(target, rec, args)
        if args.latest:
            args.source = str(get_latest(target))
        return back(args, target) if args.back else update(args, target)
    finally:
        if args.latest:                       # only needed for this run: the old code goes to the backup, not this
            drop_download(target)
        if lock is not None:
            lock.release_and_tidy(made)


if __name__ == "__main__":
    sys.exit(main())
