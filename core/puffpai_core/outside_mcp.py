"""``puffpai mcp``: the MCP server an outside AI app starts (D11, D184). Stdio, the way desktop AI apps add a server.

It holds no power of its own. Each tool call goes to this bot's running Core on 127.0.0.1 with the outside-AI token
(``<bot>/settings/outside_ai.key``, written by the Core only after the owner's Yes), and nothing else: never the
terminal key (``terminal.json`` is not read), never an owner key, never a proxy. Off, or the bot not running: every call
answers one plain sentence and sends nothing. Which bot: ``PUFFPAI_STATE`` (the setup the Core shows names it), else the
usual bot folder. Its port: from the bot's own lock note, which says which port its running Core holds.

``puffpai mcp --setup`` and ``puffpai mcp --off`` are the terminal's way to turn it on or off: the same routes as the
Settings tile, through the running Core with this computer's terminal key, and turning on still needs her Yes with her
PIN on the card (floor-level, D29), so no program can turn it on by itself.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import outside_ai

OFF = ("Outside AI apps are turned off on this BuildBot, so it can't answer. The owner can turn them on in BuildBot's "
       "Settings, under Outside AI apps.")
NOT_RUNNING = "BuildBot is not running, so it can't answer. Start BuildBot, then ask again."
FAILED = "BuildBot did not answer that ({why}). Nothing else was sent."
ASK_TIMEOUT_S = 600.0
CALL_TIMEOUT_S = 60.0
LOGS_TIMEOUT_S = outside_ai.LOGS_WAIT_S + 30.0

INSTRUCTIONS = ("This is the owner's BuildBot, a private AI bot on her own computer. You may ask it questions, search "
                "the public books and articles it downloaded, and list its apps. You can't change anything on it. "
                "read_logs asks the owner each time, and sends nothing until she says Yes.")

#: No proxy, ever: the token goes to 127.0.0.1 and nowhere else, whatever HTTP_PROXY the outside app sets.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Link:
    """This bot's Core, as the outside-AI token sees it. *opener*, *port_of*: tests' stand-ins."""

    def __init__(self, state: Path | str, opener: Any = None, port_of: Callable[[Path], int | None] | None = None) -> None:
        self.state = Path(state)
        self.opener = opener or _OPENER
        self.port_of = port_of or _running_port

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = CALL_TIMEOUT_S) -> tuple[bool, Any]:
        """``(True, the JSON answer)``, or ``(False, one plain sentence)``."""
        token = outside_ai.read_key(self.state)
        if token is None:
            return False, OFF
        port = self.port_of(self.state)
        if not port:
            return False, NOT_RUNNING
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{int(port)}{path}", data=data, method=method,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return True, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                return False, OFF                 # turned off: the token was taken back
            try:
                said = json.loads(exc.read().decode("utf-8")).get("error")
            except (ValueError, AttributeError, OSError):
                said = None
            return False, str(said or FAILED.format(why=f"HTTP {exc.code}"))
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            return False, NOT_RUNNING
        except ValueError:
            return False, FAILED.format(why="an answer that was not JSON")


def _running_port(state: Path) -> int | None:
    """The port this bot's running Core holds, from its lock note (``corelock``), or None when no Core holds it."""
    from . import corelock
    info = corelock.holder(state)
    try:
        port = int((info or {}).get("port") or 0)
    except (TypeError, ValueError):
        return None
    return port if port > 0 and (info or {}).get("kind") == corelock.CORE else None


def _lines_of_hits(hits: list) -> str:
    if not hits:
        return "Nothing in the public library matched."
    out = []
    for h in hits:
        credit = h.get("from") or {}
        head = " ".join(x for x in (str(credit.get("title") or h.get("file") or ""),
                                    f"({credit.get('source')})" if credit.get("source") else "") if x)
        out.append(f"- {head}\n  {str(h.get('snippet') or '').strip()}"
                   + (f"\n  {credit['url']} ({credit.get('license') or 'license not given'})" if credit.get("url") else ""))
    return "\n".join(out)


def build(state: Path | str, link: Link | None = None):
    """The MCP server, with its four tools. Each is read-only on the bot (MCP annotations say so)."""
    from mcp.server.mcpserver import MCPServer
    from mcp_types import ToolAnnotations
    link = link or Link(state)
    server = MCPServer("buildbot", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    @server.tool(annotations=read_only)
    def ask_bot(question: str) -> str:
        """Ask the owner's bot one question. It answers with its own brain, reading only its app list and the public
        library. It never changes anything and never reads the owner's private things."""
        ok, got = link.call("POST", "/v1/outside-ai/ask", {"question": question}, timeout=ASK_TIMEOUT_S)
        if not ok:
            return got
        return str(got.get("text") or "") if not got.get("empty") else "The bot gave no answer."

    @server.tool(annotations=read_only)
    def search_library(query: str) -> str:
        """Search the public books and articles the bot downloaded (Wikipedia, Project Gutenberg and the like). Never
        the owner's own files."""
        ok, got = link.call("GET", "/v1/outside-ai/library?" + urllib.parse.urlencode({"q": query}))
        return _lines_of_hits(got.get("hits") or []) if ok else got

    @server.tool(annotations=read_only)
    def list_apps() -> str:
        """The apps and tools installed on the bot: names and one-line descriptions."""
        ok, got = link.call("GET", "/v1/outside-ai/apps")
        if not ok:
            return got
        apps = got.get("apps") or []
        if not apps:
            return "Nothing is installed on this bot yet."
        return "\n".join(f"- {a.get('name')}" + (f": {a['description']}" if a.get("description") else "") for a in apps)

    @server.tool(annotations=read_only)
    def read_logs(lines: int = 50, request: str = "") -> str:
        """The last lines of the bot's activity record. Every request asks the owner on her screen first, and nothing
        is sent until she says Yes. If she has not answered yet, call again with the request id you were given."""
        body: dict = {"lines": lines}
        if request:
            body["request"] = request
        ok, got = link.call("POST", "/v1/outside-ai/logs", body, timeout=LOGS_TIMEOUT_S)
        if not ok:
            return got
        if got.get("state") != "sent":
            return str(got.get("said") or outside_ai.LOGS_NO)
        return str(got.get("said") or "") + "\n" + "\n".join(str(x) for x in got.get("lines") or [])

    return server


def serve() -> int:
    """``puffpai mcp``: the stdio server, for this bot (``PUFFPAI_STATE``, else the usual folder)."""
    from .paths import state_dir
    build(state_dir()).run("stdio")
    return 0


# -- the terminal's way to turn it on or off ---------------------------------------------------------------------------
def command(args: Any) -> int:
    if not (args.setup or args.off):
        return serve()
    from . import cli
    info = cli._terminal()
    if info is None:
        print("BuildBot is not running. Start it, then run this again.")
        return 1
    if args.off:
        status, view = cli._call(info, "PUT", "/v1/outside-ai", {"on": False})
        print("Outside AI apps are off. Any app you connected can't reach your bot any more." if status == 200
              else f"Not changed: {view.get('error') if isinstance(view, dict) else view}")
        return 0 if status == 200 else 1
    status, body = cli._call(info, "PUT", "/v1/outside-ai", {"on": True})
    if status == 202:
        cli._show_card(body["card"], body["floor"])
        answer, factor, pin = cli._ask_yes(body["floor"])
        from .consent import card_sha
        status, rec = cli._call(info, "POST", f"/v1/consent/{body['consent_id']}/answer",
                                {"answer": answer, "factor": factor, "pin": pin, "card_sha": card_sha(body["card"])})
        if status != 200:
            print("Your answer was not taken:")
            cli._problems(rec)
            return 1
        if answer == "no":
            print("Outside AI apps stay off.")
            return 0
    elif status != 200:
        print("Not changed:")
        cli._problems(body)
        return 1
    status, view = cli._call(info, "GET", "/v1/outside-ai")
    if status != 200 or not isinstance(view, dict) or not view.get("on"):
        print("Outside AI apps are still off.")
        return 1
    print(view["line"])
    print(view["snippet"])
    return 0


__all__ = ["Link", "NOT_RUNNING", "OFF", "build", "command", "serve"]
