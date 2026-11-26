"""D172: setup moves into the window, goal first. Each walk runs against BOTH renderers (the terminal and the
browser's Core API), on the one set of step definitions (``packages/wizard/puffpai.json``)."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import REPO
from puffpai_core.wizard import Engine, load_steps
from puffpai_core.wizard.steps import CODED_STEPS, RETIRED_STEPS
from wizard_kit import RENDERERS, Kit, first_run

WEB = REPO / "packages" / "desktop" / "web"


@pytest.fixture(params=RENDERERS, ids=lambda r: r.name)
def renderer(request):
    return request.param


def _walk(run, steps):
    return [run.step(sid, inputs) for sid, inputs in steps]


def _wait(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


# -- the order --------------------------------------------------------------------
def test_the_steps_go_goal_first(state):
    steps, _preset, _id = load_steps(state)
    walked = [s["id"] for s in steps if not s.get("behind")]
    assert walked == ["goal", "name", "look", "brain", "vault", "review", "done"]
    assert {s["id"] for s in steps if s.get("behind") == "review"} == {"places", "bridge", "toolsmith", "more"}
    assert "scan" not in [s["id"] for s in steps]               # it runs silently, inside the brain step


def test_the_first_question_is_the_goal(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    assert run.engine.overview()["current"] == "goal"
    screen = run.engine.submit("goal", {}, renderer=run.name)
    field = screen["field"]
    assert field["id"] == "goal" and field["label"] == "What kind of bot do you want?"
    assert field["suggestions"] == ["A bot that helps me plan meals", "A bot that knows everything about space",
                                    "A bot that manages my 3D printer"]
    assert field["example_line"].startswith("For example: A bot that helps me plan meals")


def test_the_terminal_meets_the_goal_first(state):
    from wizard_kit import TerminalRun
    run = TerminalRun(Kit(state))
    run.inputs = {"goal": ["A bot that knows everything about space"]}
    run.term.run_step(run.engine.overview()["current"])
    first = run.all_text().split("  > ")[0]
    assert "What kind of bot do you want?" in first
    assert "PIN" not in first and "Bridge" not in first and "vault" not in first.lower()


def test_a_whole_first_run_with_enter_everywhere(state, renderer):
    """Enter on every question but going online, which she answers No (D179: it has no Enter)."""
    kit = Kit(state)
    run = renderer(kit)
    screens = _walk(run, first_run())
    assert [s["status"] for s in screens] == ["done"] * 7, [(s["step"], s["status"], s.get("lines")) for s in screens]
    assert run.engine.overview()["complete"] is True
    assert kit.models.pulled == ["qwen3.5:9b"]                   # the download started at the brain step
    assert kit.bridge.posture == "closed"                       # ships closed
    tool = json.loads((state / "settings" / "toolsmith.json").read_text(encoding="utf-8"))
    assert tool["where"] == "local"
    assert (state / "settings" / "data.json").is_file()          # the places step settled with its defaults
    assert kit.network_calls == []                              # the home network stays off on Enter
    assert "where" in [a["field"] for a in screens[4]["answered"]]   # one option: taken, never asked
    assert _wait(lambda: kit.toolsmith.planned)                 # the finding runs after setup, in the background
    assert kit.toolsmith.asked[0][0] == "A bot that knows everything about space"
    text = run.all_text()
    assert "Desktop" not in text and "/plan" not in text and ".cmd" not in text.replace("Chat with BuildBot.cmd", "")


def test_the_terminal_walks_the_same_order(state):
    from wizard_kit import TerminalRun
    run = TerminalRun(Kit(state))
    run.inputs = {"goal": ["A bot that helps me plan meals"], "pin": ["482913"], "pin_again": ["482913"], "online": ["2"],
                  "recovery_confirm": ["QX7M-2KPA-9WTE-H4RD"]}
    assert run.term.run() == 0
    heads = [line[3:] for line in run.all_text().splitlines() if line.startswith("== ")]
    assert heads == ["Your bot", "Its name", "Its look", "Its brain", "Your vault", "Here's the plan", "Finish"]


# -- the plan screen ----------------------------------------------------------------
def test_change_on_the_plan_opens_that_step_and_comes_back(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    _walk(run, first_run()[:5])
    opened = run.step("review", {"online": "closed", "change": "places"})   # D179: she answers going online first here
    assert opened["status"] == "open" and opened["open"] == "places"
    back = run.step("places", {"data_folder": "", "knowledge_folder": "", "linked": ""})
    assert back["status"] == "done" and back["next"] == "review"
    again = run.engine.submit("review", {}, renderer=run.name)
    assert again["status"] == "ask" and again["field"]["id"] == "online" and again["field"]["default"] == "closed"   # her own pick
    assert run.step("review", {"online": "search"})["status"] == "done"
    assert kit.bridge.posture == "search"


def test_a_cloud_model_still_shows_the_whole_consent(state, renderer):
    from wizard_kit import CONSENT, KEY
    kit = Kit(state)
    run = renderer(kit)
    _walk(run, first_run()[:5])
    run.step("review", {"online": "closed", "change": "toolsmith"})
    done = run.step("toolsmith", {"where": "cloud", "provider": "anthropic", "consent": "yes", "key": KEY, "cost_cap": ""})
    assert done["status"] == "done"
    assert CONSENT in run.all_text()
    assert KEY not in run.all_text()


# -- the finish -----------------------------------------------------------------------
@pytest.mark.parametrize("answer,on", [("yes", True), ("no", False), ("", False)])
def test_the_phone_question_turns_the_network_on_only_on_yes(state, renderer, answer, on):
    from puffpai_core.api.network import CONSENT
    kit = Kit(state)
    run = renderer(kit)
    _walk(run, first_run()[:6])
    ask = run.engine.submit("done", {}, renderer=run.name)
    assert ask["field"]["label"] == "Use it from your phone too?" and ask["field"]["help"] == CONSENT
    assert run.step("done", {"phone": answer})["status"] == "done"
    assert kit.network_calls == ([True] if on else [])


def test_the_phone_yes_through_the_route_uses_the_network_step(state):
    from puffpai_core.api import network
    from wizard_kit import BrowserRun
    kit = Kit(state)
    run = BrowserRun(kit)
    from puffpai_core.api.groups.wizard import network_on
    run.engine.services.network = network_on(run.app)
    _walk(run, first_run()[:6])
    assert network.saved_on(state) is False
    run.step("done", {"phone": "yes"})
    assert network.saved_on(state) is True


def test_home_hears_about_the_finding_and_can_try_again(state, renderer):
    from puffpai_core.wizard import lines as L
    kit = Kit(state)
    jobs = kit.toolsmith.interpret
    kit.toolsmith.interpret = lambda goal, brain: {"build": "b0", "jobs": []}     # the first try finds no jobs
    run = renderer(kit)
    _walk(run, first_run())
    assert _wait(lambda: (run.engine.overview().get("finding") or {}).get("state") == "failed")
    said = run.engine.overview()["finding"]["line"]
    assert said == L.FINDING_FAILED.format(why=L.FINDING_NO_JOBS)
    kit.toolsmith.interpret = jobs
    assert run.engine.find_again()["state"] in ("looking", "done")
    assert _wait(lambda: run.engine.overview()["finding"]["state"] == "done")
    home = (WEB / "pages" / "home.js").read_text(encoding="utf-8")
    assert '"/v1/wizard/find"' in home and "Try again" in home and 'find.state === "looking"' in home
    assert L.FINDING_NOW == ("Looking for what your bot needs. This can take a few minutes while its brain finishes "
                             "downloading.")


# -- what D165 retired ------------------------------------------------------------------
def test_the_retired_steps_are_gone(state):
    for sid in ("yes", "build", "prove"):
        assert RETIRED_STEPS[sid] is None and sid not in CODED_STEPS
    eng = Kit(state).engine()
    assert not {"yes", "build", "prove"} & set(eng.hooks)
    from puffpai_core import wiring
    for gone in ("yes", "start", "progress", "answer_card", "answer_step"):
        assert not hasattr(wiring.WizardToolsmith, gone)


def test_an_old_saved_state_on_a_retired_step_resumes_sanely(state):
    old = ["scan", "brain", "vault", "bridge", "toolsmith", "goal", "name", "look", "plan"]
    (state / "settings").mkdir(parents=True)
    (state / "settings" / "wizard.json").write_text(json.dumps({
        "steps": {sid: {"state": "done", "at": "2026-11-01T00:00:00Z", "by": "terminal"} for sid in old},
        "partial": {"yes": {"answers": {"use": "none"}, "settled": ["use"]}},
        "answers": {"goal": {"goal": "A bot that helps me plan meals"}}, "build": "b1", "complete": False}),
        encoding="utf-8")
    kit = Kit(state)
    eng = kit.engine()
    view = eng.overview()
    assert view["current"] == "review" and "yes" not in [r["id"] for r in view["steps"]]
    assert eng.submit("review", {"online": "closed", "change": "ok"})["status"] == "done"
    done = eng.submit("done", {"phone": "no"})
    assert done["status"] == "done" and eng.overview()["complete"] is True


# -- the built-in parts -------------------------------------------------------------------
def test_built_in_parts_come_with_no_card_and_a_lookalike_still_asks(state, tmp_path):
    from puffpai_core.api import create_app
    from puffpai_core.packages.manager import INSTALLER_YES, SYSTEM_PARTS
    from puffpai_core.api.app import wire_core
    app = create_app(state)
    core = wire_core(app)                                       # its Drawbridge and audit log, nothing started
    lookalike = tmp_path / "not-ours" / "desktop"
    shutil.copytree(REPO / "packages" / "desktop", lookalike)
    staged = core.packages.add(str(lookalike))                  # a package that only has a built-in's id
    assert staged["id"] == "desktop"
    assert (core.consent.get(staged["consent_id"]) or {}).get("status") == "pending"   # its card waits for her
    core.consent.answer(staged["consent_id"], "no", by="owner")
    before = len(core.consent.list())
    got = core.packages.add_system_parts()
    assert {r["id"]: r["status"] for r in got} == {pid: "installed" for pid in SYSTEM_PARTS}, got
    for pid in SYSTEM_PARTS:
        assert core.registry.get(pid)["yes_record"] == INSTALLER_YES
    assert len(core.consent.list()) == before                   # no card made, none answered
    assert core.packages.add_system_parts() == []               # once: nothing again


def test_one_list_of_system_parts():
    from puffpai_core import bot_move
    from puffpai_core.packages.manager import SYSTEM_PARTS
    from puffpai_core.wizard import terminal
    assert terminal.BUILTINS is SYSTEM_PARTS and bot_move._SYSTEM == frozenset(SYSTEM_PARTS)
    for path in ("core/puffpai_core/wizard/terminal.py", "core/puffpai_core/bot_move.py"):
        assert '"desktop", "wizard", "cloud-avatar"' not in (REPO / path).read_text(encoding="utf-8")


# -- the window ------------------------------------------------------------------------------
def test_the_window_shows_setup_and_never_bounces_to_the_dashboard():
    js = (WEB / "window.js").read_text(encoding="utf-8")
    html = (WEB / "window.html").read_text(encoding="utf-8")
    assert 'openDashboard("#setup")' not in js and "Setup is not finished" not in js
    assert '<script src="setup.js"></script>' in html and 'id="setup"' in html
    assert "wizard_complete" in js and "PuffSetup" in js
    setup = (WEB / "setup.js").read_text(encoding="utf-8")
    for word in ("/plan", ".cmd", "Desktop", "style:"):
        assert word not in setup, word
    assert '"/v1/vault/unlock"' in setup                         # a locked vault: the PIN is asked here


# -- the root launcher --------------------------------------------------------------------------
@pytest.mark.skipif(os.name != "nt", reason="the .cmd launcher is Windows'")
def test_the_root_cmd_launcher_runs_the_venv_command(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copy(REPO / "scripts" / "launchers" / "puffpai.cmd", repo / "puffpai.cmd")
    # A stand-in for the venv's puffpai.exe: a real program that echoes what it was given.
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", repo / ".venv" / "Scripts" / "puffpai.exe")
    got = subprocess.run(["cmd.exe", "/d", "/c", str(repo / "puffpai.cmd"), "/q", "cmd"], capture_output=True,
                         text=True, timeout=30, cwd=str(tmp_path))
    assert got.returncode == 0, got.stderr                     # where.exe /q cmd: found, so 0


def test_the_root_sh_launcher_runs_the_venv_command(tmp_path):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not here")
    repo = tmp_path / "repo"
    (repo / ".venv" / "bin").mkdir(parents=True)
    text = (REPO / "scripts" / "launchers" / "puffpai").read_bytes().replace(b"\r\n", b"\n")
    (repo / "puffpai").write_bytes(text)
    (repo / ".venv" / "bin" / "puffpai").write_bytes(b'#!/bin/sh\necho "venv puffpai: $*"\n')
    (repo / ".venv" / "bin" / "puffpai").chmod(0o755)     # D222: as pip writes it (Git Bash on Windows needs no bit)
    got = subprocess.run([bash, (repo / "puffpai").as_posix(), "new", "tool", "my-tool"], capture_output=True,
                         text=True, timeout=30, cwd=str(tmp_path))
    assert got.stdout.strip() == "venv puffpai: new tool my-tool", (got.stdout, got.stderr)


def test_the_installers_write_the_root_launcher_and_hand_off_to_the_window():
    ps1 = (REPO / "install.ps1").read_text(encoding="utf-8")
    sh = (REPO / "install.sh").read_text(encoding="utf-8")
    assert "puffpai.cmd" in ps1 and "[switch]$Terminal" in ps1
    assert "scripts/launchers/puffpai" in sh and "--terminal" in sh
    for text in (ps1, sh):
        assert "Setup goes on in the window" in text
        assert "PATH" not in [w for w in text.split() if w.startswith("setx")]
    assert "setx" not in ps1.lower()
