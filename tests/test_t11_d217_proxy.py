"""D217 round eight (7d): from an app, the Bridge proxy refuses this computer, the Docker host, the home network,
the cloud metadata address and the Core's own API port, whether the host is off the card (403, before any look-up)
or on it but answering an inside address (refused at the dial; a LAN grant can never name loopback or link-local).
Real sockets on 127.0.0.1, the real Proxy, names answered by a stub (never a resolver)."""

from __future__ import annotations

import base64
import socket

import pytest

from puffpai_core.zone3.proxy import Proxy
from z3helpers import grant, manifest, zone


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


class Listener:
    """Something listening on 127.0.0.1 (stands in for the Core's own API): it must never be reached."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]

    def reached(self) -> bool:
        try:
            c, _ = self.sock.accept()
            c.close()
            return True
        except OSError:
            return False

    def close(self):
        self.sock.close()


def _auth(url):
    userinfo = url.split("//", 1)[1].rsplit("@", 1)[0]
    return "Basic " + base64.b64encode(userinfo.encode()).decode()


def _send(port, head: bytes) -> bytes:
    s = socket.create_connection(("127.0.0.1", port), 5)
    s.settimeout(5)
    try:
        s.sendall(head)
        return s.recv(4096)
    except OSError:
        return b""
    finally:
        s.close()


def _proxy(state, answers, hosts):
    z = zone(state)
    grant(z, manifest(hosts=hosts))
    px = Proxy(z._proxy_decide, z.bridge.ledger, z.credentials, port=0, resolve=lambda h, p: list(answers(h)))
    return z, px, px.start()


@pytest.fixture
def core_api():
    lst = Listener()
    yield lst
    lst.close()


OFF_CARD = ["127.0.0.1:{api}", "localhost:{api}", "host.docker.internal:8421", "gateway.docker.internal:80",
            "192.168.1.10:80", "10.0.0.1:443", "169.254.169.254:80", "[::1]:{api}", "0.0.0.0:{api}",
            "metadata.google.internal:80"]


@pytest.mark.parametrize("target", OFF_CARD)
def test_an_inside_place_not_on_the_card_is_refused_before_any_look_up(target, state, core_api):
    looked: list = []
    z, px, port = _proxy(state, lambda h: looked.append(h) or ["127.0.0.1"], ["api.example.com:443"])
    try:
        t = target.format(api=core_api.port)
        auth = _auth(z.credentials.issue("freshtable"))
        r = _send(port, f"CONNECT {t} HTTP/1.1\r\nProxy-Authorization: {auth}\r\n\r\n".encode())
        assert r.startswith(b"HTTP/1.1 403"), (t, r[:60])
        host = t.rsplit(":", 1)[0].strip("[]")
        r = _send(port, f"GET http://{t}/latest/meta-data/ HTTP/1.1\r\nHost: {host}\r\nProxy-Authorization: {auth}"
                        "\r\n\r\n".encode())
        assert r.startswith((b"HTTP/1.1 403", b"HTTP/1.1 400")), (t, r[:60])
        assert not core_api.reached() and looked == []
    finally:
        px.stop()


@pytest.mark.parametrize("answer, code", [("127.0.0.1", "network_filter"), ("169.254.169.254", "inside_address"),
                                          ("192.168.1.10", "inside_address"), ("10.1.2.3", "inside_address"),
                                          ("172.17.0.1", "inside_address"), ("::1", "network_filter"),
                                          ("fe80::1", "inside_address")])
def test_a_host_on_the_card_that_answers_an_inside_address_is_never_dialled(answer, code, state, core_api):
    z, px, port = _proxy(state, lambda h: [answer], [f"api.example.com:{core_api.port}"])
    try:
        auth = _auth(z.credentials.issue("freshtable"))
        r = _send(port, f"CONNECT api.example.com:{core_api.port} HTTP/1.1\r\nProxy-Authorization: {auth}\r\n\r\n"
                  .encode())
        assert r.startswith(b"HTTP/1.1 502"), r[:60]
        assert not core_api.reached()
        assert any(x["code"] == code for x in z.bridge.ledger.read()), z.bridge.ledger.read()[-1:]
    finally:
        px.stop()


def test_a_lan_grant_can_never_name_loopback_or_link_local():
    from puffpai_core.zone3 import hosts
    for a in ("127.0.0.1", "::1", "169.254.169.254", "fe80::1", "0.0.0.0", "224.0.0.1", "255.255.255.255"):
        assert not hosts.is_private_address(a), a
    assert hosts.is_private_address("192.168.1.10") and hosts.is_private_address("10.0.0.1")
