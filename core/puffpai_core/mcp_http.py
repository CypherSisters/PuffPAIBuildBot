"""The one HTTP client the Core hands the MCP SDK (zone2 tool calls and the package checker's tool list).

Built here, not with the SDK's private HTTP client helper (``create_mcp_http_client``), which can
vanish in any release. Same effective settings as that helper in ``mcp`` 2.3.0: 30 seconds to connect,
write and wait for a pooled connection, 300 seconds to read (a server may hold a stream open), and no
redirect following by the client itself. The SDK's streamable HTTP transport follows a redirect only
while it stays on the endpoint's own origin (``streamable_http_client``, ``http_client=``), whatever
the client says. ``httpx2`` comes with ``mcp`` 2.x, and the transport takes an ``httpx2.AsyncClient``.
"""

from __future__ import annotations

from typing import Any

TIMEOUT_S = 30.0          # connect, write, pool
READ_TIMEOUT_S = 300.0    # a server may hold a response stream open


def client(headers: dict[str, str] | None = None) -> Any:
    """A fresh ``httpx2.AsyncClient`` for one MCP connection. Use it as an async context manager."""
    import httpx2
    kwargs: dict[str, Any] = {"timeout": httpx2.Timeout(TIMEOUT_S, read=READ_TIMEOUT_S), "follow_redirects": False}
    if headers is not None:
        kwargs["headers"] = headers
    return httpx2.AsyncClient(**kwargs)


__all__ = ["client"]
