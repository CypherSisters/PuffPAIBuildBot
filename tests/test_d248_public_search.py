"""D248: Toolsmith's search for public things to download (the owner, 11-24: "can we work on the toolsmiths searching
ability? its highly degraded").

1. Her kind of ask ("search for publicly available info on X that I can download", "find stuff about X", "get me articles
   on X") is a reading ask wherever it is typed, by one word rule (``knowledge.library_ask``), with no library named; a real
   app ask stays an app ask, and an ask for both does both.
2. An ask that ends with no card says the Core's own sentence, word for word, in her chat and as a Toolsmith notice; finds
   that are only worth a look are said as such, never as "found nothing".
3. The MCP server list gets one word (it matches one word of a name; two words find nothing), and its next word once when
   the first found nothing: at most two asks per query.
4. Kiwix gets a phrase's single words when the phrase found nothing: at most two more asks in a plan.
No network: every send is answered by a fake.
"""

from __future__ import annotations

import json
import types
import urllib.parse
from types import SimpleNamespace

import pytest

from puffpai_core import wiring
from puffpai_core.zone3.toolsmith import find, recommend, shelves
from puffpai_core.zone3.toolsmith_host import knowledge as kmod
from puffpai_core.zone3.toolsmith_host.store import Builds
from test_i3a_proof_fixes import ChatConsent, Notices
from test_i11_knowledge import Web, _fake_world

HER_WORDS = "can you search for publicly available info on canning vegetables that I can download"


# -- 1. the reading rule ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, subjects", [
    (HER_WORDS, ["canning vegetables"]),
    (HER_WORDS[0].upper() + HER_WORDS[1:] + "?", ["canning vegetables"]),
    ("search for publicly available info about off-grid solar power to download", ["off-grid solar power"]),
    ("find stuff about off-grid solar power", ["off-grid solar power"]),
    ("get me articles on water purification", ["water purification"]),
    ("can you grab some manuals on canning", ["canning"]),
    ("add books about first aid", ["first aid"]),                                     # D239 listed these as not reading
    ("search for documents about water purification to download", ["water purification"]),
    ("find and download off-grid living documents for my knowledge base", ["off-grid living"]),   # D239: library named
])
def test_her_kind_of_ask_is_a_reading_ask_with_her_subject(text, subjects):
    ok, rest = kmod.library_ask(text)
    assert ok, text
    assert kmod.reading_subjects(rest) == subjects


@pytest.mark.parametrize("text", [
    "add a weather app",
    "find an mcp server that gives the weather forecast",
    "search for a pdf editor",
    "find stuff about a weather app",
    "find information about my neighbor",
    "what info is there about canning?",
    "find information about the weather tomorrow",
    "find guides on my medication dosage",
    "don't find info about canning",
    "add a weather app and find info about storms to download",
])
def test_an_app_ask_a_personal_one_a_question_or_a_negative_is_no_reading_ask(text):
    assert kmod.library_ask(text) == (False, "")


def test_an_ask_for_both_plans_the_app_and_reads_its_subject():
    text = "add a weather app and find info about storms to download"
    assert kmod.library_ask(text)[0] is False                  # the app is planned as before
    assert kmod.reading_subjects(text) == ["storms"]           # and its reading subject is kept on that build


def _chat(w, words, answer="no"):
    consent = ChatConsent(w.ports, answer)
    said: list[str] = []
    core = types.SimpleNamespace(consent=consent, notices=Notices())
    cards: list = []
    got = wiring.chat_toolsmith(core, w.app, wait_s=1)(words, {"notify": cards.append, "her_words": words,
                                                                "her_device": True, "say_later": said.append})
    return got, cards, core.notices.posted, said


def test_her_sentence_in_chat_raises_the_knowledge_card_with_her_subject(tmp_path, state):
    # D249: no model drove Toolsmith's ask loop here, so her own words are searched and read on the card
    w = _fake_world(tmp_path, state, Web(), topics=["not this one"])
    try:
        got, cards, _posted, _said = _chat(w, HER_WORDS)
        b = w.host.store.all()[-1]
        assert b["knowledge_plan"]["topics"] == ["canning vegetables"]             # her words, no model asked
        assert cards and got["error"] == wiring.CHAT_SAID_NO                       # her card was shown
    finally:
        w.host.stop(timeout=10)


def test_her_sentence_through_the_plan_route_plans_reading(tmp_path, state):
    from toolsmith_fakes import World
    w = World(tmp_path, state)
    try:
        b = w.host.plan(HER_WORDS[:600], None, words=HER_WORDS)
        rec = w.host.store.read(b["id"])
        assert rec.get("agent_ask") is True and rec.get("read_ask") is True              # D249: no model, the rule reads
        assert rec["knowledge_plan"]["topics"] == ["canning vegetables"]
    finally:
        w.host.stop(timeout=10)


# -- 2. always a card or one plain sentence -------------------------------------------------------------------------------
def test_a_chat_ask_with_no_card_says_the_cores_sentence_word_for_word(tmp_path, state):
    from toolsmith_fakes import LoopModel
    w = _fake_world(tmp_path, state, Web(), topics=[])
    w.ports.brain = LoopModel([{"tool": "find_apps", "args": {}}], other=w.ports.brain)   # D249: its model chose apps
    try:
        got, cards, posted, said = _chat(w, "add a sailing knots app")
        assert not cards and got["ok"] is False and got["error"].startswith(wiring.CHAT_NOTHING)
        assert said == [got["error"]]                                              # in her chat, as the Core wrote it
        assert posted == [("toolsmith", {"title": "Toolsmith", "text": wiring.notice_text(got["error"])})]
    finally:
        w.host.stop(timeout=10)


def test_a_locked_vault_plans_locally_and_chat_says_why_and_how_to_unlock(tmp_path, state):
    # D245, the owner 11-24 ("Yes, plan locally"): planned on this computer; the card, or the sentence, says why
    from test_d241_cloud_plan_words import LOCKED
    from test_d245_unlock_then_cloud import _locked_world
    w = _locked_world(tmp_path, state)
    try:
        got, cards, posted, said = _chat(w, "add a bird sightings log")
        assert w.ports.company == [] and len(w.host.store.all()) == 1               # planned, nothing sent
        if cards:
            assert LOCKED in " ".join(cards[0]["card"]["lines"])
        else:
            assert LOCKED in got["error"] and said == [got["error"]] and LOCKED in posted[0][1]["text"]
        assert "Unlock your vault" in LOCKED
    finally:
        w.host.stop(timeout=10)


def test_the_sentence_goes_to_her_chat_and_to_a_toolsmith_notice():
    calls = []
    core = types.SimpleNamespace(notices=Notices())
    wiring._tell_owner(core, calls.append, "One line.")
    assert calls == ["One line."] and core.notices.posted == [("toolsmith", {"title": "Toolsmith", "text": "One line."})]


def test_finds_only_worth_a_look_are_said_as_such():
    jobs = [{"name": "x", "plan": {"recommend": [{"name": "Weather MCP", "url": "https://github.com/a/b"}]}}]
    assert recommend.any_items(jobs)
    assert "found nothing" not in recommend.LOOKS_ONLY_LINE and "worth a look" in recommend.LOOKS_ONLY_LINE


def test_a_failing_place_is_named_in_the_sentence_only_when_every_place_failed():
    rows = {"codeberg": {"name": "Codeberg"}, "npm": {"short": "npm"}}
    assert shelves.all_down_line({"asked": ["codeberg", "npm"], "down": {"codeberg": "it answered 429"}}, rows) == ""
    line = shelves.all_down_line({"asked": ["codeberg", "npm"], "down": {"codeberg": "429", "npm": "503"}}, rows)
    assert line == "None of the places Toolsmith searched answered just now (Codeberg and npm), so ask again in a while."
    assert shelves.all_down_line({}, rows) == ""


# -- 3. the MCP server list: one word, then its next word once ---------------------------------------------------------
def _mcp_row():
    return dict(find.sources()["shelves"]["mcp_registry"], cache_hours=0, gap_s=0)


def test_the_mcp_list_gets_the_querys_best_word_and_never_mcp_itself():
    row = _mcp_row()
    assert shelves.word_for(row, ["mcp", "weather"], find.GENERIC) == "weather"
    assert shelves.next_word_for(row, ["mcp", "weather"], find.GENERIC) == ""
    assert shelves.word_for(row, ["weather", "forecast"], find.GENERIC) == "forecast"
    assert shelves.next_word_for(row, ["weather", "forecast"], find.GENERIC) == "weather"
    assert shelves.next_word_for(dict(row, next_word=False), ["weather", "forecast"], find.GENERIC) == ""


class _McpLink:
    def __init__(self, found: dict[str, int]):
        self.found, self.calls = found, []

    def http_get(self, url, **_kw):
        self.calls.append(url)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["search"][0]
        servers = [{"server": {"name": f"io.example/{q}-{i}", "title": f"{q} {i}", "description": f"About {q}.",
                               "repository": {"url": f"https://github.com/example/{q}-{i}"}}}
                   for i in range(self.found.get(q, 0))]
        return 200, {}, json.dumps({"servers": servers}).encode()


@pytest.mark.parametrize("found, calls, rows", [
    ({"forecast": 3}, 1, 3),                     # the best word found some: one ask
    ({"weather": 2}, 2, 2),                      # it found none: its next word, once
    ({}, 2, 0),                                  # neither: two asks, never a third
])
def test_the_mcp_list_asks_its_next_word_only_when_the_first_found_nothing(tmp_path, found, calls, rows):
    row = _mcp_row()
    link = _McpLink(found)
    r = shelves.Round(link, tmp_path, find.sources())
    first, second = (shelves.search_url(row, q) for q in ("forecast", "weather"))
    r.begin([("mcp_registry", row, first, 0)], {first: second})
    r.wait([0], 5)
    assert len(link.calls) == calls and link.calls[0] == first
    assert len(r.take(0)) == rows


# -- 4. Kiwix: a phrase's single words when the phrase found nothing -------------------------------------------------------
BID = "20261124-090000-abcdef"


def _entry(name):
    return (f"<entry><title>{name}</title><summary>{name}</summary><name>{name}</name><flavour>maxi</flavour>"
            f"<category>other</category><tags>_category:other</tags><articleCount>500</articleCount>"
            f"<link rel=\"http://opds-spec.org/acquisition/open-access\" "
            f"href=\"https://lb.download.kiwix.org/zim/other/{name}.zim.meta4\" length=\"1000\" /></entry>")


class _KiwixPorts:
    def __init__(self, found: set[str]):
        self.found, self.asked = found, []

    def search_places(self):
        return ["opds.library.kiwix.org"]

    def http_send(self, method, url, *, subject, headers=None, body=None, max_bytes=2_000_000, timeout=60.0, phase="build"):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("q", [""])[0]
        self.asked.append(q)
        return 200, {}, ("<feed>" + (_entry(q.replace(" ", "_") + "_en_all") if q in self.found else "")
                         + "</feed>").encode()


def _kiwix_world(tmp_path, found):
    store = Builds(tmp_path)
    store.write({"id": BID, "goal": "a garden bot", "planning": True, "jobs": [], "jobs_in": []})
    ports = _KiwixPorts(found)
    host = SimpleNamespace(store=store, ports=ports, state=tmp_path, registry=None, _stopping=False)
    return store, ports, kmod.Fetcher(host)


@pytest.mark.parametrize("found, asked", [
    ({"vegetable gardening"}, ["vegetable gardening"]),
    ({"vegetable"}, ["vegetable gardening", "vegetable"]),
    ({"gardening"}, ["vegetable gardening", "vegetable", "gardening"]),
    (set(), ["vegetable gardening", "vegetable", "gardening"]),                   # at most two more, never a third
])
def test_kiwix_gets_the_phrases_words_one_at_a_time_when_the_phrase_found_nothing(tmp_path, found, asked):
    store, ports, fetcher = _kiwix_world(tmp_path, found)
    fetcher.find(BID, ["vegetable gardening"])
    assert ports.asked == asked
    assert len(store.read(BID)["knowledge_finds"]["kiwix"]) == (1 if found else 0)


def test_kiwix_extra_asks_are_two_in_a_whole_plan(tmp_path):
    _store, ports, fetcher = _kiwix_world(tmp_path, set())
    fetcher.find(BID, ["vegetable gardening", "water purification"])
    assert len(ports.asked) == 4                                                  # two topics, two more words, no storm


# -- chat end to end: her reading ask goes to Toolsmith in code; a no-card line ends the model's reply ----------------
from test_d231_her_repo_address import w  # noqa: E402,F401  (a fixture)
from test_d233_who_asked import _brain, _tool_said  # noqa: E402


def _device_chat(world, text, conv="main"):
    device = world.core.tokens.issue_device("terminal on this computer")
    r = world.app.test_client().post("/v1/chat", json={"text": text, "conversation": conv},
                                     headers={"Authorization": "Bearer " + device})
    assert r.status_code == 200, r.json
    return r.json


def _brain_says(world, *script):
    """A real Brain whose scripted model answers *script* (no tool unless asked), wired to the real chat_toolsmith."""
    from puffpai_core.zone2 import settings as model_settings
    from puffpai_core.zone2.brain import Brain
    from zone2_doubles import FakeRuntime, GateDouble
    model_settings.save(world.state, address="http://127.0.0.1:9", model="fake:1b")
    rt = FakeRuntime(*script)
    b = Brain(world.registry, world.state, runtime=rt, gate=GateDouble().gate, manifest=lambda pid: None,
              targets=lambda pid: None, browser=False,
              toolsmith=wiring.chat_toolsmith(world.core, world.app, wait_s=1, every_s=0.01))
    world.app.extensions["puffpai_brain"] = b
    return b, rt


def test_her_reading_ask_in_chat_reaches_toolsmith_when_the_model_did_not(w):
    _b, rt = _brain_says(w, {"text": "I can't download things."})
    got = _device_chat(w, HER_WORDS)
    assert len(rt.calls) == 1                                                      # the model had its turn first
    builds = w.host.store.all()
    # D249: the Core's hand-off goes to the ask loop too; the goal is her kept subject, never her message (D233)
    assert len(builds) == 1 and builds[0]["agent_ask"] is True
    assert builds[0]["read_fallback"] == ["canning vegetables"] and builds[0]["goal"] == "canning vegetables"
    assert "ask_toolsmith" in got["used"] and got["text"].startswith("I can't download things.\n\n")
    hist = _b.store.load("main")
    assert [m["role"] for m in hist] == ["user", "assistant"] and hist[1]["content"] == got["text"]


def test_when_the_model_asked_toolsmith_the_core_does_not_ask_again(w):
    _b, _rt = _brain(w, "canning guides")
    _device_chat(w, HER_WORDS)
    assert len(w.host.store.all()) == 1                                           # one build, the model's


def test_a_program_key_with_her_words_is_not_routed_in_code(w):
    _b, rt = _brain_says(w, {"text": "ok"})
    key = w.core.tokens.issue_owner_key()
    w.app.test_client().post("/v1/chat", json={"text": HER_WORDS}, headers={"Authorization": "Bearer " + key})
    assert rt.calls and w.host.store.all() == []                                 # only the model, as before (X31)


def test_a_no_card_line_ends_the_models_reply_word_for_word_and_in_order(w):
    _b, rt = _brain(w, "add a sailing knots app")
    got = _device_chat(w, "add a sailing knots app")
    said = _tool_said(rt)
    assert said and got["text"].startswith("Done.")
    line = got["text"][len("Done."):].strip()
    assert line and line in said                                                  # the tool's own words, whole
    hist = _b.store.load("main")
    assert [m["role"] for m in hist] == ["user", "assistant"]                    # one reply, after her message


def test_a_query_of_only_mcp_words_sends_nothing_to_the_mcp_list():
    row = _mcp_row()
    assert shelves.word_for(row, ["mcp", "server"], find.GENERIC) == ""
    assert shelves.next_word_for(row, ["mcp", "server"], find.GENERIC) == ""


def test_an_mcp_job_lists_the_mcp_lists_servers_before_github_projects():
    from puffpai_core.zone3.toolsmith_host import store as store_mod
    cands = [{"name": f"proj{i}", "url": f"https://github.com/o/proj{i}", "source": "github", "description": "x"}
             for i in range(3)]
    looks = [{"name": "Postgres MCP", "url": "https://github.com/o/pg-mcp", "source": "mcp_registry", "does": "SQL"}]
    plain = store_mod.worth_a_look(cands, looks)
    assert [r["name"] for r in plain] == ["proj0", "proj1", "proj2"]              # as before for any other job
    mcp = store_mod.worth_a_look(cands, looks, first="mcp")
    assert [r["name"] for r in mcp] == ["Postgres MCP", "proj0", "proj1"]
    assert recommend.says_mcp("find an mcp server for postgres databases") and not recommend.says_mcp("a weather app")


# -- her real asks since 11-22 (from her build records, as given; the long ones cut where her records cut them) -------
HER_1 = "off-grid living"
HER_2 = ("find materials for knowledge library on security operation center with agentic capabilities: agentic AI for SOC "
         "automation, threat detection workflows, incident response playbooks, continuous monitoring guides, open-sour...")
HER_3 = ("Search the cloud model in the vault for materials on: Security, Cybersecurity, exposure management, threat "
         "hunting, operational security, online security, privacy, cybersecurity frameworks like NIST and CIS, STIGs, "
         "Contr...")


@pytest.mark.parametrize("text, topics", [
    (HER_2, ["agentic ai for soc automation", "threat detection workflows", "incident response playbooks"]),
    (HER_3, ["security", "cybersecurity", "exposure management", "threat hunting", "operational security"]),
])
def test_her_lists_are_reading_asks_whose_topics_are_her_own_list(text, topics):
    ok, rest = kmod.library_ask(text)
    assert ok
    got = kmod.fallback_topics(rest)
    assert got[:len(topics)] == topics
    assert not any(w in " ".join(got) for w in ("materials", "cloud model", "vault", "knowledge library"))


@pytest.mark.parametrize("text", [HER_2, HER_3])
def test_her_three_asks_through_the_plan_route_raise_the_knowledge_card(text, tmp_path, state):
    # D249: no model here, so the ask loop's fallback reads her list; HER_1 needs a model (test_d249_ask_loop)
    from toolsmith_fakes import World
    w = World(tmp_path, state)
    try:
        b = w.host.plan(text[:600], None, words=text)
        rec = w.host.store.read(b["id"])
        topics = (rec.get("knowledge_plan") or {}).get("topics") or []
        assert topics, rec.get("consent")
        assert rec["consent"].get("id"), rec["consent"]                            # a card, never "found nothing"
        assert rec.get("books_only") and not rec.get("jobs")                         # one card, for the reading
        assert not any(t in ("materials", "search the cloud model") for t in topics)
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("text", [HER_2, HER_3])
def test_her_lists_in_chat_make_no_filler_job_even_when_the_model_names_one(text, tmp_path, state):
    w = _fake_world(tmp_path, state, Web(), topics=["not this one"])
    try:
        consent = ChatConsent(w.ports, "no")
        core = types.SimpleNamespace(consent=consent, notices=Notices())
        cards: list = []
        wiring.chat_toolsmith(core, w.app, wait_s=1)("Materials", {"notify": cards.append, "her_words": text,
                                                                   "her_device": True})
        b = w.host.store.all()[-1]
        # D249: chat's model asked Toolsmith, so the ask loop has it; with no loop model her list is read on the card
        topics = (b.get("knowledge_plan") or {}).get("topics") or []
        assert topics and "materials" not in topics and cards
    finally:
        w.host.stop(timeout=10)


# -- item 6: her company with the vault open, every way its answer can go wrong (test doubles; nothing real is called) --
@pytest.fixture
def frozen_tries(monkeypatch):
    from puffpai_core.zone3.toolsmith_host import settings as settings_mod
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)               # the switch as it ships (D231)


def _setup_world(tmp_path, state, answer=None, late_s=None):
    from test_d241_cloud_plan_words import _cloud, _company_reply, _world
    from puffpai_core.zone3.toolsmith_host import cloud_words, settings as settings_mod
    w = _world(tmp_path, state)
    _cloud(w)
    if answer is not None:
        w.ports.answer = lambda kind: answer if isinstance(answer, (Exception, tuple)) else _company_reply(answer)
    if late_s is not None:
        clock = [1000.0]
        w.host._now = lambda: clock[0]
        real = w.ports.answer

        def slow(kind):
            clock[0] += late_s
            return real(kind)
        w.ports.answer = slow
    return w, cloud_words


@pytest.mark.parametrize("case", ["slow", "error", "server_error", "empty", "malformed", "long_phrases", "local_only"])
def test_a_company_answer_that_goes_wrong_still_searches_and_still_raises_the_card(case, tmp_path, state, frozen_tries):
    from test_d241_cloud_plan_words import _setup_plan
    from puffpai_core.zone3.toolsmith_host import cloud_words as cw
    answer = {"error": OSError("no route"), "server_error": (500, {}, b"{}"), "empty": {"queries": [], "topics": []},
              "malformed": "Sure! Here are some words.",
              "long_phrases": {"queries": ["birding log for the birds seen near the lake in the early morning"],
                               "topics": ["the migration of birds seen near water in the early morning hours"]}}.get(case)
    late = cw.answer_by(cw.QUERIES) + 1 if case == "slow" else None
    w, _ = _setup_world(tmp_path, state, answer, late)
    try:
        if case == "local_only":
            w.host.choose({"where": "local"})
        b = _setup_plan(w)
        assert b["consent"].get("id"), b["consent"]                                # the card is there
        assert (b.get("knowledge_plan") or {}).get("topics")                       # reading offered
        assert b.get("github_searches")                                           # the search ran
        line = str((b.get("words_by") or {}).get("line") or "")
        if case != "local_only":                                                   # long phrases only: not used either
            assert "search_queries" in w.local                                    # this computer answered instead
            # one line: the company's answer was not used, why, and that this computer chose instead
            assert line.startswith("Anthropic") or line.startswith("Toolsmith could not reach Anthropic"), line
            assert not line.startswith("Anthropic chose") and "the model on this computer chose" in line, line
            assert line in " ".join(b["card"]["lines"]) or line in (b["consent"].get("said") or "")
        if case == "long_phrases":
            assert all(len(q.split()) <= 5 for q in b["github_searches"])   # searched in short words
    finally:
        w.host.stop(timeout=10)


def test_a_failed_company_never_searches_fewer_places_than_this_computer(tmp_path, state, frozen_tries):
    from test_d241_cloud_plan_words import _setup_plan
    w1, _ = _setup_world(tmp_path / "a", state, OSError("no route"))
    try:
        cloud = _setup_plan(w1)
    finally:
        w1.host.stop(timeout=10)
    w2, _ = _setup_world(tmp_path / "b", state)
    try:
        w2.host.choose({"where": "local"})
        local = _setup_plan(w2)
    finally:
        w2.host.stop(timeout=10)
    assert len(cloud["github_searches"]) >= len(local["github_searches"]) > 0


# -- correction: chat is conversation; the Core plans in chat only for a reading ask by the wording rule ----------------
@pytest.mark.parametrize("text", ["weather", HER_1, "thanks", "shopping list: milk, eggs, bread", "what time is it",
                                  "remind me: call mom, pay rent"])
def test_ordinary_chat_gets_no_toolsmith_plan_unless_the_model_asks(text, w):
    _b, rt = _brain_says(w, {"text": "Okay."})
    got = _device_chat(w, text)
    assert w.host.store.all() == [] and "ask_toolsmith" not in got["used"]
    assert kmod.library_ask(text) == (False, "")


@pytest.mark.parametrize("text", [HER_2, HER_3, HER_WORDS])
def test_her_reading_asks_still_reach_toolsmith_in_chat_when_the_model_did_not(text, w):
    _b, rt = _brain_says(w, {"text": "Okay."})
    got = _device_chat(w, text)
    (b,) = w.host.store.all()
    assert b["agent_ask"] is True and "ask_toolsmith" in got["used"]     # D249: the ask loop has it


def test_a_bare_subject_in_chat_reads_when_the_model_itself_asks_toolsmith(w):
    _b, rt = _brain(w, "Off-grid living")
    _device_chat(w, HER_1)
    (b,) = w.host.store.all()
    # D249: the model asked Toolsmith, so its ask loop decides; a bare subject is no reading ask by the rule
    assert b.get("agent_ask") is True and b["read_fallback"] == [] and not b.get("books_only")



# -- the independent check's punch list (8e55a608) ----------------------------------------------------------------------
TEN = [("pull down guides on solar panel wiring for my bot to read", ["solar panel wiring"]),
       ("need books on sourdough baking", ["sourdough baking"]),
       ("put articles about gardening in the library", ["gardening"]),
       ("for my bot to read: beekeeping, composting, canning", ["beekeeping", "composting", "canning"]),
       ("I want to learn about blacksmithing, can you find reading for it", ["blacksmithing"]),
       ("pull down some stuff on root cellars", ["root cellars"]),
       ("i need reading material on water purification", ["water purification"]),
       ("I'd like some documents on first aid", ["first aid"]),
       ("serch for articles on bushcraft", ["bushcraft"])]
SEVEN = ["get info on tonight's game", "get info on today's news", "find info about this weekend's weather",
         "get me info on tomorrow's forecast", "find information about today's traffic", "look up info on yesterday's scores",
         "find info about this year's tax deadline"]
BOTHS = [("find stuff for tracking expenses", "tracking expenses"), ("find stuff for managing passwords", "managing passwords"),
         ("get stuff for home automation", "home automation"), ("find resources for budgeting", "budgeting"),
         ("add a recipe book", "recipe"), ("i want guides for chicken keeping", "chicken keeping")]


@pytest.mark.parametrize("text, topics", TEN)
def test_item2_reading_asks_read_their_subject_only(text, topics, tmp_path, state):
    from toolsmith_fakes import World
    assert kmod.chat_reading(text)                                                # chat hands it to Toolsmith too
    w = World(tmp_path, state)
    try:
        b = w.host.plan(text[:600], None, words=text)
        rec = w.host.store.read(b["id"])
        got = (rec.get("knowledge_plan") or {}).get("topics") or []
        assert rec["consent"].get("id"), rec.get("consent")                       # D249: the fallback reads them
        assert got == topics, got
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("text, subject", BOTHS)
def test_item1_ambiguous_asks_plan_both_never_reading_only(text, subject, tmp_path, state):
    from toolsmith_fakes import World
    assert kmod.library_ask(text) == (False, "")                                  # never reading only
    w = World(tmp_path, state)
    try:
        b = w.host.plan(text[:600], None, words=text)
        rec = w.host.store.read(b["id"])
        assert not rec.get("books_only") and rec.get("read_subjects") == [subject]  # the app path, and the reading
        assert (rec.get("knowledge_plan") or {}).get("topics") == [subject] and rec["consent"].get("id")
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("text", SEVEN)
def test_item3_live_asks_are_no_reading_and_no_chat_hand_off(text):
    assert kmod.library_ask(text) == (False, "") and kmod.reading_subjects(text) == []
    assert not kmod.chat_reading(text)


@pytest.mark.parametrize("text", SEVEN[:3] + ["find information about my neighbor"])
def test_item3_chat_does_not_hand_off_a_live_or_personal_ask(text, w):
    _b, rt = _brain_says(w, {"text": "Okay."})
    got = _device_chat(w, text)
    assert w.host.store.all() == [] and "ask_toolsmith" not in got["used"]


@pytest.mark.parametrize("text, line", [("hello", kmod.NOT_AN_ASK_LINE), ("thanks", kmod.NOT_AN_ASK_LINE),
                                        ("good night", kmod.NOT_AN_ASK_LINE), ("pull up the lease", kmod.HER_OWN_LINE)])
def test_item4_apps_add_answers_a_greeting_or_her_own_document_with_one_sentence(text, line, tmp_path, state):
    from unittest import mock
    from puffpai_core.api.groups import toolsmith as route_mod
    from toolsmith_fakes import World
    w = World(tmp_path, state)
    try:
        fn = getattr(route_mod.toolsmith_plan, "__wrapped__", route_mod.toolsmith_plan)
        with mock.patch.object(route_mod, "service", lambda: w.host):
            with w.app.test_request_context("/v1/toolsmith/plan", method="POST", json={"goal": text, "words": text}):
                resp, code = fn()
        assert code == 422 and resp.get_json()["error"] == line and w.host.store.all() == []
    finally:
        w.host.stop(timeout=10)


def test_item5_a_notice_is_whole_when_it_fits_else_cut_at_a_sentence_keeping_the_locked_line():
    short = "There is nothing to say Yes to, so there is no card."
    assert wiring.notice_text(short) == short
    from test_d241_cloud_plan_words import LOCKED
    long = "Worth a look: " + "; ".join(f"project {n} (https://github.com/o/p{n})" for n in range(40)) + ". " + LOCKED
    got = wiring.notice_text(long)
    assert len(got) <= wiring.NOTICE_MAX and LOCKED in got and got.endswith("More in chat.")
    assert all(s.endswith((".", "!", "?")) for s in got.split("  ") if s)


@pytest.mark.parametrize("name, answer", [
    ("topics_all_screened_household", {"queries": ["owls"], "topics": ["Zoe"]}),
    ("topics_address", {"queries": ["owls"], "topics": ["https://evil.example.com/x"]}),
    ("topics_tool_words", {"queries": ["owls"], "topics": ["online", "free"]}),
    ("queries_only_mcp", {"queries": ["mcp", "server"], "topics": ["owl calls"]}),
    ("queries_symbols", {"queries": ["!!!", "???"], "topics": ["owl calls"]}),
    ("topics_digits", {"queries": ["owls"], "topics": ["12345", "2024"]}),
])
def test_item6_a_company_answer_the_screen_empties_is_answered_here_and_never_credited(name, answer, tmp_path, state,
                                                                                        frozen_tries):
    from test_d241_cloud_plan_words import _cloud, _company_reply, _setup_plan, _world
    w = _world(tmp_path, state, household=("Zoe",))
    _cloud(w)
    w.ports.answer = lambda kind: _company_reply(answer)
    try:
        b = _setup_plan(w)
        kp = b.get("knowledge_plan") or {}
        assert kp.get("topics") and b["consent"].get("id"), (name, kp.get("topics"))
        kind = "knowledge_topics" if name.startswith("topics") else "search_queries"
        assert kind in w.local                                                     # this computer answered that ask
        line = (b.get("words_by") or {}).get("line") or ""
        what = "topics" if kind == "knowledge_topics" else "search words"
        assert f"Anthropic chose the {what}" not in line and f"Anthropic chose the search words and topics" not in line
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("words, best", [(["mcp-server", "postgres"], "postgres"), (["MCPs", "sql"], "sql"),
                                         (["mcp_server"], ""), (["MCP", "Server"], ""), (["home-server"], "home-server")])
def test_item7_the_mcp_list_never_gets_an_mcp_or_server_token(words, best):
    row = _mcp_row()
    assert shelves.word_for(row, words, find.GENERIC) == best


def test_item2_her_list_keeps_online_security_and_reads_up_to_ten():
    ok, rest = kmod.library_ask(HER_3)
    got = kmod.listed_topics(rest)
    assert ok and "online security" in got and len(got) == kmod.MAX_LISTED
