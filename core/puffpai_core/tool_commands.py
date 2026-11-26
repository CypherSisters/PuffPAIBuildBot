"""A tool server the owner starts with a command on this computer (D170): it becomes a small ``kind: tool`` package.

Most MCP servers people have are the command kind (stdio), set up in other AI apps as
``{"command": "npx", "args": ["-y", "some-server"], "env": {...}}``. This is NOT a new way to run a command. The Core
writes a tool package for it (``abilities.mcp`` over stdio, D124, a ``setup``-only run block, a README and the generic
tool icon from ``templates/tool``) and adds it through the Package Manager's own ``add``: Drawbridge's check, the one
Yes card, Steward, health, Stop and Remove all apply unchanged.

- **The one rule** (:func:`checked`, used by the Developer page, a pasted config and chat): the program is one word, a
  name or a path taken whole (spaces are fine: no shell reads it), never a shell line (no shell or control characters,
  not a shell or a script host), and after Steward's own no-shell rule (``steward.noshell.resolve``) it must be a real
  program. Arguments are a list, each passed as it is, with no shell.
  An argument that looks like a key is refused: keys go in its settings, which go to the vault.
- **Settings** (``env``). A value that looks like a secret, or that is not plainly a number, a path, a plain web address
  or a mode word, is a key: it goes to the vault through the Archivist's own ``put_secret`` (the "store a key" path of
  Settings, Keys and APIs) and is declared in ``needs.keys``, never written to a file. With the vault not open, nothing
  is added. A key name already in the vault is refused (never replaced or shared). Plain values go in the run block's
  ``env``.
- **The card** is the Package Manager's own card. Its consent text names the exact program and arguments, says it runs
  as her and can read her files (D118's words), and names (never values) the settings kept in her vault, with what her
  Yes allows for them.
- **Her Yes** allows the keys she pasted in this add for this tool only (D174): once installed under that Yes, the
  Archivist pairs each with this package (``allow_for_app``; the Package Manager's install records the same pair from
  the card) and it is bound to this package (:func:`bound`), so the Core's stdio start gives it to this package only.
  It is never ticked to work before the PIN (D27 stays her own choice); the card says so. Her No, or no install: the
  keys this add created are deleted.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import threading
import weakref
from pathlib import Path
from typing import Any

from . import jsonfile

logger = logging.getLogger(__name__)

MAX_ARGS = 40
MAX_ARG = 1000
MAX_ENV = 30
MAX_PASTE = 64 * 1024
ICON = Path(__file__).resolve().parents[2] / "templates" / "tool" / "icons" / "icon.svg"
#: One program, taken whole: a name or a path. Spaces and ( ) are fine (no shell reads it); shell characters are not.
PROGRAM_RE = re.compile(r"[\w .+\-/\\:()@]{1,260}")
#: Programs that read a shell line or a script from their arguments: as the program they would bring a shell back.
SHELLS = {"cmd", "command", "powershell", "pwsh", "powershell_ise", "bash", "sh", "zsh", "fish", "dash", "ksh", "csh",
          "tcsh", "ash", "wsl", "wscript", "cscript", "mshta", "conhost", "rundll32", "start", "env", "xargs", "sudo",
          "doas", "runas", "su", "nohup", "osascript"}
LINE_META = re.compile(r"[|&;<>$`\r\n\x00\"']")      # chat's one line: split on spaces only, so no quotes either
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
KEY_NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
SECRET_NAME = re.compile(r"(?i)(key|token|secret|passw|pwd|pass$|auth|credential|private|cookie|session|bearer|cert|"
                         r"signature|salt|dsn|connection|conn_str)")
PLAIN_VALUE = [re.compile(p) for p in (
    r"-?\d{1,12}(\.\d{1,6})?",
    r"(?i)(true|false|yes|no|on|off|debug|info|warn|warning|error|trace|verbose|quiet|production|development|dev|prod|"
    r"test|stdio|http|local|none|auto|default)",
    r"([A-Za-z]:[\\/]|/|~[\\/]|\.{1,2}[\\/])[^\x00-\x1f?#@=&;|<>$`\"']{0,400}",
    r"https?://[A-Za-z0-9.\-]{1,253}(:\d{1,5})?(/[A-Za-z0-9._~/\-]{0,300})?",
)]

NAME_LINE = "Give it a short name of 2 to 40 letters or digits, like my_tools."
PROGRAM_LINE = ("Give the program on its own, like npx or C:\\Program Files\\nodejs\\node.exe. Put each argument in the "
                "arguments list.")
NOT_FOUND_LINE = "BuildBot can't find a program called {name} on this computer. Give its full path. Nothing was kept."
SHELL_CHARS_LINE = ("The program can't hold shell characters ({found}). BuildBot starts it with no shell, so give "
                    "the program on its own and each argument in the arguments list.")
SHELL_PROGRAM_LINE = ("{name} is a shell or a script host, which would run its arguments as a shell line. Give the "
                      "server's own program instead, like npx, uvx, python or the server's .exe.")
LINE_CHARS_LINE = ("That command has shell characters or quotes in it (like |, &, ; or \"). BuildBot never runs a shell "
                   "line, and a program path with spaces must be added on the Developer page. Nothing was kept.")
ARGS_LINE = "The arguments are a list of words, at most 40, each on one line."
BRACES_LINE = "BuildBot can't pass { or } inside an argument. Nothing was kept."
KEYISH_ARG_LINE = ("Argument {n} looks like a key or a password. Put it in a setting instead, so it goes into your "
                   "vault. Nothing was kept.")
ENV_LINE = "Settings are names with text values, at most 30, like LOG_LEVEL: \"debug\"."
ENV_NAME_LINE = "{name} is not a setting name BuildBot can pass: use letters, digits and _, starting with a letter."
ENV_CORE_LINE = "BuildBot sets {name} itself, so a tool can't. Leave it out."
KEY_NAME_LINE = ("{name} holds a key, and a key's name must be capital letters, digits and _, like API_KEY, so it can "
                 "go into your vault. Nothing was kept.")
KEY_EXISTS_LINE = ("Your vault already has a key called {name}, and BuildBot never replaces or shares one from here. "
                   "Change or delete it in Settings, Keys and APIs first. Nothing was kept.")
KEY_EMPTY_LINE = "{name} has no value. Paste it, so it goes into your vault. Nothing was kept."
VAULT_LOCKED_LINE = "Unlock your vault first, so its keys ({names}) have a safe home. Nothing was kept."
VAULT_SETUP_LINE = "Set up your vault first, so its keys ({names}) have a safe home. Nothing was kept."
VAULT_FAILED_LINE = "Its keys could not be put in your vault, so it was not added."
TAKEN_LINE = "Something installed on this bot already uses the name {id}. Pick another name."
NO_PACKAGES_LINE = "The Package Manager is not running, so nothing was added."
JSON_LINE = "That is not a config BuildBot can read: paste JSON, like {\"mcpServers\": {...}}. {why}"
EMPTY_PASTE_LINE = "Paste a config with at least one server in it."
BIG_PASTE_LINE = "That paste is too long. Paste only the servers part."
HEADERS_LINE = ("It sends headers (like a password), which this form can't take. Add it with the web address form, "
                "which takes its password.")
NEITHER_LINE = "It has no command and no url."
WAITING_LINE = ("Your Yes card for {name} is ready. It names the exact program that will run. Nothing runs before "
                "your Yes.")


class Refused(ValueError):
    """One plain line and the HTTP status. Never repeats a value that may be a key."""

    def __init__(self, line: str, status: int = 400) -> None:
        super().__init__(line)
        self.line = line
        self.status = status


def _keyish(text: str) -> bool:
    try:
        from .zone1 import secret_detector
        return bool(secret_detector.find(text))
    except Exception:  # noqa: BLE001 - fail closed: treated as a key
        return True


def package_id(name: Any) -> str:
    """The package id for her name: the tool server slug, with ``-`` (a package id has no ``_``, D55)."""
    from .tool_servers import slug
    pid = slug(name).replace("_", "-")
    return pid if re.fullmatch(r"[a-z][a-z0-9-]{1,39}", pid or "") else ""


def is_secret(name: str, value: str) -> bool:
    """A key, unless it is plainly not one (D170): when unsure, it is one."""
    if SECRET_NAME.search(name) or _keyish(value):
        return True
    return not any(p.fullmatch(value) for p in PLAIN_VALUE)


def checked(name: Any, command: Any, args: Any = None, env: Any = None) -> dict:
    """THE one rule for a command-style tool server, for every entry point. ``{id, name, command, args, plain, keys}``
    (``keys``: name to the value she pasted), or :class:`Refused`."""
    from .steward import noshell
    from .steward.steward import _BLOCK_ENV_NEVER
    from .tool_servers import _label
    pid = package_id(name)
    if not pid:
        raise Refused(NAME_LINE)
    if not isinstance(command, str) or not command.strip():
        raise Refused(PROGRAM_LINE)
    command = command.strip()
    if not PROGRAM_RE.fullmatch(command):
        found = sorted({c for c in command if not PROGRAM_RE.fullmatch(c)})
        said = ", ".join(found[:6]) if command.isprintable() else "hidden ones"
        raise Refused(SHELL_CHARS_LINE.format(found=said))
    stem = noshell.windows_name(command)
    stem = stem[:-4] if stem.endswith((".exe", ".com")) else stem
    if stem in SHELLS:
        raise Refused(SHELL_PROGRAM_LINE.format(name=noshell.windows_name(command)))
    args = [] if args is None else args
    if not isinstance(args, list) or len(args) > MAX_ARGS or not all(isinstance(a, str) for a in args):
        raise Refused(ARGS_LINE)
    for n, a in enumerate(args, 1):
        if len(a) > MAX_ARG or not a.isprintable():
            raise Refused(ARGS_LINE)
        if "{" in a or "}" in a:
            raise Refused(BRACES_LINE)
        if _keyish(a):
            raise Refused(KEYISH_ARG_LINE.format(n=n))
    if _keyish(command):
        raise Refused(PROGRAM_LINE)
    try:
        argv = noshell.resolve([command, *args])        # Steward's own no-shell rule: no batch file, npx through node
    except noshell.NoShell as exc:
        raise Refused(exc.reason + " Nothing was kept.") from None
    if not _real_program(argv[0]):
        raise Refused(NOT_FOUND_LINE.format(name=noshell.windows_name(command) or "that"))
    env = {} if env is None else env
    if not isinstance(env, dict) or len(env) > MAX_ENV:
        raise Refused(ENV_LINE)
    plain, keys = {}, {}
    for k, v in env.items():
        if not isinstance(k, str) or not ENV_NAME_RE.fullmatch(k):
            raise Refused(ENV_NAME_LINE.format(name=_said_name(k)))
        if _BLOCK_ENV_NEVER.match(k):
            raise Refused(ENV_CORE_LINE.format(name=k))
        if isinstance(v, bool):
            v = "true" if v else "false"
        if isinstance(v, (int, float)):
            v = str(v)
        if not isinstance(v, str) or len(v) > 4096:
            raise Refused(ENV_LINE)
        if v == "" and not SECRET_NAME.search(k):
            plain[k] = v
        elif v == "" or is_secret(k, v) or "{" in v or "}" in v:
            if not KEY_NAME_RE.fullmatch(k):
                raise Refused(KEY_NAME_LINE.format(name=k))
            if v == "":
                raise Refused(KEY_EMPTY_LINE.format(name=k))
            keys[k] = v
        else:
            plain[k] = v
    return {"id": pid, "name": _label(name, pid), "command": command, "args": list(args), "plain": plain, "keys": keys}


def _real_program(word: str) -> bool:
    """The program the no-shell rule gave is a real file: a path that is a file, or a name found on PATH."""
    if re.search(r"[\\/]", word):
        return Path(word).is_file()
    return shutil.which(word) is not None


def _said_name(k: Any) -> str:
    text = str(k)[:40]
    return text if text.isprintable() and not _keyish(text) else "One setting"


def shown(argv: list[str]) -> str:
    """The exact program and arguments, as one line she can read: a word with a space or a quote is quoted."""
    return " ".join('"' + w.replace('"', '\\"') + '"' if (not w or any(c.isspace() or c in "\"'" for c in w)) else w
                    for w in argv)


def consent_text(spec: dict) -> str:
    """The card's words. A key she pasted here is named with what her Yes allows (D174: this tool only, while her
    vault is open)."""
    line = (f"{spec['name']} runs a program on this computer: {shown([spec['command'], *spec['args']])}. It runs as "
            "you, so it can read your files, and your bot's brain can use its tools.")
    if spec["keys"]:
        many, names = len(spec["keys"]) > 1, ", ".join(sorted(spec["keys"]))
        it = "them" if many else "it"
        line += (f" Its setting{'s' if many else ''} {names} {'are' if many else 'is'} kept in your vault, never in its "
                 f"files. Your Yes lets BuildBot give {it} to this tool each time it starts, and to no other app. After "
                 f"a restart it waits for your PIN.")
    return line


# -- her Yes on the card: the keys this add created are allowed for this tool, or taken out again (D27, D170) --------

PENDING_FILE = "tool_keys_pending.json"       # {consent_id: {"id", "created": [names]}}: names only, never a value
BOUND_FILE = "tool_keys.json"                 # {"keys": {NAME: package id}}: which tool this path gives each key to
ALLOW_FAILED_LINE = ("{name} was not allowed for this tool (the vault was locked or refused it), so the tool starts "
                     "without it. Remove the tool and add it again with your vault open.")
_HOOK_LOCK = threading.RLock()
_HOOKED: "weakref.WeakSet" = weakref.WeakSet()


def bound(state: Path | str) -> dict[str, str]:
    """Which package this path gives each key it created to (``zone2.mcp``'s stdio start reads it)."""
    raw = jsonfile.read(Path(state) / "settings" / BOUND_FILE, {})
    keys = raw.get("keys") if isinstance(raw, dict) else None
    return {k: v for k, v in (keys or {}).items() if isinstance(k, str) and isinstance(v, str)} if isinstance(keys, dict) else {}


def _bind(state: Path | str, name: str, pid: str) -> None:
    with _HOOK_LOCK:
        keys = bound(state)
        keys[name] = pid
        jsonfile.write(Path(state) / "settings" / BOUND_FILE, {"keys": keys})


def _pending(state: Path | str) -> dict:
    raw = jsonfile.read(Path(state) / "settings" / PENDING_FILE, {})
    return raw if isinstance(raw, dict) else {}


def _hook(core: Any) -> None:
    """One listener per consent store: her answer on a card this path raised settles its keys."""
    store = core.consent
    with _HOOK_LOCK:
        if store in _HOOKED:
            return
        _HOOKED.add(store)
        store.on_answer(lambda rec: _answered(core, rec))


def _answered(core: Any, rec: dict) -> None:
    if (rec.get("scope") or {}).get("kind") != "package":
        return
    with _HOOK_LOCK:                          # an add still writing its entry finishes first
        kept = _pending(core.state)
        entry = kept.pop(str(rec.get("consent_id") or ""), None)
        if not isinstance(entry, dict):
            return
        jsonfile.write(Path(core.state) / "settings" / PENDING_FILE, kept)
    pid = str(entry.get("id") or "")
    names = [n for n in entry.get("created") or [] if isinstance(n, str) and KEY_NAME_RE.fullmatch(n)]
    if rec.get("status") != "granted":
        _take_out(core, names)
        return
    threading.Thread(target=_after_install, args=(core, rec["consent_id"], pid, names), daemon=True,
                     name=f"tool-keys-{pid}").start()


def _after_install(core: Any, cid: str, pid: str, names: list[str]) -> None:
    """Only once it is installed under this Yes: each key is allowed (the Archivist's own owner call) and bound to it."""
    try:
        core.packages.wait(cid, timeout_s=3600)
    except Exception:  # noqa: BLE001 - the row below decides
        pass
    row = core.registry.get(pid) if getattr(core, "registry", None) is not None else None
    if row is None or row.get("yes_record") != cid:
        _take_out(core, names)                # the install did not happen: nothing is allowed, the keys go
        return
    a = _archivist(core)
    for name in names:
        if _allow(a, pid, name):
            _bind(core.state, name, pid)
        else:
            try:
                core.steward.say(pid, ALLOW_FAILED_LINE.format(name=name))
            except Exception:  # noqa: BLE001
                logger.warning("a tool key was not allowed and its log could not say so")


def _allow(a: Any, pid: str, name: str) -> bool:
    """D174: her Yes allows the key for THIS tool only (the Archivist's pair; the Package Manager's install already
    recorded it from the card, this makes sure). Never the before-PIN tick (D27), which stays her own choice. No value
    is read here."""
    try:
        a.allow_for_app(pid, [name])
        return a.app_keys().get(pid, {}).get(name) is True
    except Exception:  # noqa: BLE001 - locked or refused: not allowed
        return False


def _take_out(core: Any, names: list[str]) -> None:
    """Her No (or no install): the keys THIS add created leave the vault. A name that was there before is never one."""
    a = _archivist(core)
    for name in names:
        try:
            a.delete_secret(name)
        except Exception:  # noqa: BLE001
            logger.warning("a tool key this add created was not taken back out of the vault")


def _archivist(core: Any) -> Any:
    from .zone1 import archivist
    return archivist.for_state(core.state, core.bus)


def manifest(spec: dict) -> dict:
    """The tool package's ``puffpai.json`` (contracts/puffpai-package.schema.json): no value of a key in it."""
    block: dict = {"type": "command", "setup": []}
    if spec["plain"]:
        block["env"] = dict(spec["plain"])
    return {
        "schema": "puffpai-package/1", "id": spec["id"], "kind": "tool", "name": spec["name"], "version": "1.0.0",
        "description": f"A tool server the owner added: {shown([spec['command'], *spec['args']])}"[:300],
        "author": "the owner", "license": "Not stated", "icon": "icons/icon.svg",
        "run": {"default": block},
        "health": {"file": "{pkg}/puffpai.json", "every_s": 60},          # its tools listed are the real proof (D124)
        "abilities": {"mcp": {"transport": "stdio", "command": [spec["command"], *spec["args"]]}},
        "needs": {"hosts": [], "keys": [{"name": k, "why": f"{spec['name']} reads it from its settings."}
                                        for k in sorted(spec["keys"])]},
        "consent": consent_text(spec),
    }


README = """# {name}

A tool server the owner added on the Developer page (D170). BuildBot starts it over stdio, with no shell, when the
brain uses its tools:

    {line}

It runs as the owner, so it can read her files. Settings kept in her vault (names only): {keys}.
"""


def write_package(spec: dict, where: Path) -> Path:
    """The package folder in *where*: ``puffpai.json``, ``README.md`` and the generic tool icon. Never a key's value."""
    folder = Path(where) / spec["id"]
    (folder / "icons").mkdir(parents=True)
    shutil.copyfile(ICON, folder / "icons" / "icon.svg")
    (folder / "puffpai.json").write_text(json.dumps(manifest(spec), indent=2) + "\n", encoding="utf-8")
    (folder / "README.md").write_text(README.format(name=spec["name"], line=shown([spec["command"], *spec["args"]]),
                                                    keys=", ".join(sorted(spec["keys"])) or "none"), encoding="utf-8")
    return folder


def add(core: Any, archivist: Any, name: Any, command: Any, args: Any = None, env: Any = None) -> tuple[int, dict]:
    """Check, write the tool package, and raise its Yes card through the Package Manager. ``(status, reply)``.

    Keys go to the vault only after the card is raised; if that fails the card is taken back. Nothing runs before her
    Yes on the card."""
    from .consent import card_view
    from .packages.manager import AddError
    try:
        spec = checked(name, command, args, env)
    except Refused as exc:
        return exc.status, _refusal(exc.line)
    pm = getattr(core, "packages", None)
    if pm is None:
        return 503, _refusal(NO_PACKAGES_LINE)
    registry = getattr(core, "registry", None)
    if registry is not None and registry.get(spec["id"]) is not None:
        return 409, _refusal(TAKEN_LINE.format(id=spec["id"]))
    store = dict(spec["keys"])
    if spec["keys"]:
        refused = _vault_ready(archivist, spec)
        if refused:
            return refused
    if store:
        _hook(core)
    made = Path(tempfile.mkdtemp(prefix="made-", dir=pm.staging))
    with _HOOK_LOCK:                          # her answer on this card waits until its keys are recorded below
        try:
            folder = write_package(spec, made)
            try:
                staged = pm.add(str(folder))
            except AddError as exc:
                return exc.status, _refusal(" ".join(str(p) for p in exc.problems[:3]) or "It was not added.")
        finally:
            shutil.rmtree(made, ignore_errors=True)
        kept = []
        try:
            for k, v in store.items():
                if not archivist.put_secret(k, v, label="secret.api_key").get("saved"):   # no app allowed yet: not yet usable
                    raise ValueError("sealed")
                kept.append(k)
        except Exception:  # noqa: BLE001 - any failure: the card is taken back and nothing stays
            for k in kept:
                try:
                    archivist.delete_secret(k)
                except Exception:  # noqa: BLE001
                    logger.warning("a tool server key was not taken back out of the vault")
            try:
                core.consent.expire(staged["consent_id"], VAULT_FAILED_LINE)
            except Exception:  # noqa: BLE001
                logger.exception("a tool server card was not taken back")
            return 409, _refusal(VAULT_FAILED_LINE)
        if kept:
            pending = _pending(core.state)
            pending[staged["consent_id"]] = {"id": spec["id"], "created": kept}
            jsonfile.write(Path(core.state) / "settings" / PENDING_FILE, pending)
    seen = card_view(staged["card"], bool(staged.get("floor")))
    return 202, {"consent_id": staged["consent_id"], "card_sha": staged["card_sha"], "id": spec["id"],
                 "state": "waiting", "title": seen["title"], "lines": seen["lines"],
                 "program": shown([spec["command"], *spec["args"]]), "kept_in_vault": sorted(spec["keys"]),
                 "line": WAITING_LINE.format(name=spec["name"])}


def _vault_ready(archivist: Any, spec: dict) -> tuple[int, dict] | None:
    names = ", ".join(sorted(spec["keys"]))
    try:
        state = str(archivist.vault.status().get("state") or "")
    except Exception:  # noqa: BLE001 - can't tell: not open
        state = ""
    if state != "open":
        return 409, _refusal((VAULT_LOCKED_LINE if state == "locked" else VAULT_SETUP_LINE).format(names=names))
    for k in sorted(spec["keys"]):
        if archivist.vault.meta(k) is not None:         # never replaced, never shared: only keys this add creates
            return 409, _refusal(KEY_EXISTS_LINE.format(name=k))
    return None


# -- a pasted config ------------------------------------------------------------------------------------------------

def parse_config(text: Any) -> list[dict]:
    """Each server in a pasted config, ``{"mcpServers": {name: {...}}}`` or one server object. JSON only, never run.
    Each row: ``{name, kind: "program" | "web", ...}`` with a plain ``problem`` when it can't be added. Never a value
    of a setting: only its name, and whether it would go to the vault."""
    if not isinstance(text, str) or not text.strip():
        raise Refused(EMPTY_PASTE_LINE)
    if len(text) > MAX_PASTE:
        raise Refused(BIG_PASTE_LINE)
    try:
        data = json.loads(text)
    except ValueError as exc:
        where = f"Line {exc.lineno}, column {exc.colno}." if hasattr(exc, "lineno") else ""
        raise Refused(JSON_LINE.replace("{why}", where).strip()) from None
    if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
        found = list(data["mcpServers"].items())
    elif isinstance(data, dict) and ("command" in data or "url" in data):
        found = [(data.get("name") or "my_tool", data)]
    else:
        raise Refused(JSON_LINE.replace("{why}", "It has no mcpServers part and is not one server.").strip())
    rows = []
    for key, entry in found[:MAX_ENV]:
        rows.append(_row(str(key)[:60], entry))
    if not rows:
        raise Refused(EMPTY_PASTE_LINE)
    return rows


def _row(name: str, entry: Any) -> dict:
    if not isinstance(entry, dict):
        return {"name": name, "kind": "unknown", "problem": NEITHER_LINE}
    if "url" in entry and "command" not in entry:
        row = {"name": name, "kind": "web", "address": entry.get("url") if isinstance(entry.get("url"), str) else ""}
        if entry.get("headers"):
            row["problem"] = HEADERS_LINE
        return row
    if "command" not in entry:
        return {"name": name, "kind": "unknown", "problem": NEITHER_LINE}
    row = {"name": name, "kind": "program"}
    try:
        spec = checked(name, entry.get("command"), entry.get("args"), entry.get("env"))
        row.update(command=spec["command"], args=spec["args"], program=shown([spec["command"], *spec["args"]]),
                   settings=sorted(spec["plain"]), kept_in_vault=sorted(spec["keys"]))
    except Refused as exc:
        row["problem"] = exc.line
    return row


def picked(text: Any, names: Any) -> list[tuple[str, dict]]:
    """``(name, entry)`` for each ticked name, from the same paste (parsed again: the window never sends values twice)."""
    data = json.loads(text)
    found = dict(data["mcpServers"]) if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) else \
        {str(data.get("name") or "my_tool"): data}
    want = [n for n in names if isinstance(n, str)] if isinstance(names, list) else []
    return [(str(k)[:60], v) for k, v in found.items() if str(k)[:60] in want and isinstance(v, dict)]


def _refusal(line: str) -> dict:
    return {"error": line, "line": line}


__all__ = ["Refused", "add", "checked", "consent_text", "is_secret", "manifest", "package_id", "parse_config", "picked",
           "shown", "write_package"]
