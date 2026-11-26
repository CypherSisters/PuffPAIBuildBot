"""D252: the ask loop's runaway guard is 8 calls; a package tool's Yes card in chat waits only a moment in the turn (as
D250's core cards do), and her answer later still works; chat says a library is ready when its indexing ends."""

from __future__ import annotations

import time
import types

import pytest

from conftest import wait_for
from puffpai_core import wiring
from puffpai_core.consent import card_sha
from puffpai_core.zone1 import books
from puffpai_core.zone2.tools import CARD_UP_LINE, ToolTable, call as call_tool, make
from puffpai_core.zone3.toolsmith import knowledge as loop_mod
from puffpai_core.zone3.toolsmith_host.knowledge_downloads import package_id


# -- fix 1: the guard ------------------------------------------------------------------------------------------------
class Searcher:
    """A model that never calls done: a new search every time."""

    def __init__(self):
        self.users: list[str] = []

    def brain_json(self, _system, user, **_k):
        self.users.append(user)
        return {"tool": "search_materials", "args": {"query": f"topic {len(self.users)}"}}

    def knowledge_search(self, query):
        return {"sent": True, "query": query, "items": []}


def test_the_loop_stops_at_8_calls_and_the_last_one_is_told_to_call_done():
    assert loop_mod.MAX_CALLS == 8
    link = Searcher()
    got = loop_mod.ask_loop(link, "I need books on wilderness first aid", time.time() + 60)
    assert len(got["calls"]) == 8 and len(link.users) == 8
    assert "This is your last call: call done with your picks." in link.users[-1]
    assert "(2 calls left)" in link.users[-2] and "last call" not in link.users[-2]
    assert "as often as you like" not in loop_mod.LOOP_SYSTEM


# -- fix 3: a package tool's card in a chat turn ----------------------------------------------------------------------
class Asks:
    def review_action(self, package, tool, args, *, labels=(), caller=""):
        return {"verdict": "ask", "reason_code": "needs_yes", "review_id": "rv_9", "floor": False, "line": ""}

    def see_tools(self, *a, **k):
        pass


def _call(cards, later=None):
    c = {"package": "notes", "name": "add_note", "args": {"text": "soup"}, "summary": ["text: soup"],
         "notify": cards.append}
    return dict(c, later=later) if later else c


def _answer(core, cards, word):
    core.consent.answer(cards[0]["consent_id"], word, "tap", by="owner", card_sha=cards[0]["card_sha"])


@pytest.mark.parametrize("word", ["yes", "no"])
def test_a_tool_card_in_chat_ends_the_turn_and_her_answer_later_still_counts(core, word):
    review = wiring.tool_review(core, Asks(), wait_s=20, turn_s=0.05)
    cards, later = [], []
    began = time.monotonic()
    got = review(_call(cards, later.append))
    assert time.monotonic() - began < 5                                   # never the card's whole life
    assert got["run"] is False and got["asked"] is True and got["end"] is True and got["line"] == CARD_UP_LINE
    assert core.consent.get(cards[0]["consent_id"])["status"] == "pending"   # the card keeps its life
    assert not later                                                      # nothing said, nothing run yet
    _answer(core, cards, word)
    said = wait_for(lambda: later, 20)[0]
    if word == "yes":
        assert said["run"] is True and said["review_id"] == "rv_9"         # her Yes, for exactly this call
    else:
        assert said["run"] is False and "said No" in said["line"]


def test_a_tool_card_nobody_answers_runs_nothing(core):
    review = wiring.tool_review(core, Asks(), wait_s=0.3, turn_s=0.05)
    cards, later = [], []
    assert review(_call(cards, later.append))["line"] == CARD_UP_LINE
    said = wait_for(lambda: later, 20)[0]
    assert said["run"] is False and "got no answer in time" in said["line"]
    assert core.consent.get(cards[0]["consent_id"])["status"] != "granted"


def test_outside_a_chat_turn_the_call_still_waits_for_her_answer(core):
    """No ``later`` (Toolsmith's own calls, a routine): the call waits as before, and a Yes runs it."""
    review = wiring.tool_review(core, Asks(), wait_s=20, turn_s=0.05)
    cards = []
    got = {}
    import threading
    t = threading.Thread(target=lambda: got.update(review(_call(cards))), daemon=True)
    t.start()
    wait_for(lambda: cards, 20)
    time.sleep(0.3)
    assert t.is_alive()                                                   # still waiting past turn_s
    _answer(core, cards, "yes")
    t.join(20)
    assert got["run"] is True


def test_in_chat_her_later_yes_runs_the_tool_once_and_says_it_and_a_no_runs_nothing(core):
    review = wiring.tool_review(core, Asks(), wait_s=20, turn_s=0.05)
    for word in ("yes", "no"):
        ran, said, cards = [], [], []
        tool = make("notes.add_note", "Add a note.", {"properties": {"text": {"type": "string"}}},
                    lambda args, ctx: ran.append((args, ctx.get("review_id"))) or {"said": "Added."}, changes=True,
                    package="notes")
        ctx = {"review": lambda c: review(dict(c, summary=["text: soup"], notify=cards.append)),
               "say_later": said.append}
        got = call_tool(ToolTable([tool]), "notes__add_note", {"text": "soup"}, ctx)
        assert got["ok"] is False and got["error"] == CARD_UP_LINE and got["end_turn"] is True and not ran
        _answer(core, cards, word)
        wait_for(lambda: said, 20)
        if word == "yes":
            assert ran == [({"text": "soup"}, "rv_9")] and said == ["Added."]
        else:
            assert not ran and "said No" in said[0]


# -- fix 2: chat says a library is ready -----------------------------------------------------------------------------
def test_chat_says_once_when_a_library_from_this_build_is_ready(core, tmp_path, monkeypatch):
    offer = {"source": "kiwix", "id": "water_treatment_en", "title": "Water Treatment Library"}
    mine, other = package_id("kiwix", "water_treatment_en"), "kn-kiwix-other-0000"
    rounds = [[{"source": mine, "title": "Water Treatment Library", "stage": "indexing"},
               {"source": other, "title": "Other", "stage": "indexing"}],
              [{"source": mine, "title": "Water Treatment Library", "stage": "indexing"},
               {"source": other, "title": "Other", "stage": "ready"}],
              [{"source": mine, "title": "Water Treatment Library", "stage": "ready"},
               {"source": other, "title": "Other", "stage": "ready"}]]
    seen = []
    monkeypatch.setattr(books, "libraries", lambda _s: seen.append(1) or rounds[min(len(seen) - 1, len(rounds) - 1)])
    posted = []
    monkeypatch.setattr(core, "notices", types.SimpleNamespace(post=lambda who, n: posted.append(n["text"])), raising=False)
    said = []
    wiring._say_ready(core, types.SimpleNamespace(state=tmp_path), {"knowledge_plan": {"offers": [offer]}},
                      said.append, 0.01, time.monotonic() + 10)
    line = "Water Treatment Library is ready: ask me about it."
    assert said == [line] and posted == [line]                            # once, and not for another build's library


@pytest.mark.parametrize("end", ["failed", None])
def test_a_library_that_fails_or_is_removed_says_nothing_in_chat(core, tmp_path, monkeypatch, end):
    pid = package_id("kiwix", "water_treatment_en")
    rounds = [[{"source": pid, "title": "W", "stage": "indexing"}], [{"source": pid, "title": "W", "stage": end}] if end else []]
    seen = []
    monkeypatch.setattr(books, "libraries", lambda _s: seen.append(1) or rounds[min(len(seen) - 1, 1)])
    said = []
    wiring._say_ready(core, types.SimpleNamespace(state=tmp_path),
                      {"knowledge_plan": {"offers": [{"source": "kiwix", "id": "water_treatment_en"}]}},
                      said.append, 0.01, time.monotonic() + 10)
    assert said == [] and len(seen) == 2                                  # it stopped watching, quietly


def test_a_build_with_nothing_indexing_never_watches(core, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(books, "libraries", lambda _s: seen.append(1) or [])
    said = []
    wiring._say_ready(core, types.SimpleNamespace(state=tmp_path), {}, said.append, 0.01, time.monotonic() + 10)
    assert said == [] and len(seen) == 1


def test_a_real_library_reads_ready_from_the_tracker(tmp_path):
    """The stages ``_say_ready`` reads are D250's own: indexing while the tracker has it, ready once its job is done."""
    state = tmp_path / "s"
    pid = package_id("kiwix", "water_treatment_en")
    folder = books.fetched.root(state) / pid
    folder.mkdir(parents=True)
    (folder / "puffpai.json").write_text('{"name": "Water Treatment Library"}', encoding="utf-8")
    books.track(state, pid, "indexing", 0, 10)
    row = [r for r in books.libraries(state) if r["source"] == pid][0]
    assert row["stage"] == "indexing" and row["title"] == "Water Treatment Library"
    books._save(state, {**books._load(state), "jobs": {pid: {"zim": "w.zim", "done": True, "articles": 3}}})
    with books._track_lock:
        books._track.get(str(state), {}).pop(pid, None)
    assert [r for r in books.libraries(state) if r["source"] == pid][0]["stage"] == "ready"
