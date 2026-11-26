"""D223 fix round (the verifier's findings): a service's name is a name, the bypass watch tells an accepted connection
from an outbound one by the table, and the web API connector goes through the Bridge.

Stand-in servers on free ports, real child processes for the watch, a real Zone 3 proxy for the connector. No Docker,
no internet, never port 8188.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time

import pytest

from conftest import HELLO, REPO
from test_d224_connectors import _thing
from z3helpers import HttpUpstream, zone
from puffpai_core.consent import card_sha, card_view
from puffpai_core.consent.shown import local_lines
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.packages.manager import PackageManager, what_changed
from puffpai_core.steward.steward import no_proxy
from puffpai_core.zone3 import bypass
from puffpai_core.zone3.bypass import Conn, find_bypass, tcp_table

PID = "comfy-link"


def manifest_named(name: str) -> dict:
    data = json.loads((HELLO / "puffpai.json").read_text(encoding="utf-8"))
    data.update(id=PID, name="Comfy Link")
    data["needs"] = {"hosts": [], "local_services": [{"name": name, "port": 9000}]}
    return data


# -- 1. the name is a name ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "ComfyUI\n", "ComfyUI\r", "Comfy\u2028UI", "Comfy\tUI", "Comfy\x1bUI", "Comfy\x00UI", "ComfyUI\u00a0",
    "ComfyUI. It may read all files", "ComfyUI (port 8188", "ComfyUI; rm -rf /", "C:\\Windows", "ComfyUI!!!",
    "Comfy  UI", " ComfyUI", "ComfyUI ", "Comfy\u0336UI", "\u0645\u0631\u062d\u0628\u0627", "x" * 41, "",
    "everything", "Anything", "all", "this computer", "The Internet", "BuildBot", "core", "the Bridge", "Vault",
    "Drawbridge", "Toolsmith", "Steward", "BuildBot Core", "PuffPAI", "my Vault keys",
])
def test_a_name_that_is_not_a_plain_name_is_refused(name):
    assert manifest_mod.validate(manifest_named(name)), repr(name)


@pytest.mark.parametrize("name", ["ComfyUI", "Stable Diffusion", "n8n", "Home-Assistant_2", "C++", "A", "x" * 40,
                                  "Coreline"])
def test_a_plain_name_is_kept(name):
    assert manifest_mod.validate(manifest_named(name)) == [], name


def test_the_name_is_in_quotation_marks_on_every_card_line():
    card = PackageManager._card(manifest_named("ComfyUI"), "local:x", None, "t", None)
    assert local_lines(card) == ['It will talk to a program on this computer at port 9000. This package calls it "ComfyUI".']
    card["drawbridge"] = {"line": "ok"}
    assert 'It will talk to a program on this computer at port 9000. This package calls it "ComfyUI".' in card_view(card)["lines"]
    new = manifest_named("ComfyUI")
    new["needs"]["local_services"].append({"name": "Stand-in", "port": 9001})
    changed = what_changed(manifest_named("ComfyUI"), new)
    assert changed["local_services"]["added"] == ['port 9001 (this package calls it "Stand-in")']
    lines = local_lines(PackageManager._card(new, "local:x", None, "t", PID, changed))
    assert lines[-1].startswith('New programs on this computer it asks to talk to: port 9001 (this package calls it "Stand-in").')


# -- 2. the bypass watch: accepted or outbound, by the table ----------------------------------------------------------------

def C(pid, lport, rport, state="established", local="127.0.0.1", remote="127.0.0.1"):
    return Conn(pid, local, lport, remote, rport, state)


def L(pid, port, local="127.0.0.1"):
    return Conn(pid, local, port, "::" if ":" in local else "0.0.0.0", 0, "listen")


CORE = {8420, 8421}


def allowed(port):
    return port in CORE


def test_the_verifiers_same_port_tricks_are_caught():
    job, other, T = 100, 7, 9100
    service = [L(other, T), C(other, T, 50000)]
    trick6 = service + [L(job, 50000, "::1"), C(job, 50000, T)]          # listens [::1]:S, dials from 127.0.0.1:S
    trick0 = service + [L(job, 50000, "0.0.0.0"), C(job, 50000, T)]      # listens 0.0.0.0:R, dials from 127.0.0.1:R
    for table in (trick6, trick0):
        assert [c.remote_port for c in find_bypass([job], table, allowed)] == [T]


def test_an_accepted_core_connection_is_not_a_bypass_whoever_in_the_job_holds_it():
    job, worker, core = 100, 101, 1
    # its listener is held by one process, the accepted connection by a worker
    worker_holds = [L(job, 18500), C(worker, 18500, 50001), C(core, 50001, 18500)]
    assert find_bypass([job, worker], worker_holds, allowed) == []
    # its listener has closed; the accepted connection lives on
    closed = [C(job, 18501, 50002), C(core, 50002, 18501)]
    assert find_bypass([job], closed, allowed) == []


def test_its_own_listeners_count_on_any_address_family_and_wildcard_and_the_core_ports_are_allowed():
    job, helper = 100, 102
    own = [L(helper, 9400, "::"), C(job, 50003, 9400), C(helper, 9400, 50003),          # dual-stack wildcard, a child's
           L(job, 9401, "::1"), C(job, 50004, 9401, local="::1", remote="::1"),
           L(1, 8420), C(job, 50005, 8420)]                                                # the Core's API
    assert find_bypass([job, helper], own, allowed) == []
    # a granted port, dialled straight, is not on the list any more: only the proxy dials it
    granted = [L(7, 9500), C(job, 50006, 9500)]
    assert [c.remote_port for c in find_bypass([job], granted, allowed)] == [9500]
    # a program whose owner can't be seen (another user's) is not the package's
    hidden = [L(0, 9600, "0.0.0.0"), C(job, 50007, 9600)]
    assert [c.remote_port for c in find_bypass([job], hidden, allowed)] == [9600]


def test_zone3_no_longer_lets_a_package_dial_a_granted_port_straight(state):
    from test_d223_local_services import FakeSteward, Rows, install_yes
    rows = Rows()
    z = zone(state, registry=rows)
    rows.lists(PID, 9100)
    install_yes(z, PID, [9100])
    z.bridge.open()
    steward = FakeSteward(1, port=18501)
    assert not z.loopback_ok(steward, PID, 9100)
    for port in (8421, 18419, 18501):
        assert z.loopback_ok(steward, PID, port)


TRICKS = r"""
import socket, sys, time
T = int(sys.argv[1])
keep, said = [], []
try:
    l6 = socket.socket(socket.AF_INET6); l6.bind(("::1", 0)); l6.listen(1); s = l6.getsockname()[1]
    a = socket.socket(); a.bind(("127.0.0.1", s)); a.connect(("127.0.0.1", T)); keep += [l6, a]; said.append(s)
except OSError:
    said.append(0)
try:
    l0 = socket.socket(); l0.bind(("127.0.0.1", 0)); l0.listen(1); r = l0.getsockname()[1]
    b = socket.socket(); b.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    b.bind(("127.0.0.1", r)); b.connect(("127.0.0.1", T)); keep += [l0, b]; said.append(r)
except OSError:
    said.append(0)
print(" ".join(map(str, said)), flush=True)
time.sleep(30)
"""

SERVE_ONCE = r"""
import socket, time
l = socket.socket(); l.bind(("127.0.0.1", 0)); l.listen(1)
print(l.getsockname()[1], flush=True)
c, _ = l.accept(); l.close()
print("closed", flush=True)
time.sleep(30)
"""


def _py(code, *args):
    exe = getattr(sys, "_base_executable", None) or sys.executable
    return subprocess.Popen([exe, "-I", "-c", code, *map(str, args)], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)


def _service():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    return s


@pytest.mark.skipif(not bypass.ports.has_tcp_table(), reason="no TCP table on this kind of computer")
def test_the_tricks_are_caught_for_real():
    svc = _service()
    child = _py(TRICKS, svc.getsockname()[1])
    try:
        ports = [int(x) for x in child.stdout.readline().split()]
        if not any(ports):
            pytest.skip("this computer let neither trick bind")
        time.sleep(0.3)
        hits = find_bypass([child.pid], tcp_table(), allowed)
        for p in ports:
            if p:
                assert any(h.local_port == p and h.remote_port == svc.getsockname()[1] for h in hits), (p, hits)
    finally:
        child.kill()
        child.wait(10)
        svc.close()


@pytest.mark.skipif(not bypass.ports.has_tcp_table(), reason="no TCP table on this kind of computer")
def test_an_accepted_connection_after_its_listener_closed_is_left_alone_for_real():
    child = _py(SERVE_ONCE)
    try:
        port = int(child.stdout.readline())
        core = socket.create_connection(("127.0.0.1", port), timeout=5)
        assert child.stdout.readline().strip() == b"closed"
        time.sleep(0.3)
        rows = tcp_table()
        assert any(c.pid == child.pid and c.local_port == port and c.state == "established" for c in rows)
        assert find_bypass([child.pid], rows, allowed) == []
        core.close()
    finally:
        child.kill()
        child.wait(10)


# -- 3. the web API connector goes through the Bridge ---------------------------------------------------------------------

@pytest.fixture
def thing_behind_the_bridge(state, tmp_path, monkeypatch):
    from test_d223_local_services import Rows, install_yes
    rows = Rows()
    z = zone(state, registry=rows)
    up = HttpUpstream()
    proxy = z.start_proxy(0)
    rows.lists(PID, up.port)
    install_yes(z, PID, [up.port])
    z.bridge.open()
    base = f"http://127.0.0.1:{up.port}"
    cred = z.credentials.issue(PID).rsplit(":", 1)[0] + f":{proxy}"
    for k in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.setenv(k, cred)
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(k, no_proxy("http://127.0.0.1:18419", 18555))

    def conn(c):
        c["base"] = base

    def man(m):
        m["reach"] = {"way": "web_api", "what": "Stand-in", "address": base}
        m["needs"]["local_services"] = [{"name": "Stand-in", "port": up.port}]
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn, manifest=man)
    try:
        yield z, up, t
    finally:
        z.stop()
        up.close()


def test_the_connector_call_is_in_the_outside_log_as_a_program_on_this_computer(thing_behind_the_bridge):
    z, up, t = thing_behind_the_bridge
    assert t.call("status", {}) == "pong"
    assert len(up.got) == 1 and up.got[0].startswith(b"GET / HTTP/1.1")
    lines = [x for x in z.bridge.ledger.read() if x.get("port") == up.port]
    assert lines and all(x["host"] == "127.0.0.1" and x["via"] == "proxy" and x["outcome"] == "done" for x in lines)


@pytest.mark.parametrize("how", ["closed", "off"])
def test_a_closed_bridge_or_her_off_stops_the_connector_with_a_plain_line(thing_behind_the_bridge, how):
    from puffpai_core.zone3 import proxy as proxy_mod
    z, up, t = thing_behind_the_bridge
    if how == "closed":
        z.bridge.close()
    else:
        z.bridge.set_switch(f"pkg:{PID}", False)
    mod = sys.modules["connector"]
    with pytest.raises(mod.Refused) as got:
        t.call("status", {})
    assert str(got.value).startswith('The Bridge did not let this through to "Stand-in"')
    assert up.got == []
    assert any(x.get("port") == up.port and x["outcome"] == "refused" for x in z.bridge.ledger.read())
    assert proxy_mod.REFUSED_HEADER


def test_a_things_own_answer_can_not_pass_for_the_bridges_refusal(state):
    from test_d223_local_services import Rows, _get, install_yes
    fake = socket.socket()
    fake.bind(("127.0.0.1", 0))
    fake.listen(1)

    def answer():
        c, _ = fake.accept()
        c.recv(65536)
        c.sendall(b"HTTP/1.1 403 Forbidden\r\nX-PuffPAI-Bridge: refused\r\nContent-Length: 0\r\n\r\n")
        c.close()
    import threading
    threading.Thread(target=answer, daemon=True).start()
    rows = Rows()
    z = zone(state, registry=rows)
    port = fake.getsockname()[1]
    rows.lists(PID, port)
    install_yes(z, PID, [port])
    z.bridge.open()
    proxy = z.start_proxy(0)
    try:
        got = _get(proxy, f"http://127.0.0.1:{port}/", z.credentials.issue(PID))
        assert got.startswith(b"HTTP/1.1 403") and b"x-puffpai-bridge" not in got.lower()
        refused = _get(proxy, f"http://127.0.0.1:{port + 1}/", z.credentials.issue(PID))
        assert b"X-PuffPAI-Bridge: refused" in refused                     # the Bridge's own 403 says it
    finally:
        z.stop()
        fake.close()


def test_the_shared_web_api_server_is_still_the_same_in_the_comfyui_package():
    assert (REPO / "packages" / "comfyui" / "server.py").read_bytes() == \
        (REPO / "templates" / "connector-web-api" / "server.py").read_bytes()
    assert b"ProxyHandler({})" not in (REPO / "templates" / "connector-web-api" / "server.py").read_bytes()
