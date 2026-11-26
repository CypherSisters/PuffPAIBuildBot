"""D122 (lane i25b): Stop BuildBot stops BuildBot during setup too, and a question answered elsewhere does not hold setup.

Her words: "the stop buildbot command is not working."

The real-console tests run the real ``puffpai setup`` and the real ``puffpai shutdown`` in a hidden console of their
own, in the test's own Job Object, on free ports (never 8420-8422). Toolsmith's process is a script
(``console_setup_d122.py``); nothing needs a brain, a key or a paid call. Three unrelated goals run through the words.
"""

from __future__ import annotations

import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from puffpai_core.api.app import STOPPED_LINE
from puffpai_core.wizard import Terminal
from puffpai_core.wizard import lines as L
from puffpai_core.wizard import terminal as term
from wizard_kit import Kit

REPO = Path(__file__).resolve().parents[1]
DRIVER = REPO / "tests" / "console_setup_d122.py"
JOBS = ["Home recipe box", "Small-business invoices", "Birdwatching log"]    # any goal, the same behaviour
windows_only = pytest.mark.skipif(os.name != "nt", reason="a real Windows console")
PIN = "correct-horse-917"
BEFORE_YES = ("goal", "name", "look", "brain", "vault")       # D172: the steps before the plan screen


# -- Answers: a read that blocks never holds up a stop ------------------------------------------------------------
def _blocked_read(_prompt):
    threading.Event().wait()                           # a read of a console nobody types in

#: These tests are about the wizard's Yes, Build and Prove steps, which an older installed wizard still has (D165).


def test_a_stop_ends_a_read_that_blocks():
    stop = threading.Event()
    a = term.Answers(stop.is_set, read_line=_blocked_read, read_hidden=_blocked_read)
    for read in (a.line, a.hidden):
        stop.clear()
        threading.Timer(0.2, stop.set).start()
        t0 = time.monotonic()
        with pytest.raises(term.SetupStopped):
            read("  > ")
        assert time.monotonic() - t0 < 2.0
        a._box = None                                  # noqa: SLF001 - the next read in this test is a new one
    assert not issubclass(term.SetupStopped, Exception)        # no step's except Exception takes it for a failure
    assert not issubclass(term.SetupStopped, KeyboardInterrupt)


def test_a_stop_ends_the_wait_between_two_polls():
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    t0 = time.monotonic()
    with pytest.raises(term.SetupStopped):
        term.Answers(stop.is_set).sleep(30)
    assert time.monotonic() - t0 < 2.0


def test_answers_pass_through_and_eof_and_ctrl_c_stay_what_they_were():
    a = term.Answers(lambda: False, read_line=lambda p: f"said to {p}", read_hidden=lambda p: "hidden")
    assert a.line("q") == "said to q" and a.hidden("q") == "hidden" and not a.read_is_out

    def raises(exc):
        def read(_p):
            raise exc
        return read
    for exc in (EOFError, KeyboardInterrupt):
        with pytest.raises(exc):
            term.Answers(lambda: False, read_line=raises(exc)).line("q")


def test_a_read_left_by_an_overtaken_question_takes_the_next_answer_and_says_the_new_prompt():
    typed = threading.Event()
    prompts = []

    def read(prompt):
        prompts.append(prompt)
        typed.wait()
        return "1"

    out = io.StringIO()
    a = term.Answers(lambda: False, read_line=read, out=out)

    def gone():
        raise term.Overtaken({"status": "working"})
    with pytest.raises(term.Overtaken):
        a.line("first > ", gone, 0.0)
    assert a.read_is_out
    threading.Timer(0.3, typed.set).start()
    assert a.line("second > ") == "1"
    assert prompts == ["first > "] and out.getvalue() == "second > " and not a.read_is_out


def test_a_line_typed_for_a_question_that_went_is_not_used_for_the_next_one():
    a = term.Answers(lambda: False, read_line=lambda p: "new answer")
    a._box = queue.SimpleQueue()                       # noqa: SLF001 - the old read has its line by now
    a._box.put((True, "old answer"))                   # noqa: SLF001
    assert a.line("q") == "new answer"


# -- the build: a question answered on the Desktop, and setup ending by itself ------------------------------------


def test_a_screen_with_no_asked_is_never_polled(state):
    """Every other step's question stands until she answers it: no extra call to the engine."""
    kit = Kit(state)
    eng = kit.engine()
    t = Terminal(eng, out=io.StringIO(), answers=term.Answers(lambda: False, read_line=lambda p: ""))
    assert t._watch("goal", {"status": "ask", "field": {"id": "goal"}}) is None    # noqa: SLF001


def test_an_install_a_stop_cut_short_says_so_and_never_waits_again(state, monkeypatch, drawbridge):
    """Its row stayed "installing" for good, so a build waited 30 minutes on it in every run after the stop."""
    from puffpai_core.api import create_app
    from puffpai_core.cli import main
    from puffpai_core.packages import manager
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert main(["add", str(REPO / "tests" / "fixtures" / "hello-tool")]) == 0
    core = create_app(state).extensions["puffpai"]
    core.registry.update("hello-tool", status="installing")
    core.packages.recover_after_restart()
    row = core.registry.get("hello-tool")
    assert row["status"] == "broken" and row["health"]["reason"] == manager.LEFT_INSTALLING


# -- the route: the same auth, no more 409 ------------------------------------------------------------------------
def test_the_route_stops_and_keeps_who_may_call_it(state):
    from puffpai_core.api import create_app
    from puffpai_core.api.groups.shutdown import STOP
    app = create_app(state)
    core = app.extensions["puffpai"]
    for token, code in ((None, 401), (core.tokens.issue_owner_key(), 403),
                        (core.tokens.issue_package_token("hello-tool"), 403), (core.tokens.issue_toolsmith("b-1"), 403)):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        assert app.test_client().post("/v1/shutdown", json={}, headers=headers).status_code == code
        assert STOP not in app.extensions or not app.extensions[STOP].is_set()
    r = app.test_client().post("/v1/shutdown", json={},
                               headers={"Authorization": f"Bearer {core.tokens.issue_device('this browser')}"})
    assert r.status_code == 202 and r.json["stopping"] is True and app.extensions[STOP].is_set()


def test_the_stopped_lines_name_a_way_that_works_here(tmp_path, monkeypatch):
    start = tmp_path / term.launcher_name("Start BuildBot.cmd")
    monkeypatch.setattr(term, "launcher", lambda: start)
    said = term.setup_stopped_lines()
    assert said[0] == L.SETUP_STOPPED and said[1].startswith("To go on, run this in a terminal: ") and said[1].endswith("setup")
    start.write_text("@echo off\n", encoding="ascii")
    said = term.setup_stopped_lines()
    assert said[1] == f"To go on, {term.how_to_run(start)}, then open Setup."
    if os.name == "nt":
        assert said[1] == f"To go on, double-click Start BuildBot.cmd in {tmp_path}, then open Setup."
    assert "\u2014" not in " ".join(said) + L.ANSWERED_ELSEWHERE


# -- the real setup window --------------------------------------------------------------------------------------
def _ports():
    socks = [socket.socket() for _ in range(3)]
    for s in socks:
        s.bind(("127.0.0.1", 0))
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    assert not set(ports) & {8420, 8421, 8422, 3000}
    return ports


def _env(state, script=None, parts=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "PUFFPAI_", "D122_"))}
    env.update(PYTHONUNBUFFERED="1", PIP_REQUIRE_VIRTUALENV="1", PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring",
               PYTHONPATH=os.pathsep.join([str(REPO / "core"), str(REPO / "tests")]), PUFFPAI_STATE=str(state),
               OLLAMA_HOST="127.0.0.1:11435")
    if script:
        env["D122_SCRIPT"] = str(script)
    if not parts:
        env["D122_NO_PARTS"] = "1"
    return env


def _seed(state, done, build="b1"):
    settings = state / "settings"
    settings.mkdir(parents=True, exist_ok=True)
    steps = {s: {"state": "done", "at": "2026-10-31T00:00:00Z", "by": "terminal"} for s in done}
    prog = {"steps": steps, "partial": {}, "answers": {s: {} for s in done}, "complete": False, "build": build}
    (settings / "wizard.json").write_text(json.dumps(prog), encoding="utf-8")


def _script_file(tmp_path, **data):
    path = tmp_path / "script.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _window(env, tmp_path, name, ready, *, script=(), stop=True, wait_s=30.0, settle_s=1.0, mode="none", stop_argv=None):
    """One real ``puffpai setup`` window. The owner types *script*, then Stop BuildBot runs. Returns (report, what the
    stop said). A read of the console stays blocked unless the setup window really ended it."""
    import console_kit
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    spec, said = folder / "owner.json", folder / "said.json"
    spec.write_text(json.dumps({"script": [*script, [ready, None]], "stop": stop, "settle_s": settle_s, "stop_argv": stop_argv}),
                    encoding="utf-8")
    p = _ports()
    argv = [sys.executable, str(DRIVER), "setup", "--port", str(p[0]), "--pages-port", str(p[1]), "--proxy-port", str(p[2])]
    rep = console_kit.run(argv, mode, env, ready if not script else script[0][0], folder, screen=True, settle_s=0.2,
                          during=[sys.executable, str(DRIVER), "--owner", str(spec), str(said)], wait_s=wait_s)
    time.sleep(0.2)
    return rep, json.loads(said.read_text(encoding="utf-8")) if said.is_file() else {}


def _stopped_clean(rep, said, state, *, code=1):
    screen = rep["output"]
    assert said.get("code") == 0 and said["out"].splitlines()[-1] == STOPPED_LINE, (said, screen)
    assert rep["exit"] == code, (rep["exit"], screen)
    assert rep["left"] == [], "something setup started is still running"
    assert STOPPED_LINE in screen and "Traceback" not in screen and "Fatal" not in screen, screen
    assert not (state / "settings" / "terminal.json").exists()
    return screen


def _unfinished(screen):
    flat = screen.replace("\n", "")
    assert L.SETUP_STOPPED in flat and "To go on, run this in a terminal" in flat, screen


@windows_only
def test_stop_at_each_vault_prompt_never_leaves_a_half_made_vault(state, tmp_path):
    """The read that never echoes (getpass) blocks in another way than input(): the stop ends it too. Stop before the
    vault is made, then after it is made and before its code is typed back: coming back goes on, with no dead end."""
    _seed(state, ("goal", "name", "look", "brain"), build=None)
    env = _env(state)
    hidden = "What you type is hidden."
    rep, said = _window(env, tmp_path, "pin", hidden)          # D172: "where" has one option, so the PIN comes first
    _unfinished(_stopped_clean(rep, said, state))
    prog = json.loads((state / "settings" / "wizard.json").read_text(encoding="utf-8"))
    assert prog["steps"].get("vault", {}).get("state") != "done"
    assert PIN not in json.dumps(prog) and not (state / "vault" / "vault.db").exists()

    # Back: her first answer stands. The PIN makes the vault, the code shows once; she stops before typing it back.
    rep, said = _window(env, tmp_path, "code", "Type the recovery code back", script=[[hidden, PIN], ["Type your PIN again", PIN]])
    screen = _stopped_clean(rep, said, state)
    assert "Where should the vault live?" not in screen, screen
    _unfinished(screen)
    prog = json.loads((state / "settings" / "wizard.json").read_text(encoding="utf-8"))
    assert prog["steps"].get("vault", {}).get("state") != "done" and PIN not in json.dumps(prog)

    # Back again: the vault is whole. Her PIN opens it, and the code she was shown can be replaced.
    rep, said = _window(env, tmp_path, "back", "Write it down now", script=[["type new", "new"], ["PIN", PIN]])
    screen = _stopped_clean(rep, said, state)
    assert L.CODE_LOST in screen.replace(chr(10), "") and PIN not in screen, screen


@windows_only
def test_stop_at_the_setup_done_prompt_and_in_the_chat_after_it(state, tmp_path):
    _seed(state, BEFORE_YES + ("review", "places", "bridge", "toolsmith", "more"))
    ended = _script_file(tmp_path, jobs=[], results=[], finished=True)
    env = _env(state, ended)
    rep, said = _window(env, tmp_path, "done", "[Enter] open the window", script=[["phone too", ""]])
    screen = _stopped_clean(rep, said, state, code=0)
    assert L.SETUP_STOPPED not in screen.replace("\n", "")
    assert "Setup is done." in screen

    _seed(state, BEFORE_YES + ("review", "places", "bridge", "toolsmith", "more"))
    rep, said = _window(env, tmp_path, "chat", "BuildBot", script=[["phone too", ""], ["[Enter] open the window", "t"]],
                        settle_s=4.0)
    _stopped_clean(rep, said, state, code=0)


@windows_only
def test_ctrl_c_at_a_prompt_still_stops_it(state, tmp_path):
    """Ctrl+C in the window now reaches a main thread that waits on another thread's read."""
    _seed(state, BEFORE_YES)
    plan = _script_file(tmp_path, plan={"summary": "A birdwatching bot: one job.", "items": ["Birds: a try"]}, jobs=[])
    env = _env(state, plan)
    rep, _said = _window(env, tmp_path, "ctrlc", "Here's the plan", stop=False, mode="c", settle_s=0.2)
    assert rep["sent"] and rep["exit"] == 1, rep
    assert rep["left"] == [] and STOPPED_LINE in rep["output"] and "Traceback" not in rep["output"], rep["output"]
    assert not (state / "settings" / "terminal.json").exists()


@windows_only
def test_stop_with_no_setup_and_with_setup_on_a_core_another_window_runs(state, tmp_path, monkeypatch, drawbridge):
    """``puffpai serve`` with the wizard open in a second window: both end, and a second Stop says nothing runs."""
    import console_kit
    _seed(state, BEFORE_YES)
    plan = _script_file(tmp_path, plan={"summary": "A home recipe bot: one job.", "items": ["Recipes: a try"]}, jobs=[])
    env = _env(state, plan)
    p = _ports()
    log_path = tmp_path / "serve.txt"
    with open(log_path, "w", encoding="utf-8") as log:
        core = console_kit._held([sys.executable, str(DRIVER), "serve", "--port", str(p[0]), "--pages-port", str(p[1]),   # noqa: SLF001
                                  "--proxy-port", str(p[2])], subprocess.CREATE_NEW_PROCESS_GROUP, env=env, stdout=log,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        end = time.monotonic() + 90
        key = state / "settings" / "terminal.json"
        while time.monotonic() < end and not key.is_file():
            time.sleep(0.25)
        assert key.is_file(), log_path.read_text(encoding="utf-8", errors="replace")
        rep, said = _window(env, tmp_path, "remote", "Here's the plan", settle_s=1.5)
        screen = _stopped_clean(rep, said, state)
        assert "setup uses it" in screen
        _unfinished(screen)
        assert core.proc.wait(20) == 0
        out = log_path.read_text(encoding="utf-8", errors="replace")
        assert out.rstrip().endswith(STOPPED_LINE) and "Traceback" not in out, out[-2000:]
        again = subprocess.run([sys.executable, str(REPO / "tests" / "console_core.py"), "shutdown"], env=env,
                               capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert again.returncode == 1 and "not running" in again.stdout
    finally:
        console_kit._end(core)                                                                                          # noqa: SLF001


@windows_only
def test_coming_back_with_start_shows_setup_not_finished_and_a_stop_with_no_setup_window_works(state, tmp_path):
    """Start BuildBot.cmd runs ``serve``: what the window's "Setup is not finished" row reads, and the plain Stop."""
    import console_kit
    from puffpai_core.cli import _call
    _seed(state, BEFORE_YES)
    plan = _script_file(tmp_path, plan={"summary": "A birdwatching bot: one job.", "items": ["Birds: a try"]}, jobs=[])
    env = _env(state, plan)
    rep, said = _window(env, tmp_path, "first", "Here's the plan", settle_s=1.5)
    _unfinished(_stopped_clean(rep, said, state))
    p = _ports()
    log_path = tmp_path / "serve.txt"
    with open(log_path, "w", encoding="utf-8") as log:
        core = console_kit._held([sys.executable, str(DRIVER), "serve", "--port", str(p[0]), "--pages-port", str(p[1]),   # noqa: SLF001
                                  "--proxy-port", str(p[2])], subprocess.CREATE_NEW_PROCESS_GROUP, env=env, stdout=log,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        key = state / "settings" / "terminal.json"
        end = time.monotonic() + 90
        while time.monotonic() < end and not key.is_file():
            time.sleep(0.25)
        info = json.loads(key.read_text(encoding="utf-8"))
        assert _call(info, "GET", "/v1/settings")[1]["wizard_complete"] is False     # the row shows, and is true
        assert _call(info, "GET", "/v1/wizard")[1]["current"] == "review"            # D172: the plan screen goes on
        status, screen = _call(info, "POST", "/v1/wizard/review", {"answers": {}, "renderer": "browser"})
        assert status == 200 and screen["status"] == "ask" and screen["field"]["id"] == "change"
        got = subprocess.run([sys.executable, str(REPO / "tests" / "console_core.py"), "shutdown"], env=env,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert got.returncode == 0 and got.stdout.splitlines()[-1] == STOPPED_LINE, got.stdout
        assert core.proc.wait(20) == 0
    finally:
        console_kit._end(core)                                                                                          # noqa: SLF001


@windows_only
def test_the_real_stop_buildbot_cmd_at_a_prompt(tmp_path):
    """The .cmd install.ps1 writes, run in the setup window's console. Not a double-click, the same file and program."""
    from test_i7_shutdown import _stop_launcher_folder
    repo, stop_cmd = _stop_launcher_folder(tmp_path)
    lad = tmp_path / "lad"
    state = lad / "PuffPAI" / "testbot"
    _seed(state, BEFORE_YES)
    plan = _script_file(tmp_path, plan={"summary": "A home recipe bot: one job.", "items": ["Recipes: a try"]}, jobs=[])
    env = _env(state, plan)
    del env["PUFFPAI_STATE"]
    env.update(LOCALAPPDATA=str(lad), PUFFPAI_BOT="testbot")
    cmd = os.environ.get("ComSpec", r"C:\Windows\System32\cmd.exe")
    rep, said = _window(env, tmp_path, "cmd", "Here's the plan", settle_s=1.5, stop_argv=[cmd, "/c", str(stop_cmd)])
    screen = _stopped_clean(rep, said, state)
    assert "stopping its apps" in said["out"] and L.SETUP_STOPPED in screen.replace(chr(10), "")


@windows_only
def test_a_stop_with_answers_from_a_pipe_ends_without_a_crash(state, tmp_path):
    """A read blocked on a pipe, not a console: Python could crash on its way out with one still running."""
    _seed(state, BEFORE_YES)
    plan = _script_file(tmp_path, plan={"summary": "An invoices bot: one job.", "items": ["Invoices: a try"]}, jobs=[])
    env = _env(state, plan)
    p = _ports()
    proc = subprocess.Popen([sys.executable, str(DRIVER), "setup", "--port", str(p[0]), "--pages-port", str(p[1]),
                             "--proxy-port", str(p[2])], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    try:
        key = state / "settings" / "terminal.json"
        end = time.monotonic() + 90
        while time.monotonic() < end and not key.is_file():
            time.sleep(0.25)
        time.sleep(3.0)
        got = subprocess.run([sys.executable, str(REPO / "tests" / "console_core.py"), "shutdown"], env=env,
                             capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        assert got.returncode == 0, got.stdout + got.stderr
        out, _ = proc.communicate(timeout=30)
        assert proc.returncode == 1, out
        assert STOPPED_LINE in out and L.SETUP_STOPPED in out and "Fatal" not in out and "Traceback" not in out, out
    finally:
        if proc.poll() is None:
            proc.kill()                                # this process only, the one this test started
