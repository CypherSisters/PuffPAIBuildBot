# Harvested from PuffPAIBuildBot@774e27a4:src/puffpai/programs.py (adapted): the list, register, the help reading, match,
# run_cli, finding and starting desktop programs, open_in_program. Changed for v2: runs in a job through
# zone2.commands, the audit line holds no arguments (X14), Always allow and open_yes carry a seal (X10), a batch file is
# never a plain call (D16, steward.noshell), and the file rules read v2's own folders.
"""Her own programs: command line tools and desktop apps she adds herself (D16, D138). PROPOSED, not tested by the owner.

The owner asked: "If I have Office on my computer, can I add those? If I have my own programs, can I connect them?"
Yes. One list, ``<state>/programs.json`` (``{"programs": [row ...], "open_yes": [program id ...], "seal": mac}``), one
row per program she added::

    {"id", "name", "kind": "cli" | "desktop", "path", "command", "added_at",
     "help": "<first lines of its own help>", "commands": [specs], "always_allow": false}

* **A command line program** (``kind: "cli"``) is added by its full path or by a name on ``PATH`` (``ffmpeg``), found
  once, here, and kept by its full path. Its own ``--help`` (then ``-h``, then ``/?``) runs once, 10 seconds at most, no
  shell, no window; the first 200 lines are kept and read with ``program_help``. The brain sees it in the installed
  list and in ``run_command``'s description, and runs it with ``run_command``: her Yes for every command, unless she
  turned on **Always allow** for that program. Then a plain call of THAT program (one program, its arguments, no shell
  features at all) runs as a list of arguments by its full path, never through a shell, and every run writes an audit
  line. Anything with shell features still asks.
* **A batch file** (``.bat``, ``.cmd``) can be listed, but Windows runs those only through ``cmd.exe``, a shell, so it
  is never a plain call: it asks each time, and Always allow can't be on for it.
* **A desktop program** (``kind: "desktop"``): an ``.exe`` or Start Menu shortcut on Windows, an ``.app`` on a Mac, a
  ``.desktop`` file on Linux. It is started on purpose with its window showing (``os.startfile``, ``open -a``, the
  ``.desktop`` file's own ``Exec``), optionally with a file. The brain opens a file in one with ``open_in_program``,
  which asks her Yes the first time per program, or starts it with no file (D234: its own Yes, ``start:<id>``).
  ``"default"`` stands for the file's own app, shared by every file.
* **Opening a file** works only for files inside her data folder, a linked folder or on her list, never the vault or
  the bot's own folder. A program file (``.exe``, ``.bat``, ``.js`` ...) is never opened in its default app: that would
  run it.

X10: a Yes comes only from the owner. Always allow and ``open_yes`` are Yeses, so the file carries a seal under the
machine key (``anchor``); a list that fails it asks again. Honest limit: a program written to target PuffPAI, running as
her, can read that key (09 section 3), and can replace a program's file at its path.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shlex
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Optional

from .. import anchor as anchor_mod
from .. import devshell, jsonfile
from ..steward import noshell, procflags
from ..zone1 import folders as zone1_folders
from . import commands, program_help

logger = logging.getLogger(__name__)

FILE = "programs.json"
KINDS = ("cli", "desktop")
SEAL = "own_programs"
HELP_SECONDS = 10
HELP_LINES = 200
#: A program with subcommands (git, docker, npm): at most this many ``<program> <sub> --help`` reads, this many seconds
#: for all of them, and this many commands kept.
SUB_HELP_MAX = 25
SUB_HELP_BUDGET = 60
COMMANDS_MAX = 60
#: The flag that prints a subcommand's help as text. ``git <sub> --help`` opens a web page on Windows (or a pager);
#: ``-h`` prints the usage.
SUB_HELP_FLAG = {"git": "-h"}
#: Subcommands whose help is never run (listed all the same): ones that change or remove things, publish, or start
#: something long-running, in case a program ignores ``--help`` and does the thing.
NO_SUB_HELP = frozenset({
    "help", "server", "serve", "daemon", "watch", "shell", "repl", "console", "start",
    "stop", "restart", "kill", "run", "exec", "up", "down", "rm", "rmi", "remove",
    "delete", "del", "uninstall", "unpublish", "publish", "deploy", "push", "prune",
    "purge", "clean", "reset", "destroy", "drop", "wipe", "format", "update",
    "upgrade", "self-update", "selfupdate", "install", "login", "logout", "auth",
    "edit", "open", "docs", "bugs", "repo", "home", "browse"})
#: Installed command line programs named in run_command's description.
CLI_LISTED = 12
#: "Look at this computer" (D208): at most this many rows, and this many seconds of looking.
LOOK_MAX = 400
LOOK_SECONDS = 4.0
#: The closed list of well-known command line tools the look checks for by name (a data file, so adding one is one line).
LOOK_TOOLS = Path(__file__).resolve().parent / "data" / "look_tools.json"

_IS_WINDOWS = sys.platform == "win32"
_IS_MAC = sys.platform == "darwin"
ID_RE = re.compile(r"^p[0-9a-f]{8}\Z")
_COMMAND_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z")
#: What a plain call never has: anything a shell would read as more than one program and its arguments (chaining, pipes,
#: redirection, variables, command substitution, grouping, a second line).
_SHELL_CHARS = frozenset(";|&$`<>(){}\n\r")
_CLI_EXTS_WIN = (".exe", ".com", ".bat", ".cmd", ".ps1", ".py", ".sh")
_DESKTOP_EXTS_WIN = (".exe", ".lnk")
#: Files that would RUN, not open, in their default app.
RUNNABLE_EXTS = frozenset({
    ".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js",
    ".jse", ".wsf", ".wsh", ".hta", ".msi", ".msp", ".mst", ".lnk", ".url", ".scr",
    ".pif", ".cpl", ".jar", ".reg", ".application", ".appref-ms", ".sh", ".command",
    ".app", ".desktop", ".py", ".pyw", ".scf", ".inf", ".msc", ".gadget", ".diagcab",
    ".settingcontent-ms", ".library-ms", ".search-ms", ".xll", ".xbap", ".chm",
    ".appimage", ".run", ".bin", ".pkg", ".dmg", ".deb", ".rpm"})
#: Files that can run as code in the program that opens them (scripts, programs, Office files with macros): opening
#: one in a named program asks her every time, on a card naming the file, its type and the program, and no earlier Yes
#: covers it (D208, round two). In the default app they stay refused (:data:`RUNNABLE_EXTS`).
CODE_EXTS = RUNNABLE_EXTS | frozenset({
    ".ahk", ".au3", ".rb", ".pl", ".php", ".vb", ".ws", ".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".xlsb",
    ".xlam", ".ppsm", ".potm", ".sldm",
    # round three: web pages, older Office files, Office add-ins, databases, notebooks, installers, project files, PDF
    ".html", ".htm", ".xhtml", ".mht", ".mhtml", ".svg", ".xml", ".xsl", ".hta", ".doc", ".dot", ".xls", ".xlt", ".xla",
    ".xll", ".wll", ".ppt", ".pot", ".pps", ".ppa", ".ppam", ".mdb", ".accdb", ".accde", ".mde", ".one", ".iqy", ".slk",
    ".jnlp", ".appx", ".msix", ".appinstaller", ".application", ".gadget", ".inf", ".chm", ".mjs", ".cjs", ".ts",
    ".lua", ".wsc", ".sct", ".csproj", ".vbproj", ".sln", ".ipynb", ".pdf"})


def code_ext(path: Any) -> str:
    """The extension that decides whether a file could run code, as Windows reads the name: trailing dots and spaces
    are dropped (``evil.js.`` opens as ``evil.js``), and a short 8.3 name is read as the file it names."""
    text = str(path or "").rstrip(" .")
    exts = {os.path.splitext(text)[1].lower()}
    try:
        if os.path.isabs(text) and _local_place(text):
            exts.add(os.path.splitext(zone1_folders.canon(text).rstrip(" ."))[1].lower())
    except (OSError, ValueError):
        pass
    hit = [e for e in exts if e in CODE_EXTS]
    return hit[0] if hit else next(iter(exts))

#: Programs that run any other command: with Always allow on, the bot could do anything on this computer without asking.
#: Said plainly, never refused.
_RUNS_ANYTHING = frozenset({
    "cmd", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "dash", "wsl", "python",
    "python3", "py", "pythonw", "node", "deno", "bun", "ruby", "perl", "php", "lua",
    "wscript", "cscript", "mshta", "rundll32", "regsvr32", "env", "sudo", "osascript",
    "java", "dotnet", "conhost", "start", "xargs", "find", "git"})
#: Shells and interpreters: their "help" is a banner, a prompt or an error (cmd, powershell), and some open a window.
#: It is never run for them; the row says what they are instead.
_SHELLS_NO_HELP = frozenset({
    "cmd", "powershell", "powershell_ise", "pwsh", "bash", "sh", "zsh", "fish", "dash",
    "ksh", "csh", "tcsh", "wsl", "python", "python3", "py", "pythonw", "pyw", "node",
    "deno", "bun", "ruby", "perl", "php", "lua", "wscript", "cscript", "mshta",
    "osascript", "forfiles", "wmic"})
_PY_VERSION_RE = re.compile(r"^(?:python|pythonw|python3|pypy3?|node|ruby|perl|php|lua)[0-9.]*\Z", re.IGNORECASE)
SHELL_NOTE = "A command shell: BuildBot passes it one command at a time."

ALWAYS_ALLOW_WARNING = ("This program can start any other program, so with Always allow "
                        "on, the bot can do anything on this computer without asking you.")
BATCH_NO_ALWAYS = ("This is a Windows batch file, and Windows runs those only through cmd.exe, a shell. So it asks you "
                   "each time, and Always allow can't be on for it.")
NO_SEAL = "BuildBot can't protect this choice on this computer (no machine key), so it stays off."
NO_AUDIT = "BuildBot could not write the audit line, so nothing was run."

NOT_FOUND = "There is no program at that place. Check the path and try again."
NOT_ON_PATH = ("I could not find a program called {name} on this computer. Give its "
               "full path instead.")
NOT_A_PROGRAM = "That file is not a program BuildBot can start here."
NO_SUCH = "There is no program by that name in your list."
CODE_FILE_DETAIL = ("Open {file} (a {ext} file, which can run as code) in {where}. I ask you each time for a file like "
                    "this, even after you said yes for {where}.")
LNK_UNCLEAR = ("BuildBot can't tell plainly from this shortcut which program it starts, so it was not added. Add the "
               "program's own file instead.")
LNK_NOTE = "Your bot keeps {path}, the program this shortcut names{extra}."
LNK_NOTE_ARGS = ", without the shortcut's extra settings"
NAME_FLAGGED = ("That name can't be a program's name here: {why}. Type your own name for it: up to 40 characters and 5 "
                "words, with letters, numbers, spaces and . - + ( ) & ' only.")
STEM_FLAGGED = ("That program's file name can't be used here: {why}. Rename the file, or add a copy with a plain name.")
#: What the brain (and an error) says in place of a stored name that does not pass the name rule (D208, round two).
NAME_STAND_IN = "a program on your list"
OWN_PLACE = "That program is inside your bot's own folders or your vault, so it can't be added."
OWN_UNSURE = "BuildBot can't tell where your vault is, so nothing was added."
FILE_OUTSIDE = ("I can only open files in your data folder, a document on your list, or a folder you "
                "linked. That file is somewhere else.")
FILE_MISSING = "There is no file at that place."
FILE_RUNS = ("That file is a program, not a document, so opening it would run it. "
             "I only open documents this way.")

_lock = threading.Lock()


def is_shell(command: str) -> bool:
    """True for a shell or interpreter (its help is never run)."""
    word = str(command or "").lower()
    return word in _SHELLS_NO_HELP or bool(_PY_VERSION_RE.match(word))


class ProgramError(ValueError):
    """A plain reason for the owner."""


# -- the list -----------------------------------------------------------------------------------------------------
def _file(state: Path | str) -> Path:
    return Path(state) / FILE


def _grants(data: dict) -> dict:
    """What her Yes granted: what the seal covers."""
    where = {str(r.get("id")): str(r.get("path")) for r in data.get("programs") or []}
    # A Yes to start a program with no file (D234) is kept as "start:<id>", bound to its path the same way.
    return {"allow": sorted([str(r.get("id")), str(r.get("path")), str(r.get("command"))]
                            for r in data.get("programs") or [] if r.get("always_allow") is True),
            "open": sorted([str(i), where.get(str(i).split(":")[-1], "")] for i in data.get("open_yes") or [])}


def _seal_ok(state: Path | str, raw: dict) -> bool:
    grants = _grants(raw)
    if not grants["allow"] and not grants["open"]:
        return True
    return anchor_mod.for_state(state).check(SEAL, anchor_mod.canon(grants), raw.get("seal"))


def _load(state: Path | str) -> dict:
    """The list. A file or a row that can't be read is no program: chat goes on."""
    try:
        raw = jsonfile.read(_file(state), {})
    except OSError:
        raw = {}
    if not isinstance(raw, dict):
        return {"programs": [], "open_yes": []}
    programs_ = raw.get("programs") if isinstance(raw.get("programs"), list) else []
    rows_ = [r for r in programs_ if isinstance(r, dict) and ID_RE.match(str(r.get("id") or ""))
             and r.get("kind") in KINDS]
    said = raw.get("open_yes") if isinstance(raw.get("open_yes"), list) else []
    yes = [str(i) for i in said if isinstance(i, str)]
    if not _seal_ok(state, {"programs": rows_, "open_yes": yes, "seal": raw.get("seal")}):
        logger.warning("programs.json failed its seal: every program asks again")
        for r in rows_:
            r["always_allow"] = False
        yes = []
    return {"programs": rows_, "open_yes": yes}


def _save(state: Path | str, data: dict) -> None:
    grants = _grants(data)
    seal = ""
    if grants["allow"] or grants["open"]:
        try:
            seal = anchor_mod.for_state(state).mac(SEAL, anchor_mod.canon(grants))
        except anchor_mod.AnchorUnavailable:
            raise ProgramError(NO_SEAL) from None
    jsonfile.write(_file(state), {"programs": data["programs"], "open_yes": data["open_yes"], "seal": seal})


def _public(row: dict) -> dict:
    """The row in the pinned shape (and nothing else)."""
    return {"id": str(row.get("id") or ""), "name": str(row.get("name") or ""),
            "kind": row.get("kind") if row.get("kind") in KINDS else "cli",
            "path": str(row.get("path") or ""), "command": str(row.get("command") or ""),
            "added_at": str(row.get("added_at") or ""), "help": str(row.get("help") or ""),
            "commands": [c for c in row.get("commands") if isinstance(c, dict)]
            if isinstance(row.get("commands"), list) else [],
            "always_allow": row.get("always_allow") is True}


def rows(state: Path | str) -> list[dict]:
    """Every program she added, in the pinned shape."""
    return [_public(r) for r in _load(state)["programs"]]


def get(state: Path | str, pid: Any) -> Optional[dict]:
    for r in rows(state):
        if r["id"] == pid:
            return r
    return None


def has_desktop(state: Path | str) -> bool:
    """Is there anything for ``open_in_program`` to open files in? Runs every turn: one small file."""
    return any(r["kind"] == "desktop" for r in rows(state))


def _exists(path: str) -> bool:
    if not isinstance(path, str) or not path or "\0" in path or not os.path.isabs(path):
        return False
    try:
        if _IS_MAC and path.lower().endswith(".app"):
            return os.path.isdir(path)
        return os.path.isfile(path)
    except (OSError, ValueError):
        return False


def is_there(path: Any) -> bool:
    """Is the program still at its place (D234: the Developer row says so)? Runs nothing."""
    return _exists(path)


# -- finding a program --------------------------------------------------------------------------------------------
def _path_dirs() -> list[str]:
    """``PATH`` folders, full paths only (never the current folder, never a relative entry: a program planted where
    BuildBot stands is not found)."""
    out = []
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        d = d.strip().strip('"')
        if d and os.path.isabs(d) and d not in out:
            out.append(d)
    return out


def find_on_path(name: str, dirs: Optional[list[str]] = None, *, until: Any = None) -> Optional[str]:
    """The full path of the program *name* on ``PATH``, or None.

    With *dirs* (the look, D208: its local folders only), stricter: a real program file only (``.exe`` on Windows,
    never a batch file; elsewhere an executable that is not a shell script, read from its first line), no link
    followed, and nothing read past *until*."""
    if not _COMMAND_RE.match(str(name or "")):
        return None
    look = dirs is not None
    exts = [""]
    if _IS_WINDOWS:
        _base, ext = os.path.splitext(name)
        if look:
            exts = [""] if ext.lower() == ".exe" else [".exe"]
        else:
            exts = [""] if ext.lower() in (".exe", ".com", ".bat", ".cmd") else [".exe", ".com", ".bat", ".cmd"]
    for d in (_path_dirs() if dirs is None else dirs):
        if look and _late(until):
            return None
        for ext in exts:
            cand = os.path.join(d, name + ext)
            try:
                if look and getattr(os.lstat(cand), "st_reparse_tag", 0) in _REPARSE_LINKS:
                    continue            # the look: a link is never followed (it could lead to the network)
            except (OSError, ValueError):
                continue
            try:
                if os.path.isfile(cand) and (_IS_WINDOWS or os.access(cand, os.X_OK)):
                    if look and (_batch(cand) or (not _IS_WINDOWS and _shell_script(cand))):
                        continue
                    return os.path.abspath(cand)
            except (OSError, ValueError):
                continue
    return None


#: Shells a script's first line may name (``#!/bin/sh``, ``#!/usr/bin/env bash``): the look never offers one.
_SHELL_WORDS = frozenset({"sh", "bash", "dash", "zsh", "ksh", "mksh", "fish", "csh", "tcsh", "ash", "busybox"})


def _shell_script(path: str) -> bool:
    """A file whose first line starts a shell (Mac, Linux). Only its first 128 bytes are read."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(128)
    except OSError:
        return True                     # can't tell: left out
    if not head.startswith(b"#!"):
        return False
    words = head[2:].split(b"\n", 1)[0].decode("latin-1", "replace").split()
    if words and os.path.basename(words[0]) == "env":
        words = [w for w in words[1:] if not w.startswith("-") and "=" not in w]
    return not words or os.path.basename(words[0]) in _SHELL_WORDS


def _ok_kind(path: str, kind: str) -> bool:
    low = path.lower()
    if kind == "desktop":
        if _IS_WINDOWS:
            return low.endswith(_DESKTOP_EXTS_WIN)
        if _IS_MAC:
            return low.endswith(".app") or os.access(path, os.X_OK)
        return low.endswith(".desktop") or os.access(path, os.X_OK)
    if _IS_WINDOWS:
        return low.endswith(_CLI_EXTS_WIN)
    return os.access(path, os.X_OK) or low.endswith((".sh", ".py"))


def argv_prefix(path: str) -> Optional[list[str]]:
    """How a command line program at *path* starts, as a list (no shell): the program itself, or the interpreter
    BuildBot trusts for a script."""
    low = path.lower()
    if low.endswith(".py"):
        return [sys.executable, path]
    if low.endswith(".ps1"):
        if not _IS_WINDOWS:
            return None
        ps = os.path.join(devshell.system_dir(), "WindowsPowerShell", "v1.0", "powershell.exe")
        return [ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path] \
            if os.path.isfile(ps) else None
    if low.endswith(".sh"):
        if _IS_WINDOWS:
            bash = commands.git_bash()
            return [bash, path] if bash else None
        return [path] if os.access(path, os.X_OK) else ["/bin/sh", path]
    return [path]


def _stem(path: str) -> str:
    name = os.path.basename(path.rstrip("\\/"))
    stem = os.path.splitext(name)[0] if not name.lower().endswith(".app") else name[:-4]
    return re.sub(r"[^A-Za-z0-9._+-]+", "-", stem).strip("-.")[:64] or "program"


def _batch(path: str) -> bool:
    """A file ``steward.jobs`` never starts as a program (D60): Windows would run it through cmd.exe, a shell."""
    return bool(noshell.refusal(path))


# -- its own help -------------------------------------------------------------------------------------------------
def _help_flags() -> tuple[str, ...]:
    return ("--help", "-h", "/?") if _IS_WINDOWS else ("--help", "-h")


def read_help(state: Path | str, prefix: list[str], flags: Optional[tuple[str, ...]] = None) -> str:
    """The program's own help: ``--help``, then ``-h``, then ``/?`` (Windows), each at most :data:`HELP_SECONDS`, no
    shell, no window, no input, in a job of its own. The first :data:`HELP_LINES` lines of the first one that says
    anything, secrets hidden."""
    folder = commands.folder_for(state)
    env = commands.clean_env(os.environ)
    for flag in (flags or _help_flags()):
        try:
            done = commands.run_program(prefix + [flag], folder, env, seconds=HELP_SECONDS)
        except (OSError, RuntimeError, ValueError):
            continue
        if done["text"]:
            return "\n".join(commands.hide_secrets(done["text"]).splitlines()[:HELP_LINES])
    return ""


def _sub_help_flag(command: str) -> str:
    return SUB_HELP_FLAG.get(str(command or "").lower(), "--help")


def _command_row(path: str, command: str, sub: str, about: str, info: Optional[dict]) -> dict:
    """One subcommand as a ``commands`` entry: what the brain may type (``argv``, the program's name first) and what the
    page shows (``name``, ``what``)."""
    pos = list((info or {}).get("positionals") or [])
    files = [p for p in pos if p.get("file")][:1]
    strings = [p for p in pos if not p.get("file")][:3]
    argv = [command, sub] + ["{" + p["name"] + "}" for p in pos if p in files or p in strings]
    name = re.sub(r"[^a-z0-9]+", "_", f"{command}_{sub}".lower()).strip("_")[:48].rstrip("_")
    row = {"name": name, "command": f"{command} {sub}", "what": about, "argv": argv, "bin": path,
           "strings": [{"name": p["name"], "required": bool(p.get("required"))} for p in strings],
           "has_output_option": bool((info or {}).get("has_output_option"))}
    if files:
        row["files"] = {"file": {"from": "folder", "ext": list((info or {}).get("exts") or [])}}
    return row


def specs_from_help(state: Path | str, path: str, command: str, text: str, prefix: Optional[list[str]] = None) -> list[dict]:
    """What the program can do, from its own help.

    A program with subcommands (git, docker, npm): one entry per subcommand, :data:`COMMANDS_MAX` at most, and for the
    first :data:`SUB_HELP_MAX` of them ``<program> <sub> --help`` is read the same way as the program's own help.
    Subcommands that change things or start something long-running (:data:`NO_SUB_HELP`) are listed but their help is
    never run: a program that ignores ``--help`` must not do the thing itself.

    A program without subcommands: ``derive_specs`` over the one help text already read (no more runs)."""
    try:
        subs = program_help.list_subcommands(text, COMMANDS_MAX)
    except Exception:  # noqa: BLE001 - help we cannot read is no commands
        subs = []
    if subs:
        out: list[dict] = []
        reads, started = 0, time.monotonic()
        flag = _sub_help_flag(command)
        for sub, about in subs:
            info = None
            if (prefix and reads < SUB_HELP_MAX and sub not in NO_SUB_HELP
                    and time.monotonic() - started < SUB_HELP_BUDGET):
                reads += 1
                try:
                    info = program_help.parse_help(read_help(state, prefix + [sub], (flag,)))
                except Exception:  # noqa: BLE001 - one unreadable help is no details
                    info = None
            out.append(_command_row(path, command, sub, about, info))
        return out[:COMMANDS_MAX]
    try:
        return program_help.derive_specs(path, command, lambda argv: text if argv == [path] else "", max_calls=1,
                                         host=True)
    except Exception as exc:  # noqa: BLE001 - help we cannot read is no commands
        logger.debug("programs: help not read (%s)", type(exc).__name__)
        return []


# -- adding, changing, removing -----------------------------------------------------------------------------------
def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _command_problem(word: str) -> str:
    """Why a command line program's file name can't be the word the brain types for it ("" when it can): the house
    screen, and no brain tool's name in it. It reaches the brain as the command itself, so it has no stand-in."""
    try:
        from ..zone3.text_rules import owner_text_flag
        flag = owner_text_flag(word.replace("-", " ").replace("_", " "))
        tools = brain_tools()
    except Exception:  # noqa: BLE001
        return "the check of its name could not run"
    if flag:
        return flag
    return "it has the name of one of your bot's own tools in it" if _tool_in(word, tools) else ""


def _not_in_own_places(state: Path | str, path: str) -> None:
    """D208, round two: the manual add refuses what the look leaves out, a program inside the bot's own folders or a
    vault (as written, and where it really leads when it is on a local disk). Unsure where the vault is: refused."""
    try:
        places = _own_places(state)
    except ProgramError:
        raise ProgramError(OWN_UNSURE) from None
    forms = [os.path.normcase(os.path.abspath(path))]
    if _local_place(path):
        forms.append(zone1_folders.canon(path))
    if any(zone1_folders._inside(f, p) for f in forms for p in places):  # noqa: SLF001
        raise ProgramError(OWN_PLACE)


def resolve(path: Any = "", command: Any = "") -> str:
    """The full path of the program she names: a full path that is there, or a name found on ``PATH``
    (:func:`find_on_path`). Runs nothing. Raises :class:`ProgramError` with the plain line."""
    path = str(path or "").strip().strip('"')
    command = str(command or "").strip()
    if path:
        path = os.path.expanduser(path)
        if not os.path.isabs(path) or not _exists(path):
            raise ProgramError(NOT_FOUND)
        return os.path.abspath(path)
    if command:
        found = find_on_path(command)
        if not found:
            raise ProgramError(NOT_ON_PATH.format(name=command[:64]))
        return found
    raise ProgramError("Give the program's full path, or its name.")


def runs_anything(path: str) -> bool:
    """A program that can start any other program: a shell, an interpreter, or a batch file (Windows runs those
    through cmd.exe). The same lists Always allow warns with (:func:`set_always_allow`)."""
    word = _stem(path).lower()
    return word in _RUNS_ANYTHING or is_shell(word) or _batch(path)


def register(state: Path | str, kind: str, path: str = "", command: str = "", name: str = "", *,
             read_help_now: bool = True) -> dict:
    """Add a program she chose. Refused when it is not there, when it is a Windows shortcut that does not say plainly
    which program it starts (D208: a shortcut is kept as the program it starts, never as itself, so no hidden target or
    arguments run later), or when its name reads like instructions to an AI (that name would reach the brain)."""
    kind = str(kind or "")
    if kind not in KINDS:
        raise ProgramError("Say whether it is a command line program or a desktop program.")
    path = resolve(path, command)
    if not _ok_kind(path, kind):
        raise ProgramError(NOT_A_PROGRAM)
    if _IS_WINDOWS and path.lower().endswith(".lnk"):
        prog = lnk_program(path, hosts_ok=True)          # as typing the program's own path would be
        if prog is None:
            raise ProgramError(LNK_UNCLEAR)
        path = prog["path"]
    _not_in_own_places(state, path)
    word = _stem(path) if kind == "cli" else ""
    if word:
        why = _command_problem(word)
        if why:
            raise ProgramError(STEM_FLAGGED.format(why=why))
    label = " ".join(str(name or "").split()) or _default_label(path)
    others = [str(r.get("name") or "") for r in _load(state)["programs"]
              if not (os.path.normcase(str(r.get("path"))) == os.path.normcase(path) and r.get("kind") == kind)]
    why = name_problem(label, others)
    if why:
        raise ProgramError(NAME_FLAGGED.format(why=why))
    help_text, specs = "", []
    if kind == "cli" and read_help_now and is_shell(word):
        help_text = SHELL_NOTE                  # never run: a banner or a prompt
    elif kind == "cli" and read_help_now and not _batch(path):
        prefix = argv_prefix(path)
        if prefix:
            help_text = read_help(state, prefix)
            specs = specs_from_help(state, path, word, help_text, prefix)
    row = {"id": "p" + secrets.token_hex(4), "name": label, "kind": kind, "path": path,
           "command": word, "added_at": _now(), "help": help_text, "commands": specs,
           "always_allow": False}
    with _lock:
        data = _load(state)
        same = [r for r in data["programs"] if os.path.normcase(str(r.get("path"))) == os.path.normcase(path)
                and r.get("kind") == kind]
        if same:
            # Added again: the same row, its help read again; her choices kept.
            old = same[0]
            row["id"], row["always_allow"] = old["id"], old.get("always_allow") is True
            if not name:
                row["name"] = old.get("name") or label
            data["programs"] = [row if r is old else r for r in data["programs"]]
        else:
            data["programs"].append(row)
        _save(state, data)
    return _public(row)


def remove(state: Path | str, pid: str) -> bool:
    with _lock:
        data = _load(state)
        keep = [r for r in data["programs"] if r.get("id") != pid]
        if len(keep) == len(data["programs"]):
            return False
        data["programs"] = keep
        data["open_yes"] = [i for i in data["open_yes"] if i not in (pid, START_KEY.format(pid=pid))]
        _save(state, data)
    return True


def set_always_allow(state: Path | str, pid: str, on: bool) -> dict:
    """Her choice, from a paired device only (the route checks). Returns ``{"program": row, "warning"?: line}``."""
    with _lock:
        data = _load(state)
        row = next((r for r in data["programs"] if r.get("id") == pid), None)
        if row is None:
            raise ProgramError(NO_SUCH)
        if on and _batch(str(row.get("path"))):
            raise ProgramError(BATCH_NO_ALWAYS)
        row["always_allow"] = bool(on)
        _save(state, data)
    out: dict = {"program": _public(row)}
    word = str(row.get("command") or "").lower()
    if on and (word in _RUNS_ANYTHING or is_shell(word)):
        out["warning"] = ALWAYS_ALLOW_WARNING
    return out


# -- what the brain sees ------------------------------------------------------------------------------------------
#: The name rule (D208, the lead's decision after the verifier's round two). A name is a plain label: at most
#: :data:`NAME_MOST` characters and :data:`NAME_WORDS` words, made of letters, digits, spaces and these marks only.
NAME_MOST = 40
NAME_WORDS = 5
_NAME_MARKS = frozenset(" .-+()&'")
#: Look-alike letters folded to the Latin letter they pass for (after NFKC and casefold), so "Pаint" with a Cyrillic а is
#: the same name as "Paint".
_CONFUSABLE = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "в": "b", "к": "k",
    "м": "m", "н": "h", "т": "t", "ѵ": "v", "ӏ": "l", "ґ": "r",
    "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i", "κ": "k", "ν": "v",
    "ο": "o", "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w", "γ": "y",
    "ı": "i", "ɡ": "g", "ɑ": "a", "ⅼ": "l", "ⅰ": "i"})


def _light_fold(text: str) -> str:
    """NFKC, casefold and the Cyrillic and Greek look-alikes as Latin: the spelling tool names are compared in."""
    return unicodedata.normalize("NFKC", str(text or "")).casefold().translate(_CONFUSABLE)


def _fold(text: str) -> str:
    """One spelling per look-alike name (round three): :func:`_light_fold`, then the digit 1, the letter l and the letter
    I as one, the digit 0 and the letter O as one, "rn" as "m" and "vv" as "w", spaces as one. So "Pa1nt" and "Palnt"
    are the same name as "Paint", and "rnail" as "mail"."""
    s = _light_fold(text).translate(_DIGIT_LOOKALIKES)
    s = s.replace("rn", "m").replace("vv", "w")
    return " ".join(s.split())


#: The digit and letter look-alikes :func:`_fold` merges (after casefold, so a capital I is already "i").
_DIGIT_LOOKALIKES = str.maketrans({"1": "l", "i": "l", "|": "l", "0": "o"})
#: Writing systems that share one word in ordinary names: Japanese mixes Kanji, Hiragana and Katakana (and the
#: prolonged sound and iteration marks) in one word.
_ONE_SYSTEM = {"CJK": "CJK", "HIRAGANA": "CJK", "KATAKANA": "CJK", "KATAKANA-HIRAGANA": "CJK", "IDEOGRAPHIC": "CJK",
               "HALFWIDTH": "CJK", "VERTICAL": "CJK"}
#: Windows's reserved device names: a program can't be called one.
_DEVICE_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))})
#: The bot's own places, beside the page files the Desktop has (``packages/desktop/web/pages``): a program can't take
#: one of these names, so "open Builder" always means the bot's own.
_OWN_PLACES = ("builder", "your turn", "setup", "dashboard", "window", "store", "bridge", "home", "chat", "desktop")
_SPLIT_NAME = re.compile(r"[\s.\-+()&'_]+")


def _tokens(text: str) -> list[str]:
    return [t for t in _SPLIT_NAME.split(_light_fold(text)) if t]


def _tool_in(text: str, tools: set[str]) -> bool:
    """A brain tool's name made of consecutive words of *text* ("run command", "Run-Command Pro", "r u n command"), never a
    part of a word ("Open Apparel", "Spread App" pass)."""
    flat = {t.replace("_", "").casefold() for t in tools}
    toks = _tokens(text)
    for i in range(len(toks)):
        acc = ""
        for j in range(i, len(toks)):
            acc += toks[j]
            if acc in flat:
                return True
    return False


def _reserved_names() -> set[str]:
    """Names a program can't take: Windows's device names, the seven agents (``termchat.AGENTS``, as the Agent Team
    says them) and the bot's own pages (the Desktop's page files and :data:`_OWN_PLACES`)."""
    names = set(_DEVICE_NAMES) | set(_OWN_PLACES)
    try:
        from ..termchat import AGENTS
        names |= {_light_fold(a[1]) for a in AGENTS} | {_light_fold(a[0]) for a in AGENTS}
    except Exception:  # noqa: BLE001 - the built-in places still stand
        pass
    pages = Path(__file__).resolve().parents[3] / "packages" / "desktop" / "web" / "pages"
    try:
        names |= {_light_fold(p.stem) for p in pages.glob("*.js")}
    except OSError:
        pass
    return names


def brain_tools() -> set[str]:
    """Every tool name the brain can be given, read from the modules that register them, at check time."""
    from ..routines import chat as routine_chat
    from . import concierge
    names = set(concierge.CORE_TOOL_NAMES) | set(concierge.SERVER_TOOL_NAMES) | set(getattr(routine_chat, "NAMES", ()))
    names |= {concierge.SET_PERSONA, concierge.READ_PINNED, concierge.SHOW_PASSAGE, concierge.SEND_DOCUMENT,
              concierge.SKILL_VIEW, OPEN_TOOL, commands.TOOL, "program_help", concierge.STOP_BUILD,
              concierge.CONNECT_TOOL, concierge.STOP_CONNECTING, concierge.HOW_DO_I}     # D226, D229, D235
    return {n for n in names if isinstance(n, str) and n}


def _script(ch: str) -> str:
    try:
        word = unicodedata.name(ch).split()[0]
    except ValueError:
        return "?"
    return _ONE_SYSTEM.get(word, word)


#: At most this many combining marks in a row after a letter (Hindi, Tamil and Thai vowel and tone marks, a decomposed
#: accent); more is a stack meant to smear the name.
MARKS_IN_A_ROW = 3


def name_problem(text: Any, others: Any = ()) -> str:
    """Why *text* can't be a program's name here, in plain words ("" when it can). All of: the house screen for words
    she reads and the brain reads (``text_rules.owner_text_flag``); the plain shape after NFC (:data:`NAME_MOST`
    characters, :data:`NAME_WORDS` words, letters with at most :data:`MARKS_IN_A_ROW` combining marks after each,
    digits, spaces and ``. - + ( ) & '`` only, an apostrophe only inside a word, so no quotes, colons, slashes,
    brackets, underscores, line breaks, format or bidi marks); one writing system per word (Kanji, Hiragana and
    Katakana count as one); no brain tool's name made of its words; not a Windows device name, an agent's or one of
    the bot's own pages; and not the same look-alike name as one in *others* (the names already on her list). Fail
    closed: a check that can't run is a reason."""
    if not isinstance(text, str):
        return "it is not plain text"
    name = unicodedata.normalize("NFC", text).strip()
    if not name:
        return "it is empty"
    try:
        from ..zone3.text_rules import owner_text_flag
        flag = owner_text_flag(name)
    except Exception:  # noqa: BLE001
        return "the check of its name could not run"
    if flag:
        return flag
    if len(name) > NAME_MOST:
        return f"it is longer than {NAME_MOST} characters"
    words = name.split(" ")
    if any(not w for w in words) or len(words) > NAME_WORDS:
        return f"it has more than {NAME_WORDS} words, or spaces in a row"
    marks = 0
    for i, ch in enumerate(name):
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Mc"):
            marks += 1
            if i == 0 or marks > MARKS_IN_A_ROW or not (name[i - 1].isalpha() or
                                                        unicodedata.category(name[i - 1]) in ("Mn", "Mc")):
                return "it has a character a program's name here can't have"
            continue
        marks = 0
        if ch == "'":
            if not (0 < i < len(name) - 1 and name[i - 1].isalpha() and name[i + 1].isalpha()):
                return "it has an apostrophe outside a word"
        elif not (ch in _NAME_MARKS or ch.isdigit() or cat.startswith("L")):
            return "it has a character a program's name here can't have"
    for w in words:
        if len({_script(c) for c in w if c.isalpha()}) > 1:
            return "it mixes letters of different alphabets in one word"
    try:
        tools = brain_tools()
        reserved = _reserved_names()
    except Exception:  # noqa: BLE001
        return "the check of its name could not run"
    if _tool_in(name, tools):
        return "it has the name of one of your bot's own tools in it"
    if _light_fold(name) in reserved or (_tokens(name)[:1] and _tokens(name)[0] in _DEVICE_NAMES):
        return "it is the name of a device Windows keeps, or of one of your bot's own pages or agents"
    same = [o for o in others or () if isinstance(o, str) and _fold(o) == _fold(name)]
    if same:
        return "it looks the same as a name already on your list"
    return ""


def name_flag(text: Any) -> str:
    """The name rule for a name standing alone (no list to compare with)."""
    return name_problem(text)


def shown_name(row: dict) -> str:
    """THE way a stored program name leaves her list for the brain or an error: the name only if it still passes the
    name rule (a list written before the rule, or edited by hand, is covered), else :data:`NAME_STAND_IN`."""
    name = row.get("name") if isinstance(row, dict) else None
    return name.strip() if isinstance(name, str) and not name_problem(name) else NAME_STAND_IN


def _default_label(path: str) -> str:
    """A name from a program's file name when she gives none: ``my_tool`` reads as "my tool"."""
    stem = _stem(path).replace("_", " ")
    return " ".join(stem.split())[:NAME_MOST].strip()


def _brain_name(row: dict) -> str:
    return shown_name(row)


def listing(state: Path | str) -> list[dict]:
    """Her programs in the installed list's shape, with how the brain uses each."""
    out = []
    for r in rows(state):
        pid = f"program:{r['id']}"
        name = _brain_name(r)
        if r["kind"] == "cli":
            how = "run_command " + r["command"] + " ..."
            if r["always_allow"]:
                how += " (Always allow: a plain call runs without asking)"
            names = [str(c.get("command") or "") for c in r["commands"][:4]]
            what = "Your own command line program"
            if any(names):
                what += ": " + ", ".join(n for n in names if n)
            out.append({"id": pid, "name": name, "kind": "program", "status": "ready",
                        "description": f"{what}. {how}", "has_tools": False})
        else:
            out.append({"id": pid, "name": name, "kind": "desktop", "status": "ready",
                        "description": f'Your own desktop program. Can open it, or open files in it: open_in_program '
                                       f'with program "{_called(r)}"', "has_tools": False})
    return out


def cli_commands(state: Path | str) -> dict[str, str]:
    """``{command: how the brain runs it}`` for ``run_command``'s description."""
    out: dict[str, str] = {}
    for r in rows(state):
        if r["kind"] != "cli" or not r["command"] or not _exists(r["path"]):
            continue
        shown = [" ".join(a for a in c["argv"] if isinstance(a, str)) for c in r["commands"][:3]
                 if isinstance(c.get("argv"), list)]
        word = f'"{r["path"]}"' if _batch(r["path"]) else r["command"]     # a shell finds a batch file by its path
        line = f"{word} ... (your own program {_brain_name(r)}"
        if shown:
            line += "; for example " + ", ".join(s.strip() for s in shown)
        out[r["command"]] = line + ")"
    return out


# -- what she hears when she asks what is on her computer (D207) --------------------------------------------------
#: The place the look reads on this computer, in her words.
LOOK_PLACE = "your Start Menu" if _IS_WINDOWS else "your Applications folders" if _IS_MAC else "your app menu"
#: Where she adds more: the Developer page's tile and its button.
WHERE_TO_ADD = ("When you press Look at this computer on the Developer page, I read {place} and check a short list of "
                "well-known tools to suggest more. Nothing is added until you tick it and press Add the ticked ones.")
#: The most names said in one answer or one prompt line.
NAMES_SAID = 12


def _names(rows_: list[dict]) -> str:
    names = [_brain_name(r) for r in rows_]
    said = ", ".join(names[:NAMES_SAID])
    return said + (f", and {len(names) - NAMES_SAID} more" if len(names) > NAMES_SAID else "")


def chat_answer(rows_: Optional[list[dict]]) -> str:
    """The true answer to "what programs are on my computer?", with no model: the ``/programs`` command."""
    if rows_ is None:
        first = "I could not read your list of programs just now."
    elif rows_:
        first = f"I only see the programs on your list: {_names(rows_)}."
    else:
        first = "I only see the programs on your list, and you have not added any yet."
    return f"{first} {WHERE_TO_ADD.format(place=LOOK_PLACE)}"


def brain_note(state: Path | str) -> str:
    """The one line in the brain's prompt (D207), so a small model answers that question truly, with no tool call."""
    try:
        mine = rows(state)
    except Exception:  # noqa: BLE001 - a list that can't be read is no reason to stop a turn
        mine = []
    known = f"only the ones on her list: {_names(mine)}" if mine else "only the ones on her list, and she has not added any yet"
    return ("Programs on the owner's computer: you see " + known + ". When she asks what programs or tools are on her "
            "computer, or asks you to scan or look at it, answer with no tool call: say you see only the ones on her "
            "list, name them, and tell her about Look at this computer on the Developer page (in A program on this "
            f"computer): it reads {LOOK_PLACE} and checks a short list of well-known tools to suggest more, and "
            "nothing is added until she ticks it and presses Add the ticked ones. Do not use "
            "run_command to search her computer for programs. Tell her about Look at this computer instead.")


def lnk_note(path: Any) -> str:
    """What the page says after she adds a Windows shortcut by its path: the program it really starts (D208)."""
    text = str(path or "").strip().strip('"')
    if not (_IS_WINDOWS and text.lower().endswith(".lnk")):
        return ""
    prog = lnk_program(os.path.expanduser(text), hosts_ok=True)
    if prog is None:
        return ""
    return LNK_NOTE.format(path=prog["path"], extra=LNK_NOTE_ARGS if prog["args"] else "")


# -- the brain runs her command line programs (run_command) -------------------------------------------------------
def _words(text: str) -> list[str]:
    """One command line as its words. On Windows a backslash is part of a path, not an escape (v1 lost them)."""
    return shlex.split(text.replace("\\", "\\\\") if _IS_WINDOWS else text, posix=True)


def match(state: Path | str, command: str) -> Optional[tuple[dict, list[str]]]:
    """``(row, arguments)`` when *command* is ONE plain call of a command line program she added (by its name or its
    full path), else None. Plain: no shell features at all, so it can run as a list of arguments. A batch file is never
    plain: Windows would run it through cmd.exe."""
    text = str(command or "").strip()
    if not text or any(c in _SHELL_CHARS for c in text):
        return None
    try:
        words = _words(text)
    except ValueError:
        return None
    if not words:
        return None
    head = words[0]
    for r in rows(state):
        if r["kind"] != "cli" or not _exists(r["path"]):
            continue
        same = (head.lower() == r["command"].lower() if _IS_WINDOWS else head == r["command"]) \
            or os.path.normcase(head) == os.path.normcase(r["path"])
        if not same:
            continue
        return None if _batch(r["path"]) else (r, words[1:])
    return None


def argv_for(row: dict, args: list[str]) -> list[str]:
    """What runs: the program by its full path and *args*, a list. ProgramError when it can't start here."""
    prefix = argv_prefix(row["path"]) if _exists(row["path"]) else None
    if not prefix:
        raise ProgramError(f"{shown_name(row)} cannot start on this computer.")
    return prefix + [str(a) for a in args]


def _log(ctx: dict, record: dict) -> None:
    """One audit line, or nothing runs: "every run is logged" (D16). Names and counts, never arguments (X14)."""
    audit = (ctx or {}).get("audit")
    if not callable(audit):
        raise ProgramError(NO_AUDIT)
    try:
        audit({"actor": "concierge", **record})
    except Exception:  # noqa: BLE001 - not logged: not run
        raise ProgramError(NO_AUDIT) from None


def run_cli(row: dict, args: list[str], *, folder: str, asked: bool, ctx: Optional[dict] = None) -> dict:
    """Run her program by its full path with *args*, a list, never a shell, in a job of its own. One audit line per run
    (which program, asked or Always allow)."""
    argv = argv_for(row, args)
    _log(ctx or {}, {"action": "own_program_run", "program": row["id"], "command": devshell.first_word(row["command"]),
                     "how": "asked" if asked else "always_allow", "arguments": len(args)})
    try:
        done = commands.run_program(argv, folder, commands.clean_env(os.environ), cancelled=(ctx or {}).get("cancelled"))
    except OSError as exc:
        return {"exit_code": None, "worked": False, "folder": folder, "output": "",
                "note": f"{shown_name(row)} could not start ({type(exc).__name__})."}
    return commands.outcome(done, folder)


# -- files she may open -------------------------------------------------------------------------------------------
def _folders(state: Path | str) -> tuple[str, list[str], list[str]]:
    """Her data folder, linked folders and the files she pinned or added, as she has them."""
    data = jsonfile.read(Path(state) / "settings" / "folders.json", {})
    data = data if isinstance(data, dict) else {}
    home = str(data.get("data") or (Path(state) / "data"))
    linked = [p for p in data.get("linked") or [] if isinstance(p, str) and p.strip()]
    return home, linked, [str(p) for p in [*zone1_folders.pinned_paths(state), *zone1_folders.added_paths(state)]]


def file_refusal(state: Path | str, path: Any, *, default_app: bool = True) -> str:
    """"" when *path* may be opened, else the plain reason."""
    text = str(path or "").strip().strip('"')
    if not text or "\0" in text or not os.path.isabs(text) or zone1_folders._pin_odd_path(text):  # noqa: SLF001
        return FILE_OUTSIDE
    real = zone1_folders.canon(text)
    if zone1_folders._pin_odd_path(real):  # noqa: SLF001 - and where it really leads
        return FILE_OUTSIDE
    home, linked, pinned = _folders(state)
    pinned = [f for f in pinned if not zone1_folders.file_problem(state, f, data=home)]   # the walk's own check, as handable's
    home, linked, pinned = (zone1_folders.canon(home), [zone1_folders.canon(f) for f in linked],
                            [zone1_folders.canon(f) for f in pinned])
    try:
        vaults = [zone1_folders.canon(v) for v in zone1_folders._vault_places(Path(state))]  # noqa: SLF001
    except (OSError, ValueError):
        return FILE_OUTSIDE                  # unsure where the vault is: nothing opens
    if any(zone1_folders._inside(real, v) for v in vaults):  # noqa: SLF001
        return FILE_OUTSIDE
    inside = real in pinned or any(zone1_folders._inside(real, f) and real != f.rstrip("\\/")  # noqa: SLF001
                                   for f in [home, *linked])
    own = zone1_folders._inside(real, zone1_folders.canon(state))  # noqa: SLF001
    if not inside or (own and not zone1_folders._inside(real, home)):  # noqa: SLF001
        return FILE_OUTSIDE
    if not os.path.isfile(real):
        return FILE_MISSING
    if default_app and os.path.splitext(real)[1].lower() in RUNNABLE_EXTS:
        return FILE_RUNS
    return ""


def resolve_file(state: Path | str, file: Any) -> str:
    """A full path for *file*: as given when full, else inside her data folder or a linked folder, else the file on her
    list of that name."""
    text = str(file or "").strip().strip('"')
    if not text or os.path.isabs(text):
        return text
    home, linked, pinned = _folders(state)
    for base in (home, *linked):
        cand = os.path.join(base, text)
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    for p in pinned:
        if os.path.basename(p).lower() == text.lower():
            return p
    return os.path.join(home, text)


# -- starting a desktop program -----------------------------------------------------------------------------------
_FIELD_CODES = re.compile(r"%[fFuUdDnNickvm%]")


def desktop_exec(desktop_file: str) -> Optional[list[str]]:
    """The ``Exec`` of a Linux ``.desktop`` file as a list, its program by full
    path (found on ``PATH`` once), the file codes (``%f`` ...) left in."""
    entry = _read_desktop(desktop_file)
    if not entry or not entry.get("exec"):
        return None
    try:
        words = shlex.split(entry["exec"], posix=True)
    except ValueError:
        return None
    if not words:
        return None
    head = words[0]
    full = head if os.path.isabs(head) else find_on_path(head)
    if not full or not os.path.isfile(full):
        return None
    return [full] + words[1:]


def _fill(words: list[str], file: str) -> list[str]:
    out, placed = [], False
    for w in words:
        if w in ("%f", "%F", "%u", "%U"):
            if file and not placed:
                out.append(file)
                placed = True
            continue
        w = _FIELD_CODES.sub(lambda m: "%" if m.group(0) == "%%" else "", w)
        if w:
            out.append(w)
    if file and not placed:
        out.append(file)
    return out


def _start_window(target: str, file: str = "") -> None:
    """Start *target* (a program, shortcut, app or ``.desktop`` file; empty:
    the file's default app) with its window SHOWING: that window is the
    point. Never a shell."""
    if _IS_WINDOWS:
        if target:
            if file:
                os.startfile(target, "open", subprocess.list2cmdline([file]))  # type: ignore[attr-defined]  # noqa: S606
            else:
                os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
        else:
            os.startfile(file)  # type: ignore[attr-defined]  # noqa: S606
        return
    if _IS_MAC:
        if target and target.lower().endswith(".app"):
            argv = ["/usr/bin/open", "-a", target] + ([file] if file else [])
        elif target:
            argv = [target] + ([file] if file else [])
        else:
            argv = ["/usr/bin/open", file]
    elif target and target.lower().endswith(".desktop"):
        words = desktop_exec(target)
        if not words:
            raise ProgramError("That program's .desktop file does not say how to start it.")
        argv = _fill(words, file)
    elif target:
        argv = [target] + ([file] if file else [])
    else:
        argv = ["/usr/bin/xdg-open", file]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                     cwd=os.path.expanduser("~"), **procflags.hidden())


def launch(state: Path | str, pid: str, file: str = "") -> dict:
    """Start her desktop program *pid*, optionally with *file*."""
    row = get(state, pid)
    if not row or row["kind"] != "desktop":
        raise ProgramError(NO_SUCH)
    if not _exists(row["path"]):
        raise ProgramError(f"{shown_name(row)} is not at {row['path']} any more.")
    if file:
        file = resolve_file(state, file)
        why = file_refusal(state, file, default_app=False)
        if why:
            raise ProgramError(why)
    _start_window(row["path"], file)
    return {"ok": True}


def open_file(state: Path | str, path: str) -> dict:
    """Open *path* in its default app (Word for a .docx)."""
    path = resolve_file(state, path)
    why = file_refusal(state, path, default_app=True)
    if why:
        raise ProgramError(why)
    _start_window("", path)
    return {"ok": True}


# -- the brain's open_in_program ----------------------------------------------------------------------------------
OPEN_TOOL = "open_in_program"
OPEN_KIND = "open_program"
OPEN_WORDS = ("Open one of the owner's desktop programs (like Word or Excel) on this computer's screen, on its own or with "
              "a file from her folders (her data folder, her linked folders, a document on her list), or open such a file "
              "in its own app. When she says \"open\" and a program's name, give that program and leave file empty. The "
              "owner says yes the first time per program.")
#: D234: a Yes to start one program with no file. It covers starting it again, never opening files in it.
START_KEY = "start:{pid}"
NAME_ONE = "Say which program to open, or which file."
#: D234 (fix round): more than one program goes by the name she said. Nothing starts on a tie.
WHICH_ONE = "More than one program on your list goes by that name: {names}. Which one should I open? Nothing was opened."
#: The card's sentence naming the file the Core holds for that program, never the model's words. It ends the card's
#: first line: the open card's lines (``consent/shown.py``) are that line, Program and File.
STARTS = "The file {where} starts: {path}"
#: A shell, interpreter, terminal or other program that starts programs (the look's list, :func:`_starts_others`).
SHELL_EACH = ("{where} is a command shell, or a program that can start other programs, so I ask you every time, even "
              "after a yes.")
PATH_CHANGED = ("{where} on your list is not the file you said yes to any more, so nothing was opened. Ask me again and "
                "I will show you its file.")
OPEN_SCHEMA = {"type": "object", "properties": {
    "program": {"type": "string", "description": "The name of one of the owner's desktop "
                "programs (from the installed list), or empty for the file's own app."},
    "file": {"type": "string", "description": "The file: a full path, or its name. Empty to open the program on its own."}},
    "required": [], "additionalProperties": False}


def _said_alike(text: Any) -> str:
    """A name as she says it: spaces, - and _ read alike ("Proton Mail" is the file Proton-Mail, D234)."""
    return " ".join(re.sub(r"[-_]+", " ", str(text or "")).split()).lower()


def _called(row: dict) -> str:
    """How the brain names a program: its name, or its id when the name does not pass the name rule."""
    name = shown_name(row)
    return name if name != NAME_STAND_IN else row["id"]


def _desktop_named(state: Path | str, name: Any) -> Optional[dict]:
    """The one window program she means, or None when none goes by *name*. The first level with any match decides:
    her own name for it as she named it (any case), or its id; then that name with spaces, - and _ read alike; then its
    file name read the same way, only when no name matches at all. More than one at that level: :data:`WHICH_ONE` is
    raised and nothing starts (D234, fix round)."""
    said = " ".join(str(name or "").split())
    if not said:
        return None
    want = _said_alike(said)
    desk = [r for r in rows(state) if r["kind"] == "desktop"]
    levels = (lambda r: " ".join(r["name"].split()).casefold() == said.casefold() or r["id"] == said.lower(),
              lambda r: _said_alike(r["name"]) == want,
              lambda r: _said_alike(_stem(r["path"])) == want)
    for level in levels:
        hits = [r for r in desk if level(r)]
        if len(hits) > 1:
            raise ProgramError(WHICH_ONE.format(names=", ".join(_called(r) for r in hits)))
        if hits:
            return hits[0]
    return None


def _starts_others(path: str) -> bool:
    """A command shell, interpreter, terminal, script host or other program that starts what it is told (the look's
    list, :data:`LOOK_HOSTS`, by its file name or the names in its version resource, so a renamed copy is caught; on
    Linux the ``.desktop`` file's own program). Starting one, or opening a file in one, asks every time. Fail closed."""
    try:
        if _is_host_file(path):
            return True
        if not _IS_WINDOWS and not _IS_MAC and path.lower().endswith(".desktop"):
            words = desktop_exec(path)
            return not words or _is_host_file(words[0])
    except Exception:  # noqa: BLE001 - can't tell: asks every time
        return True
    return False


def _same_as_asked(row: Optional[dict], ctx: dict) -> None:
    """Her Yes was for the file its card showed: when the program by that name now has another file, nothing starts."""
    asked = (ctx or {}).get("yes_for")
    if (ctx or {}).get("said_yes") is True and isinstance(asked, dict) and asked.get("kind") == OPEN_KIND:
        if str(asked.get("starts") or "") != (row["path"] if row else ""):
            raise ProgramError(PATH_CHANGED.format(where=shown_name(row) if row else "That program"))


def open_question(state: Path | str, args: dict, ctx: dict) -> Optional[dict]:
    """Asks the first time per program; None once she said Yes for it. Raises for a refusal: she is not asked. A file
    that can run as code, or any open in a program that starts other programs, asks every time."""
    commands.check_not_safe_mode(ctx)
    keep = (ctx or {}).get("keep")
    if not callable(keep):
        raise ProgramError(commands.ONLY_CHAT)
    row = _desktop_named(state, args.get("program"))
    if args.get("program") and not row:
        raise ProgramError(NO_SUCH)
    if not str(args.get("file") or "").strip():
        return _start_question(state, args, ctx)
    file = resolve_file(state, args.get("file"))
    why = file_refusal(state, file, default_app=row is None)
    if why:
        raise ProgramError(why)
    if keep(file) != file:
        raise ProgramError(commands.HOLDS_PRIVATE)      # X6: a card is a plain store, and this one shows the path
    where = shown_name(row) if row else "its own app"
    starts = row["path"] if row else ""
    ext = code_ext(file)
    if ext in CODE_EXTS:                                 # every time, never covered by a Yes for the program
        q = {"title": f"May I open this file in {where}? It can run as code.", "each_time": True,
             "detail": CODE_FILE_DETAIL.format(file=os.path.basename(file), ext=ext, where=where)}
    elif row and _starts_others(starts):                 # every time, never kept
        q = {"title": f"May I open this file in {where}? It is a command shell.", "each_time": True,
             "detail": f"Open {os.path.basename(file)} in {where}. " + SHELL_EACH.format(where=where)}
    elif (row["id"] if row else "default") in _load(state)["open_yes"] and ctx.get("her_device") is True:
        return None
    else:
        q = {"title": f"May I open files in {where}?",
             "detail": f"Open {os.path.basename(file)} in {where}. After this yes I open files from your folders in "
                       f"{where} without asking again."}
    q.update({"kind": OPEN_KIND, "tool": OPEN_TOOL, "program": where, "file": file, "starts": starts, "end_turn": True})
    if callable(ctx.get("notify")):
        q["notify"] = ctx["notify"]
    return q


def _started_yes(state: Path | str, row: dict, ctx: dict) -> bool:
    """Did she say Yes before to start *row* (or to open files in it, which is more)? Only on her own device, and
    never for a program that starts other programs (asked every time)."""
    yes = _load(state)["open_yes"]
    return (row["id"] in yes or START_KEY.format(pid=row["id"]) in yes) and (ctx or {}).get("her_device") is True \
        and not _starts_others(row["path"])


def _start_row(state: Path | str, args: dict) -> dict:
    row = _desktop_named(state, args.get("program"))
    if row is None:
        raise ProgramError(NAME_ONE)
    if not _exists(row["path"]):
        raise ProgramError(f"{shown_name(row)} is not at {row['path']} any more.")
    return row


def _start_question(state: Path | str, args: dict, ctx: dict) -> Optional[dict]:
    """D234: "open Proton Mail", a program she added, with no file. Asks the first time per program; a command shell
    or another program that starts programs, every time."""
    row = _start_row(state, args)
    if _started_yes(state, row, ctx):
        return None
    where = shown_name(row)
    q = {"kind": OPEN_KIND, "tool": OPEN_TOOL, "title": f"May I open {where}?", "program": where, "file": "",
         "starts": row["path"], "detail": f"Open {where} on this screen, with no file. After this yes I open {where} "
                                          "without asking again. Opening a file in it still asks first.", "end_turn": True}
    if _starts_others(row["path"]):
        q.update({"title": f"May I open {where}? It is a command shell.", "each_time": True,
                  "detail": f"Open {where} on this screen, with no file. " + SHELL_EACH.format(where=where)})
    if callable(ctx.get("notify")):
        q["notify"] = ctx["notify"]
    return q


def open_card(q: dict) -> dict:
    """The stored card for one ``open_in_program`` question: only what her Yes covers, with the file the Core holds for
    that program (:data:`STARTS`)."""
    what = str(q.get("detail") or "")
    if str(q.get("starts") or ""):
        what += " " + STARTS.format(where=str(q.get("program") or ""), path=q["starts"])
    return {"title": str(q.get("title") or ""), "what": commands.visible(what), "tool": OPEN_TOOL,
            "program": commands.visible(str(q.get("program") or "")),
            "open_file": commands.visible(str(q.get("file") or "")) or "No file, only the program"}


def open_tool(state: Path | str, args: dict, ctx: dict) -> dict:
    commands.check_not_safe_mode(ctx)
    if not str(args.get("file") or "").strip():          # D234: the program on its own
        row = _start_row(state, args)
        _same_as_asked(row, ctx)
        with _lock:
            said_yes = (ctx or {}).get("said_yes") is True
            if not said_yes and not _started_yes(state, row, ctx):
                raise ProgramError("this was not approved")
            data = _load(state)
            start = START_KEY.format(pid=row["id"])
            if row["id"] not in data["open_yes"] and start not in data["open_yes"] and not _starts_others(row["path"]):
                data["open_yes"].append(start)
                _save(state, data)
        _log(ctx, {"action": "own_program_opened", "program": row["id"]})
        launch(state, row["id"])
        return {"opened": True, "in": shown_name(row)}
    row = _desktop_named(state, args.get("program"))
    if args.get("program") and not row:
        raise ProgramError(NO_SUCH)                      # never the file's own app in place of a program she named
    _same_as_asked(row, ctx)
    key = row["id"] if row else "default"
    each = code_ext(resolve_file(state, args.get("file"))) in CODE_EXTS or code_ext(args.get("file")) in CODE_EXTS \
        or (row is not None and _starts_others(row["path"]))
    with _lock:
        data = _load(state)
        said_yes = (ctx or {}).get("said_yes") is True
        if each and not said_yes:
            raise ProgramError("this was not approved")      # code, or a shell: her Yes for this time only
        if not said_yes and not (key in data["open_yes"] and (ctx or {}).get("her_device") is True):
            raise ProgramError("this was not approved")
        if key not in data["open_yes"] and not each:
            data["open_yes"].append(key)
            _save(state, data)
    _log(ctx, {"action": "own_program_opened", "program": row["id"] if row else "default"})
    if row:
        launch(state, row["id"], str(args.get("file") or ""))
        return {"opened": True, "in": shown_name(row)}
    open_file(state, str(args.get("file") or ""))
    return {"opened": True, "in": "its own app"}


# -- programs installed on this computer: "Look at this computer" (D208) ------------------------------------------
#: A shortcut is a small file: one bigger than this is not read at all (D208, the verifier's cap on bytes per shortcut).
LNK_MAX_BYTES = 65536
_LNK_IDLIST, _LNK_INFO, _LNK_NAME, _LNK_REL, _LNK_WORKDIR, _LNK_ARGS, _LNK_ICON, _LNK_UNICODE = (
    0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40, 0x80)
_LNK_FORCE_NO_INFO, _LNK_HAS_EXP = 0x100, 0x200
_LNK_ENV_BLOCK = 0xA0000001


def _lnk_read(path: str) -> dict:
    """What a Windows shortcut (.lnk, MS-SHLLINK) says, from its own bytes only (nothing it names is opened or followed):
    ``{"ok", "target", "network", "args", "env"}``. ``target``: its LinkInfo's local path, or "" (an advertised
    shortcut, an IDList only, a relative path only, Windows told to ignore the LinkInfo). ``network``: its LinkInfo
    names a network place. ``args``: it carries arguments. ``env``: the target its environment-variable block gives,
    as written (``%ProgramFiles%\\...``)."""
    out = {"ok": False, "target": "", "network": False, "args": False, "env": ""}
    try:
        with open(path, "rb") as fh:
            data = fh.read(LNK_MAX_BYTES + 1)
    except OSError:
        return out
    if len(data) > LNK_MAX_BYTES:
        return out
    try:
        if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
            return out
        flags = struct.unpack_from("<I", data, 0x14)[0]
        at = 0x4C
        if flags & _LNK_IDLIST:
            at += 2 + struct.unpack_from("<H", data, at)[0]
        target = ""
        if flags & _LNK_INFO:
            size, head = struct.unpack_from("<II", data, at)
            info = data[at:at + size]
            info_flags = struct.unpack_from("<I", info, 8)[0]
            if info_flags & 0x2:                             # CommonNetworkRelativeLinkAndPathSuffix
                out["network"] = True
            elif info_flags & 0x1 and not flags & _LNK_FORCE_NO_INFO:    # VolumeIDAndLocalBasePath, and in use
                if head >= 0x24:
                    ubase = struct.unpack_from("<I", info, 28)[0]
                    usuf = struct.unpack_from("<I", info, 32)[0]
                    target = _utf16z(info, ubase) + (_utf16z(info, usuf) if usuf else "")
                else:
                    base_off = struct.unpack_from("<I", info, 16)[0]
                    suffix_off = struct.unpack_from("<I", info, 24)[0]
                    target = _ansiz(info, base_off) + (_ansiz(info, suffix_off) if suffix_off else "")
            at += size
        wide = bool(flags & _LNK_UNICODE)
        for bit in (_LNK_NAME, _LNK_REL, _LNK_WORKDIR, _LNK_ARGS, _LNK_ICON):     # StringData, in this order
            if not flags & bit:
                continue
            n = struct.unpack_from("<H", data, at)[0]
            raw = data[at + 2:at + 2 + (n * 2 if wide else n)]
            at += 2 + len(raw)
            if bit == _LNK_ARGS:
                text = raw.decode("utf-16-le" if wide else "latin-1", "replace")
                out["args"] = bool(text.strip(" \0\t"))
        while at + 8 <= len(data):                           # ExtraData blocks, each at least 8 bytes
            size, sig = struct.unpack_from("<II", data, at)
            if size < 8:
                break
            if sig == _LNK_ENV_BLOCK and size >= 0x314:
                block = data[at:at + size]
                out["env"] = (_utf16z(block, 268) or _ansiz(block, 8)).strip()
            at += size
        if flags & _LNK_HAS_EXP and not out["env"]:
            out["env"] = "?"                                 # says it has one, and it can't be read: unsure
        out["target"], out["ok"] = target.strip(), True
    except (struct.error, IndexError, UnicodeDecodeError, ValueError):
        out["ok"] = False
    return out


def _ansiz(buf: bytes, off: int) -> str:
    end = buf.index(b"\0", off)
    return buf[off:end].decode("mbcs" if _IS_WINDOWS else "latin-1", "replace")


def _utf16z(buf: bytes, off: int) -> str:
    end = off
    while end + 1 < len(buf) and buf[end:end + 2] != b"\0\0":
        end += 2
    return buf[off:end].decode("utf-16-le", "replace")


def _start_menu_dirs() -> list[str]:
    out = []
    for var in ("ProgramData", "APPDATA"):
        base = os.environ.get(var)
        if base and os.path.isabs(base):
            out.append(os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs"))
    return out


#: Not programs to offer: uninstallers, installers, updaters, help, read-me files and links to web pages, by their name.
_SKIP_NAME = re.compile(r"(?i)\b(uninstall\w*|uninst|remove|repair|readme|read me|help|license|website|web site|"
                        r"homepage|home page|on the web|online|support|release notes|documentation|manual|"
                        r"install\w*|setup|updater?|update checker)\b")
#: The same, by the file a shortcut points to (``unins000.exe``, ``setup.exe``, ``Update.exe``, ``crashreporter.exe``).
_SKIP_FILE = re.compile(r"(?i)^(unins\w*|uninst\w*|\w*setup\w*|\w*install\w*|\w*updat\w*|\w*crash\w*report\w*|"
                        r"\w*bugreport\w*)\.exe\Z")
#: Programs that start other programs, scripts or commands given words (shells, script hosts, interpreters, terminals,
#: remote and admin tools): the look never offers one as "a program with a window". A data file, beside the closed list
#: of tools. She can still add one by its path, where the D138 rules apply.
LOOK_HOSTS = Path(__file__).resolve().parent / "data" / "look_hosts.json"
#: How much of a program file is read for its version resource: its headers, then the resource directory, then the
#: version block, each read on its own and bounded (D208, round two). Nothing in it is run.
PE_HEAD_BYTES = 4096
PE_DIR_BYTES = 4096
PE_VERSION_BYTES = 65536


def _hosts() -> tuple[frozenset, list]:
    data = jsonfile.read(LOOK_HOSTS, {})
    data = data if isinstance(data, dict) else {}
    names = frozenset(str(n).lower() for n in data.get("names") or [] if isinstance(n, str))
    pats = []
    for p in data.get("patterns") or []:
        try:
            pats.append(re.compile(str(p), re.IGNORECASE))
        except re.error:
            continue
    return names, pats


def _is_host(stem: str, hosts: Optional[tuple] = None) -> bool:
    """A program the look never offers, by a file name (without ``.exe``): the data file's list, a shell or
    interpreter, or one that runs anything (D16)."""
    names, pats = hosts or _hosts()
    stem = str(stem or "").lower()
    if stem.endswith((".exe", ".mui")):
        stem = stem[:-4]
    if not stem.strip() or stem.startswith("."):
        return True                       # a name that is only an extension (".ahk"): never offered
    return stem in names or any(p.fullmatch(stem) for p in pats) or is_shell(stem) or stem in _RUNS_ANYTHING


def pe_names(path: str) -> list[str]:
    """The ``OriginalFilename`` and ``InternalName`` a Windows program file gives itself in its version resource, read
    from its own bytes (bounded reads of its headers, resource directory and version block; nothing is run), so a
    renamed copy of a shell is still known. [] when there are none or the file can't be read that way."""
    try:
        with open(path, "rb") as fh:
            return _pe_names(fh)
    except (OSError, struct.error, IndexError, ValueError, UnicodeDecodeError):
        return []


def _pe_names(fh) -> list[str]:
    head = fh.read(PE_HEAD_BYTES)
    if head[:2] != b"MZ" or len(head) < 0x40:
        return []
    pe = struct.unpack_from("<I", head, 0x3C)[0]
    if pe + 24 > len(head) or head[pe:pe + 4] != b"PE\0\0":
        return []
    nsec = struct.unpack_from("<H", head, pe + 6)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", head, opt)[0]
    dirs = opt + (96 if magic == 0x10B else 112 if magic == 0x20B else -1)
    if dirs < opt or dirs + 24 > len(head):
        return []
    rsrc_rva = struct.unpack_from("<I", head, dirs + 16)[0]                # data directory 2: resources
    sections = []
    at = opt + struct.unpack_from("<H", head, pe + 20)[0]
    for i in range(min(nsec, 96)):
        s = at + 40 * i
        if s + 40 > len(head):
            break
        vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", head, s + 8)
        sections.append((va, max(vsize, raw_size), raw_ptr))

    def offset(rva: int) -> Optional[int]:
        for va, size, raw in sections:
            if va <= rva < va + size:
                return raw + (rva - va)
        return None

    base = offset(rsrc_rva) if rsrc_rva else None
    if base is None:
        return []

    def read_at(off: int, n: int) -> bytes:
        fh.seek(off)
        return fh.read(n)

    def entries(off: int) -> list[tuple[int, int]]:
        d = read_at(base + off, PE_DIR_BYTES)
        named, ids = struct.unpack_from("<HH", d, 12)
        out = []
        for k in range(min(named + ids, (len(d) - 16) // 8)):
            name, to = struct.unpack_from("<II", d, 16 + 8 * k)
            out.append((name, to))
        return out

    ver = next((to for name, to in entries(0) if name == 16 and to & 0x80000000), None)        # RT_VERSION
    if ver is None:
        return []
    leaf = ver & 0x7FFFFFFF
    for _depth in range(2):                                                          # name, then language
        first = entries(leaf)
        if not first:
            return []
        to = first[0][1]
        if not to & 0x80000000:
            leaf = to
            break
        leaf = to & 0x7FFFFFFF
    data_rva, size = struct.unpack_from("<II", read_at(base + leaf, 16), 0)
    voff = offset(data_rva)
    if voff is None:
        return []
    block = read_at(voff, min(size, PE_VERSION_BYTES))
    out = []
    for key in ("OriginalFilename", "InternalName"):
        k = key.encode("utf-16-le") + b"\0\0"
        i = block.find(k)
        if i < 0:
            continue
        j = i + len(k)
        j += (-j) % 4                                                                 # the value is 32-bit aligned
        end = j
        while end + 1 < len(block) and block[end:end + 2] != b"\0\0":
            end += 2
        value = block[j:end].decode("utf-16-le", "replace").strip()
        if value:
            out.append(value)
    return out


def _is_host_file(path: str, hosts: Optional[tuple] = None) -> bool:
    """A program file the look never offers: by its file name, or by the names in its version resource."""
    hosts = hosts or _hosts()
    if _is_host(os.path.splitext(os.path.basename(path))[0], hosts):
        return True
    return any(_is_host(os.path.splitext(os.path.basename(n))[0], hosts) for n in pe_names(path))
#: Characters a name never shows and a path never has here: control codes, bidi and other format marks (a right-to-left
#: mark makes ``evil\u202Eexe.txt`` read as another name), and unassigned or private ones.
_HIDDEN_CATEGORIES = ("Cc", "Cf", "Cn", "Co", "Cs")
_LATE = object()
_DRIVE_FIXED = 3                                       # GetDriveTypeW: a disk inside this computer
_REPARSE_LINKS = (0xA000000C, 0xA0000003)              # a symbolic link or a junction: it can lead to the network
_WALK_DEPTH = 6


def _odd(text: str) -> bool:
    return any(unicodedata.category(c) in _HIDDEN_CATEGORIES for c in text)


def _clean_name(text: Any) -> str:
    """A name as she can read it: hidden characters out, spaces as one, 80 characters at most."""
    name = "".join(c for c in str(text or "") if unicodedata.category(c) not in _HIDDEN_CATEGORIES)
    name = " ".join(name.split())
    return name if len(name) <= 80 else name[:79].rstrip() + "..."


def _drive_kind(root: str) -> int:
    """Windows's own word for a drive (``C:\\``): 3 is a disk inside this computer. Read from Windows's table of drives,
    never by reaching the drive."""
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))  # type: ignore[attr-defined]
    except (OSError, AttributeError, ValueError):
        return 0


def _no_links_on_the_way(path: str) -> bool:
    """No folder on the way to *path* (nor *path*) is a symbolic link or a junction, so reading it can't lead to the
    network. Each part is looked at itself (``lstat``), from the drive down, never followed."""
    drive, rest = os.path.splitdrive(path)
    at = drive + os.sep
    for part in [p for p in rest.split(os.sep) if p]:
        at = os.path.join(at, part)
        try:
            st = os.lstat(at)
        except OSError:
            return False
        if getattr(st, "st_reparse_tag", 0) in _REPARSE_LINKS:
            return False
    return True


def _local_place(path: Any, drives: Optional[dict] = None) -> bool:
    """*path* is a full path on a disk inside this computer: never a network place (``\\\\server\\share``, a mapped
    network drive), a device path, an NTFS stream, or a place reached through a link. Asking reaches no network."""
    if not isinstance(path, str) or not path or len(path) > 1024 or _odd(path):
        return False
    if not _IS_WINDOWS:
        return path.startswith("/") and not path.startswith("//")
    text = path.replace("/", "\\")
    if not re.match(r"^[A-Za-z]:\\", text) or zone1_folders._pin_odd_path(text):  # noqa: SLF001
        return False
    root = text[:3].upper()
    kinds = drives if drives is not None else {}
    if root not in kinds:
        kinds[root] = _drive_kind(root)
    return kinds[root] == _DRIVE_FIXED and _no_links_on_the_way(text)


def lnk_program(path: str, drives: Optional[dict] = None, *, hosts_ok: bool = False) -> Optional[dict]:
    """The program a shortcut starts, only when its own bytes say so plainly: ``{"path", "args"}`` (``args``: it carried
    arguments, which are never kept), else None. Plainly means: a LinkInfo local path (not one Windows is told to ignore,
    not only an IDList, a relative path or an environment-variable block), an environment-variable block that, if there
    is one, says the same place, and that place a program file (``.exe``) on a disk inside this computer, reached with no
    link and no network. With *hosts_ok* false (the look), a shell, script host, installer or Explorer is never one."""
    got = _lnk_read(path)
    if not got["ok"] or got["network"] or not got["target"]:
        return None
    target = os.path.normpath(got["target"])
    if got["env"]:
        said = os.path.expandvars(got["env"])          # this computer's own variables: nothing is reached
        if "%" in said or os.path.normcase(os.path.normpath(said)) != os.path.normcase(target):
            return None
    if not target.lower().endswith(".exe") or not _local_place(target, drives) or not os.path.isfile(target):
        return None
    if not hosts_ok and _is_host(os.path.splitext(os.path.basename(target))[0]):
        return None                       # by its name here; the look's _desktop_ok also reads its version resource
    return {"path": target, "args": bool(got["args"])}


class Deadline:
    """The look's clock (round three: injectable, so a test, or a busy machine in a test, never decides a result that is
    not about the clock): *clock* is read each time, *seconds* after its first reading."""

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.at = clock() + max(0.1, float(seconds))

    def passed(self) -> bool:
        return self.clock() > self.at


def _late(until: Any) -> bool:
    """*until*: a :class:`Deadline`, a ``time.monotonic()`` moment, or None (no clock)."""
    if until is None:
        return False
    if isinstance(until, Deadline):
        return until.passed()
    return time.monotonic() > until


def _files_under(root: str, until: Any):
    """``(folder, file name)`` under *root*, a few folders deep, links and junctions never followed. The clock is read
    for every entry, so one huge folder can't run past *until*: then ``(_LATE, "")`` and the end."""
    stack = [(root, 0)]
    while stack:
        if _late(until):
            yield _LATE, ""
            return
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = []
                for e in it:
                    if _late(until):
                        yield _LATE, ""
                        return
                    entries.append(e)
        except OSError:
            continue
        entries.sort(key=lambda e: e.name.lower())
        subs = []
        for e in entries:
            if _late(until):
                yield _LATE, ""
                return
            try:
                st = e.stat(follow_symlinks=False)
                if e.is_symlink() or getattr(st, "st_reparse_tag", 0) in _REPARSE_LINKS:
                    continue
                if e.is_dir(follow_symlinks=False):
                    if depth < _WALK_DEPTH:
                        subs.append((e.path, depth + 1))
                elif e.is_file(follow_symlinks=False):
                    yield folder, e.name
            except OSError:
                continue
        stack.extend(reversed(subs))


def _start_menu(until: Any = None) -> list[dict]:
    """Programs in the Start Menu (all users, then hers): each shortcut's name and the program file it plainly starts
    (:func:`lnk_program`), never the shortcut itself. A shortcut that does not say plainly, or points at a document, a
    web page, a folder, a script, a batch file, a shell or the network, is left out; nothing on the network is
    touched. The clock is read for every file."""
    out: list[dict] = []
    drives: dict = {}
    for root in _start_menu_dirs():
        if not _local_place(root, drives):
            continue
        for folder, f in _files_under(root, until):
            if folder is _LATE or _late(until):
                out.append({"late": True})
                return out
            if not f.lower().endswith(".lnk"):
                continue                # .url, .appref-ms, .pif, .scf and the rest: never offered
            name = f[:-4]
            if _SKIP_NAME.search(name):
                continue
            prog = lnk_program(os.path.join(folder, f), drives)
            if prog is None or _SKIP_FILE.match(os.path.basename(prog["path"])):
                continue
            out.append({"name": name, "path": prog["path"], **({"args": True} if prog["args"] else {})})
    return out


def _read_desktop(path: str) -> dict:
    """``{"name", "exec", "hidden"}`` from a Linux ``.desktop`` file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(65536)
    except OSError:
        return {}
    out: dict = {}
    section = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
            continue
        if section != "[Desktop Entry]" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key == "Name":
            out["name"] = value.strip()
        elif key == "Exec":
            out["exec"] = value.strip()
        elif key == "Type":
            out["type"] = value.strip()
        elif key in ("NoDisplay", "Hidden") and value.strip().lower() == "true":
            out["hidden"] = True
    return out


def _linux_dirs() -> list[str]:
    home = os.path.expanduser("~")
    return ["/usr/share/applications", "/usr/local/share/applications",
            os.path.join(home, ".local", "share", "applications"),
            "/var/lib/flatpak/exports/share/applications",
            "/var/lib/snapd/desktop/applications"]


def _plain_exec(line: str) -> bool:
    """A ``.desktop`` file's ``Exec`` is one program and its words: no shell features, and not a shell or interpreter
    (``sh -c '...'``) that would run anything."""
    if not line or any(c in _SHELL_CHARS for c in line):
        return False
    try:
        words = shlex.split(line, posix=True)
    except ValueError:
        return False
    return bool(words) and not is_shell(_stem(words[0]).lower())


def _linux(until: Any = None) -> list[dict]:
    out: list[dict] = []
    for d in _linux_dirs():
        if _late(until):
            out.append({"late": True})
            return out
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for f in names:
            if not f.endswith(".desktop"):
                continue
            p = os.path.join(d, f)
            e = _read_desktop(p)
            if e.get("name") and e.get("exec") and not e.get("hidden") \
                    and e.get("type", "Application") == "Application" and _plain_exec(e["exec"]):
                out.append({"name": e["name"], "path": p})
    return out


def _mac_dirs() -> list[str]:
    return ["/Applications", os.path.join(os.path.expanduser("~"), "Applications")]


def _mac(until: Any = None) -> list[dict]:
    out: list[dict] = []
    for d in _mac_dirs():
        if _late(until):
            out.append({"late": True})
            return out
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        out += [{"name": n[:-4], "path": os.path.join(d, n)} for n in names
                if n.endswith(".app")]
    return out


def look_tools() -> list[str]:
    """The closed list of well-known command line tools, from :data:`LOOK_TOOLS` (names only, at most 100)."""
    data = jsonfile.read(LOOK_TOOLS, {})
    names = data.get("tools") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str) and _COMMAND_RE.match(n)][:100] if isinstance(names, list) else []


def _own_places(state: Path | str) -> list[str]:
    """The bot's own folders and every vault of this bot: nothing in them is offered. Unsure where the vault is: the
    look does not run."""
    from ..paths import data_root
    try:
        places = [str(p) for p in zone1_folders._vault_places(Path(state))]  # noqa: SLF001
    except Exception:  # noqa: BLE001 - fail closed
        raise ProgramError(LOOK_NO_VAULT) from None
    places += [str(state), str(data_root()), str(Path(__file__).resolve().parents[1])]
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        places.append(sys.prefix)                       # the venv BuildBot runs from
    out = [os.path.normcase(os.path.abspath(p)) for p in places]     # as written, and where each really is
    out += [zone1_folders.canon(p) for p in places if _local_place(p) or not _IS_WINDOWS]
    return list(dict.fromkeys(out))


#: What the page says before the first look, per computer.
_LOOK_TAIL = ("It runs nothing, and the list stays on this computer. Nothing is added until you tick it and press Add the "
              "ticked ones. After that, your bot asks you before each run of a command line tool, unless you switch on "
              "Always allow for it, and asks the first time it opens files in a program with a window (every time for a "
              "file that could run code, like a script, a web page or an Office file). ")
LOOK_LINES = {
    "windows": ("Your bot reads the names of programs in your Start Menu, and where each one is, and looks for a short "
                "list of well-known tools. " + _LOOK_TAIL + "A program it leaves out, like one with no plain Start Menu "
                "shortcut, can be added by typing its path above."),
    "mac": ("Your bot reads the names of apps in your Applications folders, and looks for a short list of well-known "
            "tools. " + _LOOK_TAIL + "An app it leaves out, like one outside those folders, can be added by typing its "
            "path above."),
    "linux": ("Your bot reads the names of apps in your app menu's folders, and looks for a short list of well-known "
              "tools. " + _LOOK_TAIL + "A program it leaves out, like one with no app menu entry, can be added by "
              "typing its path above."),
}
LOOK_NO_VAULT = "BuildBot can't tell where your vault is, so it did not look."
LOOK_HERE_ONLY = "Look at this computer works only on this computer itself, not from another device."


def look_line() -> str:
    return LOOK_LINES["windows" if _IS_WINDOWS else "mac" if _IS_MAC else "linux"]


def _desktop_ok(path: str, hosts: Optional[tuple] = None) -> bool:
    """A row the look may offer as a program with a window: on Windows a program file (``.exe``, never a shortcut,
    script or batch file) that is not a shell, script host, interpreter, terminal or remote tool (:data:`LOOK_HOSTS`), by
    its file name or by the names in its version resource; on a Mac an ``.app``; on Linux a ``.desktop`` file (its
    ``Exec`` was checked when it was read)."""
    low = path.lower()
    if _IS_WINDOWS:
        return low.endswith(".exe") and os.path.isfile(path) and not _is_host_file(path, hosts)
    if _IS_MAC:
        return low.endswith(".app") and os.path.isdir(path)
    return low.endswith(".desktop") and os.path.isfile(path)


def look(state: Path | str, *, seconds: Optional[float] = None, limit: int = LOOK_MAX,
         finders: Optional[list[Callable[..., list[dict]]]] = None,
         clock: Callable[[], float] = time.monotonic) -> dict:
    """"Look at this computer" (D208): programs found here, for HER eyes only, to tick and add one by one.

    ``{"rows": [{"name", "kind": "desktop" | "cli", "path", "added", "args"?, "flag"?}], "capped", "stopped", "max",
    "seconds"}``. ``args``: its shortcut carried arguments, which are not kept. ``flag``: its name reads like
    instructions to an AI (or has a link or markup), so it can be added only under a name she types.

    Reads, and runs nothing: the Start Menu's shortcuts (Windows, each one only when it says plainly which program file
    it starts, and then that file is the row), ``/Applications`` (Mac) or the app menu's ``.desktop`` files (Linux), and
    the closed list :data:`LOOK_TOOLS` found on ``PATH`` (real program files only). Never the registry, running
    programs, documents or the whole disk, and never the network. Leaves out uninstallers, installers, updaters, help
    and web links, shells and script hosts, anything in the bot's own folders or a vault, and anything with hidden
    characters in its path; marks what is on her list already. At most *limit* rows and about *seconds*: the clock is
    read for every file, folder and PATH entry. Nothing found here is logged, put in the audit trail, or given to the
    brain: the brain learns of a program only when she adds it (``register``)."""
    seconds = LOOK_SECONDS if seconds is None else float(seconds)
    until = Deadline(seconds, clock)
    places = _own_places(state)
    hosts = _hosts()
    listed = rows(state)
    mine = {(r["kind"], os.path.normcase(r["path"])) for r in listed}
    names = [r["name"] for r in listed]
    drives: dict = {}
    got: list[dict] = []
    seen: set = set()
    capped = stopped = False

    def take(kind: str, name: Any, path: Any, args: bool = False) -> None:
        nonlocal capped
        name = _clean_name(name)
        path = str(path or "")
        key = (kind, os.path.normcase(path))
        if not name or key in seen or not _local_place(path, drives):
            return
        if kind == "desktop" and not _desktop_ok(path, hosts):
            return
        if any(zone1_folders._inside(zone1_folders.canon(path), p) for p in places):  # noqa: SLF001
            return
        if len(got) >= limit:
            capped = True
            return
        seen.add(key)
        row = {"name": name, "kind": kind, "path": path, "added": key in mine}
        if args:
            row["args"] = True
        flag = "" if key in mine else name_problem(name, names)
        if flag:
            row["flag"] = flag
        got.append(row)

    local_dirs = []
    for d in _path_dirs():
        if _late(until):
            stopped = True
            break
        if _local_place(d, drives):
            local_dirs.append(d)
    for word in look_tools() if not stopped else []:
        if _late(until):
            stopped = True
            break
        found = find_on_path(word, dirs=local_dirs, until=until)
        if found:
            take("cli", word, found)
    if finders is None:
        finders = [_start_menu] if _IS_WINDOWS else [_mac] if _IS_MAC else [_linux]
    for find in finders:
        if stopped or _late(until):
            stopped = True
            break
        try:
            found_rows = list(find(until=until) or [])
        except Exception as exc:  # noqa: BLE001 - one place never hides the others; no name or path is logged
            logger.debug("programs: look %s (%s)", getattr(find, "__name__", "?"), type(exc).__name__)
            continue
        for g in found_rows:
            if _late(until):
                stopped = True
                break
            if not isinstance(g, dict):
                continue
            if g.get("late"):
                stopped = True
                continue
            if _SKIP_NAME.search(str(g.get("name") or "")) or _SKIP_FILE.match(os.path.basename(str(g.get("path") or ""))):
                continue
            take("desktop", g.get("name"), g.get("path"), g.get("args") is True)
    got.sort(key=lambda r: (r["kind"] != "desktop", r["name"].lower()))
    return {"rows": got, "capped": capped, "stopped": stopped, "max": limit, "seconds": int(round(seconds))}


__all__ = ["ALWAYS_ALLOW_WARNING", "ID_RE", "KINDS", "LOOK_MAX", "NO_SUCH", "OPEN_KIND", "OPEN_SCHEMA", "OPEN_TOOL",
           "OPEN_WORDS", "START_KEY", "ProgramError", "WHERE_TO_ADD", "argv_for", "brain_note", "chat_answer", "cli_commands",
           "file_refusal", "find_on_path", "get", "has_desktop", "is_there", "launch", "listing", "look", "look_line",
           "look_tools",
           "lnk_note", "lnk_program", "match", "name_flag", "open_card", "open_file", "open_question", "open_tool",
           "read_help", "register", "remove", "resolve", "rows", "run_cli", "runs_anything", "set_always_allow"]
