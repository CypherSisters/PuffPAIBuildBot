"""D231 and D233, fourth round: one ask never decides reuse, subjects are screened before they are stored and her card
says when her subject could not be used, Check again says what really happens with tries off, and the default refusal
for a found app is the freeze line. The re-plan rule is ``tests/test_d233_replan.py``; once-only adds are in
``tests/test_d231_her_repo.py``."""

from __future__ import annotations

import json

from puffpai_core.zone3.toolsmith import find, recommend
from puffpai_core.zone3.toolsmith_host import knowledge as K, public_read, service, store
from test_d231_her_repo_address import _owner, w  # noqa: F401 - the fixture
from test_i3a_proof_fixes import BrainDouble, FitLink, freshtable_row
from toolsmith_fakes import World


# -- 1. one ask never decides reuse ------------------------------------------------------------------------------------
class _Split(BrainDouble):
    """The first ask picks freshtable; the second (never reached when time is up) picks another app."""

    def __call__(self, package, ask):
        self.seen.append((package, ask))
        pkg = "freshtable" if "shopping" in ask else "notes-app"
        return {"ok": True, "asked": True, "package": pkg, "called": [f"{pkg}.add_item"], "reason": ""}


ROWS = [freshtable_row(), {**freshtable_row(), "id": "notes-app", "name": "Notes"}]
JOB = {"name": "Egg timer", "does": "remind me when the eggs are done", "sample_ask": "put eggs on the shopping list"}


def test_time_up_after_one_ask_is_no_reuse(tmp_path):
    t = {"n": 0}

    def clock():
        t["n"] += 1
        return 0 if t["n"] <= 1 else 100              # the plan's time is up after the first ask
    brain = _Split()
    f = find.Finder(FitLink(brain), tmp_path, clock=clock, ends_at=50)
    not_used: list = []
    assert f.brain_reuse(JOB, ROWS, not_used, []) is None and f.ran_late
    assert len(brain.seen) == 1 and "one ask alone never decides reuse" in not_used[-1]["detail"]


def test_time_up_before_the_first_ask_asks_nothing(tmp_path):
    brain = _Split()
    f = find.Finder(FitLink(brain), tmp_path, clock=lambda: 100, ends_at=50)
    assert f.brain_reuse(JOB, ROWS, [], []) is None and brain.seen == []


def test_two_asks_that_agree_still_reuse(tmp_path):
    class Same(BrainDouble):
        def __call__(self, package, ask):
            self.seen.append((package, ask))
            return {"ok": True, "asked": True, "package": "freshtable", "called": ["freshtable.add_item"], "reason": ""}
    assert find.Finder(FitLink(Same()), tmp_path).brain_reuse(JOB, ROWS, [], []) == "freshtable"


# -- 5. subjects are screened before they are stored -------------------------------------------------------------------
def test_a_household_name_is_never_stored_and_the_card_says_use_plain_words(w):
    w.ports.household_names = lambda: ["Robin Example"]
    assert w.host.her_subjects("find books about Robin") == ([], True)
    assert w.host.her_subjects("add books about first aid") == (["first aid"], False)
    for words in ("add books about world war 2", "add books about 3d printing", "add books about children's health",
                  "add books about one two three four five six"):
        assert w.host.her_subjects(words) == ([], True), words
    assert w.host.her_subjects("connect my ComfyUI") == ([], False)       # no reading asked: the plain line
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": "an app", "words": "find books about Robin"}, headers=o)
    b = w.host.store.read(r.json["id"])
    assert b["read_subjects"] == [] and bool(b.get("read_dropped")) is True and "robin" not in json.dumps(b).lower()
    jobs = [{"n": 0, "name": "An app", "pasted": [], "plan": {"reuse": None, "candidates": []}}]
    card = store.card("an app", jobs, [], {"where": "local"}, knowledge={"topics": []}, frozen=True, knowledge_off="dropped")
    assert K.KNOWLEDGE_DROPPED_LINE in card["lines"] and K.KNOWLEDGE_OFF_LINE not in card["lines"]
    assert K.KNOWLEDGE_DROPPED_LINE == ("This build adds no reading. I could not use that subject. Use plain words and say where it goes, "
                                        "like: find articles about first aid for my knowledge library.")


def test_no_household_reader_keeps_no_subject(w):
    w.ports.household_names = lambda: (_ for _ in ()).throw(OSError("locked"))
    assert w.host.her_subjects("add books about first aid") == ([], True)    # fail closed


# -- 6 and 7. the default path's words ----------------------------------------------------------------------------------
def test_check_again_and_a_found_app_say_what_happens_with_tries_off(tmp_path, state):
    world = World(tmp_path, state)
    try:
        b = world.build_with_yes([], {"name": "Garden helper", "does": "plans what to sow", "sample_ask": ""})
        assert public_read.found_why_not(world.host, b) == recommend.FROZEN_LINE
        card = world.host._again_card(b, [b["jobs"][0]["id"]], world.host.settings(), "why")
        assert "looks again for 1 job" in card["sentence"] and "Nothing is downloaded or run." in card["sentence"]
        assert " tries " not in card["sentence"]
        assert "nothing is downloaded or run" in service.AGAIN_SAY_FROZEN
    finally:
        world.host.stop(timeout=10)
