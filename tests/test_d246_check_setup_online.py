"""D246: ``puffpai check --setup-online``. A setup step may reach the package index during setup only.

No real network: the check's Bridge decides for real, but every connection it lets through is dialled to a fake
index on this computer (``Proxy._vetted_dial`` replaced for every test here), so no name is ever looked up."""

from __future__ import annotations

import asyncio
import json
import socket
import threading

import pytest

from puffpai_core.cli import build_parser, main
from puffpai_core.packages import check as check_mod
from puffpai_core.packages.check import FAIL, NA, PASS, SETUP_HOSTS, Report, check
from puffpai_core.zone3 import proxy as proxy_mod

PROBE = r'''"""Asks the Bridge proxy for a TLS tunnel to each host named, as pip or npm would."""
import base64, os, socket, ssl, sys
from urllib.parse import urlsplit


def hello(host):
    ctx = ssl.create_default_context()
    i, o = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ctx.wrap_bio(i, o, server_hostname=host)
    try:
        obj.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return o.read()


def ask(host):
    u = urlsplit(os.environ["HTTPS_PROXY"])
    s = socket.create_connection((u.hostname, u.port), 10)
    s.settimeout(10)
    cred = base64.b64encode(f"{u.username}:{u.password}".encode()).decode()
    s.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\nProxy-Authorization: Basic {cred}\r\n\r\n".encode())
    head = b""
    while b"\r\n\r\n" not in head:
        got = s.recv(4096)
        if not got:
            break
        head += got
    if b" 200 " not in head.split(b"\r\n", 1)[0]:
        s.close()
        return False
    s.sendall(hello(host))
    back = s.recv(4096)
    s.close()
    return bool(back)


if __name__ == "__main__":
    results = [ask(h) for h in sys.argv[1:]]
    sys.exit(0 if all(results) else 3)
'''

RUN_PROBE = '''import runpy
import probe
probe.ask("pypi.org")
runpy.run_path("server.py", run_name="__main__")
'''


class FakeIndex:
    """Stands in for every host the Bridge lets through: reads the client's first bytes, answers, closes."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            try:
                c.settimeout(5)
                c.recv(16384)
                c.sendall(b"fake index answer")
            except OSError:
                pass
            finally:
                c.close()

    def close(self):
        self.sock.close()


@pytest.fixture(autouse=True)
def dialled(monkeypatch):
    """Every dial the Bridge allows, as ``(subject, host, port, phase)``; each goes to the fake index."""
    index = FakeIndex()
    seen: list[tuple] = []

    async def dial(self, subject, host, port, phase, method):
        seen.append((subject, host, port, phase))
        return await asyncio.open_connection("127.0.0.1", index.port)
    monkeypatch.setattr(proxy_mod.Proxy, "_vetted_dial", dial)
    yield seen
    index.close()


def _pkg(folder, *, setup=None, install_hosts=(), hosts=(), start=None, files=None):
    (folder / "probe.py").write_text(PROBE, encoding="utf-8")
    (folder / "runprobe.py").write_text(RUN_PROBE, encoding="utf-8")
    for name, text in (files or {}).items():
        (folder / name).write_text(text, encoding="utf-8")
    data = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    block = {"type": "command", "start": start or ["{python}", "server.py"]}
    if setup is not None:
        block["setup"] = setup
    data["run"] = {"windows": block, "default": block}
    data["needs"] = {"hosts": list(hosts), "install_hosts": list(install_hosts)}
    (folder / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    return folder


def _items(report):
    return {(lv, item): (status, words) for lv, item, status, words in report.items}


def _result(report):
    return report.lines()[-1]


INDEX = ["pypi.org", "files.pythonhosted.org"]


def test_off_by_default_a_setup_that_needs_the_index_is_not_run_and_never_a_level(drawbridge, no_brain, hello_copy,
                                                                                    dialled):
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=INDEX)
    report = check(hello_copy)
    status, words = _items(report)[(1, 2)]
    assert status == NA and status != PASS
    assert "its setup step needs the internet (it asked for pypi.org), so it was not run here" in words
    assert "Run the check again with --setup-online." in words
    assert report.passed() == 0 and not report.level_ok(1) and not report.level_ok(3)
    assert _result(report) == ("Result: it could not be checked here, so no level is proven yet. Its setup step needs "
                               "the internet, so it was not run here. Run the check again with --setup-online. Then "
                               "setup stopped: Setup step 1 (['{python}', 'probe.py', 'pypi.org']) failed (exit 3). "
                               "See its log.")
    assert not any("does not install" in line for line in report.lines())
    assert report.first_problem().startswith("item 2: not run: its setup step needs the internet")
    assert dialled == []                                          # the Bridge held closed: nothing was let through
    assert not any(line.startswith("Setup reached") for line in report.lines())


def test_with_the_flag_setup_reaches_only_the_fixed_hosts_and_only_while_it_sets_up(drawbridge, no_brain, hello_copy,
                                                                                    dialled):
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org", "files.pythonhosted.org"]], install_hosts=INDEX)
    report = check(hello_copy, setup_online=True)
    items = _items(report)
    assert items[(1, 2)][0] == PASS and items[(1, 6)][0] == PASS, report.lines()
    assert report.passed() == 3, report.lines()
    assert sorted(dialled) == [("pkg:hello-tool", "files.pythonhosted.org", 443, "install"),
                               ("pkg:hello-tool", "pypi.org", 443, "install")]
    assert "Setup reached these hosts through the check's Bridge proxy: files.pythonhosted.org, pypi.org." \
        in report.lines()
    # Item 6 is judged on the run: setup's hosts are on their own line, not in its words
    assert items[(1, 6)][1] == "it asked for no outside host while it ran (through the Bridge proxy, held closed)"


def test_with_the_flag_a_host_off_the_list_is_refused_and_named(drawbridge, no_brain, hello_copy, dialled):
    """The flag was given: a setup that then fails is a FAIL in its own words, and the refused host is named."""
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org", "github.com"]],
         install_hosts=INDEX + ["github.com"])
    report = check(hello_copy, setup_online=True)
    status, words = _items(report)[(1, 2)]
    assert status == FAIL and words.startswith("it does not start: Setup step 1") and "exit 3" in words
    assert "Setup asked for these hosts and the check's Bridge refused them: github.com." in report.lines()
    assert [d[1] for d in dialled] == ["pypi.org"]               # github.com never left this computer
    assert report.passed() == 0 and report.not_run == {}
    assert not any("Run the check again with --setup-online" in line for line in report.lines())
    assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."


def test_with_the_flag_an_index_host_it_did_not_declare_stays_refused_and_fails_item_6(drawbridge, no_brain,
                                                                                      hello_copy, dialled):
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=[])
    report = check(hello_copy, setup_online=True)
    items = _items(report)
    assert dialled == []
    assert items[(1, 2)][0] == FAIL and "Run the check again" not in items[(1, 2)][1]
    assert items[(1, 6)][0] == FAIL and "pypi.org" in items[(1, 6)][1]
    assert any(line.startswith("--setup-online: nothing was opened for setup: needs.install_hosts names none")
               for line in report.lines())
    assert "Setup asked for these hosts and the check's Bridge refused them: pypi.org. Add pypi.org to " \
           "needs.install_hosts." in report.lines()
    assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."   # a real FAIL (item 6)


@pytest.mark.parametrize("declared", [False, True])
def test_the_bridge_is_closed_again_before_the_start(drawbridge, no_brain, hello_copy, dialled, declared):
    """The run asks for pypi.org with the flag on: refused as today, and flagged unless needs.hosts names it."""
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=INDEX,
         hosts=["pypi.org"] if declared else [], start=["{python}", "runprobe.py"])
    report = check(hello_copy, setup_online=True)
    items = _items(report)
    assert items[(1, 2)][0] == PASS and items[(1, 3)][0] == PASS, report.lines()
    assert [d[3] for d in dialled] == ["install"]                # the run's ask was never let through
    if declared:
        assert items[(1, 6)] == (PASS, "every outside host it asked for while it ran is in needs.hosts (pypi.org)")
    else:
        assert items[(1, 6)] == (FAIL, "it contacted hosts that are not in needs.hosts: pypi.org")
        assert report.passed() == 0


def test_without_the_flag_a_run_time_ask_is_what_it_is_today(drawbridge, no_brain, hello_copy, dialled):
    _pkg(hello_copy, start=["{python}", "runprobe.py"])
    report = check(hello_copy)
    assert _items(report)[(1, 6)] == (FAIL, "it contacted hosts that are not in needs.hosts: pypi.org")
    assert dialled == [] and report.not_run == {}
    assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."


def test_no_setup_step_is_the_same_with_and_without_the_flag(drawbridge, no_brain, hello_copy, dialled):
    off, on = check(hello_copy), check(hello_copy, setup_online=True)
    assert off.items == on.items and off.passed() == on.passed() == 3
    assert on.notes == ["--setup-online: it has no setup step, so nothing was opened."] and off.notes == []
    assert off.lines()[-1] == on.lines()[-1] and dialled == []


@pytest.mark.parametrize("online", [False, True])
def test_an_ordinary_setup_failure_is_still_a_fail(drawbridge, no_brain, hello_copy, dialled, online):
    _pkg(hello_copy, setup=[["{python}", "fail.py"]], install_hosts=INDEX,
         files={"fail.py": "import sys\nsys.exit(2)\n"})
    report = check(hello_copy, setup_online=online)
    status, words = _items(report)[(1, 2)]
    assert status == FAIL and words.startswith("it does not start: Setup step 1") and "exit 2" in words
    assert report.not_run == {} and report.passed() == 0
    assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."


def test_a_bridge_that_does_not_close_after_setup_means_no_start(drawbridge, no_brain, hello_copy, dialled,
                                                                 monkeypatch):
    from puffpai_core.steward.steward import Steward
    from puffpai_core.zone3.bridge import Bridge
    started = []
    monkeypatch.setattr(Bridge, "close", lambda self, by="owner": self.posture())       # stays open
    real_start = Steward.start
    monkeypatch.setattr(Steward, "start", lambda self, id, *a, **k: started.append(id) or real_start(self, id, *a, **k))
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=INDEX)
    report = check(hello_copy, setup_online=True)
    status, words = _items(report)[(1, 2)]
    assert status == NA and "could not close its Bridge again after setup, so it was not started here" in words
    assert started == [] and report.passed() == 0


def test_the_list_is_fixed_and_a_package_never_widens_it():
    assert SETUP_HOSTS == ("pypi.org", "files.pythonhosted.org", "registry.npmjs.org")
    data = {"run": {"default": {"type": "command", "start": ["x"], "setup": ["x"]}},
            "needs": {"install_hosts": ["files.pythonhosted.org", "evil.example", "http://pypi.org:80", "pypi.org:8443",
                                        "github.com", "pypi.org"]}}
    assert check_mod._setup_hosts(data) == ["pypi.org", "files.pythonhosted.org"]
    assert check_mod.SetupWindow(None, data, "x", online=False).allow == []


def test_not_run_is_never_a_pass_and_never_says_does_not_install():
    r = Report()
    r.add(1, 1, PASS, "ok")
    r.add(1, 2, NA, "not run: ...")
    r.add(2, 8, PASS, "mcp")
    r.add(3, 13, PASS, "icon")
    assert r.passed() == 3
    r.not_run[2] = "Its setup step needs the internet, so it was not run here."
    assert r.passed() == 0 and r.first_problem() == "item 2: not run: ..."
    assert r.lines()[-1].startswith("Result: it could not be checked here, so no level is proven yet.")
    r.add(1, 5, FAIL, "it wrote outside")                        # a real FAIL still reads as one
    assert r.lines()[-1] == "Result: does not install. Fix the Level 1 items that FAIL."
    assert r.first_problem() == "item 2: not run: ..."              # in item order, as check() sorts them
    assert Report(items=[(1, 1, PASS, "ok"), (1, 5, FAIL, "it wrote outside")]).first_problem() == \
        "item 5: it wrote outside"


@pytest.mark.parametrize("verdict, held", [("hold", True), ("block", False)])
def test_a_drawbridge_hold_says_not_run_here_and_a_block_does_not_install(hello_copy, monkeypatch, verdict, held):
    from puffpai_core import seams
    monkeypatch.setattr(seams, "drawbridge_check", lambda *a, **k: {"verdict": verdict, "tunnels": ["t.js"],
                                                                     "line": "Its code can start a tunnel."})
    monkeypatch.setattr(check_mod, "_run_levels", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")))
    report = check(hello_copy)
    assert _items(report)[(1, 7)][0] == FAIL and report.passed() == 0         # item 7 is unchanged (D117)
    if held:
        assert _result(report) == ("Result: it could not be checked here, so no level is proven yet. Drawbridge wants "
                                   "the owner to look at its code first, so it was not run here. Adding it asks her.")
    else:
        assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."


def test_the_cli_flag(drawbridge, no_brain, capsys):
    assert build_parser().parse_args(["check", "x"]).setup_online is False
    assert build_parser().parse_args(["check", "x", "--setup-online"]).setup_online is True
    from conftest import HELLO
    assert main(["check", str(HELLO), "--setup-online"]) == 0
    assert "--setup-online: it has no setup step, so nothing was opened." in capsys.readouterr().out


# -- the verifier's round: an open tunnel, misattribution, an interrupt -----------------------------------------------

class Echo:
    """A fake upstream that answers every chunk it gets, for as long as the tunnel stays open."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    @staticmethod
    def _one(c):
        try:
            while True:
                got = c.recv(65536)
                if not got:
                    break
                c.sendall(b"ECHO:" + got[:16])
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.sock.close()


@pytest.fixture
def echo(monkeypatch):
    up = Echo()

    async def dial(self, subject, host, port, phase, method):
        return await asyncio.open_connection("127.0.0.1", up.port)
    monkeypatch.setattr(proxy_mod.Proxy, "_vetted_dial", dial)
    yield up
    up.close()


def _connect(url, host):
    import base64
    from urllib.parse import urlsplit
    u = urlsplit(url)
    cred = base64.b64encode(f"{u.username}:{u.password}".encode()).decode()
    s = socket.create_connection(("127.0.0.1", u.port), 5)
    s.settimeout(5)
    s.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\nProxy-Authorization: Basic {cred}\r\n\r\n".encode())
    head = b""
    while b"\r\n\r\n" not in head:
        got = s.recv(4096)
        if not got:
            break
        head += got
    return s, head.split(b"\r\n", 1)[0]


def _tunnel(url, host):
    from z3helpers import client_hello
    s, status = _connect(url, host)
    assert b" 200 " in status, status
    s.sendall(client_hello(host))
    assert s.recv(4096).startswith(b"ECHO:")
    return s


def _relays(s) -> bool:
    """Does the tunnel still carry data both ways?"""
    try:
        s.settimeout(2)
        s.sendall(b"DATA-AFTER-CLOSE")
        return bool(s.recv(4096))
    except OSError:
        return False


def test_a_tunnel_open_when_the_setup_window_closes_is_ended_before_the_start(state, echo):
    """The verifier's probe: open the window, tunnel to pypi.org with the setup credential, close, keep sending."""
    from z3helpers import zone
    z = zone(state)
    z.start_proxy(0)
    try:
        data = {"id": "p1", "run": {"default": {"type": "command", "start": ["x"], "setup": ["x"]}},
                "needs": {"install_hosts": ["pypi.org"]}}
        w = check_mod.SetupWindow(z, data, "p1", online=True)
        w.open()
        url = z.package_env("p1", phase="install")["HTTPS_PROXY"]
        s = _tunnel(url, "pypi.org")
        assert z.proxy.open_count("p1") == 1
        w.close()                                                   # does not raise: it confirmed none is left
        assert z.proxy.open_count("p1") == 0
        assert not _relays(s)                                       # nothing more is relayed
        s2, status = _connect(url, "pypi.org")                      # and the setup credential is dead
        assert b" 407 " in status
        s.close()
        s2.close()
    finally:
        z.stop()


def test_on_a_real_bot_a_revoked_credential_ends_its_open_tunnels(state, echo):
    """The same tightening on any bot: at Stop the Steward revokes the package's credential (D183), and now its open
    tunnels end with it. The Bridge still decides every new connection as before."""
    from z3helpers import grant, manifest, zone
    z = zone(state)
    grant(z, manifest(hosts=["api.example.com"]))
    z.start_proxy(0)
    try:
        url = z.package_env("freshtable")["HTTPS_PROXY"]
        s = _tunnel(url, "api.example.com")
        other = z.package_env("other")["HTTPS_PROXY"]
        s_other, status = _connect(other, "api.example.com")       # another package's ask: refused, as before
        assert b" 403 " in status
        z.credentials.revoke("freshtable")
        assert z.proxy.wait_none_open("freshtable") and not _relays(s)
        s.close()
        s_other.close()
        url2 = z.package_env("freshtable")["HTTPS_PROXY"]           # a new start: a new credential works again
        s3 = _tunnel(url2, "api.example.com")
        assert _relays(s3)
        s3.close()
    finally:
        z.stop()


def test_a_tunnel_that_does_not_end_means_no_start(drawbridge, no_brain, hello_copy, dialled, monkeypatch):
    from puffpai_core.steward.steward import Steward
    started = []
    monkeypatch.setattr(proxy_mod.Proxy, "wait_none_open", lambda self, user, timeout=5.0: False)
    real_start = Steward.start
    monkeypatch.setattr(Steward, "start", lambda self, id, *a, **k: started.append(id) or real_start(self, id, *a, **k))
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=INDEX)
    report = check(hello_copy, setup_online=True)
    status, words = _items(report)[(1, 2)]
    assert status == NA and "could not close its Bridge again after setup" in words
    assert started == [] and report.passed() == 0


ASK_THEN_OK = '''import sys
import probe
probe.ask(sys.argv[1])
sys.exit(0)
'''


def _two_steps(folder, host, install_hosts):
    return _pkg(folder, setup=[["{python}", "askok.py", host], ["{python}", "fail.py"]], install_hosts=install_hosts,
                files={"askok.py": ASK_THEN_OK, "fail.py": "import sys\nsys.exit(2)\n"})


def test_flag_off_a_refused_ask_then_another_failure_is_not_run_and_says_the_real_failure(drawbridge, no_brain,
                                                                                          hello_copy, dialled):
    _two_steps(hello_copy, "pypi.org", INDEX)
    report = check(hello_copy)
    status, words = _items(report)[(1, 2)]
    assert status == NA and report.passed() == 0
    assert "its setup step needs the internet (it asked for pypi.org)" in words
    assert "Then setup stopped: Setup step 2 (" in words and "failed (exit 2)" in words
    assert "Then setup stopped: Setup step 2 (" in _result(report)
    assert not any("does not install" in line for line in report.lines())


def test_flag_on_any_setup_failure_is_a_fail_in_its_own_words(drawbridge, no_brain, hello_copy, dialled):
    _two_steps(hello_copy, "github.com", ["github.com"])
    report = check(hello_copy, setup_online=True)
    status, words = _items(report)[(1, 2)]
    assert status == FAIL and words.startswith("it does not start: Setup step 2 (") and "failed (exit 2)" in words
    assert "Setup asked for these hosts and the check's Bridge refused them: github.com." in report.lines()
    assert report.not_run == {} and not any("Run the check again" in line for line in report.lines())
    assert _result(report) == "Result: does not install. Fix the Level 1 items that FAIL."


@pytest.mark.parametrize("online", [False, True])
def test_a_safety_hold_after_a_refused_ask_keeps_its_own_words(drawbridge, no_brain, hello_copy, dialled, monkeypatch,
                                                               online):
    from puffpai_core.steward import steward as steward_mod
    held = "Drawbridge holds what its setup brought in: x.py line 2."
    monkeypatch.setattr(steward_mod.safety, "after_setup", lambda *a, **k: held)
    _pkg(hello_copy, setup=[["{python}", "askok.py", "github.com"]], install_hosts=INDEX,
         files={"askok.py": ASK_THEN_OK})
    report = check(hello_copy, setup_online=online)
    status, words = _items(report)[(1, 2)]
    assert status == FAIL and words == f"it does not start: {held}"
    assert "internet" not in words and report.not_run == {}


def test_an_interrupt_during_setup_stays_an_interrupt_even_when_closing_fails(drawbridge, no_brain, hello_copy,
                                                                              dialled, monkeypatch):
    from puffpai_core.steward.steward import Steward
    from puffpai_core.zone3.bridge import Bridge
    started = []

    def interrupted(self, id, *a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(Steward, "setup", interrupted)
    monkeypatch.setattr(Bridge, "close", lambda self, by="owner": self.posture())       # closing can't be shown
    monkeypatch.setattr(Steward, "start", lambda self, id, *a, **k: started.append(id))
    _pkg(hello_copy, setup=[["{python}", "probe.py", "pypi.org"]], install_hosts=INDEX)
    with pytest.raises(KeyboardInterrupt):
        check(hello_copy, setup_online=True)
    assert started == []
