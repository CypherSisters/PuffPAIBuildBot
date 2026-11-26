"""Routines v0 (D169): the schedule maths, the one file, the Core's routine thread, a routine turn that never changes
anything, the chat tools and the API. Every clock here is injected; nothing sleeps."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest

from puffpai_core.routines import chat as routine_chat
from puffpai_core.routines import scheduler as routine_clock
from puffpai_core.routines.scheduler import Scheduler
from puffpai_core.routines.store import (FULL_LINE, MAX_ROUTINES, RoutineError, RoutineStore, make_when, next_after,
                                         parse_time, when_words)
from puffpai_core.routines.turn import conversation_id
from zone2_doubles import ConsentDouble, FakeRuntime, call, make_brain

WED = datetime(2026, 11, 11, 6, 0)          # a Wednesday


def test_the_calendar_is_what_the_tests_think():
    assert WED.weekday() == 2


# -- the schedule maths ---------------------------------------------------------------------------------
def test_every_day_today_then_across_midnight():
    when = make_when("7am")
    assert when == {"kind": "daily", "time": "07:00"}
    assert next_after(when, WED) == datetime(2026, 11, 11, 7, 0)
    assert next_after(when, datetime(2026, 11, 11, 7, 0)) == datetime(2026, 11, 12, 7, 0)      # strictly after
    assert next_after(make_when("00:15"), datetime(2026, 11, 11, 23, 59)) == datetime(2026, 11, 12, 0, 15)
    assert next_after(make_when("23:30"), datetime(2026, 12, 31, 23, 45)) == datetime(2027, 1, 1, 23, 30)


def test_chosen_weekdays_skip_the_gap():
    when = make_when("17:00", "monday and Fridays")
    assert when == {"kind": "days", "days": [0, 4], "time": "17:00"}
    assert next_after(when, WED) == datetime(2026, 11, 13, 17, 0)                     # Wednesday to Friday
    assert next_after(when, datetime(2026, 11, 13, 17, 0)) == datetime(2026, 11, 16, 17, 0)   # Friday to Monday
    assert make_when("7:30 pm", "weekdays")["days"] == [0, 1, 2, 3, 4]
    assert next_after(make_when("09:00", "weekends"), WED) == datetime(2026, 11, 14, 9, 0)
    assert make_when("07:00", "every day") == make_when("07:00", "") == {"kind": "daily", "time": "07:00"}


def test_every_n_hours_and_once():
    assert next_after(make_when(every_hours=3), datetime(2026, 11, 11, 10, 20, 31)) == datetime(2026, 11, 11, 13, 20)
    once = make_when("07:00", date_="2026-11-20")
    assert once == {"kind": "once", "at": "2026-11-20T07:00"}
    assert next_after(once, WED) == datetime(2026, 11, 20, 7, 0)
    assert next_after(once, datetime(2026, 11, 20, 7, 0)) is None


def test_plain_words_and_plain_refusals():
    assert when_words(make_when("07:00")) == "Every day at 7:00 AM"
    assert when_words(make_when("17:00", "monday, friday")) == "Mondays and Fridays at 5:00 PM"
    assert when_words(make_when("19:30", "weekdays")) == "Weekdays at 7:30 PM"
    assert when_words(make_when(every_hours=1)) == "Every hour"
    assert when_words(make_when("12:00", date_="2026-11-20")) == "Once, on Friday 20 November 2026 at 12:00 PM"
    for bad in (lambda: make_when(), lambda: parse_time("25:00"), lambda: parse_time("13pm"),
                lambda: make_when("07:00", "someday"), lambda: make_when(every_hours=0.5),
                lambda: make_when(every_hours=1000)):
        with pytest.raises(RoutineError):
            bad()


# -- the one file -----------------------------------------------------------------------------------------
def test_the_store_survives_a_restart_and_has_a_cap(state):
    store = RoutineStore.for_bot(state)
    r = store.add("Give me a morning summary", make_when("07:00"), now=WED)
    assert (state / "routines.json").is_file()
    again = RoutineStore.for_bot(state).get(r["id"])                       # a new Core start reads the same file
    assert again == r and again["on"] is True and again["next_run"] == "2026-11-11T07:00:00"
    assert RoutineStore.for_bot(state).find("morning summary")["id"] == r["id"]
    for i in range(MAX_ROUTINES - 1):
        store.add(f"ask {i}", make_when("08:00"), now=WED)
    with pytest.raises(RoutineError) as got:
        store.add("one more", make_when("08:00"), now=WED)
    assert str(got.value) == FULL_LINE
    with pytest.raises(RoutineError):
        store.add("too late", make_when("07:00", date_="2026-11-01"), now=WED)


# -- the routine thread -------------------------------------------------------------------------------------
class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _setup(state, freshtable, *script, consent=None, checklist=None):
    rt = FakeRuntime(*script)
    brain, items, _reg = make_brain(state, freshtable, rt, consent=consent, checklist=checklist)
    store = RoutineStore.for_bot(state)
    posts: list[tuple[str, str]] = []
    clock = Clock(WED)
    sched = Scheduler(store, lambda: brain, lambda title, text: posts.append((title, text)), clock=clock, tick_s=3600)
    return rt, brain, items, store, posts, clock, sched


def test_a_due_routine_runs_one_turn_in_its_own_conversation_and_posts_a_notice(state, freshtable):
    rt, brain, _items, store, posts, clock, sched = _setup(state, freshtable, {"text": "Mars is bright tonight."})
    r = store.add("Give me today's space update", make_when("07:00"), name="Space update", now=WED)
    sched.tick()
    assert rt.calls == [] and posts == []                                   # 06:00: not due yet
    clock.now = datetime(2026, 11, 11, 7, 0, 30)
    sched.tick()
    assert len(rt.calls) == 1 and "Give me today's space update" in rt.seen(0)
    assert posts == [("Space update", "Mars is bright tonight.")]
    got = store.get(r["id"])
    assert got["last_result"] == "Mars is bright tonight." and got["next_run"] == "2026-11-12T07:00:00"
    assert got["fails"] == 0 and got["last_run"] == "2026-11-11T07:00:30"
    assert [m["role"] for m in brain.store.load(conversation_id(r["id"]))] == ["user", "assistant"]
    assert brain.store.load("main") == []                                   # never in her chat
    sched.tick()
    assert len(rt.calls) == 1 and len(posts) == 1                           # once per time


class NoChecklist:
    def __init__(self) -> None:
        self.added: list = []

    def add(self, *a, **kw):
        self.added.append(a)
        return {"id": "x", "title": "x"}


def test_a_changing_tool_never_runs_in_a_routine_turn_and_the_notice_says_what_it_wanted(state, freshtable):
    consent, checklist = ConsentDouble(True), NoChecklist()      # even a Yes that would say yes is never asked
    rt, _brain, items, store, posts, clock, sched = _setup(
        state, freshtable, call("freshtable__show_list"), call("freshtable__add_to_list", item="milk"),
        call("checklist_add", title="Buy milk", why="the list"), {"text": "The list was empty; milk is not on it."},
        consent=consent, checklist=checklist)
    store.add("Check my shopping list and put milk on it", make_when("07:00"), name="Shopping", now=WED)
    clock.now = datetime(2026, 11, 11, 7, 1)
    sched.tick()
    assert items == [] and checklist.added == [] and consent.questions == []
    tool_lines = [m["content"] for m in rt.calls[1]["messages"] if m.get("role") == "tool"]
    assert any("The list is empty" in t for t in tool_lines)                 # a read-only tool still runs
    title, text = posts[0]
    assert title == "Shopping" and text.startswith("The list was empty; milk is not on it.")
    assert "nothing was changed" in text and "freshtable.add_to_list (item: milk)" in text and "checklist_add" in text


def test_a_busy_brain_makes_a_routine_wait(state, freshtable):
    rt, brain, _items, store, posts, clock, sched = _setup(state, freshtable, {"text": "Done waiting."})
    r = store.add("Give me a morning summary", make_when("07:00"), now=WED)
    clock.now = datetime(2026, 11, 11, 7, 0)
    brain._turns[0] = 1                                                      # her chat is running
    sched.tick()
    assert rt.calls == [] and posts == [] and store.get(r["id"])["next_run"] == "2026-11-11T07:00:00"
    brain._turns[0] = 0
    clock.now = datetime(2026, 11, 11, 7, 0, 30)
    sched.tick()
    assert len(rt.calls) == 1 and posts[0][1] == "Done waiting."


def test_three_failures_in_a_row_turn_it_off(state, freshtable):
    rt, _brain, _items, store, posts, clock, sched = _setup(state, freshtable)       # the model says nothing
    r = store.add("Give me a morning summary", make_when("07:00"), name="Summary", now=WED)
    for day in (11, 12, 13):
        clock.now = datetime(2026, 11, day, 7, 0, 5)
        sched.tick()
        got = store.get(r["id"])
        assert got["fails"] == day - 10
        assert got["on"] is (day < 13)
    assert [p[0] for p in posts] == ["Summary: did not run"] * 3
    assert "stays on" in posts[0][1] and "the brain gave no answer" in posts[0][1]
    assert "turned off" in posts[2][1]
    clock.now = datetime(2026, 11, 14, 7, 0, 5)
    sched.tick()
    assert len(posts) == 3 and len(rt.calls) == 3


def test_a_missed_run_fires_once_at_start_and_an_old_one_is_skipped(state, freshtable):
    rt, _brain, _items, store, posts, clock, sched = _setup(state, freshtable, {"text": "Made up."})
    recent = store.add("Give me a morning summary", make_when("07:00"), name="Recent", now=WED)
    old = store.add("Give me an evening summary", make_when("20:00"), name="Old", now=datetime(2026, 11, 8, 6, 0))
    clock.now = datetime(2026, 11, 11, 18, 0)                                # the bot was off from before 07:00
    sched.start()                                                            # the Core starts: the first tick at once
    try:
        end = time.monotonic() + 10
        while not posts and time.monotonic() < end:
            time.sleep(0.02)
    finally:
        sched.stop()
    assert not sched.running
    assert posts == [("Recent", "Made up.")] and len(rt.calls) == 1
    assert store.get(recent["id"])["next_run"] == "2026-11-12T07:00:00"
    skipped = store.get(old["id"])                                           # due 11-08 20:00: more than a day ago
    assert skipped["next_run"] == "2026-11-11T20:00:00" and skipped["last_result"].startswith("Missed")
    clock.now = datetime(2026, 11, 11, 18, 1)
    sched.tick()
    assert len(rt.calls) == 1                                                # never twice for one missed day


def test_run_now_keeps_the_schedule(state, freshtable):
    rt, _brain, _items, store, posts, _clock, sched = _setup(state, freshtable, {"text": "Now."})
    r = store.add("Give me a morning summary", make_when("07:00"), now=WED)
    sched.run_now(r["id"])
    sched.tick()
    assert posts[0][1] == "Now." and store.get(r["id"])["next_run"] == "2026-11-11T07:00:00"


def test_the_core_starts_and_stops_the_routine_thread(core):
    from puffpai_core import wiring
    wiring.start(core)
    try:
        assert isinstance(core.routines, Scheduler) and core.routines.running
    finally:
        wiring.stop(core)
    assert not core.routines.running
    assert not [t for t in threading.enumerate() if t.name == "routines"]


# -- chat ---------------------------------------------------------------------------------------------------
def test_add_routine_asks_first_and_saves_nothing_without_the_yes(state, freshtable):
    ask = call("add_routine", ask="Give me a space update", time="07:00", days="every day")
    consent = ConsentDouble(False)
    rt = FakeRuntime(ask, {"text": "Okay, I did not save it."})
    brain, _items, _reg = make_brain(state, freshtable, rt, consent=consent)
    brain.turn("every morning at 7 give me a space update")
    assert "add_routine" in [t["function"]["name"] for t in rt.calls[0]["tools"]]
    q = consent.questions[0]
    assert q["kind"] == "core_change" and q["tool"] == "add_routine"
    assert "asks: Give me a space update" in q["arguments"] and "when: Every day at 7:00 AM" in q["arguments"]
    assert RoutineStore.for_bot(state).list() == []
    consent.answer = True
    rt.script = [ask, {"text": "Saved."}]
    brain.turn("every morning at 7 give me a space update")
    [r] = RoutineStore.for_bot(state).list()
    assert r["ask"] == "Give me a space update" and r["when"] == {"kind": "daily", "time": "07:00"}


def test_routine_tools_only_on_a_turn_about_a_schedule(state, freshtable):
    rt = FakeRuntime({"text": "hi"}, {"text": "hi"})
    brain, _items, _reg = make_brain(state, freshtable, rt)
    brain.turn("shopping list")
    assert not {t.split("_")[-1] for t in [x["function"]["name"] for x in rt.calls[0]["tools"]]} & {"routine", "routines"}
    brain.turn("list my routines")
    assert "list_routines" in [x["function"]["name"] for x in rt.calls[1]["tools"]]
    assert {"add_routine", "remove_routine", "pause_routine", "list_routines"} == {t.name for t in
                                                                                    routine_chat.tools(state, str)}


# -- the API ------------------------------------------------------------------------------------------------
def test_the_routes_are_for_the_owner_only(state):
    from puffpai_core.api import create_app
    app = create_app(state)
    core, client = app.extensions["puffpai"], app.test_client()
    pkg = {"Authorization": "Bearer " + core.tokens.issue_package_token("freshtable")}
    routes = [("get", "/v1/routines"), ("post", "/v1/routines"), ("put", "/v1/routines/x"),
              ("delete", "/v1/routines/x"), ("post", "/v1/routines/x/run")]
    for method, path in routes:
        assert getattr(client, method)(path, json={}).status_code == 401, path
        assert getattr(client, method)(path, json={}, headers=pkg).status_code == 403, path
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    r = client.post("/v1/routines", headers=owner, json={"ask": "Remind me to back up my files", "time": "17:00",
                                                         "days": "friday"})
    assert r.status_code == 201 and r.json["when_words"] == "Fridays at 5:00 PM"
    rid = r.json["id"]
    assert client.post("/v1/routines", headers=owner, json={"ask": "x"}).status_code == 400
    assert client.put(f"/v1/routines/{rid}", headers=owner, json={"on": False}).json["on"] is False
    assert client.put(f"/v1/routines/{rid}", headers=owner, json={"on": True, "every_hours": 2}).json["when_words"] == "Every 2 hours"
    assert client.post(f"/v1/routines/{rid}/run", headers=owner).status_code == 409          # no routine thread here
    assert [x["id"] for x in client.get("/v1/routines", headers=owner).json["routines"]] == [rid]
    assert client.delete(f"/v1/routines/{rid}", headers=owner).status_code == 200
    assert client.delete(f"/v1/routines/{rid}", headers=owner).status_code == 404
    assert routine_clock.NOTICE_FROM == "routines"
