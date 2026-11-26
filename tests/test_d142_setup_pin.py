"""D142: when setup is the Core and has a real terminal, it asks for the PIN right there at the build's wait for a locked vault.

Her words: she could not work out how to reach a chat in a second terminal, or a browser, from a setup over SSH.

The real Engine and its Plan and Build steps on a fake Toolsmith; a real Core on free ports (never 8420-8422) and a real
vault for the route. The PIN is made up. A real terminal's hidden read can't run under pytest: the reads are stand-ins,
and getpass itself is not exercised here."""

from __future__ import annotations

import getpass
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from conftest import REPO
from puffpai_core.wizard import Terminal
from puffpai_core.wizard import lines as L
from puffpai_core.wizard import terminal as term
from wizard_kit import Kit

REAL_READ = REPO / "tests" / "real_read_d142.py"
CORE = str(Path(term.__file__).resolve().parents[2])      # the core under test
windows_only = pytest.mark.skipif(os.name != "nt", reason="a real Windows console")
posix_only = pytest.mark.skipif(os.name == "nt", reason="a real pty, with real termios: there is none on Windows")

PIN = "made-up-pin-917"
WRONG = "not-the-pin-204"
REFUSED = "Your vault did not open: That didn't match."


JOBS = ["Home recipe box", "Small-business invoices", "Birdwatching log"]    # any goal, the same behaviour

#: These tests are about the wizard's Yes, Build and Prove steps, which an older installed wizard still has (D165).


def _until(test, timeout_s=15.0, why=""):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if test():
            return
        time.sleep(0.02)
    raise AssertionError(why() if callable(why) else why or "it never came")


def _no_line(prompt):
    raise AssertionError(f"a visible read was not expected here: {prompt}")


def _script(*typed):
    """A hidden read that gives these answers, one each, and says how often it was asked."""
    left, asked = list(typed), []

    def read(prompt):
        asked.append(prompt)
        return left.pop(0)
    read.asked = asked
    return read


def _held_read(value=""):
    """A hidden read nobody has answered yet: ``read.go.set()`` is her Enter."""
    go = threading.Event()

    def read(prompt):
        read.asked.append(prompt)
        go.wait(30)
        return value
    read.asked, read.go = [], go
    return read


def _held_read_on(go):
    def read(prompt):
        go.wait(30)
        return PIN
    return read


def _finished(th, got):
    th.join(20)
    assert not th.is_alive() and "raised" not in got, got
    return got["screen"]


# -- the engine ------------------------------------------------------------------------------------------------------


def test_the_words_are_plain_and_cover_what_she_asked():
    assert L.PIN_HERE == ("Or type your PIN right here and press Enter. Nothing shows as you type, that is normal. "
                          "To skip this, just press Enter.")
    for line in (L.PIN_HERE, L.PIN_SKIPPED, L.PIN_OPENED, L.PIN_ENTER_FIRST, L.PIN_NOT_NEEDED, L.PIN_NOT_REACHED, L.HIDDEN_READ_OUT):
        assert "\u2014" not in line and "\t" not in line


# -- Enter skips -----------------------------------------------------------------------------------------------------


def _free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert port not in (8420, 8421, 8422, 3000)
    return port


def _ports():
    return ["--port", str(_free()), "--pages-port", str(_free()), "--proxy-port", "0"]


@pytest.mark.parametrize("stdin, stdout, passed", [(True, True, True), (False, True, False), (True, False, False), (False, False, False)],
                         ids=["terminal", "stdin-a-pipe", "stdout-a-pipe", "both-pipes"])
def test_only_setup_as_the_core_on_a_real_terminal_passes_unlock(monkeypatch, capsys, state, stdin, stdout, passed):
    from puffpai_core.zone2 import settings as model_settings
    model_settings.save(state, address="http://127.0.0.1:9")       # nothing listens: no real model server
    fake_in = object()
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(term, "is_console", lambda s: stdin if s is fake_in else stdout)
    monkeypatch.setattr(term, "builtins", lambda core, ask, write: [])
    got = []

    class Spy(term.Terminal):
        def __init__(self, *a, **kw):
            got.append(kw.get("unlock"))
            super().__init__(*a, **kw)

        def run(self):
            return 1
    monkeypatch.setattr(term, "Terminal", Spy)
    assert term.main(_ports() + ["--exit"]) == 1
    assert got == [term.core_unlock if passed else None]


def test_the_real_nul_is_not_a_console():
    """F3, no stand-in: the real device. On Windows ``isatty`` says yes to it, which is the fault."""
    with open(os.devnull, encoding="utf-8") as nul:
        assert nul.isatty() is (os.name == "nt")
        assert term.is_console(nul) is False


@pytest.mark.parametrize("stream", [io.StringIO(), None, types.SimpleNamespace(isatty=lambda: True)], ids=["text", "none", "no-file"])
def test_what_has_no_real_handle_is_not_a_console_on_windows(stream):
    assert term.is_console(stream) is (os.name != "nt" and stream is not None and stream.isatty())


@windows_only
def test_a_real_setup_with_no_console_and_its_output_on_nul_passes_no_unlock(tmp_path):
    """F3. A detached process with stdin and stdout on NUL, as nul_run does: there getpass spins at full CPU."""
    report = tmp_path / "nul.json"
    with open(os.devnull, encoding="utf-8") as stdin, open(os.devnull, "w", encoding="utf-8") as stdout:
        ran = subprocess.run([sys.executable, str(REAL_READ), CORE, "nul", str(report)], stdin=stdin, stdout=stdout,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS, timeout=60, check=False)
    assert ran.returncode == 0
    got = json.loads(report.read_text(encoding="utf-8"))
    assert got["stdin_isatty"] is True and got["stdout_isatty"] is True     # what used to pass
    assert got["setup_passes_unlock"] is False and got["stdin_is_console"] is False


def test_setup_on_a_core_another_window_runs_passes_no_unlock(monkeypatch, capsys, state):
    monkeypatch.setattr(term, "is_console", lambda s: True)
    got = []

    class Spy(term.Terminal):
        def __init__(self, *a, **kw):
            got.append(kw.get("unlock"))
            super().__init__(*a, **kw)

        def run(self):
            return 0
    monkeypatch.setattr(term, "Terminal", Spy)
    assert term._setup_remote({"port": 1, "token": "x"}, lambda *a: (200, {})) == 0   # noqa: SLF001
    assert got == [None]


# -- trap a: a visible read left out -------------------------------------------------------------------------------
def _overtaken(answers):
    """Leave a visible read out, as a question answered on the Desktop does (D122)."""
    def gone():
        raise term.Overtaken({"status": "working"})
    with pytest.raises(term.Overtaken):
        answers.line("  > ", gone, 0.0)
    assert answers.read_is_out


def test_answers_never_read_a_secret_through_a_visible_read():
    go = threading.Event()
    out = io.StringIO()

    def line(prompt):
        go.wait(30)
        return "a line that shows"
    a = term.Answers(lambda: False, read_line=line, read_hidden=lambda p: "the hidden answer", out=out)
    _overtaken(a)
    threading.Timer(0.3, go.set).start()
    assert a.hidden("  > ") == "the hidden answer"     # its own hidden read, after that one ended
    assert L.PIN_ENTER_FIRST in out.getvalue()


# -- trap b: a hidden read left out ----------------------------------------------------------------------------------
def test_a_hidden_read_left_out_never_answers_a_later_question():
    go = threading.Event()
    stop = threading.Event()

    def hidden(prompt):
        go.wait(30)
        return PIN
    a = term.Answers(stop.is_set, read_line=lambda p: "her own answer", read_hidden=hidden, out=io.StringIO())
    threading.Timer(0.1, stop.set).start()
    with pytest.raises(term.SetupStopped):
        a.hidden("  > ")
    assert a.read_is_out
    stop.clear()
    threading.Timer(0.3, go.set).start()
    assert a.line("  > ") == "her own answer"


class FakeTermios:
    TCSANOW = 0
    TCSAFLUSH = 2

    def __init__(self):
        self.set = []

    def tcgetattr(self, fd):
        return ["the settings of", fd]

    def tcsetattr(self, fd, when, saved):
        self.set.append((fd, when, saved))


@pytest.fixture
def fake_terminal(monkeypatch):
    """Runs on every computer, Windows too: a stand-in for ``termios``, and an ``os._exit`` that only writes it down."""
    fake = FakeTermios()
    monkeypatch.setattr(term, "termios", fake)
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(fileno=lambda: 7))
    fake.exits = []
    monkeypatch.setattr(term.os, "_exit", fake.exits.append)
    return fake


def test_a_stop_at_the_hidden_read_gives_her_terminal_back(fake_terminal):
    stop = threading.Event()
    read = _held_read()
    a = term.Answers(stop.is_set, read_hidden=read)
    threading.Timer(0.1, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(term.SetupStopped):
        a.hidden("  > ")
    assert time.monotonic() - t0 < 2.0 and a.read_is_out
    assert fake_terminal.set == []                     # not before the way out
    term._leave(a, 1)                                  # noqa: SLF001
    # TCSAFLUSH, or a half-typed PIN goes to her shell (F4). The real pty test below shows that for real.
    assert fake_terminal.set == [(7, FakeTermios.TCSAFLUSH, ["the settings of", 7])] and fake_terminal.exits == [1]
    read.go.set()


def test_ctrl_c_at_the_hidden_read_gives_her_terminal_back(fake_terminal):
    read = _held_read()
    a = term.Answers(lambda: False, read_hidden=read)

    def ctrl_c():
        raise KeyboardInterrupt                        # off Windows the signal comes to the main thread, not the read
    with pytest.raises(KeyboardInterrupt):
        a.hidden("  > ", ctrl_c, 0.0)
    term._leave(a, 1)                                  # noqa: SLF001
    assert len(fake_terminal.set) == 1 and fake_terminal.exits == [1]
    read.go.set()


def test_a_read_that_ended_or_a_visible_one_touches_no_terminal_settings(fake_terminal):
    a = term.Answers(lambda: False, read_hidden=lambda p: "x")
    assert a.hidden("  > ") == "x"
    assert term._leave(a, 0) == 0                      # noqa: SLF001
    assert fake_terminal.set == [] and fake_terminal.exits == []

    go = threading.Event()

    def line(prompt):
        go.wait(30)
        return ""
    a = term.Answers(lambda: False, read_line=line)
    _overtaken(a)
    term._leave(a, 1)                                  # noqa: SLF001
    assert fake_terminal.set == [] and fake_terminal.exits == [1]
    go.set()


def test_a_stdin_with_no_terminal_has_nothing_to_give_back(monkeypatch):
    monkeypatch.setattr(term, "termios", FakeTermios())
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(fileno=lambda: (_ for _ in ()).throw(ValueError("closed"))))
    assert term._echo_back() is None                   # noqa: SLF001


@windows_only
def test_on_windows_with_no_console_there_is_nothing_to_give_back(monkeypatch):
    def no_console(set_to=None):
        raise OSError("no console")
    monkeypatch.setattr(term, "_conin_mode", no_console)
    assert term._echo_back() is None                   # noqa: SLF001
    monkeypatch.setattr(term, "_conin_mode", lambda set_to=None: None)
    assert term._echo_back() is None                   # noqa: SLF001


@windows_only
def test_a_real_console_gets_its_input_mode_back_after_a_stop(tmp_path):
    """F1, no stand-in: real getpass and its getwch, a real hidden console, the real ``_leave``. Nobody types, as at a
    stop. The console is gone with the process here; that a later program in the same window can read is ``after2.py``."""
    report = tmp_path / "console.json"
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0                                 # hidden: no window pops up while the tests run
    proc = subprocess.Popen([sys.executable, str(REAL_READ), CORE, "console", str(report)],
                            creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=si)
    try:
        assert proc.wait(60) == 7
    finally:
        if proc.poll() is None:
            proc.kill()                                # this process only, the one this test started
    got = json.loads(report.read_text(encoding="utf-8"))
    assert got["stdin_is_console"] is True and got["stdout_is_console"] is True     # F3: a real console still counts
    assert got["left_out"] is True and got["code"] == 7
    assert got["before"] and got["during"] == 0        # what getwch does: the fault itself, or this proves nothing
    assert got["after"] == got["before"]


@posix_only
def test_a_retyped_pin_never_shows_on_a_real_pty():
    """F2, no stand-in: real getpass on a real pty, retyped straight after the refusal."""
    ran = subprocess.run([sys.executable, str(REAL_READ), CORE, "gap"], capture_output=True, text=True, timeout=60, check=False)
    got = json.loads(ran.stdout)
    assert got["refused"] and got["asked_again"] and not got["retyped_visible"] and not got["first_visible"], got
    assert got["echo_on_ms"] is not None and got["echo_on_ms"] < 500, got     # the route here answers at once; it was 2000


@posix_only
def test_a_half_typed_pin_does_not_reach_her_real_shell_at_a_stop():
    """F4, no stand-in: a real shell on a real pty, and echo works again in it."""
    ran = subprocess.run([sys.executable, str(REAL_READ), CORE, "flush"], capture_output=True, text=True, timeout=60, check=False)
    got = json.loads(ran.stdout)
    assert got["stopped"] and not got["half_reached_the_shell"] and got["shell_echoes_again"], got


def test_a_question_after_a_hidden_read_left_out_says_to_press_enter():
    """F6. Ctrl+C at the chat's /unlock leaves its read out, off Windows, and the chat's next line waits on it."""
    go = threading.Event()
    out = io.StringIO()
    a = term.Answers(lambda: False, read_line=lambda p: "next line", read_hidden=_held_read_on(go), out=out)

    def ctrl_c():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        a.hidden("  > ", ctrl_c, 0.0)
    threading.Timer(0.3, go.set).start()
    assert a.line("  > ") == "next line"
    assert out.getvalue().count(L.HIDDEN_READ_OUT) == 1 and L.PIN_ENTER_FIRST not in out.getvalue()


def test_ctrl_c_at_a_prompt_puts_the_stopped_line_on_a_line_of_its_own(monkeypatch, capsys, state):
    """F7. The real main; the Ctrl+C is raised where a read that ended with it raises it, with no read left out."""
    from puffpai_core.api.app import STOPPED_LINE
    from puffpai_core.zone2 import settings as model_settings
    model_settings.save(state, address="http://127.0.0.1:9")       # nothing listens: no real model server
    monkeypatch.setattr(term, "builtins", lambda core, ask, write: [])

    def at_the_prompt(self):
        print("  > ", end="", flush=True)
        raise KeyboardInterrupt
    monkeypatch.setattr(term.Terminal, "run", at_the_prompt)
    term.main(_ports() + ["--exit"])
    out = capsys.readouterr().out
    assert STOPPED_LINE in out.splitlines()


@posix_only
def test_a_real_pty_gets_its_echo_back(monkeypatch):
    import pty
    import termios
    master, slave = pty.openpty()
    try:
        monkeypatch.setattr(sys, "stdin", os.fdopen(os.dup(slave)))
        monkeypatch.setattr(term.os, "_exit", lambda code: None)
        go, off, stop = threading.Event(), threading.Event(), threading.Event()

        def read(prompt):                              # what getpass does to the terminal; its finally never comes
            now = termios.tcgetattr(slave)
            now[3] &= ~termios.ECHO
            termios.tcsetattr(slave, termios.TCSAFLUSH, now)
            off.set()
            go.wait(30)
            return ""
        a = term.Answers(stop.is_set, read_hidden=read)
        threading.Timer(0.3, stop.set).start()
        with pytest.raises(term.SetupStopped):
            a.hidden("  > ")
        assert off.wait(5) and not termios.tcgetattr(slave)[3] & termios.ECHO
        term._leave(a, 1)                              # noqa: SLF001
        assert termios.tcgetattr(slave)[3] & termios.ECHO
        go.set()
    finally:
        os.close(master)
        os.close(slave)


def test_core_unlock_sends_the_one_call_and_clears_the_body(monkeypatch):
    from puffpai_core import cli
    calls = []

    def call(info, method, path, body=None):
        calls.append((method, path, dict(body), body))
        return 200, {"state": "open"}
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 1, "token": "the-terminal-key"})
    monkeypatch.setattr(cli, "_call", call)
    assert term.core_unlock(PIN) == (True, L.PIN_OPENED)
    (method, path, sent, body), = calls
    assert (method, path, sent) == ("POST", "/v1/vault/unlock", {"method": "pin", "secret": PIN}) and body == {}


@pytest.mark.parametrize("reply, words", [
    ((401, {"error": "That didn't match.", "code": "wrong"}), "Your vault did not open: That didn't match."),
    ((429, {"error": "Too many tries. Wait a minute.", "code": "throttled"}), "Your vault did not open: Too many tries. Wait a minute."),
    ((500, "<html>"), "Your vault did not open: the PIN was not taken."),
])
def test_core_unlock_says_the_routes_own_words(monkeypatch, reply, words):
    from puffpai_core import cli
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 1, "token": "k"})
    monkeypatch.setattr(cli, "_call", lambda *a: reply)
    assert term.core_unlock(PIN) == (False, words)


def test_core_unlock_with_no_core_or_a_failed_call_never_says_the_error_text(monkeypatch):
    from puffpai_core import cli
    monkeypatch.setattr(cli, "_terminal", lambda: None)
    assert term.core_unlock(PIN) == (False, f"Your vault did not open: {L.PIN_NOT_REACHED}")
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 1, "token": "k"})

    def fails(*a):
        raise OSError(f"a message with {PIN} in it")
    monkeypatch.setattr(cli, "_call", fails)
    ok, words = term.core_unlock(PIN)
    assert ok is False and PIN not in words


# -- all of it, for real: a real Core, a real vault, the real route ---------------------------------------------------

