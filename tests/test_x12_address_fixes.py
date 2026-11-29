"""X12 as written, on the brain's one path: a redirect is never followed, a refused address gets no adapter and is
never asked, and ``address_kind`` judges an address as urllib will call it. Every server here is a fake on a port the
OS picks; a socket to any other host fails the test."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from puffpai_core.api import create_app
from puffpai_core.zone2 import models
from puffpai_core.zone2 import settings as ms
from puffpai_core.zone2.embedder import OllamaEmbedder
from puffpai_core.zone2.errors import BrainError
from puffpai_core.zone2.ollama import OllamaRuntime
from puffpai_core.zone2.settings import _ask_version as REAL_ASK_VERSION      # before the autouse stub

OUTSIDE = "203.0.113.9"


@pytest.fixture
def dialed(monkeypatch):
    """Every host a socket was opened to. Only this computer is really dialed; anything else fails the test."""
    seen, real = [], socket.create_connection

    def dial(address, *a, **kw):
        seen.append(address[0])
        if address[0] not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"a socket to {address[0]}")
        return real(address, *a, **kw)
    monkeypatch.setattr(socket, "create_connection", dial)
    return seen


@pytest.fixture
def redirector():
    """A local model server that answers every call with a 302 to an outside host."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _moved(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(302)
            self.send_header("Location", f"http://{OUTSIDE}:18081{self.path}")
            self.send_header("Content-Length", "0")
            self.end_headers()
        do_GET = do_POST = _moved
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_a_redirect_from_the_model_server_is_never_followed(redirector, dialed):
    assert REAL_ASK_VERSION(redirector) is False and ms._has_model(redirector, "qwen3.5:9b") is False
    rt = OllamaRuntime(redirector, timeout_s=3)
    assert rt.state("qwen3.5:9b")["state"] == "error" and rt.is_available() is False
    for stream in (None, lambda _t: None):
        with pytest.raises(BrainError) as err:
            rt.chat([{"role": "user", "content": "hi"}], model="qwen3.5:9b", on_token=stream)
        assert "the model server sent something unreadable" in err.value.message and err.value.retry is False
    assert OllamaEmbedder(redirector, "nomic-embed-text").is_available() is False      # the same one opener
    assert dialed and set(dialed) == {"127.0.0.1"}


def test_a_refused_address_in_the_file_gets_no_adapter_and_is_never_asked(state, dialed, monkeypatch):
    from puffpai_core.wiring import WizardModels
    monkeypatch.setattr(ms, "_ask_version", REAL_ASK_VERSION)
    ms.path(state).parent.mkdir(parents=True, exist_ok=True)
    ms.path(state).write_text(json.dumps({"address": "http://8.8.8.8:18081", "model": "m"}), encoding="utf-8")
    app = create_app(state)
    core = app.extensions["puffpai"]
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    device = {"Authorization": "Bearer " + core.tokens.issue_device("laptop")}
    c = app.test_client()
    got = c.get("/v1/model", headers=owner)
    assert got.status_code == 200 and got.json["state"] == {"model": "m", "reason": ms.NOT_LOCAL, "state": "error"}
    got = c.get("/v1/models", headers=device)
    assert got.status_code == 200 and got.json["problem"] == ms.NOT_LOCAL and got.json["installed"] == []
    got = c.put("/v1/model", headers=device, json={"model": "other"})
    assert got.status_code == 503 and ms.NOT_LOCAL in got.json["error"] and ms.load(state).model == "m"
    with pytest.raises(ValueError, match=ms.NOT_LOCAL):
        models.runtime_for(ms.load(state))
    assert WizardModels(state).pull("m") == ms.NOT_LOCAL and models.installed(state) == []
    assert "8.8.8.8" not in dialed


@pytest.mark.parametrize("address", ["http://evil.example\\@127.0.0.1:18081", "http://127.0.0.1@evil.example/",
                                     "http://user:pw@127.0.0.1:11434", "http://127.0.0.1\\.evil.example:18081",
                                     "http://127.0.0.1\t:18081", "http://[::1%25eth0]:11434", "http://:11434",
                                     "http://127.0.0.1:x.evil.com:80", "http://localhost:8.8.8.8:80",
                                     "http://192.168.1.50:x.evil.com:80"])
def test_an_address_urllib_would_read_differently_is_refused(address):
    for lan in ([], ["127.0.0.1", "192.168.1.50"]):
        assert ms.address_kind(address, lan) == "refused"


ACCEPTED = {"http://127.0.0.1:11434": "local", "http://localhost:11434/": "local", "http://LOCALHOST:11434": "local",
            "http://[::1]:11434": "local", "https://127.0.0.1:11434": "local", "http://127.0.0.1:11434/api?x=1": "local",
            "http://127.0.0.1": "local", "http://localhost": "local", "http://192.168.1.50:8080": "lan",
            "http://192.168.1.50": "lan"}


def test_the_addresses_accepted_before_still_are_and_are_what_is_dialled():
    import http.client
    import urllib.request
    from urllib.parse import urlsplit
    for address, kind in ACCEPTED.items():
        assert ms.address_kind(address, ["192.168.1.50"]) == kind, address
        dialled = http.client.HTTPConnection(urllib.request.Request(address).host).host
        assert dialled.lower() == urlsplit(address).hostname, address           # the judged host is the one dialled
    assert ms.address_kind("http://192.168.1.51:8080", ["192.168.1.50"]) == "refused"
    assert ms.address_kind("http://8.8.8.8:80") == "refused"
