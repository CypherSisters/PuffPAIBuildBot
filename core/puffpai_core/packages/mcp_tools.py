"""Read a package's tool list from its own MCP server (02: ``list_tools`` is the source of truth).

The Core calls the package's MCP endpoint with the package's own
``PUFFPAI_TOKEN`` (``Authorization: Bearer``); the endpoint must refuse calls
without it (``refuses_without_token`` checks that, for ``puffpai check`` item 4
and the floor suite). Stdio servers are started on demand for the call and
end with it. Uses the official ``mcp`` SDK (v2 ``Client``).

The brain's own MCP client (tool calls, lane L2) is separate; this module only lists.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..steward.steward import fill, split_command


class McpError(RuntimeError):
    pass


def endpoint(manifest: dict, values: dict[str, str]) -> tuple[str, Any] | None:
    """``("http", url)`` or ``("stdio", argv)`` from ``abilities.mcp``, placeholders filled; None if none."""
    mcp = (manifest.get("abilities") or {}).get("mcp")
    if not mcp:
        return None
    if mcp["transport"] == "http":
        return "http", fill(mcp["url"], values)
    command = mcp["command"]
    argv = split_command(command) if isinstance(command, str) else list(command)
    return "stdio", [fill(a, values) for a in argv]


async def _list(target: Any, token: str | None, env: dict | None, cwd: str | None, timeout_s: float) -> list[dict]:
    import anyio
    from mcp import Client, StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client
    from .. import mcp_http

    with anyio.fail_after(timeout_s):
        if isinstance(target, str):
            headers = {"Authorization": f"Bearer {token}"} if token else None
            async with mcp_http.client(headers=headers) as http:
                async with Client(streamable_http_client(target, http_client=http)) as client:
                    result = await client.list_tools()
        else:
            if cwd:                                  # git never looks above the package folder (gitfence)
                from ..steward.gitfence import ceiling
                env = {**(env or {}), "GIT_CEILING_DIRECTORIES": ceiling(cwd)}
            params = StdioServerParameters(command=target[0], args=list(target[1:]), env=env, cwd=cwd)
            async with Client(params) as client:
                result = await client.list_tools()
    out = []
    for tool in result.tools:
        notes = tool.annotations
        out.append({
            "name": tool.name,
            "description": (tool.description or "").strip(),
            "input_schema": tool.input_schema or {},
            "read_only": getattr(notes, "read_only_hint", None) if notes else None,
            "destructive": getattr(notes, "destructive_hint", None) if notes else None,
        })
    return out


def list_tools(manifest: dict, values: dict[str, str], token: str | None, *, env: dict | None = None,
               cwd: Path | str | None = None, timeout_s: float = 20) -> list[dict]:
    """``[{name, description, input_schema, read_only, destructive}]``. Raises :class:`McpError`."""
    ep = endpoint(manifest, values)
    if ep is None:
        raise McpError("It has no MCP server (abilities.mcp).")
    kind, target = ep
    boxed = None
    if kind == "stdio" and cwd:                      # D199: an app tried in a Docker box answers from its box only
        from ..zone3 import box_app
        command = manifest["abilities"]["mcp"]["command"]
        try:
            boxed = box_app.stdio(cwd, manifest, manifest.get("origin"),
                                  split_command(command) if isinstance(command, str) else list(command))
        except box_app.BoxedApp as exc:
            raise McpError(str(exc)) from None
        if boxed is not None:
            target, env = boxed[0], {**(env or {}), **boxed[1](), **({"PUFFPAI_TOKEN": token} if token else {})}
    if kind == "stdio" and boxed is None:            # Steward's no-shell rule, as for every program the Core starts
        from ..steward import noshell
        try:
            target = noshell.resolve(target)
        except noshell.NoShell as exc:
            raise McpError(f"Its MCP server was not started: {exc.reason}") from None
    try:
        return asyncio.run(_list(target, token, env if kind == "stdio" else None,
                                 str(cwd) if cwd else None, timeout_s))
    except BaseException as exc:  # the SDK raises exception groups; any failure is "no tools"
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise McpError(f"Its MCP server did not list its tools ({_first(exc)}).") from None


def _first(exc: BaseException) -> str:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return type(exc).__name__ + (f": {exc}" if str(exc) else "")


NEW_REVISION = "2026-07-28"     # no initialize, no sessions; the version rides on each request
OLD_REVISION = "2025-06-18"     # the initialize handshake


def refuses_without_token(url: str, timeout_s: float = 10) -> bool:
    """True when an MCP call with no credential is refused with HTTP 401 or 403.

    Two probes, both with no token, sharing one ``timeout_s``. First a new-revision
    ``server/discover`` (``MCP-Protocol-Version`` and ``Mcp-Method`` headers). A 401 or 403 is a
    refusal; a 2xx carrying a JSON-RPC ``result`` means it answered without a token, so False at
    once. Anything else (400, 404, 405, a JSON-RPC error, a redirect, no answer) proves nothing,
    so an old-style ``initialize`` follows, and only a 401 or 403 to it counts. Redirects are
    never followed: a refusal must come from this address itself.
    """
    deadline = time.monotonic() + timeout_s
    discover = {"jsonrpc": "2.0", "id": 1, "method": "server/discover",
                "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": NEW_REVISION,
                                     "io.modelcontextprotocol/clientInfo": _CLIENT_INFO,
                                     "io.modelcontextprotocol/clientCapabilities": {}}}}
    new_headers = {"MCP-Protocol-Version": NEW_REVISION, "Mcp-Method": "server/discover"}
    status, answered = _probe(url, discover, new_headers, deadline)
    if status in (401, 403):
        return True
    if answered:
        return False
    initialize = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": OLD_REVISION, "capabilities": {}, "clientInfo": _CLIENT_INFO}}
    status, _ = _probe(url, initialize, {}, deadline)
    return status in (401, 403)


_CLIENT_INFO = {"name": "puffpai-check", "version": "1"}
_PROBE_BODY_MAX = 64 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None              # the 3xx itself comes back as an HTTPError: not a refusal


def _probe(url: str, message: dict, headers: dict[str, str], deadline: float) -> tuple[int | None, bool]:
    """``(HTTP status, answered with a result)`` for one tokenless POST; ``(None, False)`` with no answer."""
    left = deadline - time.monotonic()
    if left <= 0:
        return None, False
    req = urllib.request.Request(url, data=json.dumps(message).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream", **headers})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=left) as resp:
            return resp.status, 200 <= resp.status < 300 and _answered(resp)
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code, False
    except OSError:
        return None, False


def _answered(resp: Any) -> bool:
    """Whether a JSON or event-stream body holds a JSON-RPC message with a ``result``.

    Reads line by line, so a stream the server holds open after its answer is not waited out."""
    lines: list[bytes] = []
    seen = 0
    try:
        while seen < _PROBE_BODY_MAX:
            line = resp.readline(_PROBE_BODY_MAX - seen)
            if not line:
                break
            seen += len(line)
            lines.append(line)
            if line.startswith(b"data:") and _has_result(line[5:]):
                return True
    except OSError:
        pass
    return _has_result(b"".join(lines))


def _has_result(raw: bytes) -> bool:
    try:
        msg = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return False
    return any(isinstance(one, dict) and "result" in one and "error" not in one
               for one in (msg if isinstance(msg, list) else [msg]))


__all__ = ["McpError", "endpoint", "list_tools", "refuses_without_token"]
