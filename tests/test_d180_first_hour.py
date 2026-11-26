"""D180, the first hour: who the bot is from her goal with no model, the store suggests only an app about the job, the
name screen has no apology, a status line shows on the next screen only, the plan card's layout keeps every line and
its hashed text, setup's chips wrap, and the installers honour PUFFPAI_HOME."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from conftest import REPO
from puffpai_core.consent.store import card_sha
from puffpai_core.termchat import must_read
from puffpai_core.wizard import engine as engine_mod
from puffpai_core.zone2 import persona
from puffpai_core.zone3.toolsmith_host import store
from wizard_kit import Kit

NODE = shutil.which("node")
WEB = REPO / "packages" / "desktop" / "web"
GOAL = "A bot that knows everything about space"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_window_pieces_with_node():
    """The plan card's layout, Home's first block, the name chips, and setup.js's said line on the next screen only."""
    got = subprocess.run([NODE, str(REPO / "tests" / "js" / "d180.test.js")], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stdout + got.stderr


# -- 10: who the bot is, from the goal, before any model ------------------------------------------------------------
def test_the_role_text_exists_after_the_goal_step_with_no_model(state):
    eng = Kit(state).engine()
    assert eng.submit("goal", {"goal": GOAL + "."}, renderer="browser")["status"] == "done"
    rec = persona.load(state)
    assert rec["source"] == "goal" and rec["goal_sha"] == persona.goal_sha(GOAL + ".")
    text = persona.in_use(state)
    assert "knows everything about space" in text and persona.role_of(text) == "a bot that knows everything about space"
    assert not persona.flag(text)                                   # Drawbridge's screen takes it as it is
    system = persona.system_text("TOOLS", "RULES", role=text, name="Nova")
    assert system.startswith("Your name is Nova.") and "everything about space" in system and system.endswith(persona.RULES_WIN)


def test_the_brain_may_write_over_the_plain_role_and_a_failed_ask_keeps_it(state):
    persona.write_plain(state, "help me plan meals for my family")
    assert persona.needs_writing(state, "help me plan meals for my family")      # only a start: the brain may improve it
    said = persona.write_from_goal(state, "help me plan meals for my family", "b1", lambda s, u: (None, "local"))
    assert said["text"] == "" and persona.load(state)["source"] == "goal"           # nothing usable: the plain one stays
    persona.write_from_goal(state, "help me plan meals for my family", "b1",
                            lambda s, u: ({"role": "a family meal planner", "can_help": ["Plan the week's dinners"]}, "local"))
    assert persona.view(state)["role"] == "a family meal planner"
    persona.write_plain(state, "help me plan meals for my family")                  # the brain's, same goal: kept
    assert persona.view(state)["role"] == "a family meal planner"
    persona.set_text(state, "Role: my own words.")
    persona.write_plain(state, "a garden helper")                                   # hers: never replaced
    assert persona.load(state)["source"] == "owner"


@pytest.mark.parametrize("goal, role", [
    ("A bot that knows everything about space", "a bot that knows everything about space"),
    ("I want an assistant that tracks my plants", "an assistant that tracks the owner's plants"),
    ("help me plan meals for my family", "a helper for this goal: help me plan meals for my family"),
])
def test_the_role_reads_from_any_goal(goal, role):
    text = persona.from_goal(goal)
    assert persona.role_of(text) == role and goal in text and chr(0x2014) not in text
    assert persona.from_goal("   ") == ""


# -- 12: a store app only when it is about the job -------------------------------------------------------------------
WORKOUTS = {"id": "fitfam", "name": "FitFam", "description": "Workouts for each person in the household, with streaks.",
            "abilities": [{"tool": "fitfam.log_workout", "description": "Log a workout and see its status."}]}
CALENDAR = {"id": "calendar", "name": "Calendar", "description": "Events, tasks and bills on one month view.",
            "abilities": [{"tool": "calendar.add_event", "description": "Add an event with its date."}]}


@pytest.mark.parametrize("job, app, about", [
    ({"name": "Mission status", "does": "Follow the status of current space missions"}, WORKOUTS, False),
    ({"name": "Celestial events", "does": "Tell about upcoming celestial events"}, CALENDAR, False),
    ({"name": "Exoplanet data", "does": "Look up data about exoplanets"}, CALENDAR, False),
    ({"name": "Workout log", "does": "Log my workouts"}, WORKOUTS, True),
    ({"name": "Family calendar", "does": "Keep the family's plans in one place"}, CALENDAR, True),
    ({"name": "Doctor visits", "does": "Remember the date of each appointment"}, CALENDAR, True),
])
def test_the_store_matcher_refuses_a_generic_word_only_match(job, app, about):
    assert store.about_job(job, app) is about
    offer = {"package": app["id"], "name": app["name"], "tool": app["abilities"][0]["tool"], "picked": [],
             "judged": True}                                                       # D181: the judge said yes
    kept = store._store_offer(offer, [app], job)                                     # noqa: SLF001 - the Core's check
    assert (kept is not None) is about                                               # no real match: nothing said


# -- 3 and 4: the name screen, and one line said after each step ------------------------------------------------------
def test_the_name_screen_has_one_question_one_help_line_and_names_to_tap(state):
    eng = Kit(state).engine()
    eng.submit("goal", {"goal": GOAL}, renderer="browser")
    screen = eng.submit("name", {}, renderer="browser")
    f = screen["field"]
    assert screen["lines"] == [] and f["label"] == "What should your bot be called?" and f["default"] == "Puff"
    words = " ".join([f["help"], f.get("hint", "")] + screen["lines"])
    assert "below" not in words and "could not" not in words and not f.get("hint")
    assert [o["value"] for o in f["options"]] == ["Puff"] + engine_mod.names_from_goal(GOAL)
    assert engine_mod.names_from_goal(GOAL) == engine_mod.names_from_goal(" a bot that KNOWS everything about space ")


def test_each_step_says_one_line_when_it_is_done(state):
    eng = Kit(state).engine()
    eng.submit("goal", {"goal": GOAL}, renderer="browser")
    for step, answers in (("name", {"name": "Nova"}), ("look", {"theme": "clean"}), ("brain", {"model": ""})):
        done = eng.submit(step, answers, renderer="browser")
        assert done["status"] == "done" and len(done["lines"]) == 1, (step, done["lines"])


# -- 2: the goal's examples wrap and never clip ----------------------------------------------------------------------
def test_setup_chips_wrap_and_are_never_cut():
    css = re.sub(r"/\*.*?\*/", "", (WEB / "desktop.css").read_text(encoding="utf-8"), flags=re.S)
    rule = re.findall(r"\.wiz \.chips \.chip \{([^}]*)\}", css)[-1]
    assert "white-space: normal" in rule and "max-width: 100%" in rule and "overflow: visible" in rule
    assert css.rindex(".wiz .chips .chip {") > css.index("\n.chip {")               # later, so it wins over .chip's 34ch
    assert "flex-wrap: wrap" in re.findall(r"\.wiz \.chips \{([^}]*)\}", css)[0]


# -- 11: the plan card's text, hashed, is byte for byte what it was --------------------------------------------------
def _job(n, name, **plan):
    return {"n": n, "name": name, "does": name,
            "plan": {"reuse": None, "candidates": [], "not_used": [], "notes": [], "code": [], **plan}}


def test_the_plan_cards_hashed_text_is_unchanged():
    """The same fixture card as at a500d1a2, before D180: the window only lays its lines out."""
    jobs = [_job(0, "Workout log", store={"package": "fitfam", "name": "FitFam", "tool": "fitfam.log_workout", "picked": []}),
            _job(1, "Star map"), _job(2, "Space news")]
    card = store.card(GOAL, jobs, [], {"where": "local", "looks": True})
    # D189 changed this card on purpose: the store app moved to its own card, the "After your Yes" line no longer
    # covers tries and made apps, and the card says what Yes and No mean. Hash of the card after D189.
    assert card_sha(card) == "e202269f913ce6f4cd7ee7631e0b5fc8662588596075e9bd8ab0febf10a120b3"
    assert [must_read(x) for x in card["lines"]].count(True) == 1                      # the "After your Yes" line


# -- 13 and 15: the installers ---------------------------------------------------------------------------------------
def test_the_installers_honour_puffpai_home_and_say_the_dashboard():
    ps1 = (REPO / "install.ps1").read_text(encoding="utf-8")
    assert "[System.IO.Path]::IsPathRooted($env:PUFFPAI_HOME.Trim())" in ps1 and "$Home_ = $env:PUFFPAI_HOME.Trim()" in ps1
    home = ps1.index("if ($HomeMoved) {")                                                # every launcher carries it
    assert "@($Launcher, $StopLauncher, $ChatLauncher, $SignInLauncher, $WindowLauncher)" in ps1[home:home + 120]
    assert "(Add-HomeLine (Get-Content -LiteralPath $written))" in ps1
    assert "Your bot's folder: \" + $BotDir" in ps1
    sh = (REPO / "install.sh").read_text(encoding="utf-8")
    assert 'case "${PUFFPAI_HOME:-}" in /*) HOME_MOVED=1' in sh and 'BOT_HOME="$PUFFPAI_HOME"' in sh
    assert 'DATA_ENV="export PUFFPAI_HOME=$(printf \'%q\' "$BOT_HOME")"' in sh and 'say "  Your bot\'s folder: $BOT_DIR"' in sh
    for text in (ps1, sh):
        assert "your Desktop" not in text


def test_the_installer_says_only_the_python_it_picked_unless_verbose():
    ps1 = (REPO / "install.ps1").read_text(encoding="utf-8")
    assert "-Notes $PyNotes" in ps1 and '$VerbosePreference -eq "Continue"' in ps1 and "[void]$LogOnly.AddRange(@($PyNotes))" in ps1
    assert ps1.count("try { Stop-Transcript | Out-Null } catch { }") == 1             # only inside Stop-Log
