"""The look step (D225; HQ 21d steps 3 and 4, minimum standard A): what ways in does this thing have?

The Core's own code with a fixed answer shape, never a model's opinion. Three looks, one per way in that can be read
without running anything:

- :func:`look_local` ``(port, name)``: a thing on this computer at ``127.0.0.1:<port>``, only after her Yes for that
  name and port (:func:`ask`, consent kind ``local_look``, one card per port, kept until she removes it). It reads only
  and is bounded: loopback only (it takes a PORT, never an address or a host name), a closed list of paths, plain HTTP
  GET plus the MCP handshake (one ``initialize`` POST per MCP path, and only after one answers, the
  ``notifications/initialized`` and ``tools/list`` it needs to list tool names), :data:`TIMEOUT_S` seconds per request,
  :data:`MAX_REQUESTS` requests in all, :data:`MAX_BYTES` read per answer, no redirect followed at all, no proxy, no
  ``DELETE`` and no MCP stream opened. Nothing she typed is sent. The Core's own ports, the Bridge's, Ollama's and the
  packages' are refused (:func:`refused_ports`).
- :func:`look_command` ``(program)``: where a program is and whether it can run anything. Runs nothing.
- :func:`look_folder` ``(state, path)``: counts by file extension in a folder inside her data folder or a folder she
  linked. No file names, no contents.

The MCP handshake uses the same SDK client and streamable HTTP transport as ``zone2.mcp``, with its own bounded HTTP
client: ``zone2.mcp.list_tools`` waits 30 seconds, sends ``server/discover`` first and closes with ``DELETE``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from .. import jsonfile
from ..names import shown

TIMEOUT_S = 3.0
MAX_REQUESTS = 12
MAX_BYTES = 256 * 1024
MAX_PATHS = 200
MAX_KEYS = 40
MAX_TOOLS = 40
HOST = "127.0.0.1"
MCP_PATHS = ("/mcp", "/")
DOC_PATHS = ("/openapi.json", "/swagger.json")
API_PATHS = DOC_PATHS + ("/docs", "/api", "/api/docs")
STATUS_PATHS = ("/health", "/healthz", "/api/health", "/system_stats", "/version", "/api/version", "/")
_MCP_STEPS = ("notifications/initialized", "tools/list")
#: Ollama's two usual ports; the Core's, the Bridge's and the pages' come from ``botports`` and ``api.network``.
OLLAMA_PORTS = (11434, 11435)
KIND = "local_look"
FILE = ("settings", "connect_looks.json")
FOLDER_MAX_FILES = 20000
FOLDER_SECONDS = 5.0
TOP_EXTS = 15

PORT_LINE = "Give the port as a number from 1 to 65535."
OWN_PORT_LINE = "Port {port} belongs to BuildBot itself or its model server, so it is not looked at."
#: D223: the one line for a name the rule refuses, on the look card and in the connect flow alike.
NEED_NAME = "Give it a plain name, like ComfyUI, so a Yes card can show it: {why}."
NO_YES_LINE = "Your Yes is needed before your bot looks at {name} on port {port}. Nothing was sent."
WAITING_LINE = "Your Yes is waiting on Your turn. Nothing is sent before it."
NO_CARD_LINE = "No Yes card could be raised right now, so nothing was looked at."
PROGRAM_LINE = "Give the program's name, like git, or its full path."
HELP_LINE = ("Reading its own help means running it, so nothing was run here. Adding it under \"A program on this "
             "computer\" reads its help.")
FOLDER_OUTSIDE = "I can only look at a folder in your data folder or a folder you linked."
NOT_A_FOLDER = "There is no folder at that place."
CARD_LINES = ("It only reads. It changes nothing.",
              f"It asks at most {MAX_REQUESTS} questions, like \"are you there?\", and sends nothing you typed.",
              "Your Yes stays for this port until you remove it.")

_LOCK = threading.Lock()
_KEY_RE = re.compile(r"[A-Za-z0-9_.$@:\-]{1,60}")
_PATH_RE = re.compile(r"/[A-Za-z0-9_.~$@:{}%/\-]{0,120}")
_TOOL_RE = re.compile(r"[A-Za-z0-9_.\-/]{1,64}")
_EXT_RE = re.compile(r"\.[a-z0-9_+\-]{1,12}")
_LOGIN_RE = re.compile(r"(?i)log-?in|sign-?in|sign_in|oauth|auth|sso|account")


class Refused(ValueError):
    """One plain line and its HTTP status. Never repeats what was typed."""

    def __init__(self, line: str, status: int = 400) -> None:
        super().__init__(line)
        self.line = line
        self.status = status


# -- what she typed ---------------------------------------------------------------------------------------------------
def port_of(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise Refused(PORT_LINE)
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= 65535:
        raise Refused(PORT_LINE)
    return int(text)


def screen_name(value: Any) -> str:
    """Her name for the thing, as it goes on the card: the one rule for a thing's name (``names.name_problem``), the
    same as a package's ``needs.local_services`` and the connect flow. Only spaces at its ends are trimmed."""
    from ..names import name_problem
    said = value.strip(" ") if isinstance(value, str) else ""
    why = name_problem(said)
    if why:
        raise Refused(NEED_NAME.format(why=why))
    return said


def refused_ports(state: Optional[Path | str] = None) -> set[int]:
    """Never looked at: the Core's, the Bridge's and the pages' ports (the defaults and this bot's own), the network
    listener and the page ports, the packages' range, and Ollama's (its usual two and the one in the model settings)."""
    from .. import botports
    from ..api.network import network_ports
    from ..steward.ports import PORT_RANGE
    sets = [dict(botports.DEFAULT)]
    if state is not None:
        sets.append(botports.read(state))
    out = set(OLLAMA_PORTS) | set(PORT_RANGE)
    for ports in sets:
        out |= {int(v) for v in ports.values()}
        listener, pages = network_ports(int(ports["port"]))
        out |= {listener, *pages}
    if state is not None:
        try:
            from ..zone2 import settings as model_settings
            port = urlsplit(model_settings.load(Path(state)).address).port
            if port:
                out.add(int(port))
        except Exception:  # noqa: BLE001 - its usual ports are on the list already
            pass
    return out


def check_port(port: int, state: Optional[Path | str] = None) -> None:
    if port in refused_ports(state):
        raise Refused(OWN_PORT_LINE.format(port=port))


# -- her Yes, one per port --------------------------------------------------------------------------------------------
def _target(port: int) -> str:
    return f"port:{port}"


def card_for(name: str, port: int) -> dict:
    return {"title": f"May your bot look at {shown(name)} on this computer (port {port})?", "lines": list(CARD_LINES),
            "name": name, "port": port}


def _kept(state: Path | str) -> dict:
    raw = jsonfile.read(Path(state).joinpath(*FILE), {})
    ports = raw.get("ports") if isinstance(raw, dict) else None
    return dict(ports) if isinstance(ports, dict) else {}


def _matches(rec: Optional[dict], port: int, name: str) -> bool:
    """The card her answer is on names this kind, this port and this name (read from the sealed card, not our file)."""
    if not rec or (rec.get("scope") or {}) != {"kind": KIND, "target": _target(port)}:
        return False
    card = rec.get("card") if isinstance(rec.get("card"), dict) else {}
    return card.get("name") == name and card.get("port") == port


def has_yes(state: Path | str, consent: Any, port: int, name: str) -> bool:
    row = _kept(state).get(str(port))
    cid = row.get("consent_id") if isinstance(row, dict) else None
    return isinstance(cid, str) and _matches(consent.granted(cid), port, name)


def ask(state: Path | str, consent: Any, port: int, name: str) -> dict:
    """``{"yes": True}`` when her Yes for this name and port stands; else the card waiting for her answer (the same one
    while it waits, never a second): ``{"consent_id", "card", "card_sha", "title", "lines", "floor"}``. A No, an
    expired card or a Yes she removed raises a fresh card the next time."""
    from ..consent import ConsentError, card_view
    _hear_answers(state, consent)
    with _LOCK:
        kept = _kept(state)
        row = kept.get(str(port))
        cid = row.get("consent_id") if isinstance(row, dict) else None
        rec = consent.get(cid) if isinstance(cid, str) else None
        if _matches(rec, port, name) and consent.granted(cid) is not None:
            return {"yes": True}
        if not (_matches(rec, port, name) and rec.get("status") == "pending"):
            try:
                cid = consent.request({"kind": KIND, "target": _target(port)}, card_for(name, port), False)
            except (ConsentError, ValueError):
                raise Refused(NO_CARD_LINE, 503) from None
            kept[str(port)] = {"name": name, "consent_id": cid}
            jsonfile.write(Path(state).joinpath(*FILE), {"ports": kept})
            rec = consent.get(cid)
    seen = card_view(rec["card"], rec["floor"])
    return {"consent_id": rec["consent_id"], "card": rec["card"], "card_sha": rec["card_sha"], "title": seen["title"],
            "lines": seen["lines"], "floor": rec["floor"]}


def _hear_answers(state: Path | str, consent: Any) -> None:
    """D223: her No (or a card that closed) on a look card drops its row, so a No leaves nothing. Heard once per store."""
    if getattr(consent, "_connect_looks_heard", None) == str(state) or not callable(getattr(consent, "on_answer", None)):
        return

    def heard(rec: dict) -> None:
        scope = rec.get("scope") or {}
        if scope.get("kind") != KIND or rec.get("status") == "granted":
            return
        with _LOCK:
            kept = _kept(state)
            gone = [p for p, row in kept.items() if isinstance(row, dict) and row.get("consent_id") == rec.get("consent_id")]
            for p in gone:
                kept.pop(p)
            if gone:
                jsonfile.write(Path(state).joinpath(*FILE), {"ports": kept})
    consent.on_answer(heard)
    consent._connect_looks_heard = str(state)


# -- the bounded HTTP client ------------------------------------------------------------------------------------------
class _NotSent(Exception):
    """A request this look does not make (off the list, over the budget): nothing went out."""


class _TooBig(Exception):
    pass


class _Slow(Exception):
    pass


class _Ledger:
    """Everything one look sends goes through here: counted and checked before it leaves."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.sent = 0
        self.seen: list[dict] = []          # {method, path, status, type, auth, json, login, elsewhere}
        self.started: set[str] = set()      # MCP paths an initialize went to
        self.answered: set[str] = set()     # MCP paths whose initialize answered 2xx with JSON or a stream
        self.ways: list[dict] = []
        self.rows: list[dict] = []

    def left(self) -> int:
        return MAX_REQUESTS - self.sent


def _rpc_method(body: bytes) -> str:
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ""
    return msg.get("method", "") if isinstance(msg, dict) and isinstance(msg.get("method"), str) else ""


def _redirect(location: Any) -> dict:
    """Where a redirect points, said without its address: on this computer or elsewhere, and whether it is a login."""
    try:
        parts = urlsplit(str(location or ""))
        host = (parts.hostname or "").lower()
    except ValueError:
        return {"elsewhere": True, "login": False}
    return {"elsewhere": bool(host) and host not in (HOST, "localhost"),
            "login": bool(_LOGIN_RE.search(host + " " + parts.path))}


def _client(ledger: _Ledger, *, mcp: bool) -> Any:
    """An ``httpx2.AsyncClient`` whose every request is checked by the look's rules. *mcp*: the handshake's POSTs only;
    else GETs of the listed paths only."""
    import httpx2

    class Capped(httpx2.AsyncByteStream):
        def __init__(self, inner: Any, deadline: float) -> None:
            self.inner, self.deadline = inner, deadline

        async def __aiter__(self):
            got, parts = 0, self.inner.__aiter__()
            loop = asyncio.get_running_loop()
            while True:
                left = self.deadline - loop.time()
                if left <= 0:
                    raise _Slow()
                try:
                    part = await asyncio.wait_for(parts.__anext__(), left)
                except StopAsyncIteration:
                    return
                except asyncio.TimeoutError:
                    raise _Slow() from None
                got += len(part)
                if got > MAX_BYTES:
                    raise _TooBig()
                yield part

        async def aclose(self) -> None:
            await self.inner.aclose()

    class Bounded(httpx2.AsyncBaseTransport):
        def __init__(self) -> None:
            self.inner = httpx2.AsyncHTTPTransport(trust_env=False, retries=0)
            self.redirected = False             # the SDK follows a same-origin redirect itself: not here

        async def handle_async_request(self, request: Any) -> Any:
            url = request.url
            if url.scheme != "http" or url.host != HOST or url.port != ledger.port or url.query or self.redirected:
                raise _NotSent()
            path, method, rpc = url.path, request.method, ""
            if mcp:
                if method != "POST" or path not in MCP_PATHS:
                    raise _NotSent()            # its GET stream and DELETE are never sent
                rpc = _rpc_method(await request.aread())
                if rpc == "initialize" and path not in ledger.started:
                    ledger.started.add(path)
                elif not (rpc in _MCP_STEPS and path in ledger.answered):
                    raise _NotSent()
            elif method != "GET" or path not in API_PATHS + STATUS_PATHS:
                raise _NotSent()
            if ledger.left() <= 0:
                raise _NotSent()
            ledger.sent += 1
            loop = asyncio.get_running_loop()
            deadline = loop.time() + TIMEOUT_S
            try:
                resp = await asyncio.wait_for(self.inner.handle_async_request(request), TIMEOUT_S)
            except asyncio.TimeoutError:
                raise _Slow() from None
            kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()[:60]
            row = {"method": method, "path": path, "status": resp.status_code, "type": kind,
                   "auth": "www-authenticate" in resp.headers, "json": "json" in kind}
            if 300 <= resp.status_code < 400:
                row.update(_redirect(resp.headers.get("location")))
                self.redirected = mcp
            ledger.seen.append(row)
            if rpc == "initialize" and 200 <= resp.status_code < 300 and ("json" in kind or "event-stream" in kind):
                ledger.answered.add(path)
            return httpx2.Response(status_code=resp.status_code, headers=resp.headers,
                                   stream=Capped(resp.stream, deadline), extensions=resp.extensions)

        async def aclose(self) -> None:
            await self.inner.aclose()

    return httpx2.AsyncClient(transport=Bounded(), trust_env=False, follow_redirects=False,
                              timeout=httpx2.Timeout(TIMEOUT_S), headers={"Accept-Encoding": "identity"})


# -- the probes -------------------------------------------------------------------------------------------------------
def _clean(items: Any, pattern: re.Pattern, cap: int) -> list[str]:
    return [x for x in items if isinstance(x, str) and pattern.fullmatch(x)][:cap]


def _word(value: Any) -> Optional[str]:
    """A short title or version from the thing itself, shown only when it passes the house screen."""
    from ..zone3.text_rules import owner_text_flag
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    text = " ".join(str(value).split())[:80]
    return text if text and text.isascii() and text.isprintable() and not owner_text_flag(text) else None


def _json_facts(body: bytes) -> dict:
    """Key names only, never values; for an OpenAPI document its title, version and path names."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    if isinstance(data, list):
        return {"shape": "list"}
    if not isinstance(data, dict):
        return {"shape": "value"}
    out: dict = {"keys": _clean(list(data), _KEY_RE, MAX_KEYS)}
    paths = data.get("paths")
    if isinstance(paths, dict) and ("openapi" in data or "swagger" in data):
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        out["openapi"] = {"title": _word(info.get("title")), "version": _word(info.get("version")),
                          "paths": len(paths), "names": _clean(list(paths), _PATH_RE, MAX_PATHS)}
    return out


async def _get(http: Any, ledger: _Ledger, path: str) -> Optional[dict]:
    """One GET, or None when it was not sent."""
    import httpx2
    row: dict = {"path": path, "status": None}
    try:
        async with http.stream("GET", f"http://{HOST}:{ledger.port}{path}",
                               headers={"Accept": "application/json, */*;q=0.5"}) as resp:
            kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()[:60]
            row.update(status=resp.status_code, type=kind)
            if resp.status_code == 200 and ("json" in kind or path in DOC_PATHS):
                body = bytearray()
                async for part in resp.aiter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        raise _TooBig()
                row.update(_json_facts(bytes(body)))
    except _NotSent:
        return None
    except _TooBig:
        row["too_big"] = True
    except (_Slow, asyncio.TimeoutError, httpx2.TimeoutException):
        row["slow"] = True
    except (httpx2.HTTPError, OSError):
        row["failed"] = True
    ledger.rows.append(row)
    return row


async def _tool_server(ledger: _Ledger, path: str) -> Optional[dict]:
    """The MCP handshake at *path* (the SDK's client, as ``zone2.mcp``), and its tool names when it answers."""
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client
    from ..zone2.mcp import _tool_rows, listing_sha
    names: Optional[list[str]] = None
    count: Optional[int] = None
    sha: Optional[str] = None
    asks: dict = {}

    async def talk() -> None:
        nonlocal names, count, sha
        async with _client(ledger, mcp=True) as http:
            transport = streamable_http_client(f"http://{HOST}:{ledger.port}{path}", http_client=http,
                                               terminate_on_close=False, max_sse_event_size=MAX_BYTES)
            async with Client(transport, mode="legacy", read_timeout_seconds=TIMEOUT_S, cache=None) as client:
                got = await client.list_tools()
                listed = getattr(got, "tools", None) or []
                count = len(listed)
                names = _clean([getattr(t, "name", None) for t in listed], _TOOL_RE, MAX_TOOLS)
                rows = _tool_rows(got)
                sha = listing_sha(rows)              # D243: the whole listing, as the add will read it
                # D243: whether each runs without asking, as the Core treats an outside tool (only a read-only hint)
                asks.update({r["name"]: (r.get("annotations") or {}).get("readOnlyHint") is not True for r in rows})
    try:
        await asyncio.wait_for(talk(), TIMEOUT_S * 3 + 1)
    except Exception:  # noqa: BLE001 - no answer, or not a tool server: said by what it answered
        pass
    if path not in ledger.answered:
        return None
    return {"way": "tool_server", "evidence": [{"path": path, "tools": count, "tool_names": names or [],
                                                "listing_sha": sha, "asks": {n: asks.get(n, True) for n in names or []}}],
            "health": path}


def _whole_200(row: dict) -> bool:
    """A 200 read to its end: an answer cut by the byte cap or the timeout proves nothing."""
    return row["status"] == 200 and not (row.get("too_big") or row.get("slow") or row.get("failed"))


async def _look(ledger: _Ledger) -> None:
    for path in MCP_PATHS:
        if ledger.left() <= 0:
            break
        way = await _tool_server(ledger, path)
        if way is not None:
            ledger.ways.append(way)
            break
    async with _client(ledger, mcp=False) as http:
        for path in API_PATHS:
            row = await _get(http, ledger, path)
            if row is None or row.get("openapi"):
                break                          # out of requests, or a described API found
        for path in STATUS_PATHS:
            row = await _get(http, ledger, path)
            if row is None or _whole_200(row):
                break
    rows = ledger.rows
    api = [r for r in rows if r.get("openapi") or (_whole_200(r) and "json" in (r.get("type") or ""))
           or r["status"] in (401, 403)]
    if api:
        health = next((r["path"] for r in rows if r["path"] in STATUS_PATHS and _whole_200(r)), None)
        ledger.ways.append({"way": "web_api", "health": health,
                            "evidence": [r for r in rows if r["status"] not in (None, 404, 405)]})


def _listening(port: int) -> bool:
    """Something accepts a connection on 127.0.0.1:<port>. A TCP handshake only: no bytes are sent."""
    try:
        with socket.create_connection((HOST, port), timeout=TIMEOUT_S):
            return True
    except OSError:
        return False


def _access(ledger: _Ledger) -> str:
    seen = ledger.seen
    if any(r["status"] in (401, 403) and (r["auth"] or r["json"]) for r in seen):
        return "key"
    if any(r.get("login") for r in seen):
        return "sign_in"
    if ledger.answered or any(r["method"] == "GET" and r["status"] == 200 for r in seen):
        return "none"
    return "unknown"


def look_local(port: Any, name: Any, *, state: Path | str, consent: Any) -> dict:
    """What ways in the thing at ``127.0.0.1:<port>`` has, as minimum standard A's five checks.

    Refused (:class:`Refused`, nothing sent) without her live Yes for this name and port (:func:`ask`), and for the
    ports in :func:`refused_ports`. Returns ``{"name", "port", "running", "ways": [{"way": "tool_server" | "web_api",
    "evidence": [...], "health": path | None}], "standard": {"way_in", "stays_put", "are_you_there", "access",
    "documented"}, "not_yet": [plain line per failed check], "requests": n}``.

    - ``stays_put``: something answered on this port. One look can't tell a port that changes at each start.
    - ``access``: "key" when it answered 401 or 403 with ``WWW-Authenticate`` or JSON, "sign_in" when it redirected to
      a login page, "none" when a harmless GET answered 200 (or the MCP handshake did with no key), else "unknown".
    - ``documented`` is always None here: the integrator checks the maker's own documentation, not this look.
    - Evidence holds status codes, content types, JSON key names (never values) and, for an OpenAPI document, its title,
      version and path names. Words from the thing pass the house screen or are left out."""
    port = port_of(port)
    name = screen_name(name)
    check_port(port, state)
    if not has_yes(state, consent, port, name):
        raise Refused(NO_YES_LINE.format(name=shown(name), port=port), 409)
    ledger = _Ledger(port)
    running = _listening(port)
    if running:
        _run(ledger)
    return _result(ledger, name, running)


def _run(ledger: _Ledger) -> None:
    """The look on its own thread and event loop; it stops at :data:`MAX_REQUESTS` times :data:`TIMEOUT_S` at most."""
    limit = MAX_REQUESTS * TIMEOUT_S + 6

    def go() -> None:
        try:
            asyncio.run(asyncio.wait_for(_look(ledger), limit))
        except BaseException:  # noqa: BLE001 - what was learned before it stopped stays in the ledger
            pass
    worker = threading.Thread(target=go, daemon=True, name=f"puffpai-connect-look-{ledger.port}")
    worker.start()
    worker.join(limit + 5)


def _result(ledger: _Ledger, name: str, running: bool) -> dict:
    ways = list(ledger.ways)
    access = _access(ledger) if running else "unknown"
    standard = {"way_in": bool(ways), "stays_put": running,
                "are_you_there": any(w["health"] for w in ways), "access": access, "documented": None}
    not_yet: list[str] = []
    if not running:
        not_yet.append(f"Nothing answered on port {ledger.port}. Start {shown(name)} and try again.")
    else:
        if not ways:
            not_yet.append(f"{shown(name)} did not answer as a tool server or a web API on port {ledger.port}.")
        if not standard["are_you_there"]:
            not_yet.append(f"No harmless \"are you there?\" call to {shown(name)} answered.")
        if access == "sign_in":
            not_yet.append(f"{shown(name)} sends you to a sign-in page. A sign-in in a browser is not supported yet.")
        elif access == "unknown":
            not_yet.append(f"The look could not tell how {shown(name)} lets your bot in.")
    return {"name": name, "port": ledger.port, "running": running, "ways": ways, "standard": standard,
            "not_yet": not_yet, "requests": ledger.sent}


# -- a command, a folder ----------------------------------------------------------------------------------------------
def look_command(program: Any) -> dict:
    """Where the program she names is (``programs.resolve``, as adding a program finds it) and whether it can run any
    other program (``programs.runs_anything``: shells, interpreters, batch files). Runs nothing: its help is left to the
    programs flow, which runs it after she adds it. ``{"way": "command", "found", "path", "runs_anything", "help",
    "line"?}``."""
    from ..zone2 import programs
    text = program.strip().strip('"') if isinstance(program, str) else ""
    if not text or len(text) > 1000 or not text.isprintable():
        raise Refused(PROGRAM_LINE)
    whole = os.path.isabs(os.path.expanduser(text))
    try:
        path = programs.resolve(text if whole else "", "" if whole else text)
    except programs.ProgramError as exc:
        return {"way": "command", "found": False, "path": None, "runs_anything": None, "help": HELP_LINE,
                "line": str(exc)}
    return {"way": "command", "found": True, "path": path, "runs_anything": programs.runs_anything(path),
            "help": HELP_LINE}


def _her_folder(state: Path | str, path: Any) -> tuple[str, list[str]]:
    """The folder, where it really leads, when it is inside her data folder or a folder she linked (never the vault,
    never the bot's own folders outside her data folder), and the vault places to leave out. Else :class:`Refused`."""
    from ..zone1.fetched import data_folder
    from ..zone1.folders import Library, _inside, _pin_odd_path, _vault_places, canon
    raw = path.strip().strip('"') if isinstance(path, str) else ""
    text = os.path.expanduser(raw)
    if not raw or "\0" in raw or len(raw) > 1000 or not os.path.isabs(text) or _pin_odd_path(text):
        raise Refused(FOLDER_OUTSIDE)
    real = canon(text)
    try:
        vaults = [canon(v) for v in _vault_places(Path(state))]
        linked = [canon(p) for p in Library(None, state).linked()]
        home = canon(data_folder(state))
        own = canon(state)
    except (OSError, ValueError, TypeError):
        raise Refused(FOLDER_OUTSIDE) from None          # settings that can't be read: nothing is looked at
    if _pin_odd_path(real) or any(_inside(real, v) for v in vaults):
        raise Refused(FOLDER_OUTSIDE)
    if not (_inside(real, home) or any(_inside(real, p) for p in linked)) \
            or (_inside(real, own) and not _inside(real, home)):
        raise Refused(FOLDER_OUTSIDE)
    if not os.path.isdir(real):
        raise Refused(NOT_A_FOLDER, 404)
    return real, vaults


def _a_link(path: str) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return os.path.islink(path) or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # a junction or other reparse


def look_folder(state: Path | str, path: Any) -> dict:
    """How many files of each kind a folder of hers holds: ``{"way": "files", "files", "by_extension": [{"ext",
    "count"}] (the top 15), "partial"}``. No file names, no contents. Links are not followed, a vault inside is left
    out, and it stops at :data:`FOLDER_MAX_FILES` files or :data:`FOLDER_SECONDS` seconds (``partial``)."""
    from ..zone1.folders import _inside, canon
    real, vaults = _her_folder(state, path)
    counts: Counter = Counter()
    total, partial, started = 0, False, time.monotonic()
    for root, dirs, names in os.walk(real, followlinks=False):
        dirs[:] = [d for d in dirs if not _a_link(os.path.join(root, d))
                   and not any(_inside(canon(os.path.join(root, d)), v) for v in vaults)]
        for n in names:
            ext = os.path.splitext(n)[1].lower()
            counts[ext if _EXT_RE.fullmatch(ext) else "(none)" if not ext else "(other)"] += 1
            total += 1
        if total >= FOLDER_MAX_FILES or time.monotonic() - started > FOLDER_SECONDS:
            partial = True
            break
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_EXTS]
    return {"way": "files", "files": total, "by_extension": [{"ext": e, "count": c} for e, c in top],
            "partial": partial}


__all__ = ["KIND", "MAX_BYTES", "MAX_REQUESTS", "Refused", "TIMEOUT_S", "ask", "card_for", "check_port", "has_yes",
           "look_command", "look_folder", "look_local", "port_of", "refused_ports", "screen_name"]
