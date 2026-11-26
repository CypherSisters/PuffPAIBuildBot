"""D249: Toolsmith's ask loop (the owner, 11-24: "I want the Hermes style. That was the logic we built. We overengineered
again.").

Her ask, verbatim, goes to the model on this computer with three tools (search_materials, find_apps, done) through
``/brain/json``. The model writes its own queries; each goes through the Core's outbound screen before it leaves. Its
picks go on the existing knowledge card; nothing downloads without her Yes. No model, or no usable reply: her own words
are searched. No network: every send is answered by a fake.
"""

from __future__ import annotations

import re
import urllib.parse

import pytest

from puffpai_core.zone3.policy import KNOWLEDGE_HOSTS
from puffpai_core.zone3.toolsmith import agent
from puffpai_core.zone3.toolsmith import knowledge as loop_mod
from puffpai_core.zone3.toolsmith_host import settings as settings_mod
from toolsmith_fakes import LoopModel, World


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)        # the switch as it ships (D231)


def _entry(title):
    name = title.replace(" ", "_")
    return (f"<entry><title>{title}</title><summary>{title}</summary><name>{name}</name><flavour>maxi</flavour>"
            f"<category>other</category><tags>_category:other</tags><articleCount>500</articleCount>"
            f"<link rel=\"http://opds-spec.org/acquisition/open-access\" "
            f"href=\"https://lb.download.kiwix.org/zim/other/{name}.zim.meta4\" length=\"1000\" /></entry>")


def _kiwix(world):
    """Kiwix answers every query with one library named for it; every query that reached it is kept."""
    world.kiwix = []
    world.ports.allowed_hosts |= set(KNOWLEDGE_HOSTS) | {"opds.library.kiwix.org"}

    def send(method, url, headers, body):
        u = urllib.parse.urlsplit(url)
        if u.hostname != "opds.library.kiwix.org":
            return 404, {}, b""
        q = urllib.parse.parse_qs(u.query).get("q", [""])[0]
        if q:
            world.kiwix.append(q)
        return 200, {}, ("<feed>" + (_entry(q.title()) if q else "") + "</feed>").encode()
    world.ports.http_send_fn = send
    return world


def _world(tmp_path, state, model, ports=None):
    w = World(tmp_path, state, ports)
    w.ports.brain = model
    w.host._launch = lambda do, build_id: agent.plan(w.link(build_id), tmp_path / "cache") if do == "plan" else None
    return _kiwix(w)


def _search(q):
    return {"tool": "search_materials", "args": {"query": q}}


def _done_first(user):
    ids = re.findall(r"\[(\d+)\] ", user)
    return {"tool": "done", "args": {"picks": ids[:1], "say": "I found an offline library for you."}}


def _plan(w, text):
    b = w.host.plan(text[:600], None, words=text)
    return w.host.store.read(b["id"])


# -- her real asks, verbatim: the model searches with its own words, and a knowledge card comes -------------------------
ASKS = [("off-grid living", ["off-grid living", "homesteading"]),
        ("find materials for knowledge library on security operation center with agentic capabilities",
         ["security operations center", "incident response"]),
        ("emergency preparedness", ["emergency preparedness", "survival"]),
        ("I need books on wilderness first aid", ["wilderness first aid", "first aid"]),
        ("survival medicine", ["survival medicine", "field medicine"]),
        ("find materials for my knowledge library on first aid, water purification, food storage, emergency radio",
         ["first aid", "water purification", "food storage", "emergency radio"])]


@pytest.mark.parametrize("text, queries", ASKS)
def test_her_asks_go_to_the_model_which_searches_and_a_knowledge_card_comes(text, queries, tmp_path, state):
    model = LoopModel([_search(q) for q in queries] + [_done_first])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, text)
        assert f"Her ask: {text}\n" in model.seen[0]                               # verbatim
        assert w.kiwix == queries                                                  # its own queries, each once
        assert rec.get("read_ask") is True and rec.get("books_only") is True and rec["jobs"] == []
        kp = rec["knowledge_plan"]
        assert kp["topics"] == queries and rec["consent"].get("id")                # the existing card, its Yes
        assert [o["value"] for o in kp["offers"]] == [f"knowledge:kiwix:{queries[0].title().replace(' ', '_')}"]   # the model's pick
        assert all(o["ticked"] for o in kp["offers"])                              # its pick starts ticked; her Yes
    finally:
        w.host.stop(timeout=10)


def test_no_picks_offers_what_the_searches_found(tmp_path, state):
    model = LoopModel([_search("water purification"), _search("food storage"), {"tool": "done", "args": {"picks": []}}])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, "emergency preparedness")
        assert {o["title"] for o in rec["knowledge_plan"]["offers"]} >= {"Water Purification", "Food Storage"}  # titles as Kiwix gives them
    finally:
        w.host.stop(timeout=10)


def test_a_pick_may_name_a_title_as_the_model_saw_it(tmp_path, state):
    # live, 11-25: qwen3.5:9b picked by title ("True prepper"), not by id
    model = LoopModel([_search("water purification"), _search("food storage"),
                       {"tool": "done", "args": {"picks": ["food storage", "Not Found Anywhere"]}}])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, "emergency preparedness")
        assert [o["title"] for o in rec["knowledge_plan"]["offers"]] == ["Food Storage"]
    finally:
        w.host.stop(timeout=10)


def test_a_pick_over_two_gb_starts_unticked_and_its_line_says_so(tmp_path, state):
    model = LoopModel([_search("survival"), {"tool": "done", "args": {"picks": [1]}}])
    w = _world(tmp_path, state, model)
    big = _entry("Survival").replace('length="1000"', 'length="220000000000"')
    real = w.ports.http_send_fn
    w.ports.http_send_fn = lambda m, url, h, b: (200, {}, ("<feed>" + big + "</feed>").encode())         if "opds.library.kiwix.org" in url and "q=survival" in url else real(m, url, h, b)
    try:
        (o,) = _plan(w, "emergency preparedness")["knowledge_plan"]["offers"]
        assert o["ticked"] is False and "Over 2 GB, so it starts unticked." in o["line"]
    finally:
        w.host.stop(timeout=10)


def test_a_model_that_picks_find_apps_goes_to_the_app_path_unchanged(tmp_path, state):
    model = LoopModel([{"tool": "find_apps", "args": {"what": "a recipe box app"}}])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, "add a recipe box app")
        assert len(model.seen) == 1 and w.kiwix == []                              # no search was sent
        assert not rec.get("books_only") and not rec.get("read_ask") and rec["jobs"]
        assert rec.get("read_subjects") == [] and not (rec.get("knowledge_plan") or {}).get("topics")
    finally:
        w.host.stop(timeout=10)


def test_a_query_with_a_household_name_or_a_key_shape_is_dropped_by_the_screen_and_never_sent(tmp_path, state):
    model = LoopModel([_search("robin first aid"), _search("sk-proj-abcdefghijklmnopqrstuvwx"), _search("first aid"),
                       _done_first])
    w = _world(tmp_path, state, model)
    w.ports.household_names = lambda: ["Robin Example"]
    try:
        rec = _plan(w, "I need books on wilderness first aid")
        assert w.kiwix == ["first aid"]                                            # only the plain query left
        assert model.seen[2].count("not sent") == 2                                # the model was told, never why
        assert rec["knowledge_plan"]["topics"] == ["first aid"]
        assert "robin" not in str(rec.get("knowledge_plan")).lower() and "sk-proj" not in str(rec)
    finally:
        w.host.stop(timeout=10)


def test_no_screen_sends_nothing(tmp_path, state):
    model = LoopModel([_search("first aid"), _done_first])
    w = _world(tmp_path, state, model)
    w.ports.screen_missing = True                                                  # fail closed
    try:
        _plan(w, "I need books on wilderness first aid")
        assert w.kiwix == []
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("reply", [None, TimeoutError, "Sure, here are some books!", {"answer": "first aid books"}])
def test_no_model_a_timeout_junk_or_no_tool_falls_back_to_her_own_words(reply, tmp_path, state):
    model = LoopModel([reply])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, "I need books on wilderness first aid")
        assert len(model.seen) == 1                                                # one ask, then the fallback
        assert w.kiwix == ["wilderness first aid"]                                 # her own words, searched
        assert rec["knowledge_plan"]["topics"] == ["wilderness first aid"] and rec["consent"].get("id")
        assert rec["knowledge_plan"].get("offers")
    finally:
        w.host.stop(timeout=10)


def test_a_model_that_loops_is_stopped_at_the_ceiling(tmp_path, state):
    words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa quebec " \
            "romeo sierra tango uniform victor whiskey".split()
    model = LoopModel([(lambda u, n=n: _search(f"{n} survival")) for n in words])
    w = _world(tmp_path, state, model)
    try:
        rec = _plan(w, "emergency preparedness")
        assert len(model.seen) == loop_mod.MAX_CALLS and len(w.kiwix) == loop_mod.MAX_CALLS
        assert rec.get("read_ask") is True and rec["consent"].get("id")             # what it found is still offered
    finally:
        w.host.stop(timeout=10)


def test_the_core_refuses_searches_past_the_ceiling(tmp_path, state):
    w = _world(tmp_path, state, LoopModel([]))
    b = w.host.draft("emergency preparedness", None)
    w.host.store.change(b["id"], lambda x: x.update(agent_ask=True, planning=True))
    link = w.link(b["id"])
    got = [link.knowledge_search(f"{w_} survival") for w_ in ["alpha"] * (loop_mod.MAX_CALLS + 2)]
    assert sum(1 for g in got if g.get("sent")) == loop_mod.MAX_CALLS


def test_a_build_not_asked_by_her_never_searches_through_the_loop_route(tmp_path, state):
    w = _world(tmp_path, state, LoopModel([]))
    b = w.host.draft("emergency preparedness", None)                               # the wizard's own build: no mark
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    assert w.link(b["id"]).knowledge_search("first aid") == {"sent": False, "items": []} and w.kiwix == []


def test_a_locked_vault_with_a_cloud_model_plans_on_this_computer(tmp_path, state):
    from test_d241_cloud_plan_words import Ports_, _cloud
    from toolsmith_fakes import FakePorts  # noqa: F401
    model = LoopModel([_search("first aid"), _done_first])
    ports = Ports_(tmp_path)
    w = _world(tmp_path, state, model, ports)
    _cloud(w)
    w.ports.vault_locked = True
    w.ports.vault_open = lambda: not w.ports.vault_locked
    try:
        rec = _plan(w, "I need books on wilderness first aid")
        assert w.ports.company == [] and len(model.seen) == 2                      # the loop ran here; nothing sent
        assert rec["knowledge_plan"]["topics"] == ["first aid"] and rec["consent"].get("id")
    finally:
        w.host.stop(timeout=10)


def test_a_repeat_query_is_not_sent_again(tmp_path, state):
    model = LoopModel([_search("first aid"), _search(" First  Aid "), _done_first])
    w = _world(tmp_path, state, model)
    try:
        _plan(w, "I need books on wilderness first aid")
        assert w.kiwix == ["first aid"] and "already searched, same results" in model.seen[2]
    finally:
        w.host.stop(timeout=10)


def test_its_own_sentence_is_the_cards_first_line_and_its_pick_comes_next(tmp_path, state):
    model = LoopModel([_search("water purification"), {"tool": "done", "args": {"picks": [1], "say": "One library fits."}}])
    w = _world(tmp_path, state, model)
    try:
        lines = _plan(w, "download guides on how to purify water")["card"]["lines"]
        assert lines[0] == "One library fits." and lines[1].startswith("Download Water Purification")
    finally:
        w.host.stop(timeout=10)


def test_the_cores_chat_hand_off_runs_the_loop_with_her_message_never_kept(tmp_path, state):
    import json
    import types
    from puffpai_core import wiring
    from test_i3a_proof_fixes import ChatConsent, Notices
    model = LoopModel([_search("water purification"), _done_first])
    w = _world(tmp_path, state, model)
    words = "find materials on water purification for my knowledge library"
    try:
        core = types.SimpleNamespace(consent=ChatConsent(w.ports, "no"), notices=Notices())
        cards: list = []
        wiring.chat_toolsmith(core, w.app, wait_s=1)(words, {"notify": cards.append, "her_words": words,
                                                             "her_device": True, "reading_in_code": True})
        b = w.host.store.all()[-1]
        assert f"Her ask: {words}\n" in model.seen[0] and words not in json.dumps(b)   # read, never kept (D233)
        assert b["goal"] == "water purification" and cards
        assert [o["ticked"] for o in b["knowledge_plan"]["offers"]] == [True]        # its pick, ticked
    finally:
        w.host.stop(timeout=10)


def test_the_prompt_is_short():
    assert len(loop_mod.LOOP_SYSTEM.split()) < 250                                 # about 330 tokens with the tools
