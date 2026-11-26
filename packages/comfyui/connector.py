"""The part every connector shares (D224). The same file in every connector template; never edited per integration.

A connector is a ``kind: tool`` package. Its ``server.py`` (one per way in) reads ``connector.json`` beside it, and
this file serves what it makes: MCP (JSON-RPC over HTTP) at ``/mcp`` and ``GET /health``, on 127.0.0.1 only, every
route refusing a request without this package's own PUFFPAI_TOKEN (D48d), as ``packages/office`` does.

- :func:`problems`: the rules both files must meet, the same at start and in ``python server.py --check``. The server
  will not start while there is one, so ``puffpai check`` fails it too.
- Every answer is at most 64 KB, cut with a plain note.
- ``/health`` answers 200 while this server runs and says in its body whether the thing answered. A 503 there would
  make the Core restart the connector, then mark it broken, only because the thing was not started yet.

Standard library only. Copyright (c) 2026 Cypher Sisters. Apache-2.0 License.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

CAP = 64 * 1024
MAX_ABILITIES = 8
MAX_BODY = 1024 * 1024
NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}
MCP_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


class Refused(Exception):
    """One plain line for the owner: nothing was done."""


def read_json(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        got = json.load(f)
    if not isinstance(got, dict):
        raise ValueError(f"{os.path.basename(path)} must be one JSON object.")
    return got


def cap(text: str) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= CAP:
        return text
    return raw[:CAP].decode("utf-8", "ignore") + "\n[Cut off at 64 KB: the answer was longer than that.]"


def what(manifest: dict) -> str:
    return str((manifest.get("reach") or {}).get("what") or manifest.get("name") or "It")


def args_problems(where: str, args: Any) -> list[str]:
    if not isinstance(args, dict):
        return [f"{where}.args must be an object of name -> {{type, does}}."]
    out = []
    for name, spec in args.items():
        if not NAME_RE.fullmatch(str(name)):
            out.append(f"{where}.args: {name!r} must be lower case letters, digits and '_'.")
        elif not isinstance(spec, dict) or spec.get("type") not in TYPES or not str(spec.get("does") or "").strip():
            out.append(f"{where}.args.{name} needs a type ({', '.join(TYPES)}) and a plain 'does' sentence.")
    return out


def problems(abilities: Any, manifest: dict, way: str) -> list[str]:
    """What the abilities and puffpai.json must agree on, for every way in. Empty means none."""
    if not isinstance(abilities, list) or not abilities:
        return ["connector.json needs a list of abilities."]
    out = []
    if len(abilities) > MAX_ABILITIES:
        out.append(f"A connector has {MAX_ABILITIES} abilities at most; this one has {len(abilities)}.")
    seen: set[str] = set()
    for i, a in enumerate(abilities):
        where = f"abilities[{i}]"
        if not isinstance(a, dict):
            out.append(f"{where} must be an object.")
            continue
        name = str(a.get("name") or "")
        if not NAME_RE.fullmatch(name) or name in seen:
            out.append(f"{where}.name must be a new name of lower case letters, digits and '_'.")
        seen.add(name)
        if len(str(a.get("does") or "").strip()) < 8:
            out.append(f"{where}.does must be one plain sentence saying what it does.")
        if not isinstance(a.get("changes"), bool):
            out.append(f"{where}.changes must be true or false.")
        out += args_problems(where, a.get("args", {}))
    reach = manifest.get("reach") if isinstance(manifest.get("reach"), dict) else {}
    if reach.get("way") != way:
        out.append(f'puffpai.json needs "reach": {{"way": "{way}", "what": ...}}.')
    marked = {str(a.get("name")) for a in abilities if isinstance(a, dict) and a.get("changes") is True}
    listed = set((manifest.get("abilities") or {}).get("changes") or [])
    if marked != listed:
        out.append("abilities.changes in puffpai.json must list exactly the abilities marked \"changes\": true in "
                   f"connector.json ({', '.join(sorted(marked)) or 'none'}).")
    return out


def checked_args(spec: dict, given: Any) -> dict:
    """The arguments as declared: no unknown one, none missing (unless "optional"), each of its type."""
    if not isinstance(given, dict):
        raise Refused("The arguments must be an object.")
    for name in given:
        if name not in spec:
            raise Refused(f"It takes no argument called {name}.")
    out = {}
    for name, s in spec.items():
        if name not in given or given[name] is None:
            if not s.get("optional"):
                raise Refused(f"Say the {name}.")
            continue
        value = given[name]
        want = TYPES[s["type"]]
        if not isinstance(value, want) or (s["type"] != "boolean" and isinstance(value, bool)):
            raise Refused(f"The {name} must be a {s['type']}.")
        out[name] = value
    return out


def input_schema(spec: dict) -> dict:
    props = {n: {"type": s["type"], "description": s["does"]} for n, s in spec.items()}
    need = [n for n, s in spec.items() if not s.get("optional")]
    return {"type": "object", "properties": props, "required": need, "additionalProperties": False}


def tool_list(abilities: list[dict]) -> list[dict]:
    return [{"name": a["name"], "description": a["does"], "inputSchema": input_schema(a.get("args", {})),
             "annotations": {"readOnlyHint": not a["changes"], "destructiveHint": a.get("method") == "DELETE"}}
            for a in abilities]


def mcp_answer(name: str, abilities: list[dict], call: Callable[[str, dict], str], msg: Any) -> dict | None:
    method = msg.get("method") if isinstance(msg, dict) else None
    mid = msg.get("id") if isinstance(msg, dict) else None
    if mid is None and method:
        return None                                          # a notification

    def ok(result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        asked = (msg.get("params") or {}).get("protocolVersion")
        return ok({"protocolVersion": asked if asked in MCP_VERSIONS else MCP_VERSIONS[0],
                   "capabilities": {"tools": {}}, "serverInfo": {"name": name, "version": "1"}})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tool_list(abilities)})
    if method == "tools/call":
        params = msg.get("params") or {}
        tool = params.get("name")
        if tool not in {a["name"] for a in abilities}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "No such tool."}}
        try:
            return ok({"content": [{"type": "text", "text": cap(call(tool, params.get("arguments") or {}))}]})
        except Refused as exc:
            return ok({"content": [{"type": "text", "text": cap(str(exc))}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "No such method."}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    token = ""
    name = "connector"
    abilities: list = []
    call: Callable = staticmethod(lambda tool, args: "")
    health: Callable = staticmethod(lambda: {})

    def log_message(self, fmt, *args):                       # quiet; the Core keeps the logs it needs
        pass

    def _json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _length(self) -> int:
        raw = self.headers.get("Content-Length") or "0"
        if not raw.isascii() or not raw.isdigit() or int(raw) > MAX_BODY:
            raise ValueError("bad length")
        return int(raw)

    def _refused(self) -> bool:
        """Every route needs the token, checked before anything else is read."""
        got = self.headers.get("Authorization", "")
        got = got[7:] if got.lower().startswith("bearer ") else ""
        if self.token and hmac.compare_digest(got.encode(), self.token.encode()):
            return False
        try:
            n = self._length()
            if n:
                self.rfile.read(n)
        except (ValueError, OSError):
            self.close_connection = True
        self._json(401, {"error": "This connector needs its PuffPAI token."})
        return True

    def do_GET(self):
        if self._refused():
            return
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._json(200, {"ok": True, **type(self).health()})
        self._json(405 if path == "/mcp" else 404, {"error": "Nothing here."})

    do_HEAD = do_GET

    def do_POST(self):
        if self._refused():
            return
        if self.path.split("?", 1)[0] != "/mcp":
            return self._json(404, {"error": "Nothing here."})
        try:
            n = self._length()
            msg = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except (ValueError, UnicodeDecodeError):
            self.close_connection = True
            return self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Not JSON."}})
        try:
            answer = mcp_answer(self.name, self.abilities, type(self).call, msg)
        except Exception as exc:  # noqa: BLE001 - said by its kind, never its text
            answer = {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                      "error": {"code": -32603, "message": f"The connector stopped on this call ({type(exc).__name__})."}}
        if answer is None:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(200, answer)


def make_server(port: int, token: str, name: str, abilities: list[dict], call: Callable[[str, dict], str],
                health: Callable[[], dict]) -> ThreadingHTTPServer:
    """The server, bound to 127.0.0.1 only. Call serve_forever(); stop with shutdown()."""
    handler = type("ConnectorHandler", (Handler,), {"token": token or "", "name": name, "abilities": abilities,
                                                    "call": staticmethod(call), "health": staticmethod(health)})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def main(folder: str, build: Callable[[dict, dict, dict], Any], argv: list[str] | None = None) -> int:
    """``python server.py [--port N] [--check]``. *build(connector, manifest, env)* returns an object with
    ``problems()``, ``abilities``, ``call(tool, args)`` and ``health()``."""
    p = argparse.ArgumentParser(description="A PuffPAI connector")
    p.add_argument("--port", type=int, default=int(os.environ.get("PUFFPAI_PORT") or 0))
    p.add_argument("--check", action="store_true", help="say whether connector.json and puffpai.json agree, then stop")
    args = p.parse_args(argv)
    try:
        conn = read_json(os.path.join(folder, "connector.json"))
        manifest = read_json(os.path.join(folder, "puffpai.json"))
        thing = build(conn, manifest, dict(os.environ))
        found = thing.problems()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        found = [f"connector.json or puffpai.json can't be read: {exc}"]
    if found:
        for line in found:
            print(line)
        return 1
    if args.check:
        print("connector.json and puffpai.json agree.")
        return 0
    if not args.port:
        p.error("PuffPAI starts a connector with PUFFPAI_PORT (or --port) set.")
    server = make_server(args.port, os.environ.get("PUFFPAI_TOKEN", ""), str(manifest.get("id") or "connector"),
                         thing.abilities, thing.call, thing.health)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
