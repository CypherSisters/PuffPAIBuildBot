"""D233 (reading form): who asked, what is kept, and what is read.

D1: only the owner typing in her own chat (her paired device: the window, the dashboard, the terminal) is "her". A program
key, an owner API key, the OpenAI-compatible API, an outside AI, a routine or anything unknown is not: no reading, and no
GitHub project is added or looked up (``recommend.NOT_HERS_LINE``). D2: her raw message is never kept on a build; only the
subjects she asked to read (and the address, as before) are. D3: the topics are exactly her subjects; the model is never
asked for topics outside the setup wizard. D4: the address reader's minor holes. D5: each kind of caller, end to end.

Every test that takes a name from her runs with the working folder set to a temp folder holding decoy folders named like
the repo and ``ComfyUI`` (the ``w`` fixture). The clone is a stand-in that copies a fixture folder: nothing reaches GitHub,
no port is contacted, and the model is a scripted double.
"""

from __future__ import annotations

import threading

import pytest

from puffpai_core import outside_ai, wiring
from puffpai_core.routines import turn as routine_turn
from puffpai_core.zone2 import settings as model_settings
from puffpai_core.zone2.brain import Brain
from puffpai_core.zone3.toolsmith import agent, recommend
from puffpai_core.zone3.toolsmith_host import knowledge as K, settings as settings_mod
from test_d121_find_loop import _item
from test_d231_d233_recommend import _company_world, frozen  # noqa: F401  (a fixture)
from test_d231_her_repo import HELLO_URL
from test_d231_her_repo_address import CARD, MORE, _owner, _pending, _staged, w  # noqa: F401  (a fixture)
from zone2_doubles import FakeRuntime, GateDouble, call

KEY = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
#: A GitHub address and a perfect reading clause, in one message.
BOTH = f"add {HELLO_URL}, and add books about first aid"
COMFY = "connect my ComfyUI, and add some books about first aid"


def _hers(words, **more):
    """The chat ctx of her own turn, as ``Brain.turn`` makes it for her paired device."""
    return {"her_device": True, "her_words": words, "notify": lambda c: None, **more}


def _ask(world, job, ctx):
    return wiring.chat_toolsmith(world.core, world.app, wait_s=1, every_s=0.01)(job, ctx)


def _no_reading_anywhere(world):
    for b in world.host.store.all():
        assert not b.get("read_subjects") and not (b.get("knowledge_plan") or {}).get("topics"), b["id"]
        assert "her_words" not in b


def _brain(world, job):
    """A real Brain whose scripted model calls ask_toolsmith with *job*, wired to the real chat_toolsmith."""
    model_settings.save(world.state, address="http://127.0.0.1:9", model="fake:1b")
    rt = FakeRuntime(call("ask_toolsmith", job=job), {"text": "Done."})
    b = Brain(world.registry, world.state, runtime=rt, gate=GateDouble().gate, manifest=lambda pid: None,
              targets=lambda pid: None, browser=False,
              toolsmith=wiring.chat_toolsmith(world.core, world.app, wait_s=1, every_s=0.01))
    world.app.extensions["puffpai_brain"] = b
    return b, rt


def _tool_said(rt):
    """What the ask_toolsmith tool answered, as the model saw it on its next call."""
    return "\n".join(str(m.get("content") or "") for m in rt.calls[-1]["messages"] if m.get("role") == "tool")


# -- D5: each caller, end to end ---------------------------------------------------------------------------------------

def test_her_own_device_adds_her_project_the_control(w):
    """The control for the refusals below: the same message from her paired device does reach her project's card."""
    _b, rt = _brain(w, BOTH)
    device = w.core.tokens.issue_device("terminal on this computer")
    r = w.app.test_client().post("/v1/chat", json={"text": BOTH}, headers={"Authorization": "Bearer " + device})
    assert r.status_code == 200, r.json
    assert w.cloned == [HELLO_URL] and len(_pending(w)) == 1
    assert f"{CARD} {MORE}" in _tool_said(rt)
    assert w.planned == [] and w.host.store.all() == []         # an add, never a plan: nothing read


@pytest.mark.parametrize("how", ["program key", "owner API key"])
def test_a_program_key_turn_adds_nothing_and_reads_nothing(w, how):
    _b, rt = _brain(w, BOTH)
    c = w.app.test_client()
    if how == "program key":                                  # Home Assistant's way in: the OpenAI-compatible API
        key = w.core.tokens.issue_program_key("home assistant")
        r = c.post("/openai/v1/chat/completions", json={"messages": [{"role": "user", "content": BOTH}]},
                   headers={"Authorization": "Bearer " + key})
    else:                                                     # an owner key is a program too, never her own device
        r = c.post("/v1/chat", json={"text": BOTH}, headers={"Authorization": "Bearer " + w.core.tokens.issue_owner_key()})
    assert r.status_code == 200, r.json
    assert recommend.NOT_HERS_LINE in _tool_said(rt)
    assert w.cloned == [] and _pending(w) == [] and _staged(w) == []
    assert w.planned == [] and w.host.store.all() == []         # no build at all, so none with reading


def test_a_program_key_asking_only_for_reading_gets_a_build_that_reads_nothing(w):
    _b, _rt = _brain(w, "A first aid helper")
    key = w.core.tokens.issue_program_key("home assistant")
    r = w.app.test_client().post("/openai/v1/chat/completions", headers={"Authorization": "Bearer " + key},
                                 json={"messages": [{"role": "user", "content": "add books about first aid"}]})
    assert r.status_code == 200
    builds = w.host.store.all()
    assert len(builds) == 1 and builds[0]["read_subjects"] == [] and not K.wanted(builds[0])
    # her own device, the same words: the subject is kept (and only it)
    _b, _rt = _brain(w, "A first aid helper")
    device = w.core.tokens.issue_device("terminal on this computer")
    w.app.test_client().post("/v1/chat", json={"text": "add books about first aid", "conversation": "other"},
                             headers={"Authorization": "Bearer " + device})
    mine = [b for b in w.host.store.all() if b["id"] != builds[0]["id"]]
    assert len(mine) == 1 and mine[0]["read_subjects"] == ["first aid"]


def test_an_outside_ai_turn_adds_nothing_and_reads_nothing(w):
    b, _rt = _brain(w, BOTH)
    outside_ai.ask(b, BOTH, lambda q, n: [])
    assert w.cloned == [] and _pending(w) == [] and w.planned == [] and w.host.store.all() == []


def test_a_routine_turn_adds_nothing_and_reads_nothing(w):
    b, _rt = _brain(w, BOTH)
    routine_turn.run(b, {"id": "r1", "ask": BOTH})
    assert w.cloned == [] and _pending(w) == [] and w.planned == [] and w.host.store.all() == []


def test_no_device_mark_means_not_her(w):
    """D1's default: a ctx with her words but no mark of her own device is not her (fail closed)."""
    for ctx in ({"her_words": BOTH}, {"her_words": BOTH, "her_device": "yes"}, {"her_device": True}, {}):
        assert _ask(w, BOTH, dict(ctx, notify=lambda c: None)) == {"ok": False, "error": recommend.NOT_HERS_LINE}
    assert w.cloned == [] and w.planned == []
    assert _ask(w, "A first aid helper", {"her_words": "add books about first aid"})
    _no_reading_anywhere(w)
    assert w.host.her_repo(HELLO_URL)["line"] == recommend.NOT_HERS_LINE and w.cloned == []      # no asker: refused


# -- D2: her raw message is never kept ---------------------------------------------------------------------------------

def test_a_secret_in_her_message_is_kept_nowhere(tmp_path, state, frozen):
    world = _company_world(tmp_path, state, [_item("map-tool")])
    try:
        got = _ask(world, "A map app", _hers(f"add a map app and add books about first aid. my github token is {KEY}"))
        assert got is not None
        builds = world.host.store.all()
        assert len(builds) == 1 and builds[0]["read_subjects"] == ["first aid"]
        assert "her_words" not in world.host.view(builds[0]["id"])
        r = world.app.test_client().get(f"/v1/toolsmith/builds/{builds[0]['id']}",
                                        headers={"Authorization": "Bearer " + world.core.tokens.issue_owner_key()})
        assert r.status_code == 200 and KEY not in r.get_data(as_text=True) and "her_words" not in r.json
        held = [p for p in tmp_path.rglob("*") if p.is_file() and KEY.encode() in p.read_bytes()]
        assert held == []
    finally:
        world.host.stop(timeout=10)


def test_her_words_left_by_an_earlier_version_are_taken_out_at_start(tmp_path, state, frozen):
    world = _company_world(tmp_path, state, [])
    try:
        b = world.host.draft("A map app", [{"name": "Map", "does": "a map", "sample_ask": ""}])
        world.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "c"}, her_words=f"token {KEY}"))
        assert "her_words" not in world.host.view(b["id"])
        world.host._forget_her_words()                              # what a new ToolsmithHost does when it starts
        assert "her_words" not in world.host.store.read(b["id"])
        assert not any(KEY.encode() in p.read_bytes() for p in (state / "builds").rglob("*") if p.is_file())
    finally:
        world.host.stop(timeout=10)


# -- D3: the topics are her subjects, and the model is never asked ------------------------------------------------------

def test_the_topics_are_her_subjects_and_never_the_models(tmp_path, state, frozen, monkeypatch):
    asked = []
    monkeypatch.setattr(agent.knowledge, "topics", lambda *a, **k: asked.append(a) or
                        ["comfyui", "image generation", "stable diffusion", "artificial intelligence", "first aid"])
    world = _company_world(tmp_path, state, [_item("comfy-mcp")])
    try:
        _ask(world, "Connect my ComfyUI and read about image generation and stable diffusion", _hers(COMFY))
        (b,) = world.host.store.all()
        assert asked == []                                          # the brain was never asked for topics
        assert b["read_subjects"] == ["first aid"]
        assert b["knowledge_plan"]["topics"] == ["first aid"]
        said = [ln for ln in (b.get("card") or {}).get("lines") or [] if ln.startswith("Knowledge")]
        assert said and said[0] == "Knowledge: Toolsmith reads about first aid."
        assert not any(x in " ".join(said).lower() for x in ("comfyui", "image generation", "stable diffusion",
                                                             "artificial intelligence"))
    finally:
        world.host.stop(timeout=10)


def test_no_matching_clause_reads_nothing_and_the_card_says_how(tmp_path, state, frozen, monkeypatch):
    asked = []
    monkeypatch.setattr(agent.knowledge, "topics", lambda *a, **k: asked.append(a) or ["image generation"])
    world = _company_world(tmp_path, state, [])
    try:
        _ask(world, "Connect my ComfyUI and read about image generation", _hers("connect my ComfyUI"))
        (b,) = world.host.store.all()
        assert asked == [] and b["read_subjects"] == [] and not (b.get("knowledge_plan") or {}).get("topics")
        assert not b.get("knowledge_find_asked")
        assert K.KNOWLEDGE_OFF_LINE in ((b.get("card") or {}).get("lines") or [])
    finally:
        world.host.stop(timeout=10)


def test_a_re_plan_reads_the_kept_subjects_whatever_the_process_sends(tmp_path, state, frozen, monkeypatch):
    world = _company_world(tmp_path, state, [])
    try:
        b = world.host.draft("Connect my ComfyUI", [{"name": "ComfyUI", "does": "Connect my ComfyUI", "sample_ask": ""}])
        world.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "c"}, read_subjects=["first aid"],
                                                            planning=True))
        world.host._launch = lambda do, build_id: None
        sent = []
        # D237: "first aid" also names catalog tags (near_words.subject_tags), so find gets them as a third argument.
        monkeypatch.setattr(world.host.knowledge, "find",
                            lambda bid, topics, tags=(): sent.append(list(topics)) or {"ok": True, "found": {}})
        world.host.agent_knowledge_find(b["id"], {"topics": ["artificial intelligence", "comfyui"]})
        assert sent == [["first aid"]]
        world.host.agent_plan(b["id"], {"jobs": [{"name": "ComfyUI", "does": "x", "plan": {"store": {"package": "x"}}}],
                                        "knowledge": {"topics": ["artificial intelligence"]}})
        assert world.host.view(b["id"])["knowledge_plan"]["topics"] == ["first aid"]
    finally:
        world.host.stop(timeout=10)


def test_the_builder_and_terminal_route_keeps_only_her_subjects(w):
    c, o = _owner(w)
    for goal, subjects in (("a map app and add books about first aid", ["first aid"]), ("connect my ComfyUI", []),
                           ("add a reading list app", [])):
        r = c.post("/v1/toolsmith/plan", json={"goal": goal, "words": goal}, headers=o)
        assert r.status_code == 201, r.json
        assert w.host.store.read(r.json["id"])["read_subjects"] == subjects, goal
        assert "her_words" not in w.host.store.read(r.json["id"])


def test_the_github_route_never_reads(w, monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 1)       # with tries on, a GitHub address is planned
    c, o = _owner(w)
    r = c.post("/v1/github/code", json={"address": HELLO_URL}, headers=o)
    assert r.status_code == 201, r.json
    b = w.host.store.read(r.json["id"])
    assert b["goal"] == "Add hello-tool from GitHub" and b["read_subjects"] == [] and not K.wanted(b)
    words = f"add {HELLO_URL} and add books about first aid"
    r = c.post("/v1/toolsmith/plan", headers=o, json={"goal": "Add hello-tool from GitHub", "words": words,
                                                       "jobs": [{"name": "hello-tool", "does": "Run it", "pasted": [HELLO_URL]}]})
    assert r.status_code == 201 and w.host.store.read(r.json["id"])["read_subjects"] == []
    assert w.cloned == []


def test_a_replaced_waiting_plan_keeps_both_messages_subjects(w, monkeypatch):
    first = w.host.draft("Knots", [{"name": "Knots", "does": "knots", "sample_ask": ""}])
    w.host.store.change(first["id"], lambda x: x.update(chat={"conversation": "main", "adds": [], "closed": False},
                                                        read_subjects=["knots"]))
    monkeypatch.setattr(wiring, "_chat_open", lambda host, conv: host.view(first["id"]))
    # D248: a message of only reading clauses is a reading ask of its own now, so an app clause keeps this on the merge path
    _ask(w, "A canning helper", _hers("add a canning timer app, and add guides on canning, and add pdfs on foraging and add manuals on radios"))
    new = [b for b in w.host.store.all() if b["id"] != first["id"]]
    assert len(new) == 1 and new[0]["read_subjects"] == ["knots", "canning", "foraging"]       # at most three


def test_words_added_while_a_build_runs_keep_their_subjects_for_the_follow_up(w):
    b = w.host.draft("Knots", [{"name": "Knots", "does": "knots", "sample_ask": ""}])
    w.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "main", "adds": [], "closed": False}))
    assert wiring._add_to_running(w.host, b["id"], "A canning helper", ["canning"])
    assert wiring._add_to_running(w.host, b["id"], "A map app", [])
    got, done = [], threading.Event()
    wiring._watch_build(w.core, w.host, b["id"], None, 0.01,
                        then=lambda build, adds, reads: (got.append((adds, reads)), done.set()))
    assert done.wait(10)
    assert got == [(["A canning helper", "A map app"], ["canning"])]
    assert "her_words" not in w.host.store.read(b["id"])


# -- D4: the address reader's minors -----------------------------------------------------------------------------------

@pytest.mark.parametrize("words", ["github.com/example/hel\tlo-tool", "add github.com/example/hel\tlo-tool please",
                                   "github.com/example/hel lo-tool", "github.com/example/hel\x0blo-tool",
                                   "github.com/example/hello-tool.git.git", "add https://github.com/example/hello-tool.git.git"])
def test_a_cut_or_doubled_address_is_refused_not_shortened(w, words):
    assert recommend.repo_in(words) == []
    c, o = _owner(w)
    r = c.post("/v1/github/code", json={"address": words}, headers=o)
    assert r.status_code == 400, r.json
    assert _ask(w, "add https://github.com/example/hel", _hers(words)) == {"ok": False, "error": recommend.NOT_HERS_LINE}
    assert w.cloned == [] and _pending(w) == [] and w.planned == []


def test_a_whole_address_then_a_tab_or_a_line_still_counts():
    for words in ("add github.com/example/hello-tool\t", "add github.com/example/hello-tool\t ok",
                  "add github.com/example/hello-tool\nthanks", "add github.com/example/hello-tool\r\nthanks"):
        assert recommend.repo_in(words) == [HELLO_URL], words
    # a tab with more text right after it: refused, as the cut address above is (the safe side)
    assert recommend.repo_in("add github.com/example/hello-tool\tplease") == []


def test_the_same_project_typed_twice_is_one_project_with_no_more_line(w):
    words = f"add {HELLO_URL} and https://github.com/EXAMPLE/Hello-Tool.git"
    assert recommend.asked_more(words) is False
    got = _ask(w, f"add {HELLO_URL}", _hers(words))
    assert got == {"ok": True, "said": CARD} and w.cloned == [HELLO_URL]


def test_an_address_only_the_model_wrote_plans_nothing(w):
    for words in ("add the hello tool from github", "yes, that one"):
        assert _ask(w, f"add the hello tool {HELLO_URL}", _hers(words)) == {"ok": False, "error": recommend.NOT_HERS_LINE}
    assert w.planned == [] and w.host.store.all() == [] and w.cloned == []
