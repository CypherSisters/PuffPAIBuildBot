"""D230 (chat side, the owner's test 13): "stop the comfyui build" listed two builds by code and asked which, though one
was "Connect my ComfyUI", and raised no card. Now her own words pick the build by its goal, in code, and its ONE Yes
card is raised; she is asked only when her words fit none or more than one, and then by each build's goal, never by a
code alone. Her Yes on the card is still the only stop (D216).

Fake builds, a scripted fake model, the consent double. Every test runs in a temp working folder holding a decoy
``ComfyUI`` folder."""

from __future__ import annotations

import json
import re
import time
import types
from datetime import datetime, timedelta, timezone

import pytest

from zone2_doubles import ConsentDouble, FakeRuntime, call, make_brain
from puffpai_core.zone2 import building
from puffpai_core.zone2 import concierge as concierge_mod

COMFY, RECIPE, WORD = "20261116-101500-a1b2c3", "20261116-104500-d4e5f6", "20261116-110000-0f0e0d"


@pytest.fixture(autouse=True)
def decoy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "ComfyUI").mkdir(parents=True)
    monkeypatch.chdir(home)
    yield
    assert list((home / "ComfyUI").iterdir()) == []


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    now = time.time()
    frozen = types.SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(concierge_mod, "time", frozen)
    monkeypatch.setattr(building, "time", frozen)
    return now


def one(now, bid, goal, minutes=5, goal_by="owner", started=True) -> dict:
    at = (datetime.fromtimestamp(now, timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    return {"id": bid, "goal": goal, "goal_by": goal_by, "created_at": at, "started": started,
            "jobs": [{"status": "building"}, {"status": "waiting_you"}]}


class Stops:
    def __init__(self):
        self.ids: list = []

    def __call__(self, build_id):
        self.ids.append(build_id)
        return "stopped"


def _brain(state, freshtable, script, builds, answer=True):
    consent, stops = ConsentDouble(answer), Stops()
    brain, _i, _r = make_brain(state, freshtable, FakeRuntime(*script), consent=consent)
    brain.builds, brain.stop_build = (lambda: {"builds": builds}), stops
    return brain, consent, stops


def _told(brain, n=-1) -> dict:
    return json.loads([m for m in brain._runtime.calls[n]["messages"] if m.get("role") == "tool"][-1]["content"])


# -- one named of two ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["stop the comfyui build", "please cancel the ComfyUI one", "stop comfy ui",
                                  "Stop the build for connect my comfyui"])
def test_her_words_name_one_of_two_and_its_one_card_is_raised(state, freshtable, clock, text):
    builds = [one(clock, COMFY, "Connect my ComfyUI"), one(clock, RECIPE, "a recipe box for my family", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}], builds)
    brain.turn(text, personal=True)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]
    assert consent.questions[0]["goal"] == "Connect my ComfyUI"            # the card names it, for her eyes


def test_her_words_win_over_a_code_the_model_guessed(state, freshtable, clock):
    builds = [one(clock, COMFY, "Connect my ComfyUI"), one(clock, RECIPE, "a recipe box for my family", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build", build="d4e5f6"), {"text": "ok"}], builds)
    brain.turn("stop the comfyui build", personal=True)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]


def test_a_goal_the_core_wrote_is_matched_in_code_but_never_told_to_the_brain(state, freshtable, clock):
    builds = [one(clock, COMFY, "Connect my ComfyUI", goal_by="core"), one(clock, RECIPE, "a budget tracker", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}], builds)
    brain.turn("stop the comfyui build", personal=True)
    assert stops.ids == [COMFY]
    given = json.dumps([c["messages"] for c in brain._runtime.calls])
    assert "Connect my ComfyUI" not in given                              # the brain never got that goal


def test_her_no_on_the_named_builds_card_stops_nothing(state, freshtable, clock):
    builds = [one(clock, COMFY, "Connect my ComfyUI"), one(clock, RECIPE, "a recipe box", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "I stopped it."}], builds, False)
    out = brain.turn("stop the comfyui build", personal=True)
    assert len(consent.questions) == 1 and stops.ids == [] and out["text"] == building.STOP_SAID_NO


# -- one running -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["stop the build", "stop it", "cancel"])
def test_one_running_and_stop_the_build_picks_it(state, freshtable, clock, text):
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}],
                                   [one(clock, COMFY, "Connect my ComfyUI")])
    brain.turn(text, personal=True)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]


# -- ambiguous: asked by goal, never a code alone ----------------------------------------------------------------------
def test_words_that_fit_two_ask_by_their_goals_and_raise_no_card(state, freshtable, clock):
    builds = [one(clock, COMFY, "Connect my ComfyUI"), one(clock, WORD, "Connect my Word", minutes=20),
              one(clock, RECIPE, "a recipe box", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "Which one?"}], builds)
    brain.turn("stop the connect build", personal=True)
    told = _told(brain)
    assert consent.questions == [] and stops.ids == []
    assert told["said"] == building.STOP_WHICH
    assert told["ask"] == 'Which build should I stop: the build for "Connect my ComfyUI" or the build for "Connect my Word"?'
    assert [b["build"] for b in told["builds"]] == ["a1b2c3", "0f0e0d"]       # only the two her words fit


def test_words_that_fit_none_ask_about_all_by_goal_and_a_core_goal_by_its_time(state, freshtable, clock):
    builds = [one(clock, COMFY, "Add owner/x from GitHub", goal_by="core", minutes=12),
              one(clock, RECIPE, "a recipe box", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "Which one?"}], builds)
    brain.turn("you can stop the builds please", personal=True)
    told = _told(brain)
    assert consent.questions == [] and told["said"] == building.STOP_WHICH
    assert told["ask"] == ('Which build should I stop: the build that started 12 minutes ago (2 jobs) or the build for '
                           '"a recipe box"?')
    assert "owner/x" not in json.dumps(told) and "GitHub" not in json.dumps(told)
    for row in told["builds"]:
        assert row["goal"] and not re.fullmatch(r"[0-9a-f]+", row["goal"])  # never a code alone


def test_then_her_answer_by_goal_raises_that_ones_card(state, freshtable, clock):
    builds = [one(clock, COMFY, "Connect my ComfyUI"), one(clock, RECIPE, "a recipe box", minutes=50)]
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}], builds)
    brain.turn("the recipe one", personal=True)                            # stop_build is offered: a build is open
    assert [q["build"] for q in consent.questions] == [RECIPE] and stops.ids == [RECIPE]


# -- none running ----------------------------------------------------------------------------------------------------
def test_none_running_says_so_and_raises_no_card(state, freshtable, clock):
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}], [])
    brain.turn("stop the comfyui build", personal=True)
    assert _told(brain) == {"stopped": False, "changed": False, "said": building.STOP_NONE}
    assert consent.questions == [] and stops.ids == []


# -- the matcher itself ----------------------------------------------------------------------------------------------
def test_named_by_reads_goal_words_only_and_keeps_the_best(clock):
    found = building.open_builds({"builds": [one(clock, COMFY, "Connect my Comfy UI"),
                                             one(clock, RECIPE, "a recipe box", minutes=50)]}, clock)
    assert [b["id"] for b in building.named_by(found, "stop the comfyui build")] == [COMFY]
    assert [b["id"] for b in building.named_by(found, "stop the recipes build")] == [RECIPE]
    assert building.named_by(found, "stop the build please") == []          # "stop", "build", "please" name nothing
    assert building.named_by(found, "") == [] and building.named_by(found, None) == []
    assert [b["id"] for b in building.named_by(found, {"comfy", "ui"})] == [COMFY]   # her words as a set
    # the model's build argument is still a code only (D216): a goal word there is refused, as before
    with pytest.raises(ValueError):
        building.stop_pick({"builds": [one(clock, COMFY, "x"), one(clock, RECIPE, "y")]}, "recipe", clock)


def test_the_question_is_plain_ascii_and_reads_as_no_claim(clock):
    from puffpai_core.zone2 import loop
    found = building.open_builds({"builds": [one(clock, COMFY, "Connect my ComfyUI"),
                                             one(clock, RECIPE, "x", goal_by="core", minutes=1)]}, clock)
    got = building.stop_which(found)
    assert got["ask"].isascii() and "\u2014" not in got["ask"] and not loop.claims_work(got["ask"])
    assert "1 minute ago" in got["ask"]


# -- fix round: a negation counts only against the build it names -----------------------------------------------------
def _running(clock, n):
    return [one(clock, COMFY, "Connect my ComfyUI"), one(clock, RECIPE, "a recipe box for my family", minutes=50),
            one(clock, WORD, "a word game", minutes=20)][:n]


def _stop_turn(state, freshtable, clock, text, n):
    brain, consent, stops = _brain(state, freshtable, [call("stop_build"), {"text": "ok"}], _running(clock, n))
    brain.turn(text, personal=True)
    return brain, consent, stops


KEEP_AND_STOP_OTHERS = ["don't stop the comfyui build, stop the other one", "do not stop the ComfyUI one, stop the rest",
                        "keep the comfyui build, stop the others", "stop the other build, not the comfyui one",
                        "leave the comfyui build and stop everything else"]


@pytest.mark.parametrize("text", KEEP_AND_STOP_OTHERS)
@pytest.mark.parametrize("n", [1, 2, 3])
def test_i_the_named_build_is_kept_and_the_others_are_asked_to_stop(state, freshtable, clock, text, n):
    brain, consent, stops = _stop_turn(state, freshtable, clock, text, n)
    if n == 1:                                   # nothing else runs: nothing stopped, said so
        assert consent.questions == [] and stops.ids == [] and _told(brain)["said"] == building.STOP_KEPT
    elif n == 2:                                 # the one other build gets the card
        assert [q["build"] for q in consent.questions] == [RECIPE] and stops.ids == [RECIPE]
    else:                                        # several others: she is asked which, the kept one is not listed
        told = _told(brain)
        assert consent.questions == [] and stops.ids == [] and len(told["builds"]) == 2
        assert "ComfyUI" not in json.dumps(told)


@pytest.mark.parametrize("text", ["don't stop the comfyui build", "do not stop the ComfyUI one",
                                  "please don\u2019t stop the comfy ui build"])
@pytest.mark.parametrize("n", [1, 2, 3])
def test_ii_the_named_build_kept_and_nothing_else_asked_stops_nothing(state, freshtable, clock, text, n):
    brain, consent, stops = _stop_turn(state, freshtable, clock, text, n)
    assert consent.questions == [] and stops.ids == []
    assert _told(brain)["said"] == building.STOP_SPARED == "Nothing was stopped."


@pytest.mark.parametrize("text", ["stop the comfyui build, not the other one",
                                  "stop the comfyui build and keep the other one",
                                  "stop the comfyui build but leave the rest",
                                  "stop the comfyui build, don't stop anything else"])
@pytest.mark.parametrize("n", [1, 2, 3])
def test_iii_the_named_build_is_stopped_when_the_others_are_kept(state, freshtable, clock, text, n):
    _brain_, consent, stops = _stop_turn(state, freshtable, clock, text, n)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]


@pytest.mark.parametrize("n", [1, 2, 3])
def test_iv_a_plain_stop_by_name_is_unchanged(state, freshtable, clock, n):
    _brain_, consent, stops = _stop_turn(state, freshtable, clock, "stop the comfyui build", n)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]


@pytest.mark.parametrize("text", ["keep the recipe box going but stop the comfyui build",
                                  "stop the comfyui one, not the recipe one",
                                  "don't stop the recipe build, stop the comfyui one"])
@pytest.mark.parametrize("n", [2, 3])
def test_a_build_kept_by_name_and_another_stopped_by_name(state, freshtable, clock, text, n):
    _brain_, consent, stops = _stop_turn(state, freshtable, clock, text, n)
    assert [q["build"] for q in consent.questions] == [COMFY] and stops.ids == [COMFY]
