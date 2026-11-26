"""Lane t11: the tokenless probe speaks both MCP revisions and counts only 401 or 403 as a refusal;
the Core builds its own MCP HTTP client instead of the SDK's private helper."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from puffpai_core import mcp_http
from puffpai_core.packages import mcp_tools

REPO = Path(__file__).resolve().parents[1]
RESULT = {"jsonrpc": "2.0", "id": 1, "result": {"supportedVersions": ["2026-07-28"]}}
NO_METHOD = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}}


def _serve(answer):
    """A stub on 127.0.0.1, port 0. ``answer(method, headers)`` gives ``(status, body dict or None, extra headers)``."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            seen.append((msg.get("method"), {k.lower(): v for k, v in self.headers.items()}))
            status, body, extra = answer(msg.get("method"), self.headers)
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(status)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, seen


@pytest.fixture
def stub():
    started = []

    def start(answer):
        server, thread, seen = _serve(answer)
        started.append((server, thread))
        return f"http://127.0.0.1:{server.server_address[1]}/mcp", seen
    yield start
    for server, thread in started:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _new_only(check_token):
    def answer(method, headers):
        if method != "server/discover" or headers.get("MCP-Protocol-Version") != "2026-07-28":
            return 400, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "initialize is gone"}}, None
        if check_token and not headers.get("Authorization"):
            return 401, None, {"WWW-Authenticate": "Bearer"}
        return 200, RESULT, None
    return answer


def test_new_revision_server_that_refuses_counts(stub):
    url, seen = stub(_new_only(check_token=True))
    assert mcp_tools.refuses_without_token(url) is True
    method, headers = seen[0]
    assert method == "server/discover" and headers["mcp-method"] == "server/discover"
    assert headers["mcp-protocol-version"] == "2026-07-28" and "authorization" not in headers


def test_new_revision_server_that_answers_without_a_token_fails(stub):
    url, seen = stub(_new_only(check_token=False))
    assert mcp_tools.refuses_without_token(url) is False
    assert [m for m, _h in seen] == ["server/discover"]          # a clear fail: no second probe


def test_old_revision_server_that_refuses_initialize_counts(stub):
    url, seen = stub(lambda method, _h: (401, None, None) if method == "initialize" else (400, NO_METHOD, None))
    assert mcp_tools.refuses_without_token(url) is True
    assert [m for m, _h in seen] == ["server/discover", "initialize"]
    assert all("authorization" not in h for _m, h in seen)


@pytest.mark.parametrize("status", [400, 404, 405, 500])
def test_a_non_auth_error_is_never_a_refusal(stub, status):
    url, seen = stub(lambda _m, _h: (status, None, None))
    assert mcp_tools.refuses_without_token(url) is False
    assert [m for m, _h in seen] == ["server/discover", "initialize"]


def test_a_json_rpc_error_body_is_not_a_refusal(stub):
    url, _seen = stub(lambda _m, _h: (200, NO_METHOD, None))
    assert mcp_tools.refuses_without_token(url) is False


def test_a_json_rpc_error_on_discover_falls_back_to_initialize(stub):
    url, _seen = stub(lambda method, _h: (401, None, None) if method == "initialize" else (200, NO_METHOD, None))
    assert mcp_tools.refuses_without_token(url) is True


def test_old_server_answering_initialize_fails(stub):
    url, _seen = stub(lambda method, _h: (200, RESULT, None) if method == "initialize" else (404, None, None))
    assert mcp_tools.refuses_without_token(url) is False


def test_a_redirect_to_a_refusing_address_is_not_a_refusal(stub):
    other, other_seen = stub(lambda _m, _h: (401, None, None))
    url, _seen = stub(lambda _m, _h: (307, None, {"Location": other}))
    assert mcp_tools.refuses_without_token(url) is False
    assert other_seen == []                                     # never followed


def test_nothing_listening_is_not_a_refusal():
    server, thread, _seen = _serve(lambda _m, _h: (401, None, None))
    port = server.server_address[1]
    server.shutdown()
    server.server_close()
    thread.join(5)
    assert mcp_tools.refuses_without_token(f"http://127.0.0.1:{port}/mcp", timeout_s=3) is False


def test_the_core_client_keeps_the_sdk_defaults():
    import httpx2
    http = mcp_http.client(headers={"X-Probe": "1"})
    try:
        assert isinstance(http, httpx2.AsyncClient)
        assert http.follow_redirects is False
        t = http.timeout
        assert (t.connect, t.write, t.pool, t.read) == (30.0, 30.0, 30.0, 300.0)
        assert http.headers["X-Probe"] == "1"
    finally:
        import asyncio
        asyncio.run(http.aclose())


def test_no_core_file_uses_the_sdks_private_http_helper():
    hits = [str(p.relative_to(REPO)) for p in (REPO / "core" / "puffpai_core").rglob("*.py")
            if "_httpx_utils" in p.read_text(encoding="utf-8")]
    assert hits == []
