"""D233 (reading in a connect turn): chat's connect rule and the build's reading form agree.

A. A message whose EVERY clause is a reading ask in the build's form (``knowledge.only_reading``) is not a connect
   turn, even when it names something she has: ``ask_toolsmith`` is offered, the build reads her subject, and no connect
   starts.
B. A connect turn that also has a clause with reading subjects goes on as before, and the reply ends with
   ``CONNECT_NO_READING``, added in code once, on the plain and the streaming chat routes, also after a refusal.
C. No word list in ``zone2`` guesses "is this a reading ask" any more: ``connect_chat.BOOKS`` is gone.
E. ``connect_thing``, ``stop_connecting`` and ``how_do_i`` are names no program may take.

Scripted fake models, fake flows, no network, no port. Every test runs in a temp working folder holding decoy folders
named ``ComfyUI`` and ``Calibre`` (her home folder holds real folders named like programs)."""

from __future__ import annotations

import json

import pytest

from test_d231_her_repo_address import w  # noqa: F401  (a fixture: the real chat_toolsmith, a stand-in plan)
from zone2_doubles import ConsentDouble, FakeRuntime, call, make_brain
from puffpai_core.api import create_app
from puffpai_core.connect.look import Refused as LookRefused
from puffpai_core.zone2 import concierge as cg
from puffpai_core.zone2 import connect_chat, programs
from puffpai_core.zone3.toolsmith_host import knowledge as K

LINE = "I did not add any reading in this step. Ask for it on its own and say where it goes, like: find articles about first aid for my knowledge library."
HOW = "To add reading, say where it goes, like: find articles about first aid for my knowledge library. Or use Find books on the Knowledge page."
NOT_YET = "Nothing answered on port 8188, so nothing was connected yet."
HAS = ["ComfyUI", "Calibre"]


@pytest.fixture(autouse=True)
def decoy(tmp_path, monkeypatch):
    home = tmp_path / "her-home"
    for name in ("ComfyUI", "Calibre"):
        (home / name).mkdir(parents=True)
    monkeypatch.chdir(home)
    yield
    assert all(list((home / n).iterdir()) == [] for n in ("ComfyUI", "Calibre"))


class Flows:
    def __init__(self, refuse: str = ""):
        self.refuse = refuse
        self.calls: list = []

    def active(self):
        return []

    def connect(self, what, port=None, wants="", way="port"):
        self.calls.append(("connect", what))
        if self.refuse:
            raise LookRefused(self.refuse)
        return {"id": "f" * 12, "outcome": "not_yet", "line": NOT_YET, "card": None}

    def advance(self, fid, pick=None):
        self.calls.append(("advance", fid))
        return {"id": fid, "outcome": "not_yet", "line": NOT_YET, "card": None}


class Smith:
    def __init__(self):
        self.jobs: list = []
        self.ctx: list = []

    def __call__(self, job, ctx):
        self.jobs.append(job)
        self.ctx.append(ctx)
        return {"ok": True, "changed": True, "said": "plan"}


def _has(monkeypatch, things):
    """What she has, as the connect rule reads it: ComfyUI and Calibre, or nothing to connect."""
    monkeypatch.setattr(cg.Concierge, "_things", lambda self: list(things))
    monkeypatch.setattr(cg.Concierge, "_products", lambda self: [])


def _brain(state, freshtable, script, flows=None, consent=None):
    rt = FakeRuntime(*script)
    b, _i, _r = make_brain(state, freshtable, rt, consent=consent or ConsentDouble(True))
    b.connect, b.toolsmith = (lambda: flows if flows is not None else Flows()), Smith()
    return b, rt


def _offered(rt, n=0) -> list:
    return [t["function"]["name"] for t in rt.calls[n]["tools"] or []]


# -- the table: (her words, routing with ComfyUI and Calibre on her bot, routing with nothing to connect) -------------
# R: only reading (ordinary turn, ask_toolsmith offered, no line). CR: connect turn with reading (the line).
# C: connect turn, no reading asked (no line). N: neither. H: starts like reading ("read about ...") and would have been
# a connect turn: no connect tool, no build tool, and the reply ends with READING_HOW. h: starts like reading, would not
# have been a connect turn: an ordinary turn (ask_toolsmith offered) whose reply ends with READING_HOW.
#: The second fix round's blocker: real connect asks that hold a reading noun stay connect turns (WEAK decides).
CONNECT_ASKS = ["link my documents folder", "link my Google Docs", "sync my Google Docs", "add my documents folder",
                "use my documents folder", "can you link my documents folder", "link my Documents", "add my Google Docs",
                "use my text editor", "set up my text editor", "attach my documents folder", "work with my docs folder",
                "set up my docs", "sync my Kindle books", "add my Kindle books", "link my reference manager",
                "use my reference manager", "talk to my reference manager", "set up my knowledge base app",
                "sync with my Notion knowledge base", "link my paper trading account", "use my paper trading account"]
TABLE = [(t, "C", "C") for t in CONNECT_ASKS] + [
    ("read about network connections", "H", "H"),
    ("I want to read about connecting my ComfyUI", "H", "H"),
    ("teach me about wiring up a generator", "H", "H"),
    ("can you learn about my ComfyUI", "H", "h"),
    ("read up on paper trading", "h", "h"),
    # back to what they were before the first fix round (the lead's call): a connect turn by WEAK / STRONG, and no
    # reading line, as "my" names a thing she has and "integration" has no asking word
    ("add my first aid manuals", "C", "C"),
    ("a library of articles on integration", "C", "C"),
    # a connect turn (WEAK "use my") with a clause that asks for reading outside the form: CONNECT_NO_READING
    ("use my recipe app and get some cookbooks", "CR", "CR"),
    ("connect my calibre library", "C", "C"),
    ("connect my text editor", "C", "C"),
    ("connect my ComfyUI and add books about world war 2", "CR", "CR"),
    ("connect my ComfyUI and add books about 3d printing", "CR", "CR"),
    ("connect my ComfyUI and add books about children's health", "CR", "CR"),
    ("connect my ComfyUI and I want to read about first aid", "CR", "CR"),
    ("connect my ComfyUI and add a knowledge base about canning", "CR", "CR"),
    ("connect my ComfyUI and find me guides", "CR", "CR"),
    ("add books about ComfyUI", "R", "R"),
    ("add the ComfyUI wikipedia article", "R", "R"),
    ("find guides on setting up my ComfyUI", "R", "R"),
    ("add books about my ComfyUI", "R", "R"),
    ("please add books about Calibre", "R", "R"),
    ("find me ebooks on Calibre.", "R", "R"),
    ("add calibre manuals", "R", "R"),
    ("add books about first aid", "R", "R"),
    ("find books about connecting solar panels", "R", "R"),
    ("get me guides on wiring up a generator", "R", "R"),
    ("download the manual for my Brother printer", "R", "R"),
    ("add documentation for Home Assistant", "R", "R"),
    ("I need cookbooks for my instant pot", "R", "R"),
    ("find books about connections", "R", "R"),
    ("add books about ComfyUI, then find guides on Calibre", "R", "R"),
    ("connect my ComfyUI and add books about first aid", "CR", "CR"),
    ("add wikipedia articles on ham radio and connect my radio", "CR", "CR"),
    ("hook up my Calibre, then find books about knots", "CR", "CR"),
    ("connect my ComfyUI. Add books about image editing.", "CR", "CR"),
    ("integrate my Calibre and get guides on cataloguing", "CR", "CR"),
    ("open my Calibre and find books about knots", "CR", "N"),
    ("connect my ComfyUI", "C", "C"),
    ("hook up my Kindle books", "C", "C"),
    ("set up my Calibre library", "C", "C"),
    ("integrate first aid books into my bot", "C", "C"),
    ("make pictures with the ComfyUI", "C", "N"),
    ("what time is it", "N", "N"),
    ("add an app for my plants", "N", "N"),
    ("add a knowledge base about canning", "N", "N"),
    ("I want to read books about knots", "N", "N"),
]


@pytest.mark.parametrize("has", [True, False], ids=["she-has-them", "nothing-to-connect"])
@pytest.mark.parametrize("text,with_things,without", TABLE, ids=[t[0] for t in TABLE])
def test_each_wording_routes_by_the_form(state, freshtable, monkeypatch, text, with_things, without, has):
    _has(monkeypatch, HAS if has else [])
    want = with_things if has else without
    flows = Flows()
    b, rt = _brain(state, freshtable, [{"text": "Okay."}], flows)
    got = b.turn(text, personal=True)
    names = _offered(rt)
    connect_turn = want in ("C", "CR")
    assert ("ask_toolsmith" in names) is (want not in ("C", "CR", "H")), names
    assert ("connect_thing" in names) is connect_turn, names
    assert connect_chat.about_connecting(text, HAS if has else [], []) is connect_turn
    assert K.only_reading(text) is (want == "R")
    if want == "CR":
        assert got["text"].endswith(LINE) and got["text"].count(LINE) == 1
    else:
        assert LINE not in got["text"]
    if want in ("H", "h"):
        assert got["text"].endswith(HOW) and got["text"].count(HOW) == 1
    else:
        assert HOW not in got["text"]
    # the model called nothing: nothing started, except (D248) her own reading ask, which the Core sends to Toolsmith itself
    assert flows.calls == [] and b.toolsmith.jobs == ([text] if K.chat_reading(text) else [])
    assert not (K.chat_reading(text) and want in ("C", "CR", "H"))       # never a connect turn or a how-to


# -- reading-start words never land in a connect turn, and no build that connects starts from them ---------------------
WORDS_H = ["read about network connections", "I want to read about connecting my ComfyUI",
           "teach me about wiring up a generator", "can you learn about my ComfyUI"]
JOBS_H = ["Connect my ComfyUI", "set up ComfyUI on this computer", "install comfy-mcp from github",
          "hook up my Kindle", "add my first aid manuals"]


@pytest.mark.parametrize("text", WORDS_H)
@pytest.mark.parametrize("job", JOBS_H)
def test_reading_start_words_start_no_connect_and_no_connecting_build(state, freshtable, monkeypatch, text, job):
    _has(monkeypatch, HAS)
    flows = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), call("ask_toolsmith", job=job),
                                       {"text": "Which port is it on?"}], flows)
    got = b.turn(text, personal=True)
    assert not {"connect_thing", "ask_toolsmith"} & set(_offered(rt)) and flows.calls == []
    assert b.toolsmith.jobs == []
    assert got["text"].endswith(HOW) and got["text"].count(HOW) == 1


def test_a_reading_noun_alone_never_decides_a_connect_turn():
    """Second fix round: rule 1(b) is gone; WEAK and STRONG decide as before, whatever reading noun is in her words."""
    assert not hasattr(connect_chat, "strong_verb") and not hasattr(K, "names_reading")
    for text in CONNECT_ASKS + ["hook up my Kindle books", "integrate first aid books into my bot"]:
        assert connect_chat.about_connecting(text, HAS) and not K.asks_reading(text), text


def test_a_job_that_starts_like_reading_is_still_judged_by_its_connect_words():
    assert not connect_chat.about_connecting("read about connecting my ComfyUI")
    assert connect_chat.about_connecting("read about connecting my ComfyUI", reading_wins=False)


# -- A: an only-reading ask is an ordinary turn, the build reads her subject, nothing connects --------------------------
@pytest.mark.parametrize("has", [True, False], ids=["she-has-them", "nothing-to-connect"])
@pytest.mark.parametrize("text,subjects", [("add books about ComfyUI", ["comfyui"]),
                                           ("add the ComfyUI wikipedia article", ["comfyui"]),
                                           ("find guides on setting up my ComfyUI", ["setting up my comfyui"]),
                                           ("add calibre manuals", ["calibre"])])
def test_a_reading_ask_reaches_the_build_tool_and_never_connects(state, freshtable, monkeypatch, text, subjects, has):
    _has(monkeypatch, HAS if has else [])
    flows = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), call("ask_toolsmith", job=text),
                                       {"text": "Okay."}], flows)
    got = b.turn(text, personal=True)
    assert "ask_toolsmith" in _offered(rt) and "connect_thing" not in _offered(rt)
    assert flows.calls == []                                     # not offered: a model that calls it starts nothing
    assert b.toolsmith.jobs == [text]
    assert K.reading_subjects(b.toolsmith.ctx[0]["her_words"]) == subjects     # what the build keeps (wiring)
    assert LINE not in got["text"]


def test_a_reading_ask_is_not_stopped_by_a_thing_she_is_connecting(state, freshtable, monkeypatch):
    """ComfyUI was tried in this conversation: her reading ask about it still goes on, and only a reading job does."""
    _has(monkeypatch, HAS)
    flows = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": NOT_YET},
                                       call("ask_toolsmith", job="add books about ComfyUI"), {"text": "ok"},
                                       call("ask_toolsmith", job="connect ComfyUI"), {"text": "ok"},
                                       call("ask_toolsmith", job="find guides on ComfyUI"), {"text": "ok"}], flows)
    b.turn("connect my ComfyUI", personal=True)
    b.turn("add books about ComfyUI", personal=True)
    assert b.toolsmith.jobs == ["add books about ComfyUI"]
    b.turn("add books about ComfyUI", personal=True)             # a job that connects: refused, as before (D229)
    b.turn("ok try another way", personal=True)                  # her words are no reading ask: refused, as before
    assert b.toolsmith.jobs == ["add books about ComfyUI"] and flows.calls == [("connect", "ComfyUI")]


def test_end_to_end_her_reading_ask_about_comfyui_plans_a_build_that_reads_it(w):
    """The real chat_toolsmith behind a real Brain, from her paired device: one build, reading her subject only."""
    from test_d233_who_asked import _brain as real_brain
    _b, rt = real_brain(w, "add books about ComfyUI")
    device = w.core.tokens.issue_device("terminal on this computer")
    r = w.app.test_client().post("/v1/chat", json={"text": "add books about ComfyUI"},
                                 headers={"Authorization": "Bearer " + device})
    assert r.status_code == 200, r.json
    assert "ask_toolsmith" in _offered(rt)
    builds = w.host.store.all()
    assert len(builds) == 1 and builds[0]["read_subjects"] == ["comfyui"] and K.wanted(builds[0])
    assert LINE not in r.json["text"]


# -- B: the line, in code, once, on both routes -------------------------------------------------------------------------
@pytest.mark.parametrize("said", ["", "I started connecting ComfyUI.", "Okay. " + LINE + " Anything else? " + LINE])
def test_the_line_ends_the_reply_once_whatever_the_model_said(state, freshtable, monkeypatch, said):
    _has(monkeypatch, HAS)
    flows = Flows()
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"), {"text": said}], flows)
    got = b.turn("connect my ComfyUI and add books about first aid", personal=True)
    assert flows.calls == [("connect", "ComfyUI")]                # the connect goes on exactly as before
    assert "ask_toolsmith" not in _offered(rt) and b.toolsmith.jobs == []
    assert got["text"].endswith(LINE) and got["text"].count(LINE) == 1 and not got["empty"]
    assert b.store.load("main")[-1]["content"].endswith(LINE)      # what the history keeps is what she saw


@pytest.mark.parametrize("how", ["refused", "her-no"])
def test_the_line_comes_after_a_refusal_too(state, freshtable, monkeypatch, how):
    _has(monkeypatch, HAS)
    refusal = "That name is not something on this computer, so nothing was connected."
    flows = Flows(refuse=refusal if how == "refused" else "")
    b, rt = _brain(state, freshtable, [call("connect_thing", what="ComfyUI"),
                                       {"text": refusal if how == "refused" else "Okay, not connecting."}], flows,
                   consent=ConsentDouble(how != "her-no"))
    got = b.turn("connect my ComfyUI and add books about first aid", personal=True)
    assert flows.calls == ([("connect", "ComfyUI")] if how == "refused" else [])
    assert got["text"].endswith(LINE) and got["text"].count(LINE) == 1
    if how == "refused":
        assert got["text"].startswith(refusal)


def test_a_cancel_turn_with_reading_gets_the_line(state, freshtable, monkeypatch):
    _has(monkeypatch, HAS)
    b, rt = _brain(state, freshtable, [{"text": "ok"}])
    got = b.turn("cancel connecting ComfyUI and add books about first aid", personal=True)
    assert "ask_toolsmith" not in _offered(rt) and got["text"].endswith(LINE)


def test_no_line_without_a_connect_turn_or_without_reading(state, freshtable, monkeypatch):
    _has(monkeypatch, HAS)
    b, rt = _brain(state, freshtable, [{"text": "a"}, {"text": "b"}, {"text": "c"}])
    for text in ("connect my ComfyUI", "add books about first aid", "open my Calibre"):
        assert LINE not in b.turn(text, personal=True)["text"]


def _routes(state, freshtable, monkeypatch, flows):
    _has(monkeypatch, HAS)
    app = create_app(state)
    rt = FakeRuntime(call("connect_thing", what="ComfyUI"), {"text": "Connecting ComfyUI."},
                     call("connect_thing", what="ComfyUI"), {"text": "Connecting ComfyUI."})
    b, _i, _r = make_brain(state, freshtable, rt, consent=ConsentDouble(True))
    b.connect, b.toolsmith = (lambda: flows), Smith()
    app.extensions["puffpai_brain"] = b
    core = app.extensions["puffpai"]
    return app.test_client(), {"Authorization": "Bearer " + core.tokens.issue_device("laptop")}, b


def test_the_plain_and_the_streaming_route_both_end_with_the_line(state, freshtable, monkeypatch):
    flows = Flows()
    client, dev, b = _routes(state, freshtable, monkeypatch, flows)
    text = "connect my ComfyUI and add books about first aid"
    plain = client.post("/v1/chat", json={"text": text}, headers=dev)
    assert plain.status_code == 200, plain.json
    assert plain.json["text"].endswith(LINE) and plain.json["text"].count(LINE) == 1
    r = client.post("/v1/chat/stream", json={"text": text, "conversation": "other"}, headers=dev)
    assert r.status_code == 200
    events = [json.loads(x) for x in r.get_data(as_text=True).splitlines() if x.strip()]
    done = [e for e in events if e.get("type") == "done"]
    assert len(done) == 1 and done[0]["text"].endswith(LINE) and done[0]["text"].count(LINE) == 1
    streamed = "".join(e.get("text", "") for e in events if e.get("type") == "token")
    assert LINE not in streamed and done[0]["text"].startswith(streamed)    # the page keeps the longer done text
    assert flows.calls == [("connect", "ComfyUI")] * 2 and b.toolsmith.jobs == []


# -- C: no zone2 word list guesses reading -------------------------------------------------------------------------------
def test_the_books_word_list_is_gone_and_the_form_decides():
    assert not hasattr(connect_chat, "BOOKS") and not hasattr(connect_chat, "books")
    # the old list said "reading" for these, the form does not: a strong connect verb decides
    for text in ("integrate first aid books into my bot", "hook up my Kindle books"):
        assert not K.reading_subjects(text) and connect_chat.about_connecting(text)
    # "read about ..." is kept out of a connect turn; a reading noun alone is not (the connect words decide)
    assert not connect_chat.about_connecting("read about network connections")
    assert connect_chat.about_connecting("a library of articles on integration")
    # the old list let a named thing win over reading; the form does not
    for text in ("add books about ComfyUI", "find books about my ComfyUI", "add the ComfyUI wikipedia article"):
        assert K.only_reading(text) and not connect_chat.about_connecting(text, HAS)


def test_only_reading_follows_the_forms_own_clause_split():
    assert K.only_reading("add books about knots. find guides on sailing!")
    # the form's split leaves "then find guides on sailing" after "and": no clause in the form, so not only reading
    assert not K.only_reading("add books about knots and then find guides on sailing")
    assert not K.only_reading("add books about knots and connect my radio")
    assert not K.only_reading("") and not K.only_reading(" , . ") and not K.only_reading("thanks!")
    assert not K.only_reading("add books about R2D2")                # a subject the form would not keep
    assert K.only_reading("add books about ComfyUI, please. Thanks!")   # a polite clause alone is skipped


# -- D: the build tool says what Toolsmith does now ------------------------------------------------------------------------
def test_the_build_tools_words_say_toolsmith_adds_and_lists_never_builds_or_tries(state):
    tools = {t.name: t for t in cg.Concierge(None, state, keep=str, toolsmith=Smith()).core_tools(lambda: None, None)}
    words = tools["ask_toolsmith"].description
    assert "does not build or try apps" in words and "Store" in words and "worth a look" in words
    assert "works on it" not in words and "builds it" not in words


# -- E: the chat tool names are reserved ---------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["connect_thing", "stop_connecting", "how_do_i"])
def test_chat_tool_names_are_reserved_for_programs(name):
    assert name in programs.brain_tools()
    assert programs.name_problem(name.replace("_", " ")) == "it has the name of one of your bot's own tools in it"
    assert programs.name_problem(name)


# -- fix round, point 5: a re-plan of the setup build keeps its goal and its topics ------------------------------------
def test_a_replan_of_the_setup_build_keeps_its_goal_and_topics_whatever_goal_is_sent(w):
    from puffpai_core.wiring import WizardToolsmith
    from test_d231_her_repo_address import _owner
    ts = WizardToolsmith(w.app)
    ts.host = lambda: w.host
    first = ts.interpret("an emergency prep bot", False)["build"]
    old = w.host.store.read(first)
    assert K.wanted(old) and K.fixed_subjects(old) is None              # the setup build: the brain picks its topics
    w.host.store.change(first, lambda x: x.update(knowledge_plan={"topics": ["first aid", "water storage"]}))
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": "Connect my ComfyUI", "from_build": first}, headers=o)
    new = w.host.store.read(r.json["id"])
    assert new["goal"] == old["goal"] and new["replan_topics"] == ["first aid", "water storage"]
    sent = w.host.agent_build(new["id"])["build"]
    assert sent["goal"] == old["goal"] and sent["read_subjects"] == ["first aid", "water storage"]   # no brain asked
    # a chat build's re-plan is as before: its goal is the body's, its kept subjects stay
    chat = w.host.draft("a knots app", [{"name": "Knots", "does": "knots"}])["id"]
    w.host.store.change(chat, lambda x: x.update(chat="main", read_subjects=["knots"]))
    r2 = c.post("/v1/toolsmith/plan", json={"goal": "a sailing app", "from_build": chat}, headers=o)
    again = w.host.store.read(r2.json["id"])
    assert again["goal"] == "a sailing app" and again["read_subjects"] == ["knots"] and "replan_topics" not in again


# -- fix round, point 3: true words under the default (tries off) ------------------------------------------------------
@pytest.mark.parametrize("tries", [0, 1])
def test_where_toolsmith_may_reach_says_what_an_add_asks_under_the_default(state, monkeypatch, tries):
    from puffpai_core.zone3.toolsmith_host import settings as settings_mod
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", tries)
    app = create_app(state)
    core = app.extensions["puffpai"]
    line = app.test_client().get("/v1/toolsmith/hosts", headers={
        "Authorization": "Bearer " + core.tokens.issue_owner_key()}).json["line"]
    if tries:
        assert line.endswith("Each app it tries gets its own hosts on that build's Yes card.")
    else:
        assert line.endswith("Each app you add asks for its own hosts on its Yes card.") and "tries" not in line


def test_the_majordomo_row_reads_right_in_the_terminal():
    from puffpai_core.termchat import AGENTS
    does = dict((a[0], a[2]) for a in AGENTS)["majordomo"]
    assert does == ('Keeps your "Your turn" list and runs your routines: things your bot does on its own, '
                    'on a schedule.')
