"""D239: when her own words name her bot's library as where they go, the build is reading only and always asks the
knowledge sources.

The owner's test of 11-16: "find and download off-grid living documents for knowledge base - search cloud model for ..." read
nothing and offered a store app instead. Rounds three and four: no reading is guessed from loose words. A message is a
reading ask of its own only when it names her library (``knowledge.DESTINATIONS``), starts with a getting word, says no
thing word, no negative and no personal word, is no question and no connect ask; then its topics are her subjects in the
form, else the brain's, else her words split with no model, each screened exactly as a subject of the form is. Every
other message plans exactly as on base 4c44ef9d. The model is a scripted double (or off), the catalog a fake Kiwix feed whose every ask is recorded.
"""

from __future__ import annotations

import urllib.parse

import pytest

from puffpai_core import wiring
from puffpai_core.zone3.toolsmith import agent
from puffpai_core.zone3.toolsmith_host import knowledge as K, sender, settings as settings_mod, store as store_mod
from test_d237_large_libraries import OPDS
from toolsmith_fakes import FakePorts, World

LONG = ("find and download off-grid living documents for knowledge base - search cloud model for emergency prep, water "
        "purification, solar systems, food growing, emergency supplies articles from open access sources")
#: Reading only, with topics.
ASKS = [LONG, "find more for my knowledge library about field medicine",
        "download articles on solar power for my bot's library", "fill my library with homesteading books",
        "find more stuff for the knowledge library", "add books about first aid to my knowledge library"]
#: Round 4: these are reading only too, with these topics when the brain is off.
MORE_ASKS = {"find articles about first aid for my knowledge library": ["first aid"],
             "find articles about CPR for my knowledge library": ["cpr"],
             "find information about Bob Jones for my knowledge library": ["bob jones"],
             "find articles about Linux for my knowledge library": ["linux"],
             "Find Articles About Solar Power For My Knowledge Library": ["solar power"],
             "find articles about Texas weather for my knowledge library": ["texas weather"],
             "please find articles about Mark Twain for my library": ["mark twain"],
             "find articles about the history of libraries for my knowledge library": ["history of libraries"]}
#: Round 4: they name her library, but are no getting ask: each plans exactly as on base.
LIBRARY_NOT_ASKS = ["show my library", "what is in my knowledge library", "open my knowledge base",
                    "delete everything in my knowledge library", "back up my knowledge library",
                    "how big is my knowledge library", "export my library"] + [
    f"{v} my knowledge library to drive D" for v in ("clear", "wipe", "remove", "lock", "rename", "share", "upload", "move")] + [
    "my knowledge library is broken", "my knowledge base keeps crashing, fix it",
    "I don't want books about religion in my knowledge library", "never add articles about guns to the knowledge base",
    "no more articles about politics in my knowledge library", "stop adding to the knowledge base",
    "find articles about the acme corp lawsuit against us for the knowledge library", "is canning in the knowledge base"]
#: Round 2's list B: a thing to get or make.
THINGS = ["search for a pdf editor", "look for a text editor", "search for a tool to sign documents",
          "search for a tool to translate documents", "look for a paper trading app", "look for an epub reader for my library",
          "find an app for the library", "search for an open source knowledge base", "find a document scanner app",
          "get a document scanner", "find a pdf merger tool", "add a knowledge base app", "find a knowledge base tool",
          "find a self-hosted wiki to use as a knowledge base", "find a manual camera app", "find a book tracking app",
          "download a text to speech app", "find a document management system", "find a reference manager app",
          "find an app that reads articles aloud", "add a document viewer to the library",
          "add a tool to read pdf documents", "find software to scan papers into my library",
          "find an app to catalog the books in the library", "find a python library for pdf",
          "search for a budgeting app", "look for a weather tool"]
#: Everyday asks the second check found: each plans exactly as on base.
EVERYDAY = ["find information about my order", "get a tour guide for Rome trips", "add a manual override for the lights",
            "get directions to the library", "find paper towels deals", "get information on my flight",
            "look for information on my package delivery", "find a guide to set up my printer",
            "find the user guide for my thermostat", "teach my bot about my schedule",
            "put the documents into my google drive", "download documents from my work sharepoint",
            "grab the documents from my email", "find articles i saved last week", "find documents i scanned yesterday",
            "find information about the weather tomorrow", "put the papers in the drawer",
            "find information about my neighbor Bob Jones", "find documents about my lawsuit against Acme Corp",
            "find guides on my medication dosage", "find articles about my diagnosis", "add manuals for my dishwasher",
            "a map app and add books about first aid",
            "add a weather app and search for guides on storms",
            # D248: "add books about first aid", "search for documents about water purification to download" and "can
            # you grab some manuals on canning" are reading asks now (test_d248_public_search)
            # D248: "field medical" alone is a bare subject now: the app is looked for AND it is read (test_d248_public_search)
            "put first aid guides in the library",
            "find information about my neighbor Bob Jones for my knowledge library"]


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)        # the switch as it ships


def _world(tmp_path, state, brain=None, household=()):
    sent: list[str] = []
    ports = FakePorts(tmp_path, web={"https://opds.library.kiwix.org/*": lambda url: (sent.append(url) or 200,
                                                                                     OPDS.decode())}, brain=brain)
    ports.allowed_hosts |= {"opds.library.kiwix.org"}
    ports.household_names = lambda: list(household)
    w = World(tmp_path, state, ports)
    w.sent = sent                                                            # every ask of the catalog, in order
    # Toolsmith's own planning step, run here over the real link (no process): the plan it sends is checked by the Core
    w.host._launch = lambda do, build_id: agent.plan(w.link(build_id), tmp_path / "cache") if do == "plan" else None
    return w


def _plan(w, tmp_path, words, goal=None):
    """The owner page's route with her typed *words*, then Toolsmith's own planning step over the real link."""
    b = w.host.plan(goal or words, [{"name": (goal or words)[:80], "does": goal or words, "sample_ask": ""}], words=words)
    return w.host.view(b["id"])


def _brain(topics):
    return lambda system, user: {"topics": list(topics)} if "knowledge_topics" in system else None


#: Round 5: subjects base's strict form drops whole ("add books about <subject>"): never a topic, never sent, in part either.
DROPPED = ["jane at example dot com", "12 Oak Street", "742 evergreen terrace springfield", "bank account 12345678",
           "grandma's cancer", "john smith's divorce", "Dr. Patel's clinic", "World War 2"]


def _asked_words(w):
    return " ".join(urllib.parse.unquote_plus(u).lower() for u in w.sent)


# -- which words ask ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words", ASKS)
def test_naming_her_library_is_a_reading_ask(words):
    assert K.library_ask(words)[0]


@pytest.mark.parametrize("words", THINGS + EVERYDAY + LIBRARY_NOT_ASKS)
def test_no_other_words_are_a_reading_ask_of_their_own(words, tmp_path, state):
    assert not K.library_ask(words)[0]
    assert _world(tmp_path, state).host.her_reading(words) is None


@pytest.mark.parametrize("words", THINGS + EVERYDAY + LIBRARY_NOT_ASKS)
def test_every_other_ask_plans_exactly_as_on_base(words, tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    b = w.host.store.read(_plan(w, tmp_path, words, goal="Something for my bot")["id"])
    assert not b.get("books_only") and not b.get("read_ask") and len(b["jobs"]) == 1     # her app is looked for
    assert b["read_subjects"] == K.reading_subjects(words)                   # base's own rule, unchanged
    if not b["read_subjects"]:
        assert w.sent == [] and not (b.get("knowledge_plan") or {}).get("topics")    # nothing sent to any source


# -- a library ask is reading only -------------------------------------------------------------------------------------

@pytest.mark.parametrize("words", ASKS)
def test_each_library_ask_plans_reading_only_with_topics_and_offers(words, tmp_path, state, frozen):
    asked = []

    def brain(system, user):
        if "knowledge_topics" not in system:
            return None
        asked.append(user)
        return {"topics": ["water purification", "off grid living"]}
    w = _world(tmp_path, state, brain)
    b = w.host.store.read(_plan(w, tmp_path, words, goal="Reading for my bot")["id"])
    assert b["books_only"] and b["read_ask"] and b["jobs"] == []             # no app, store app or project looked for
    if not b.get("read_fallback"):
        # D249: no subject in her words and no loop answer: nothing is asked of any model or source, said plainly
        assert asked == [] and w.sent == [] and K.NOTHING_TO_READ_LINE in str(b["consent"].get("said"))
        return
    assert b["knowledge_plan"]["topics"] and w.sent and (b.get("consent") or {}).get("id")      # the sources were asked
    offers = b["knowledge_plan"].get("offers") or []
    assert all(o["ticked"] is False for o in offers)
    if offers:
        assert b["card"].get("knowledge_offers")
    else:                                                                    # nothing in the fake catalog fits: said so
        assert any(ln.startswith("Nothing found to download about:") for ln in b["card"]["lines"])
    assert not (b.get("searches_by_place") or {}).get("github")
    files = [p for p in w.state.rglob("*") if p.is_file()]
    assert not any(words.encode() in p.read_bytes() for p in files)          # her message is kept nowhere
    # D249: no loop answer here, so the word rule's subjects of her own words are read; no topic ask is made
    assert asked == []


def test_a_subject_in_the_form_with_her_library_is_read_exactly(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _plan(w, tmp_path, ASKS[5], goal="First aid reading")
    assert b["books_only"] and b["jobs"] == [] and b["knowledge_plan"]["topics"] == ["first aid"]


def test_the_brain_off_falls_back_to_her_words(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _plan(w, tmp_path, LONG, goal="Off-grid reading")
    assert b["knowledge_plan"]["topics"] == ["off-grid living", "emergency prep", "water purification", "solar systems",
                                             "food growing", "emergency supplies"]
    kept = w.host.store.read(b["id"])
    assert kept["read_prep"] is True and kept["read_tags"] == ["preppers", "medical"]
    assert LONG not in str(kept)                                             # only the kept phrases, never her message
    for words, got in ((ASKS[1], ["field medicine"]), (ASKS[3], ["homesteading"])):
        assert K.fallback_topics(K.library_ask(words)[1]) == got


def test_no_subject_says_so_in_true_words(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _plan(w, tmp_path, ASKS[4], goal="More reading")
    assert not (b.get("consent") or {}).get("id") and w.sent == []
    assert b["consent"]["said"] == K.NOTHING_TO_READ_LINE
    assert K.NO_TOPICS_LINE not in str(w.host.store.read(b["id"]))           # no brain was asked: never "picked no"
    assert K.fallback_topics(K.library_ask(ASKS[4])[1]) == []                # never "stuff" or "more"


@pytest.mark.parametrize("words,topics", list(MORE_ASKS.items()))
def test_more_library_asks_read_these_topics_with_the_brain_off(words, topics, tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = w.host.store.read(_plan(w, tmp_path, words, goal="Reading for my bot")["id"])
    assert b["books_only"] and b["read_ask"] and b["jobs"] == []
    assert b["knowledge_plan"]["topics"] == topics and w.sent


def test_a_public_name_she_typed_is_hers_to_search_for(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _plan(w, tmp_path, "find information about Bob Jones for my knowledge library", goal="Reading for my bot")
    assert b["knowledge_plan"]["topics"] == ["bob jones"]                    # as base's form would keep it
    assert "read_names" not in w.host.store.read(b["id"])


def test_a_household_name_is_dropped_from_the_topics_and_never_stored(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None, household=["Marisol"])
    b = _plan(w, tmp_path, "search for documents about marisol's gardens, water purification for my library",
              goal="Water reading")
    assert b["knowledge_plan"]["topics"] == ["water purification"] and "marisol" not in _asked_words(w)
    assert "marisol" not in str(w.host.store.read(b["id"])).lower()


def test_reading_tags_are_no_broader_than_d237():
    assert K.reading_tags("find articles about first aid", ["first aid"]) == (["medical", "preppers"], False)
    for words, topics in (("find books about medical billing", ["medical billing"]),
                          ("find books about medicine cabinets ikea", ["medicine cabinets ikea"]),
                          ("find books about meal prep", ["meal prep"])):
        assert K.reading_tags(words, topics) == ([], False), words
    assert K.offer_rules({"read_ask": True, "read_tags": ["medical"], "read_prep": False}, []) == (["medical"], None)
    assert "medical" not in K.find.sources()["near_words"]["subject_tags"]   # a chat build's rule is as it was


def test_topics_with_no_download_found_say_so_on_the_card(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["beekeeping"]))
    b = _plan(w, tmp_path, "find articles about beekeeping for my knowledge library", goal="Bee reading")
    assert b["knowledge_plan"]["topics"] == ["beekeeping"] and not b["knowledge_plan"].get("offers")
    line = [ln for ln in b["card"]["lines"] if ln.startswith("Nothing found to download about: beekeeping.")]
    assert line and "Try other words, like: find articles about first aid for my knowledge library." in line[0]


def test_offline_says_nothing_was_looked_for_not_nothing_found(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    w.host.ports.search_places = lambda: []
    b = _plan(w, tmp_path, ASKS[1], goal="Water reading")
    lines = b["card"]["lines"]
    assert store_mod.PLAN_BRIDGE_CLOSED_LINE in lines and K.READ_OFFLINE_LINE in lines
    assert not any(ln.startswith("Nothing found to download about") for ln in lines)


# -- who asked ---------------------------------------------------------------------------------------------------------

def _chat(w, job, ctx):
    return wiring.chat_toolsmith(w.core, w.app, wait_s=0.2, every_s=0.01)(job, ctx)


def test_only_her_own_device_makes_a_reading_ask_in_chat(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    _chat(w, "Field medicine reading", {"her_words": ASKS[1], "notify": lambda c: None})          # not her device
    (other,) = w.host.store.all()
    assert not other.get("read_ask") and not other.get("books_only") and not K.wanted(other)
    _chat(w, "Field medicine reading", {"her_device": True, "her_words": ASKS[1], "notify": lambda c: None,
                                        "conversation": "mine"})
    (mine,) = [b for b in w.host.store.all() if b["id"] != other["id"]]
    assert mine["read_ask"] and mine["books_only"] and mine["read_fallback"] == ["field medicine"]
    assert ASKS[1] not in str(mine)


# -- the one true sentence about her company model ---------------------------------------------------------------------

def _cloud(w):
    p = sender.load_providers()["anthropic"]
    w.host.choose({"where": "cloud", "provider": "anthropic", "consent_sha": sender.consent_sha(p), "cost_cap_usd": 5})


def test_a_cloud_setting_with_tries_frozen_says_the_cloud_model_is_not_used(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    _cloud(w)
    # D241: a plan that asks her company nothing (her subjects are the topics) still says this one line
    b = _plan(w, tmp_path, ASKS[5])
    assert store_mod.CLOUD_NOT_USED_LINE in b["card"]["lines"]
    # D249: her typed ask goes to the ask loop on this computer and its fallback asks no topics: the same line
    b = _plan(w, tmp_path, ASKS[1])
    assert store_mod.CLOUD_NOT_USED_LINE in b["card"]["lines"]


def test_no_cloud_line_on_this_computers_setting(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    b = _plan(w, tmp_path, ASKS[1])
    assert store_mod.CLOUD_NOT_USED_LINE not in b["card"]["lines"]


def test_no_cloud_line_when_tries_are_on(tmp_path, state, monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 1)       # find-and-try on: her company plans
    w = _world(tmp_path, state, brain=_brain(["water purification"]))
    _cloud(w)
    b = _plan(w, tmp_path, ASKS[1])
    assert b["card"]["lines"] and store_mod.CLOUD_NOT_USED_LINE not in b["card"]["lines"]


@pytest.mark.parametrize("subject", DROPPED)
@pytest.mark.parametrize("path", ["page", "chat"])
def test_a_subject_base_drops_is_dropped_whole_and_never_sent(subject, path, tmp_path, state, frozen):
    asked = []
    w = _world(tmp_path, state, brain=lambda system, user: asked.append(system) or None)
    words = f"search for {subject} for the knowledge base"
    if path == "page":
        _plan(w, tmp_path, words, goal="Reading for my bot")
    else:
        _chat(w, "Reading for my bot", {"her_device": True, "her_words": words, "notify": lambda c: None,
                                        "conversation": "c"})
    (b,) = w.host.store.all()
    assert b["read_ask"] and not (b.get("knowledge_plan") or {}).get("topics") and not b["read_fallback"]
    assert w.sent == [] and not [s for s in asked if "knowledge_topics" in s]     # no source, and no brain asked
    assert b["consent"]["said"] == K.KNOWLEDGE_DROPPED_LINE                  # the plain dropped-subject line
    assert K.reading_subjects("add books about " + subject) == [] or "." in subject   # base's form keeps none either
    for word in ("jane", "example", "oak", "evergreen", "account", "grandma", "cancer", "smith", "divorce", "patel",
                 "clinic", "world war"):
        assert word not in str(b.get("read_fallback")).lower() and word not in _asked_words(w)


def _both(w, tmp_path, path, words):
    if path == "page":
        _plan(w, tmp_path, words, goal="Reading for my bot")
    else:
        _chat(w, "Reading for my bot", {"her_device": True, "her_words": words, "notify": lambda c: None,
                                        "conversation": "c"})
    (b,) = w.host.store.all()
    return b


@pytest.mark.parametrize("words,topics", [
    ("find articles about jo@example.com for the knowledge library", []),
    ("find articles about john@acme.com for the knowledge library", []),
    ("find articles about https://example.org/a.pdf for the knowledge library", []),
    ("find articles about jo@example.com and canning for the knowledge library", ["canning"])])
@pytest.mark.parametrize("path", ["page", "chat"])
def test_an_address_counts_as_dropped_and_the_brain_is_not_asked(words, topics, path, tmp_path, state, frozen):
    asked = []

    def brain(system, user):
        if "knowledge_topics" in system:
            asked.append(user)
            return {"topics": ["jo example", "acme mail", "canning"]}        # extra topics: must never be used
        return None
    w = _world(tmp_path, state, brain=brain)
    b = _both(w, tmp_path, path, words)
    assert b["read_ask"] and asked == []                                      # the brain was not called
    assert ((b.get("knowledge_plan") or {}).get("topics") or []) == topics
    for word in ("jo", "example", "acme", "john", "https"):
        assert f"q={word}" not in " ".join(w.sent).lower()
    if topics:
        assert K.left_out_line(1) in b["card"]["lines"]                       # said once, never the dropped words
        assert "example" not in K.left_out_line(1)
    else:
        assert b["consent"]["said"] == K.KNOWLEDGE_DROPPED_LINE


@pytest.mark.parametrize("path", ["page", "chat"])
def test_a_phrase_over_the_word_limit_is_dropped_at_its_full_length(path, tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _both(w, tmp_path, path, "find articles about card number four one one one for my knowledge library")
    assert not (b.get("knowledge_plan") or {}).get("topics") and w.sent == []
    assert b["consent"]["said"] == K.KNOWLEDGE_DROPPED_LINE


def test_some_dropped_and_some_read_says_so_in_one_sentence(tmp_path, state, frozen):
    w = _world(tmp_path, state, brain=None)
    b = _plan(w, tmp_path, "find articles about water purification, 12 Oak Street, grandma's cancer for my library",
              goal="Reading for my bot")
    assert b["knowledge_plan"]["topics"] == ["water purification"]
    assert K.left_out_line(2) == "I left out 2 subjects I could not use." and K.left_out_line(2) in b["card"]["lines"]
    assert "oak" not in " ".join(b["card"]["lines"]).lower() and "grandma" not in " ".join(b["card"]["lines"]).lower()

