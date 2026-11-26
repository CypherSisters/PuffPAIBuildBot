"""Outside AI apps on a running bot (D11, D184): the Core's side of ``puffpai mcp``.

Off until the owner turns it on. Turning it on raises one floor-level Yes card (her PIN, D29: what the outside app reads
leaves through that app). Only her Yes on that card makes the one outside-AI token (``ppo_``, ``auth.OUTSIDE_AI``),
which the Core writes to ``<bot>/settings/outside_ai.key`` for ``puffpai mcp`` to read. The config she pastes into the
outside app names the program and this bot's folder, never the token, so the token never sits in that app's settings.
Turning it off takes the token, the file and the Yes back at once.

The token opens four routes and nothing else (``api.groups.outside_ai``):
- ask: one read-only turn of the bot's own brain (:func:`ask`). Only ``list_installed`` and a public-only
  ``search_knowledge`` run; every other tool, and every package tool, is a stand-in that runs nothing. The brain is
  never given real held values (as if the vault were locked), and the answer goes out in the locked form (X6).
- library: public library items only (:func:`public_search`): text the Core fetched itself (Wikipedia, Gutenberg and
  the other fetch sources), each file checked against the Core's own record of its bytes. Her own files never.
- apps: names and one-line descriptions.
- logs: the last lines of the activity record, only after her Yes on a card raised for that one request (D11).
Every call writes one line to the audit record (``actor: outside_ai``); no audit line, no answer. At most
:data:`PER_MINUTE` calls a minute, and one ``ask`` at a time.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

SETTINGS = "outside_ai.json"        # {"asking": <card id>} while her card waits; {"consent_id": <id>} while on
KEY_FILE = "outside_ai.key"         # the token, one line, only while on
KIND = "outside_ai"                 # the turning-on card
LOGS_KIND = "outside_logs"          # one card per read_logs request
TARGET = "outside-ai"
PER_MINUTE = 20
QUESTION_MAX = 2000
QUERY_MAX = 200
SEARCH_MAX = 10
LOG_LINES_MAX = 200
LOGS_WAIT_S = 30.0
CONVERSATION = "outside-ai"
#: The brain tools an outside AI's turn may run. Everything else is a stand-in that runs nothing.
TOOLS = frozenset({"list_installed", "search_knowledge"})

TITLE = "Let an outside AI app use your bot?"
LINES = [
    "An AI app you connect (like Claude Desktop, or an AI in your code editor) can ask your bot questions, list your "
    "apps by name, and search the public books and articles your bot downloaded.",
    "What it reads is sent to that app. If that app uses a company's model, it leaves your computer.",
    "It cannot change anything. It cannot read your vault or your own documents. It cannot see your logs without "
    "asking you each time.",
    f"It may ask at most {PER_MINUTE} times a minute. Turn it off in Settings at any time, and it stops at once.",
]
#: The line beside the switch (the same words as the card).
CONSENT = " ".join(LINES)
OFF_LINE = "Outside AI apps are off. Turn them on here, and connect the app with the setup shown after your Yes."
ON_LINE = "Outside AI apps are on. Paste this into your AI app's MCP settings, then restart that app."
ASKING_LINE = "Waiting for your Yes on the card."
NO_GATE = "BuildBot's privacy screen is not here, so nothing was sent."
NO_AUDIT = "BuildBot could not write this to its activity record, so nothing was sent."
TOO_MANY = (f"Your outside AI app asked too often. BuildBot takes at most {PER_MINUTE} requests a minute from it. "
            "Try again in a minute.")
BUSY = "BuildBot is still answering the last question from your outside AI app. Ask again when it is done."
LOGS_WAITING = ("Waiting for the owner's Yes on BuildBot. Nothing was sent. Call read_logs again with request "
                "\"{id}\" to see if she answered.")
LOGS_NO = "The owner said No, or did not answer in time. Nothing was sent."
LOGS_GONE = "That request is not waiting any more. Call read_logs again to ask the owner."
NOT_IN_TURN = ("Not done: an outside AI app asked this, so nothing changes and only the public library is read. Answer "
               "with what you found.")


# -- where things are ------------------------------------------------------------------------------------------------
def settings_path(state: Path | str) -> Path:
    return Path(state) / "settings" / SETTINGS


def key_path(state: Path | str) -> Path:
    return Path(state) / "settings" / KEY_FILE


def _read(state: Path | str) -> dict:
    try:
        data = json.loads(settings_path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(state: Path | str, data: dict) -> None:
    path = settings_path(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def write_key(state: Path | str, token: str) -> None:
    """The token for ``puffpai mcp``: in the bot's own settings folder, beside ``terminal.json``. Made with mode 0600
    (off Windows); on Windows the folder is under the user's own profile, which only she (and administrators) can read.
    Written to a new file and moved over the old one, so it is never half there."""
    path = key_path(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(KEY_FILE + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, token.encode("ascii"))
    finally:
        os.close(fd)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_key(state: Path | str) -> str | None:
    try:
        token = key_path(state).read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None
    return token if token.startswith("ppo_") else None


# -- on and off ------------------------------------------------------------------------------------------------------
def audit_line(core: Any, action: str, actor: str = "outside_ai", **extra: Any) -> bool:
    """One line in the audit record, names and codes only. False when it could not be written."""
    try:
        from .zone3.service import for_app
        for_app(core.app).audit.append({"actor": actor, "action": action, **extra})
        return True
    except Exception:  # noqa: BLE001 - no audit line: the caller refuses
        return False


def is_on(core: Any) -> bool:
    """On means her Yes made a token that is still in the store, its file is there, and that Yes is still live (not
    taken back, expired or damaged). Checked on every outside call and every look at the Settings tile. A Yes that is
    gone turns it off exactly like :func:`turn_off`; any other half state is tidied to off."""
    has_token = core.tokens.has_outside_ai()
    token = read_key(core.state)
    cid = _read(core.state).get("consent_id")
    rec = core.consent.granted(cid) if isinstance(cid, str) and cid else None
    yes = rec is not None and (rec.get("scope") or {}) == {"kind": KIND, "target": TARGET}
    if has_token and token is not None and core.tokens.lookup(token) is not None and yes:
        return True
    if cid:
        turn_off(core)
        return False
    if has_token or key_path(core.state).exists():
        core.tokens.revoke_outside_ai()
        key_path(core.state).unlink(missing_ok=True)
    return False


def settle(core: Any) -> None:
    """Her answer to the turning-on card, read when the Settings tile or the terminal looks again. Yes: the token is
    made and written, once. No, expired, void or gone: the card is dropped and it stays off."""
    data = _read(core.state)
    asking = data.get("asking")
    if not isinstance(asking, str) or not asking:
        return
    rec = core.consent.get(asking)
    status = (rec or {}).get("status")
    if status == "pending":
        return
    if status == "granted" and core.consent.granted(asking) is not None \
            and (rec.get("scope") or {}) == {"kind": KIND, "target": TARGET}:
        if not audit_line(core, "outside_ai_on", actor="owner"):
            return                            # no audit line: it stays off, and the card's Yes waits for the next look
        core.tokens.revoke_outside_ai()
        write_key(core.state, core.tokens.issue_outside_ai())
        _write(core.state, {"consent_id": asking})
        return
    _write(core.state, {})


def turn_on(core: Any) -> dict:
    """Raise her card (or show the one still waiting). ``{"consent_id", "card", "floor"}``. Nothing is on until her Yes."""
    settle(core)
    if is_on(core):
        return {}
    data = _read(core.state)
    waiting = core.consent.card(data.get("asking")) if isinstance(data.get("asking"), str) else None
    if waiting is None:
        cid = core.consent.request({"kind": KIND, "target": TARGET}, {"title": TITLE, "lines": list(LINES)}, floor=True)
        _write(core.state, {"asking": cid})
        waiting = core.consent.get(cid)
    return {"consent_id": waiting["consent_id"], "card": waiting["card"], "floor": waiting["floor"]}


def turn_off(core: Any) -> None:
    """At once: the token, its file and her Yes. A card still waiting is dropped, so a later Yes on it does nothing."""
    data = _read(core.state)
    core.tokens.revoke_outside_ai()
    key_path(core.state).unlink(missing_ok=True)
    cid = data.get("consent_id")
    if isinstance(cid, str) and cid:
        try:
            core.consent.revoke(cid)
        except Exception:  # noqa: BLE001 - the token is gone either way; the Yes alone opens nothing
            pass
    _write(core.state, {})
    audit_line(core, "outside_ai_off", actor="owner")


def launcher() -> tuple[str, list[str]]:
    """The program the outside app starts: this install's ``puffpai`` beside its Python, else that Python with the CLI."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").is_file():
        exe = exe.parent / "python.exe"        # a windowless Python can't be an MCP server's program
    name = "puffpai.exe" if os.name == "nt" else "puffpai"
    for folder in (exe.parent, exe.parent / "Scripts", exe.parent / "bin"):
        if (folder / name).is_file():
            return str(folder / name), ["mcp"]
    return str(exe), ["-m", "puffpai_core.cli", "mcp"]


def view(core: Any) -> dict:
    """What the Settings tile and ``puffpai mcp --setup`` show."""
    settle(core)
    on = is_on(core)
    data = _read(core.state)
    asking = None
    if not on and isinstance(data.get("asking"), str):
        asking = (core.consent.card(data["asking"]) or {}).get("consent_id")
    out: dict = {"on": on, "asking": asking, "consent": CONSENT, "per_minute": PER_MINUTE,
                 "line": ON_LINE if on else ASKING_LINE if asking else OFF_LINE, "setup": None, "snippet": ""}
    if on:
        command, args = launcher()
        server = {"command": command, "args": args, "env": {"PUFFPAI_STATE": str(Path(core.state).resolve())}}
        out["setup"] = server
        out["snippet"] = json.dumps({"mcpServers": {"buildbot": server}}, indent=2)
    return out


# -- the four requests ------------------------------------------------------------------------------------------------
class Limit:
    """At most *per_minute* requests in any 60 seconds, and one ask at a time."""

    def __init__(self, per_minute: int = PER_MINUTE, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute, self.clock = per_minute, clock
        self._lock = threading.Lock()
        self._times: list[float] = []
        self.asking = threading.Lock()

    def take(self) -> bool:
        now = self.clock()
        with self._lock:
            self._times = [t for t in self._times if now - t < 60.0]
            if len(self._times) >= self.per_minute:
                return False
            self._times.append(now)
            return True


def _gate():
    from .zone2.gate import production
    return production()


def apps(core: Any, keep: Callable[[str], str]) -> list[dict]:
    """Names and one-line descriptions, through the privacy screen. Never ids of keys, hosts, folders or status."""
    out = []
    for row in core.registry.list():
        if row.get("status") == "removed":
            continue
        line = " ".join(str(row.get("description") or "").split())[:200]
        out.append({"name": keep(str(row.get("name") or row.get("id") or ""))[:80], "description": keep(line)})
    return out


def public_search(core: Any, search: Callable[[str, int], Any] | None = None) -> Callable[[str, int], list[dict]]:
    """The library search, public items only: a hit counts only when its file is one the Core's own fetch wrote, with
    exactly the bytes it wrote (``zone1.fetched.written_by_fetch``) and a credit row. Anything else (her files, her linked
    folders, a fetched file she changed) is left out. No full path goes out: the file name and its credit only."""
    from . import wiring
    from .zone1 import fetched
    inner = search or wiring.knowledge_search(core)

    def find(query: str, limit: int) -> list[dict]:
        limit = max(1, min(int(limit or 5), SEARCH_MAX))
        out: list[dict] = []
        for hit in inner(str(query)[:QUERY_MAX], 50) or []:
            path = hit.get("path") if isinstance(hit, dict) else None
            credit = hit.get("from") if isinstance(hit, dict) else None
            if not path or not isinstance(credit, dict):
                continue
            try:
                data = Path(path).read_bytes()
            except OSError:
                continue
            if not fetched.written_by_fetch(core.state, path, data):
                continue
            out.append({"file": Path(path).name, "snippet": str(hit.get("snippet") or ""),
                        "from": {k: str(credit.get(k) or "") for k in ("source", "title", "url", "license")}})
            if len(out) >= limit:
                break
        return out
    return find


def library(core: Any, query: str, keep: Callable[[str], str], search: Callable | None = None) -> list[dict]:
    hits = public_search(core, search)(query, SEARCH_MAX)
    return [dict(h, snippet=keep(h["snippet"])) for h in hits]


def _outside_table():
    from .routines.turn import RoutineTable

    class OutsideTable(RoutineTable):
        """Only :data:`TOOLS` run, and only those are offered. A package's tool never runs, read-only or not."""

        def names(self) -> list[str]:
            return [n for n in self.inner.names() if n in TOOLS]

        def specs(self) -> list[dict]:
            return [t.spec() for t in (self.inner.find(n) for n in self.names()) if t is not None]

        def __len__(self) -> int:
            return len(self.names())

        def find(self, name: str):
            tool = self.inner.find(name)
            if tool is None:
                return None
            if tool.package or tool.name not in TOOLS or tool.changes:
                return self._stand_in(tool)
            return super().find(name)

        def _stand_in(self, tool):
            from dataclasses import replace

            from .routines.turn import NotInRoutine

            def refuse(args: dict, _ctx: dict) -> Any:
                self._note(tool.name, args)
                raise NotInRoutine(NOT_IN_TURN)
            return replace(tool, fn=refuse, changes=False, package=None, question=None, extra={})
    return OutsideTable


def outside_brain(brain: Any, search: Callable[[str, int], list[dict]], wanted: list[str]) -> Any:
    """A copy of the chat brain for one outside turn: the routine turn's copy (no Yes, nothing that changes runs, no
    Toolsmith), narrowed further: only :data:`TOOLS`, the public-only search, no pinned documents, no tool servers, no
    Checklist, and never real held values, as if the vault were locked."""
    from .routines.turn import routine_brain
    rb = routine_brain(brain, wanted, table=_outside_table())
    rb.search = search
    rb.pinned = None
    rb.outside = None
    rb.checklist = None
    rb.audit = None
    plain = rb._checked

    def checked(role: str = "chat"):
        s, gate, _real = plain(role)
        return s, gate, False                 # never the real values (D25): the answer leaves this computer
    rb._checked = checked
    return rb


def ask(brain: Any, question: str, search: Callable[[str, int], list[dict]]) -> dict:
    """One outside turn. ``{"text": the answer in the locked form, "empty"}``. Raises what ``Brain.turn`` raises."""
    wanted: list[str] = []
    rb = outside_brain(brain, search, wanted)
    got = rb.turn(question[:QUESTION_MAX], conversation=CONVERSATION, personal=False, asked_by="an outside AI app")
    said = [m for m in rb.store.load(CONVERSATION, limit=2) if m.get("role") == "assistant"]
    text = str(said[-1].get("content") or "") if said else ""
    return {"text": text, "empty": bool(got.get("empty")) or not text.strip()}


class LogRequests:
    """read_logs: one card per request, at most one waiting at a time. Each Yes gives one read, then it is used up.
    Kept in memory only: a restart forgets every request, so nothing is read after one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: dict[str, dict] = {}

    def waiting(self, consent: Any) -> str | None:
        with self._lock:
            for cid in list(self.items):
                if consent.card(cid) is not None:
                    return cid
                if (consent.get(cid) or {}).get("status") != "granted":
                    self.items.pop(cid, None)
        return None

    def add(self, cid: str, lines: int) -> None:
        with self._lock:
            self.items[cid] = {"lines": lines}

    def take(self, cid: str) -> dict | None:
        with self._lock:
            return self.items.pop(cid, None)

    def get(self, cid: str) -> dict | None:
        with self._lock:
            return self.items.get(cid)


def logs_card(lines: int) -> dict:
    return {"title": "Show your activity record to your outside AI app?",
            "lines": [f"Your outside AI app asks for the last {lines} lines of BuildBot's activity record: what "
                      "happened, by name and code, with no values.",
                      "Yes sends those lines to that app once. If that app uses a company's model, they leave your "
                      "computer.",
                      "No, or no answer in 10 minutes, sends nothing."]}


def read_logs(core: Any, requests: LogRequests, lines: Any, request_id: Any, wait_s: float = LOGS_WAIT_S) -> dict:
    """``{"state": "waiting" | "no" | "gone" | "sent", "said", "request"?, "lines"?}``. Lines go out only for a request
    whose own card she said Yes to, once."""
    if isinstance(request_id, str) and request_id:
        if requests.get(request_id) is None:
            return {"state": "gone", "said": LOGS_GONE}
        cid = request_id
    else:
        try:
            n = max(1, min(int(lines), LOG_LINES_MAX))
        except (TypeError, ValueError):
            n = 50
        cid = requests.waiting(core.consent)
        if cid is None:
            cid = core.consent.request({"kind": LOGS_KIND, "target": TARGET}, logs_card(n), floor=True)
            requests.add(cid, n)
    rec = core.consent.wait(cid, timeout_s=wait_s) or {}
    if rec.get("status") == "pending":
        return {"state": "waiting", "said": LOGS_WAITING.format(id=cid), "request": cid}
    item = requests.take(cid)
    if rec.get("status") != "granted" or core.consent.granted(cid) is None or item is None \
            or (rec.get("scope") or {}) != {"kind": LOGS_KIND, "target": TARGET}:
        return {"state": "no", "said": LOGS_NO}
    try:
        core.consent.revoke(cid)              # used up: one Yes, one read
    except Exception:  # noqa: BLE001 - it is already out of the requests, so it can't be read again
        pass
    from .zone3.service import for_app
    got = for_app(core.app).audit.read(item["lines"])
    return {"state": "sent", "said": f"The owner said Yes. The last {len(got)} lines, newest first.",
            "lines": [json.dumps(x, ensure_ascii=True, sort_keys=True) for x in got]}


__all__ = ["CONSENT", "KEY_FILE", "KIND", "LINES", "LOGS_KIND", "Limit", "LogRequests", "PER_MINUTE", "TOOLS", "apps",
           "ask", "is_on", "key_path", "library", "outside_brain", "public_search", "read_key", "read_logs", "settle",
           "turn_off", "turn_on", "view"]
