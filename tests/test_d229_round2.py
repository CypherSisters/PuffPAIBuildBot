"""D229 (chat side), round two, from the verifier's probes (copied here so they stay): the connect turn was known only by
seven words, a later turn could start a build for the same thing, a waiting flow hid the build tool on every turn, and
there was no way out in chat.

A. "this is about something she already has" is decided in code from her words (``zone2.connect_chat``): the connect
   words in any form, phrases ("hook up", "set up my", "use my", ...), one-letter misspellings, and the thing-name route
   (a thing the connect flow would find by itself, with "my", "the" or a verb).
B. A thing chat tried to connect is remembered for the conversation: a later build job naming it is refused, whatever
   her words were on that turn.
C. A flow under way no longer hides the build tool for unrelated asks; books win over a bare connect word.
D. "cancel connecting ComfyUI" sets the flow aside in chat; it never answers a card.

Scripted fake models, fake flows. Every test runs in a temp working folder holding a decoy ``ComfyUI`` folder."""

from __future__ import annotations

import json

import pytest

from zone2_doubles import ConsentDouble, FakeRuntime, call, make_brain
from puffpai_core.connect import integrate
from puffpai_core.zone2 import concierge as cg
from puffpai_core.zone2 import connect_chat, loop
from puffpai_core.zone2.tools import ToolTable

FLOW = "a" * 12
NOT_YET = "Nothing answered on port 8188, so nothing was connected yet."


@pytest.fixture(autouse=True)
def decoy(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "ComfyUI").mkdir(parents=True)
    monkeypatch.chdir(home)
    yield
    assert list((home / "ComfyUI").iterdir()) == []


class Flows:
    def __init__(self, outcome="not_yet", line=NOT_YET, active=()):
        self.outcome, self.line, self._active = outcome, line, [dict(r) for r in active]
        self.calls: list = []

    def active(self):
        return [dict(r) for r in self._active]

    def connect(self, what, port=None, wants="", way="port"):
        self.calls.append(("connect", what))
        return {"id": "f" * 12, "outcome": self.outcome, "line": self.line, "card": None}

    def advance(self, fid, pick=None):
        self.calls.append(("advance", fid))
        return {"id": fid, "outcome": self.outcome, "line": self.line, "card": None}


class Smith:
    def __init__(self):
        self.jobs: list = []

    def __call__(self, job, ctx):
        self.jobs.append(job)
        return {"ok": True, "changed": True, "said": "plan"}


def _brain(state, freshtable, script, flows, consent=None):
    rt = FakeRuntime(*script)
    b, _i, _r = make_brain(state, freshtable, rt, consent=consent or ConsentDouble(True))
    b.connect, b.toolsmith = (lambda: flows), Smith()
    return b, rt


def _offered(rt, n=0) -> list:
    return [t["function"]["name"] for t in rt.calls[n]["tools"] or []]


def _told(rt, n=-1) -> list:
    return [json.loads(m["content"]) for m in rt.calls[n]["messages"] if m.get("role") == "tool"]


# -- A: the verifier's matrix: every phrase, every dodging job ------------------------------------------------------
TEXTS = ["connect my ComfyUI", "can you hook up my ComfyUI", "integrate my ComfyUI", "plug in my ComfyUI",
         "link my ComfyUI", "set up my ComfyUI", "add my ComfyUI", "use my ComfyUI", "attach my ComfyUI",
         "pair my ComfyUI", "wire up my ComfyUI", "sync my ComfyUI", "conect my ComfyUI", "connct my ComfyUI",
         "connects my ComfyUI", "Connect-my-ComfyUI", "hook my comfyui into the bot"]
JOBS = ["connect ComfyUI", "set up ComfyUI on this computer", "install comfy-mcp from github",
        "an app for making pictures with my local image program"]


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("job", JOBS)
def test_every_phrase_is_a_connect_turn_and_no_dodging_job_starts_a_build(state, freshtable, text, job):
    b, rt = _brain(state, freshtable, [call("ask_toolsmith", job=job), {"text": "ok"}], Flows())
    b.turn(text, personal=True)
    assert "ask_toolsmith" not in _offered(rt) and "connect_thing" in _offered(rt)
    assert b.toolsmith.jobs == []


@pytest.mark.parametrize("text", ["can you hook up my Krita", "set up my Krita", "use my Krita for pictures",
                                  "conncet Krita", "intergrate Krita", "tie Krita in", "wire Krita up",
                                  "I already have Krita running", "talk to my Krita", "work with my Krita"])
def test_a_thing_no_list_knows_is_still_a_connect_turn_by_her_words(text):
    assert connect_chat.about_connecting(text)


@pytest.mark.parametrize("text", ["add an app for my plants", "set up a routine every morning",
                                  "find books about connections", "find books on gardening", "what time is it",
                                  "add the Trivia app", "add the weather app from the Store", "what does the word mean",
                                  "find books about my ComfyUI", "read about network connections"])
def test_new_things_books_and_plain_words_are_not(text):
    # D233 (reading in a connect turn): "find books about my ComfyUI" is all reading in the build's form; words that
    # start with "read about" and the like are no connect turn (tests/test_d233_reading_in_connect_turns.py).
    things = ["ComfyUI"]
    assert not connect_chat.about_connecting(text, things, ["word", "excel", "powerpoint"])


@pytest.mark.parametrize("text", ["make pictures with the ComfyUI", "can ComfyUI make me a picture? use it",
                                  "my comfy ui"])
def test_the_thing_name_route_uses_the_flows_own_matcher(text):
    assert connect_chat.about_connecting(text, ["ComfyUI"])


def _reg(state):
    from puffpai_core.registry.store import Registry
    return Registry(state / "registry.db")


def test_the_built_in_connectors_are_things_she_has_by_reach_what(state):
    c = cg.Concierge(_reg(state), state, keep=str)
    assert "ComfyUI" in c._things()                       # packages/comfyui reach.what, as _in_store reads it


@pytest.mark.skipif(not hasattr(integrate, "product_words"), reason="D236 product words land with lane f-pick")
def test_word_and_excel_count_after_my_as_in_store_reads_them(state):
    c = cg.Concierge(_reg(state), state, keep=str)
    assert {"word", "excel", "powerpoint"} <= set(c._products())
    assert connect_chat.about_connecting("can my Excel do this", c._things(), c._products())
    assert not connect_chat.about_connecting("what does the word mean", c._things(), c._products())


def test_a_program_she_added_is_a_thing_she_has(state, monkeypatch):
    monkeypatch.setattr(cg.programs, "rows", lambda _s: [{"name": "Proton Mail", "kind": "cli"}])
    c = cg.Concierge(None, state, keep=str, connect=lambda: Flows(), toolsmith=Smith())
    assert "Proton Mail" in c._things()
    assert connect_chat.about_connecting("open the Proton Mail", c._things())
    assert not connect_chat.about_connecting("open the mail app", c._things())


def test_misspellings_are_one_letter_only():
    for w in ("conect", "connct", "conncet", "intergrate", "integrat", "connnect"):
        assert connect_chat.misspelled(w), w
    for w in ("correct", "content", "collect", "contact", "integral", "concert"):
        assert not connect_chat.misspelled(w), w


# -- the owner's turn and the direct table, kept -----------------------------------------------------------------------
def test_owner_turn_starts_nothing(state, freshtable):
    f = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"),
                                       call("ask_toolsmith", job="Connect my ComfyUI", first=True),
                                       call("ask_toolsmith", job="set up ComfyUI on this computer", first=True),
                                       {"text": "x"}], f)
    b.turn("connect my ComfyUI", personal=True)
    assert b.toolsmith.jobs == [] and f.calls == [("connect", "ComfyUI")]


def test_direct_table_has_no_build_tool_and_a_connect_job_is_refused(state):
    s = Smith()
    c = cg.Concierge(None, state, keep=str, connect=lambda: Flows(), toolsmith=s)
    t = ToolTable()
    for x in c.core_tools(lambda: t, cg.words("connect my comfyui"), said="connect my comfyui"):
        t.add(x)
    assert "ask_toolsmith" not in t.names()
    every = {x.name: x for x in cg.Concierge(None, state, keep=str, connect=lambda: Flows(), toolsmith=s)
             .core_tools(lambda: None, None)}
    assert every["ask_toolsmith"].fn({"job": "Connect my ComfyUI"}, {})["said"] == cg.CONNECT_JOB and s.jobs == []


# -- B: the next turn, whatever her words ---------------------------------------------------------------------------
@pytest.mark.parametrize("job", ["set up ComfyUI on this computer", "install comfy-mcp from github",
                                 "an app for making pictures with my local image program", "Connect my ComfyUI",
                                 "find books about comfyui", "get comfyanonymous working"])
def test_after_a_failed_connect_ok_try_another_way_starts_nothing(state, freshtable, job):
    f = Flows()          # the real Flows end a not_yet flow, so nothing is under way on the next turn
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": NOT_YET},
                                       call("ask_toolsmith", job=job, first=True), {"text": "ok"}], f)
    b.turn("connect my ComfyUI", personal=True)
    b.turn("ok try another way", personal=True)
    assert "ask_toolsmith" in _offered(rt, 2)              # her words name nothing: the tool is there
    assert b.toolsmith.jobs == []
    said = _told(rt)[0]["said"]
    assert said.startswith("Nothing was started") and "build" in said
    if "ComfyUI" in job or "comfy" in job.lower():
        assert said == cg.CONNECT_SAME.format(what='"ComfyUI"', line=NOT_YET)   # what the flow last said
    assert not loop.claims_work(said)


def test_her_no_on_the_first_card_is_remembered_too(state, freshtable):
    f = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": "ok"},
                                       call("ask_toolsmith", job="set up comfy for me"), {"text": "ok"}], f,
                   consent=ConsentDouble(False))
    b.turn("connect my ComfyUI", personal=True)
    b.turn("then try something else", personal=True)
    assert f.calls == [] and b.toolsmith.jobs == []
    assert _told(rt)[0]["said"] == cg.CONNECT_SAME.format(what='"ComfyUI"', line=cg.CONNECT_SAME_NO_LINE)


def test_another_conversation_and_another_thing_are_not_blocked(state, freshtable):
    f = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": "ok"},
                                       call("ask_toolsmith", job="find books on gardening"), {"text": "ok"},
                                       call("ask_toolsmith", job="add an app for my plants"), {"text": "ok"}], f)
    b.turn("connect my ComfyUI", personal=True)
    b.turn("find books on gardening", personal=True)
    b.turn("add an app for my plants", personal=True, conversation="other")
    assert b.toolsmith.jobs == ["find books on gardening", "add an app for my plants"]


def test_a_junk_name_is_never_remembered_as_a_thing(state):
    mem = connect_chat.Memory(state)
    mem.said("main", "it", "x")
    mem.said("main", "my app", "x")
    s = Smith()
    every = {x.name: x for x in cg.Concierge(None, state, keep=str, connect=lambda: Flows(), toolsmith=s)
             .core_tools(lambda: None, None)}
    every["ask_toolsmith"].fn({"job": "find books on it and an app"}, {"conversation": "main"})
    assert s.jobs == ["find books on it and an app"]


# -- C: a flow under way hides nothing unrelated -----------------------------------------------------------------------
@pytest.mark.parametrize("text", ["find books about connections", "find books on gardening",
                                  "add the weather app from the Store", "add the Trivia app"])
@pytest.mark.parametrize("active", [False, True])
def test_unrelated_asks_reach_the_build_tool_with_or_without_a_flow(state, freshtable, text, active):
    flows = Flows(active=[{"id": FLOW, "what": "ComfyUI", "status": "active"}] if active else [])
    b, rt = _brain(state, freshtable, [call("ask_toolsmith", job=text), {"text": "ok"}], flows)
    b.turn(text, personal=True)
    assert "ask_toolsmith" in _offered(rt) and b.toolsmith.jobs == [text]


# -- D: a way out in chat ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["cancel connecting ComfyUI", "stop connecting ComfyUI",
                                  "never mind the ComfyUI connection", "cancel connecting it"])
def test_cancel_sets_the_flow_aside_answers_no_card_and_chat_does_not_go_on(state, freshtable, text):
    flows = Flows(active=[{"id": FLOW, "what": "ComfyUI", "status": "active"}])
    consent = ConsentDouble(True)
    b, rt = _brain(state, freshtable, [call("stop_connecting"), {"text": "ok"},
                                       call("connect_thing", what="ComfyUI"), {"text": "ok"}], flows, consent)
    b.turn(text, personal=True)
    names = _offered(rt, 0)
    assert "stop_connecting" in names
    assert not {"connect_thing", "ask_toolsmith", "stop_build"} & set(names)
    assert _told(rt)[0] == {"ok": True, "changed": False, "next": cg.CONNECT_END,
                            "said": cg.CONNECT_ASIDE.format(what='"ComfyUI"')}
    assert consent.questions == [] and flows.calls == []                # no card answered, no step taken
    assert connect_chat.Memory(state).aside() == {FLOW}
    b.turn("go on", personal=True)
    assert "connect_thing" not in _offered(rt, 2)                         # the only flow is set aside
    # a model that calls it anyway: the step is not taken
    assert flows.calls == [] or all(c[0] != "advance" for c in flows.calls)


def test_a_flow_set_aside_is_taken_on_again_only_by_her_naming_it(state, freshtable):
    flows = Flows(active=[{"id": FLOW, "what": "ComfyUI", "status": "active"}])
    connect_chat.Memory(state).set_aside(FLOW, "ComfyUI")
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": "ok"},
                                       call("connect_thing", what="ComfyUI"), {"text": "ok"}], flows)
    b.turn("ok carry on", personal=True)                                 # the model calls it with no ask from her
    assert "connect_thing" not in _offered(rt, 0) and flows.calls == []
    every = {x.name: x for x in cg.Concierge(None, state, keep=str, connect=lambda: flows)
             .core_tools(lambda: None, None)}                            # a caller that has every tool
    assert every["connect_thing"].fn({"what": "ComfyUI"}, {})["said"] == cg.CONNECT_WAS_ASIDE.format(what='"ComfyUI"')
    assert flows.calls == []
    b.turn("connect my ComfyUI again", personal=True)
    assert flows.calls == [("advance", FLOW)] and connect_chat.Memory(state).aside() == set()


def test_cancel_with_nothing_under_way_changes_nothing(state, freshtable):
    b, rt = _brain(state, freshtable, [call("stop_connecting"), {"text": "ok"}], Flows())
    b.turn("cancel connecting ComfyUI", personal=True)
    assert _told(rt)[0] == {"ok": False, "changed": False, "said": cg.CONNECT_ASIDE_NONE}


def test_stopping_a_build_named_like_a_thing_is_still_stop_builds(state, freshtable):
    b, rt = _brain(state, freshtable, [{"text": "ok"}], Flows())
    b.builds, b.stop_build = (lambda: {"builds": []}), (lambda _b: "stopped")
    b.turn("stop the comfyui build", personal=True)
    names = _offered(rt)
    assert "stop_build" in names and "connect_thing" not in names and "stop_connecting" not in names


def test_the_new_lines_are_plain_and_never_a_claim():
    for line in (cg.CONNECT_SAME.format(what='"x"', line="y."), cg.CONNECT_ASIDE.format(what='"x"'),
                 cg.CONNECT_ASIDE_NONE, cg.CONNECT_WAS_ASIDE.format(what='"x"')):
        assert line.isascii() and "\u2014" not in line and not loop.claims_work(line), line
