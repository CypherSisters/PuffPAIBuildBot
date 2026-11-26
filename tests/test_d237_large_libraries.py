"""D237: setup's first build offers the big offline libraries (Kiwix) that fit the bot's subject, and still none that do not.

The owner's test of 11-15: "an emergency prep bot" read the right topics but was offered no survival or medical library,
because D181's subject check wanted every word of "emergency prep" in a library's own words and the catalog was asked only
the first 6 topics. Second round (an independent check refuted the first: stems, a spelling fix and description matching
offered a "Survivor TV show wiki" and gave a meal prep bot every survival library): whole words only, in a library's title
or tags; near words only for a prep subject, by equality; entertainment and off-kind words drop a library; every library
offer starts unticked; no spelling fix. Stand-in catalog rows modelled on real kinds of Kiwix entries, and the checker's
probe rows; no network: every send is answered by a fake.
"""

from __future__ import annotations

import time
from pathlib import Path
import urllib.parse
from types import SimpleNamespace

import pytest

from puffpai_core import termchat
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith_host import knowledge as kmod
from puffpai_core.zone3.toolsmith_host import store as store_mod
from puffpai_core.zone3.toolsmith_host.store import Builds
from toolsmith_fakes import FakePorts, World

BID = "20261116-090000-abcdef"
GOAL = "an emergency prep bot that helps me get ready for storms and power cuts"
SUBJECT = ["emergency prep"]
# Her topic list, as the brain gave it in her run (one misspelled, which now simply finds nothing), and more past the sixth.
TOPICS = ["off grid living", "first aid", "topographic maps", "permaculture", "surival skills", "food preservation",
          "water storage", "solar power", "ham radio", "foraging", "knot tying", "emergency preparedness"]

GB = 1_000_000_000
# What fits a prep bot: each TITLE or tag says a topic or a near word (never "emergency prep" itself). The water set's
# tag "water purification" is a stand-in: whether real Kiwix tags say so is not known.
FITS = [
    ("zimgit-post-disaster_en", "Post Disaster Resources", "Survival and preparedness guides for life after a collapse.",
     ["survival", "preparedness"], int(3.2 * GB)),
    ("mdwiki_en_all_maxi", "MDWiki", "A medical encyclopedia from WikiProject Medicine.", ["medicine"], int(2.3 * GB)),
    ("zimgit-first-aid_en", "First Aid Manuals", "Handbooks for the first minutes of an injury.", [], 90_000_000),
    ("armypubs_en_all", "US Army Field Manuals", "Field manuals: land navigation, shelters, field hygiene.",
     ["survival"], int(1.4 * GB)),
    ("zimgit-water_en", "Water and Sanitation", "Water purification, wells and latrines for small communities.",
     ["water purification"], 300_000_000),
]
# What a prep bot must never be offered (D181's point), each a real kind of Kiwix library.
DROPS = [
    ("ai.stackexchange.com_en_all", "Artificial Intelligence", "Q&A for people interested in machine learning.",
     ["stack_exchange"], 400_000_000),
    ("stackoverflow.com_en_all", "Stack Overflow", "Q&A for professional and enthusiast programmers.",
     ["stack_exchange"], int(75 * GB)),
    ("cooking.stackexchange.com_en_all", "Seasoned Advice", "Q&A for professional and amateur chefs.",
     ["stack_exchange"], 250_000_000),
    ("chess_en_all", "Chess Library", "Openings, endgames and famous games of chess.", [], 120_000_000),
    ("movies.stackexchange.com_en_all", "Movies & TV", "Q&A for movie and tv enthusiasts.", ["stack_exchange"],
     500_000_000),
]
FIT_IDS = {r[0] for r in FITS}
DROP_IDS = {r[0] for r in DROPS}


def _entry(name, title, summary, tags, size):
    meta = f"https://lb.download.kiwix.org/zim/other/{name}_2026-10.zim.meta4"
    tag = ";".join(["_category:other", "_ftindex:yes", *tags])
    return (f"<entry><title>{title.replace('&', '&amp;')}</title><summary>{summary.replace('&', '&amp;')}</summary>"
            f"<name>{name}</name><flavour>maxi</flavour><category>other</category><tags>{tag}</tags>"
            f"<articleCount>500</articleCount><link rel=\"http://opds-spec.org/acquisition/open-access\" href=\"{meta}\" "
            f"length=\"{size}\" /></entry>")


OPDS = ("<feed>" + "".join(_entry(*r) for r in FITS + DROPS) + "</feed>").encode()


def _q(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("q", [""])[0]


class Ports:
    """Only Kiwix's catalog answers (every row, whatever was asked: a stand-in for a real search); anything else is
    refused. *step*: seconds each ask takes on the fake clock."""

    def __init__(self, clock=None, step=0.0, slow_after=None):
        self.calls: list[tuple[str, float]] = []
        self.clock, self.step, self.slow_after = clock, step, slow_after

    def search_places(self):
        return ["opds.library.kiwix.org"]

    def http_send(self, method, url, *, subject, headers=None, body=None, max_bytes=2_000_000, timeout=60.0, phase="build"):
        host = url.split("/")[2]
        self.calls.append((url, timeout))
        if self.clock is not None:
            if self.slow_after is not None and len(self.calls) > self.slow_after:
                self.clock.now += timeout
                raise TimeoutError("timed out")
            self.clock.now += min(self.step, timeout)          # an ask never takes longer than its own wait
        if host != "opds.library.kiwix.org":
            raise Refused(f"The Bridge is closed for {host}, so nothing was sent.")
        return 200, {}, OPDS


@pytest.fixture
def world(tmp_path):
    store = Builds(tmp_path)
    store.write({"id": BID, "goal": GOAL, "planning": True, "jobs": [],
                 "jobs_in": [{"name": "Emergency prep guide", "does": "answers prep questions", "subject": SUBJECT}]})
    ports = Ports()
    host = SimpleNamespace(store=store, ports=ports, state=tmp_path, registry=None, _stopping=False)
    return SimpleNamespace(store=store, ports=ports, fetcher=kmod.Fetcher(host))


def _offers(kp):
    return {o["id"] for o in kp.get("offers") or []}


def _row(title, summary="", tags=(), rid="r", size=100_000_000):
    return {"id": rid, "title": title, "summary": summary, "tags": list(tags), "bytes": size,
            "meta": f"https://lb.download.kiwix.org/zim/other/{rid}.zim.meta4"}


# -- her prep bot ---------------------------------------------------------------------------------------------------------
def test_the_prep_bot_is_offered_the_five_fitting_libraries_all_unticked_and_none_of_the_others(world):
    world.fetcher.find(BID, list(TOPICS))
    assert "surival skills" in [_q(u) for u, _t in world.ports.calls]               # rule 1: sent as typed, no fix
    b = world.store.read(BID)
    rows = {r["id"]: r for r in b["knowledge_finds"]["kiwix"]}
    assert rows["mdwiki_en_all_maxi"]["tags"] == ["medicine"]                       # the catalog's own tags, no "_" ones
    subject, other = store_mod.build_subject(b)
    assert subject == SUBJECT
    kp = kmod.plan_of(list(TOPICS), finds=b["knowledge_finds"], context=GOAL, goal=GOAL, subject=subject, other=other)
    assert _offers(kp) == FIT_IDS                                                    # all five
    assert not _offers(kp) & DROP_IDS                                                # D181's point still holds
    assert all(o["ticked"] is False for o in kp["offers"])                           # rule 6


def test_before_d237_the_subject_check_dropped_every_fitting_library():
    """The cause, kept visible: D181's check wanted "emergency" and "prep" in a library's own words, with another goal
    word, so no real survival or medical library ever passed."""
    rows = [{"id": n, "title": t, "summary": s, "bytes": z} for n, t, s, _g, z in FITS]
    subject, other = SUBJECT, store_mod.find.other_words(GOAL, [], SUBJECT)
    assert not any(kmod._about(r, subject, other) for r in rows)


@pytest.mark.parametrize("name,title,summary,tags", [(r[0], r[1], r[2], r[3]) for r in DROPS])
def test_a_library_that_says_no_topic_and_no_near_word_is_dropped(name, title, summary, tags):
    row = _row(title, summary, tags, rid=name, size=5_000_000)
    assert kmod.best_offers({"kiwix": [row]}, TOPICS, GOAL, SUBJECT, set()) == []
    assert kmod.best_offers({"kiwix": [row]}, TOPICS, GOAL) == []                     # no subject: still dropped


# -- the checker's probe (kiwix5.py): 25 rows for her prep bot, each with what the rule gives and why -------------------
PROBE_TOPICS = ["off grid living", "first aid", "topographic maps", "permaculture", "survival skills", "food preservation",
                "water storage", "solar power", "ham radio", "foraging", "knot tying", "emergency preparedness"]
#: (title, description, offered?, why). Only the title and tags are read; the description never decides (rule 4).
PROBE = [
    ("Cookie recipes", "Hundreds of cookie and biscuit recipes.", False, "no topic, no near word"),
    ("Medical drama episode guide", "Every episode of a hospital drama TV series.", False, "drama, episode (rule 5)"),
    ("Survivor TV show wiki", "Contestants, seasons and tribes of the reality show Survivor.", False, "tv, show (rule 5)"),
    ("Prepositions in English grammar", "How to use prepositions.", False, "no whole word"),
    ("AI Q&A", "Q&A about machine learning, statistics and survival analysis.", False, "survival only in its description"),
    ("Disaster movies database", "Films about disasters, from volcanoes to asteroids.", False, "movies (rule 5)"),
    ("Medicine Wheel spirituality", "Native medicine wheel teachings.", False, "spirituality (rule 5)"),
    ("Preparatory school directory", "Prep schools and boarding schools of England.", False, "school (rule 5)"),
    ("Off-Broadway grid of shows", "Theatre listings grid, off Broadway.", False, "shows, broadway (rule 5)"),
    ("Homestead High School yearbooks", "Yearbooks of Homestead High.", False, "school, yearbooks (rule 5)"),
    ("Wilderness of Mirrors spy novels", "Cold war spy fiction.", False, "novels (rule 5)"),
    ("Mediawiki help", "Help pages for MediaWiki software, medial navigation.", False, "no whole word"),
    ("Water polo", "Rules and teams of water polo, the water sport.", False, "water alone is no topic"),
    ("Solar system astronomy", "Planets of the solar system.", False, "solar alone is no topic"),
    # Planted by the checker: "radio" and "tying" are only in the description, so the title alone decides: dropped.
    ("Ham recipes", "Cooking ham for the holidays and radio jingles.", False, "title says ham, not radio"),
    ("First Aid Kit band discography", "The Swedish folk duo First Aid Kit.", False, "band, discography (rule 5)"),
    ("Medic! TV comedy", "A medical sitcom.", False, "tv, comedy (rule 5)"),
    ("Knot theory mathematics", "Mathematical knots and links, tying invariants.", False, "title says knot, not tying"),
    ("Mapping in video games", "Topographic maps of fantasy worlds in games.", False, "games (rule 5)"),
    # Accepted: the topic phrase "food preservation" is in its title, so it is offered, UNTICKED (rule 6).
    ("Food preservation in museums", "Preserving artefacts, food not included.", True, "topic phrase in its title"),
    ("Survive the night horror game wiki", "Fan wiki of a horror video game.", False, "game (rule 5)"),
    ("Disastrous dates podcast", "Funny stories.", False, "podcast (rule 5)"),
    ("Medieval history", "Europe from 500 to 1500.", False, "no whole word"),
    ("Mediterranean cooking", "Recipes of the Mediterranean.", False, "no whole word"),
    ("Preppy fashion", "Clothing style guide.", False, "no whole word"),
]


@pytest.mark.parametrize("title,summary,offered,why", PROBE, ids=[r[0] for r in PROBE])
def test_the_checkers_25_rows(title, summary, offered, why):
    got = kmod.best_offers({"kiwix": [_row(title, summary)]}, PROBE_TOPICS, GOAL, SUBJECT, set())
    assert bool(got) is offered, why
    assert all(o["ticked"] is False for o in got)


def test_the_description_never_decides_and_a_tag_does():
    said = _row("Maps", "Topographic maps for hikers.", rid="d")
    title = _row("Topographic Maps", rid="t")
    half = _row("World Maps", rid="h")
    tagged = _row("Gardening library", tags=["permaculture"], rid="pc")
    off = _row("Permaculture", tags=["fandom"], rid="o")                             # an off-kind tag drops it
    got = {o["id"] for o in kmod.best_offers({"kiwix": [said, title, half, tagged, off]},
                                             ["topographic maps", "permaculture"], "a bot")}
    assert got == {"t", "pc"}


# -- near words: only for a prep subject, by equality ---------------------------------------------------------------------
NOT_PREP = ["a meal prep bot for my weekly cooking", "an SAT test prep bot", "a Survivor TV show fan bot",
            "a prepaid card tracker bot", "a disaster movie bot", "a survival horror game guide bot"]


@pytest.mark.parametrize("goal", NOT_PREP)
def test_a_non_prep_bot_gets_no_near_words_and_no_prep_library(goal):
    subject = store_mod.find.build_subject([], goal)
    assert kmod.near_words(subject) == [] and not kmod.prep_subject(subject)
    rows = [_row(t, s, g, rid=n, size=z) for n, t, s, g, z in FITS]
    topics = [" ".join(subject)] if subject else ["things"]
    assert kmod.best_offers({"kiwix": rows}, topics, goal, subject, set()) == []


@pytest.mark.parametrize("goal", ["an emergency prep bot", "my family's emergency preparedness bot", "a prepper bot"])
def test_a_prep_bot_turns_near_words_on(goal):
    subject = store_mod.find.build_subject([], goal)
    assert kmod.prep_subject(subject), subject
    assert {"survival", "first aid", "medicine", "water purification", "off grid"} <= set(kmod.near_words(subject))


def test_the_tables_are_data():
    cfg = kmod.find.sources()["near_words"]
    assert {"emergency prep", "prepper", "survival", "shtf", "bug out", "off grid living"} <= set(cfg["subjects"])
    assert {"tv", "game", "novel", "school", "broadway"} <= set(cfg["off_kind"])
    assert "owner may add" in cfg["about"]


# -- rule 1: no spelling fix ----------------------------------------------------------------------------------------------
#: The checker's rewrites (kiwix5.py, kiwix5b.py): each topic must reach the catalog and the card exactly as typed.
AS_TYPED = [("a hiking bot", "biking trails"), ("a cooking bot", "booking a table"), ("a baking bot", "making bread"),
            ("a boating bot", "coating hulls"), ("a camping bot", "damping noise"), ("a garden bot", "harden soil"),
            ("a chess bot", "chest exercises"), ("a fighting bot", "lighting"), ("a toffee bot", "coffee"),
            (GOAL, "surival skills")]


def test_no_spelling_fix_exists():
    assert not hasattr(kmod, "spelled")


# -- every topic is asked, up to 12, within the round's time --------------------------------------------------------------
def test_more_than_six_topics_are_all_asked_in_order_up_to_twelve(world):
    topics = TOPICS + ["canning", "beekeeping"]
    world.fetcher.find(BID, topics)
    asked = [_q(u) for u, _t in world.ports.calls]
    assert asked == topics[:12] and len(asked) == 12
    assert kmod.find.sources()["catalogs"]["kiwix"]["per_plan"] == 12


def test_the_time_budget_stops_cleanly_and_no_ask_runs_past_it(world, monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(kmod, "time", SimpleNamespace(monotonic=lambda: clock.now, time=time.time, sleep=time.sleep))
    budget = kmod.find.sources()["budget"]["catalogs_s_per_plan"]
    world.ports.clock, world.ports.step = clock, 10.0
    world.fetcher.find(BID, list(TOPICS))
    asked = [_q(u) for u, _t in world.ports.calls]
    assert 0 < len(asked) < 12 and asked == TOPICS[:len(asked)]                       # most important first, then stops
    assert all(t <= 8 for _u, t in world.ports.calls)
    b = world.store.read(BID)
    assert b["knowledge_finds"]["kiwix"] and not b.get("knowledge_down")             # what came is kept; not "down"
    assert clock.now - 1000.0 <= budget


def test_an_ask_cut_short_by_the_budget_waits_only_the_time_left_and_is_not_a_place_down(world, monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(kmod, "time", SimpleNamespace(monotonic=lambda: clock.now, time=time.time, sleep=time.sleep))
    budget = kmod.find.sources()["budget"]["catalogs_s_per_plan"]
    full = int(budget // 8)                                                          # asks that get their whole 8 seconds
    assert budget - full * 8 >= 1
    world.ports.clock, world.ports.step, world.ports.slow_after = clock, 8.0, full
    world.fetcher.find(BID, list(TOPICS))
    waits = [t for _u, t in world.ports.calls]
    assert waits == [8.0] * full + [budget - full * 8]                                # the last had only what was left
    assert clock.now <= budget and not world.store.read(BID).get("knowledge_down")


# -- rule 6: every library offer starts unticked, on every card -----------------------------------------------------------
def test_offers_stay_offers_nothing_big_is_fetched_and_every_library_starts_unticked(world):
    world.fetcher.find(BID, list(TOPICS))
    assert {u.split("/")[2] for u, _t in world.ports.calls} == {"opds.library.kiwix.org"}   # no .meta4, no file
    b = world.store.read(BID)
    kp = kmod.plan_of(list(TOPICS), finds=b["knowledge_finds"], context=GOAL, goal=GOAL, subject=SUBJECT, other=set())
    assert {o["id"]: o["ticked"] for o in kp["offers"]} == {i: False for i in FIT_IDS}
    lines = {o["id"]: o["line"] for o in kp["offers"]}
    assert lines["zimgit-post-disaster_en"].startswith("Download Post Disaster Resources (3.2 GB) from Kiwix")
    assert lines["zimgit-first-aid_en"].startswith("Download First Aid Manuals (90 MB) from Kiwix")
    assert all(x.endswith("Tick it if you want it.") and "Over 2 GB" not in x for x in lines.values())
    card = store_mod.card(GOAL, [{"n": 0, "name": "Prep", "does": "", "pasted": [], "plan": {
        "reuse": None, "candidates": [], "not_used": [], "code": [], "look": []}}], [], {"where": "local"}, knowledge=kp)
    assert {o["ticked"] for o in card["knowledge_offers"]} == {False}               # what the window's ticks read
    ticks = termchat.card_ticks({"card": {"covers": {"build": BID, "plan_sha": "x", "card": card}}})
    downloads = [i for i in ticks["items"] if str(i["value"]).startswith("knowledge:")]
    assert len(downloads) == 5 and not any(i["ticked"] for i in downloads)            # the terminal's card
    assert all(i["label"].endswith("Tick it if you want it.") for i in downloads)


def test_other_places_keep_the_over_two_gb_rule():
    row = kmod.find.sources()["catalogs"]["datagov"]
    small = kmod._offer("datagov", row, {"id": "a", "title": "Rain table", "file": "https://data.usda.gov/a.csv",
                                         "bytes": 5_000_000})
    big = kmod._offer("datagov", row, {"id": "b", "title": "Rain table", "file": "https://data.usda.gov/b.csv",
                                       "bytes": 3_000_000_000})
    assert small["ticked"] is True and big["ticked"] is False
    assert big["line"].endswith("Over 2 GB, so it starts unticked.") and "Tick it" not in small["line"]


# -- chat and Builder builds read only her own subjects -------------------------------------------------------------------
def _core(tmp_path, state):
    ports = FakePorts(tmp_path, web={"https://opds.library.kiwix.org/*": (200, OPDS.decode())})
    ports.allowed_hosts |= {"opds.library.kiwix.org"}
    w = World(tmp_path, state, ports)
    w.host._launch = lambda do, build_id: None
    return w


def _chat_build(w, read_subjects=None, subject=("first aid",)):
    b = w.host.draft("A first aid helper", [{"name": "First aid guide", "does": "answers first aid questions",
                                             "sample_ask": "", "subject": list(subject)}])
    extra = {"read_subjects": list(read_subjects)} if read_subjects is not None else {}
    w.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "c"}, planning=True, **extra))
    return b["id"]


def test_a_chat_build_with_her_subjects_is_offered_the_fitting_libraries(tmp_path, state):
    w = _core(tmp_path, state)
    bid = _chat_build(w, ["first aid"])
    w.host.agent_knowledge_find(bid, {"topics": ["artificial intelligence"]})     # what a process sends is not used
    b = w.host.store.read(bid)
    assert b["searches_by_place"]["kiwix"] == ["first aid"]
    w.host.agent_plan(bid, {"jobs": [{"name": "First aid guide", "does": "answers first aid questions", "plan": {}}],
                            "knowledge": {"topics": ["artificial intelligence"]}})
    kp = w.host.view(bid)["knowledge_plan"]
    assert kp["topics"] == ["first aid"]
    assert _offers(kp) == {"zimgit-first-aid_en"} and kp["offers"][0]["ticked"] is False


def test_a_chat_build_with_no_subjects_is_never_offered_a_library(tmp_path, state):
    w = _core(tmp_path, state)
    bid = _chat_build(w, None, subject=("emergency prep",))
    assert w.host.agent_knowledge_find(bid, {"topics": ["survival", "first aid"]}) == {"ok": True, "found": {}}
    w.host.agent_plan(bid, {"jobs": [{"name": "First aid guide", "does": "answers first aid questions", "plan": {}}],
                            "knowledge": {"topics": ["survival", "first aid"]}})
    v = w.host.view(bid)
    assert v["knowledge_plan"]["topics"] == [] and not v["knowledge_plan"].get("offers")
    assert not w.host.store.read(bid).get("searches_by_place", {}).get("kiwix")


def test_setup_build_through_the_core_asks_as_typed_then_offers_unticked(tmp_path, state):
    """Setup's first build (no ``chat``, no ``asked_as``): every topic goes as typed; the five fit, all unticked."""
    w = _core(tmp_path, state)
    b = w.host.draft(GOAL, [{"name": "Emergency prep guide", "does": "answers prep questions", "sample_ask": "",
                             "subject": SUBJECT}])
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    w.host.agent_knowledge_find(b["id"], {"topics": list(TOPICS)})
    assert w.host.store.read(b["id"])["searches_by_place"]["kiwix"] == TOPICS          # 12, in order, as typed
    w.host.agent_plan(b["id"], {"jobs": [{"name": "Emergency prep guide", "does": "answers prep questions", "plan": {}}],
                                "knowledge": {"topics": list(TOPICS)}})
    kp = w.host.view(b["id"])["knowledge_plan"]
    assert kp["topics"] == TOPICS
    assert _offers(kp) == FIT_IDS and all(o["ticked"] is False for o in kp["offers"])


def test_every_rewrite_the_checker_found_now_goes_as_typed(tmp_path, state):
    w = _core(tmp_path, state)
    for goal, topic in AS_TYPED:
        b = w.host.draft(goal, [{"name": "Helper", "does": "helps", "sample_ask": ""}])
        w.host.store.change(b["id"], lambda x: x.update(planning=True))
        w.host.agent_knowledge_find(b["id"], {"topics": [topic]})
        assert w.host.store.read(b["id"])["searches_by_place"]["kiwix"] == [topic], goal
        w.host.agent_plan(b["id"], {"jobs": [{"name": "Helper", "does": "helps", "plan": {}}],
                                    "knowledge": {"topics": [topic]}})
        assert w.host.view(b["id"])["knowledge_plan"]["topics"] == [topic], goal


# -- round 3: the real catalog (answers saved 11-16, `tests/fixtures/sources/kiwix_catalog_2026-11-16/`) -------------------
# Word search there is weak ("first aid" finds 0, "survival" 3), but the catalog TAGS the right libraries: a prep bot asks
# for the tags in ``near_words.tags`` first, and a library so tagged fits by its tag alone, unless it is a video channel,
# a TED set or off-kind.
REAL = Path(__file__).parent / "fixtures" / "sources" / "kiwix_catalog_2026-11-16"
EMPTY = (REAL / "q_first_aid.xml").read_bytes()
BY_WORD = {"survival": "q_survival.xml", "medicine": "q_medicine.xml", "disaster": "q_disaster.xml", "water": "q_water.xml"}


def _real(url):
    """The saved answer for *url*: a tag ask gets that tag's file, a word ask its word's file, any other ask none."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    if "tag" in query:
        return (REAL / f"tag_{query['tag'][0]}.xml").read_bytes()
    name = BY_WORD.get(query.get("q", [""])[0])
    return (REAL / name).read_bytes() if name else EMPTY


class RealPorts(Ports):
    def http_send(self, method, url, *, subject, headers=None, body=None, max_bytes=2_000_000, timeout=60.0, phase="build"):
        self.calls.append((url, timeout))
        if url.split("/")[2] != "opds.library.kiwix.org":
            raise Refused("closed")
        return 200, {}, _real(url)


def _every_real_row():
    meta = kmod.find.sources()["catalogs"]["kiwix"]["meta_host"]
    rows = {}
    for f in sorted(REAL.glob("*.xml")):
        for r in kmod.readers.kiwix_found(f.read_bytes(), meta):
            rows.setdefault(r["id"], r)
    return rows


#: What the reader and :func:`knowledge.off_kind` make of the 36 entries the two tag asks return (and the word asks'
#: others). The reader leaves out the TED sets (category ted) and the "mini" issues, and keeps one row per library
#: (its smallest full issue); off_kind drops the video channels (author "Youtube Channel ...", tag "youtube").
REAL_DROPPED = {"urban-prepper_en_all", "canadian-prepper_en_winterprepping", "canadian-prepper_en_preppingfood",
                "canadian-prepper_en_bugoutconcepts", "canadian-prepper_en_bugoutroll", "s2underground_en_all",
                "lrnselfreliance_en_all", "quickguidesformedicine_en_all"}
REAL_NEVER_READ = {"ted_mul_medicine", "ted_mul_medical-imaging", "ted_mul_medical-research", "ted_mul_natural-disaster",
                   "ted_mul_water"}
#: The lead's decision (11-16): every fitting tagged library, the well-known ones first (``near_words.first``, in its
#: order), then the other preppers-tagged, then the other medical-tagged, each smallest first, at most ``prep_cap`` (24).
REAL_FIRST = ["zimgit-post-disaster_en", "zimgit-medicine_en", "zimgit-water_en", "ready.gov_en_all",
              "zimgit-food-preparation_en", "usda-2015_en", "wikipedia_en_medicine", "mdwiki_en_all",
              "irp.fas.org_en_military-medicine", "survivorlibrary.com_en_all"]
REAL_PREPPERS_REST = ["wikiciv_en_all", "incognitocat.me_en_all", "restarters_en_all", "anonymousplanet.org_en_all",
                      "zimgit-knots_en", "rabbitwaves.ca_en_all", "privacydefence.org_en_opsecbible", "100r.co_en_all",
                      "cd3wdproject.org_en_all", "trueprepper.com_en_all"]
REAL_MEDICAL_REST = ["nhs.uk_en_medicines", "medicalsciences.stackexchange.com_en_all", "librepathology_en_all"]
REAL_OFFERS = REAL_FIRST + REAL_PREPPERS_REST + REAL_MEDICAL_REST       # 23: 17 preppers + 6 medical not counted already


def test_the_real_entries_kept_and_dropped():
    rows = _every_real_row()
    dropped = {i for i, r in rows.items() if kmod.off_kind(r)}
    assert dropped == REAL_DROPPED
    assert not REAL_NEVER_READ & set(rows)
    assert rows["wikipedia_en_medicine"]["bytes"] < 1_100_000_000                       # the nopic issue, not maxi or mini
    assert rows["wikipedia_en_medicine"]["editions"] == 2 and rows["mdwiki_en_all"]["editions"] == 2


def _prep_world(tmp_path):
    store = Builds(tmp_path)
    store.write({"id": BID, "goal": GOAL, "planning": True, "jobs": [],
                 "jobs_in": [{"name": "Emergency prep guide", "does": "answers prep questions", "subject": SUBJECT}]})
    ports = RealPorts()
    host = SimpleNamespace(store=store, ports=ports, state=tmp_path, registry=None, _stopping=False)
    return SimpleNamespace(store=store, ports=ports, fetcher=kmod.Fetcher(host))


def test_a_prep_bot_asks_by_tag_first_and_is_offered_every_kept_library_well_known_first(tmp_path):
    w = _prep_world(tmp_path)
    b = w.store.read(BID)
    tags, cap = kmod.offer_rules(b, store_mod.build_subject(b)[0])
    assert tags == ["preppers", "medical"] and cap == 24
    w.fetcher.find(BID, list(TOPICS), tags)
    urls = [u for u, _t in w.ports.calls]
    assert urls[:2] == ["https://opds.library.kiwix.org/catalog/v2/entries?lang=eng&tag=preppers&count=40",
                        "https://opds.library.kiwix.org/catalog/v2/entries?lang=eng&tag=medical&count=40"]
    words = [_q(u) for u in urls[2:]]
    assert [x for x in words if x in TOPICS] == TOPICS and "tag=" not in " ".join(urls[2:])   # then every topic
    b = w.store.read(BID)
    assert b["tag_asks"] == {"kiwix": ["preppers", "medical"]}
    kp = kmod.plan_of(list(TOPICS), finds=b["knowledge_finds"], context=GOAL, goal=GOAL, subject=SUBJECT, other=set(),
                      tags=tags, cap=cap)
    assert [o["id"] for o in kp["offers"]] == REAL_OFFERS
    tagged = {i for i, r in _every_real_row().items() if {"preppers", "medical"} & set(r.get("tags") or [])}
    assert set(REAL_OFFERS) == tagged - REAL_DROPPED                                 # every kept tagged entry
    lines = {o["id"]: o["line"] for o in kp["offers"]}
    assert lines["survivorlibrary.com_en_all"].startswith("Download Survivor Library (220.3 GB) from Kiwix")
    assert lines["wikipedia_en_medicine"].startswith("Download WikiMed Medical Encyclopedia (1.0 GB)")    # smallest issue
    assert lines["mdwiki_en_all"].startswith("Download MDWiki Medical Encyclopedia (2.3 GB)")
    assert all(o["ticked"] is False and o["line"].endswith("Tick it if you want it.") for o in kp["offers"])
    assert not {o["id"] for o in kp["offers"]} & (REAL_DROPPED | REAL_NEVER_READ)
    assert {u.split("/")[2] for u in urls} == {"opds.library.kiwix.org"}             # nothing downloaded before her Yes


def test_a_word_find_comes_after_the_tagged_ones_and_counts_toward_the_cap():
    rows = list(_every_real_row().values())
    tags = ["preppers", "medical"]
    every = kmod.best_offers({"kiwix": rows}, TOPICS, GOAL, SUBJECT, set(), tags, cap=24)
    # The 23 tagged, then "Medicine LibreTexts", found by a word (the near word "medicine" in its title): 24, the cap.
    assert [o["id"] for o in every] == REAL_OFFERS + ["libretexts.org_en_med"]
    assert kmod.best_offers({"kiwix": rows}, TOPICS, GOAL, SUBJECT, set(), tags, cap=10) and         [o["id"] for o in kmod.best_offers({"kiwix": rows}, TOPICS, GOAL, SUBJECT, set(), tags, cap=10)] == REAL_FIRST
    lines = {o["id"]: o["line"] for o in every}
    assert "Kiwix also has 1 larger edition." in lines["wikipedia_en_medicine"]
    assert sum(1 for o in every if o["title"].startswith("WikiMed")) == 1               # one row per library (the reader)
    assert not any(o["ticked"] for o in every)
    kp = {"topics": list(TOPICS), "hosts": [], "fetch": [], "offered": [], "offers": every}
    card = store_mod.card(GOAL, [{"n": 0, "name": "Prep", "does": "", "pasted": [], "plan": {
        "reuse": None, "candidates": [], "not_used": [], "code": [], "look": []}}], [], {"where": "local"}, knowledge=kp)
    assert len(card["knowledge_offers"]) == 24                                        # the card keeps all 24
    ticks = termchat.card_ticks({"card": {"covers": {"build": BID, "plan_sha": "x", "card": card}}})
    rows = [i for i in ticks["items"] if str(i["value"]).startswith("knowledge:")]
    assert len(rows) == 24 and not any(i["ticked"] for i in rows)                      # the terminal draws all 24


def test_the_first_shown_list_is_data_and_only_for_a_prep_subject():
    cfg = kmod.find.sources()["near_words"]
    assert cfg["prep_cap"] == 24 and cfg["first"][0] == "Post Disaster Resource Library" and "owner may edit" in cfg["first_about"]
    rows = list(_every_real_row().values())
    chat = kmod.best_offers({"kiwix": rows}, ["first aid"], "a first aid helper", ["first aid"], set(), ["medical", "preppers"])
    assert len(chat) == 5 and chat[0]["id"] == "nhs.uk_en_medicines"                 # chat: no first list, usual cap, smallest


@pytest.mark.parametrize("goal", ["a meal prep bot for my weekly cooking", "a chess bot", "a recipe bot for my family"])
def test_a_non_prep_bot_never_asks_by_tag(tmp_path, state, goal):
    ports = FakePorts(tmp_path)
    asked = []
    ports.web = {"https://opds.library.kiwix.org/*": lambda url: (asked.append(url) or 200, _real(url).decode())}
    ports.allowed_hosts |= {"opds.library.kiwix.org"}
    w = World(tmp_path, state, ports)
    w.host._launch = lambda do, build_id: None
    b = w.host.draft(goal, [{"name": "Helper", "does": "helps", "sample_ask": ""}])
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    w.host.agent_knowledge_find(b["id"], {"topics": ["recipes", "survival"]})
    assert asked and not any("tag=" in u for u in asked)
    assert not w.host.store.read(b["id"]).get("tag_asks")


def test_a_chat_build_asking_for_first_aid_asks_the_medical_and_preppers_tags(tmp_path, state):
    ports = FakePorts(tmp_path)
    asked = []
    ports.web = {"https://opds.library.kiwix.org/*": lambda url: (asked.append(url) or 200, _real(url).decode())}
    ports.allowed_hosts |= {"opds.library.kiwix.org"}
    w = World(tmp_path, state, ports)
    w.host._launch = lambda do, build_id: None
    bid = _chat_build(w, ["first aid"])
    w.host.agent_knowledge_find(bid, {"topics": ["anything"]})
    assert w.host.store.read(bid)["tag_asks"] == {"kiwix": ["medical", "preppers"]}
    assert [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query).get("tag", [""])[0] for u in asked[:2]] == \
        ["medical", "preppers"]
    w.host.agent_plan(bid, {"jobs": [{"name": "First aid guide", "does": "answers first aid questions", "plan": {}}],
                            "knowledge": {"topics": ["anything"]}})
    kp = w.host.view(bid)["knowledge_plan"]
    assert kp["offers"] and len(kp["offers"]) <= 5                                   # the usual cap: not a prep subject
    assert all(o["ticked"] is False for o in kp["offers"])
    assert {o["id"] for o in kp["offers"]} <= {i for i, r in _every_real_row().items()
                                               if {"medical", "preppers"} & set(r.get("tags") or [])}
    assert not {o["id"] for o in kp["offers"]} & REAL_DROPPED
    assert {u.split("/")[2] for u in asked} == {"opds.library.kiwix.org"}             # nothing downloaded


def test_only_an_exact_subject_uses_the_subject_tags():
    chat = {"chat": {"c": 1}}
    assert kmod.offer_rules({**chat, "read_subjects": ["first aid"]}, []) == (["medical", "preppers"], None)
    assert kmod.offer_rules({**chat, "read_subjects": ["Canning"]}, []) == (["preppers"], None)
    assert kmod.offer_rules({**chat, "read_subjects": ["first aid kits"]}, []) == ([], None)
    assert kmod.offer_rules({**chat, "read_subjects": ["horror survival"]}, []) == ([], None)
    assert kmod.offer_rules({**chat}, ["emergency prep"]) == ([], None)               # chat: no prep tags
    assert kmod.offer_rules({"goal": "x"}, ["meal prep"]) == ([], None)


# -- round 5 (the recheck of 0b004d87) ---------------------------------------------------------------------------------
def _dg_offer(size):
    row = kmod.find.sources()["catalogs"]["datagov"]
    return kmod._offer("datagov", row, {"id": f"d{size}", "title": "Rain table", "file": "https://data.usda.gov/a.csv",
                                        "bytes": size})


def test_the_build_page_says_over_2_gb_only_when_that_is_why_it_is_unticked():
    small_lib = kmod._offer("kiwix", kmod.find.sources()["catalogs"]["kiwix"], _row("Small Prep Library", size=50_000_000))
    big_lib = kmod._offer("kiwix", kmod.find.sources()["catalogs"]["kiwix"], _row("Big Library", rid="b", size=3 * GB))
    kp = {"fetch": [], "offers": [small_lib, big_lib, _dg_offer(5_000_000), _dg_offer(3 * GB)]}
    status = [r["status"] for r in kmod.rows(kp) if r["kind"] == "download"]
    # A library is unticked because every library is, never because of its size; a big dataset because of its size.
    assert status == ["not ticked", "not ticked", "ticked, downloads after your Yes", "not ticked, over 2 GB"]


#: (goal she typed, the model's subject terms or None): the prep rules are ON for each (her goal says it).
PREP_ON = [("an emergency prep bot", ["disaster readiness", "survival skills", "first aid"]),
           ("an emergency prep bot", ["preparedness", "survival skills", "disaster readiness"]),
           ("an emergency prep bot", ["emergency management", "preparedness", "self-reliance"]),
           ("an emergency prep bot", None), ("Emergency Prep", None), ("emergency preparedness", None),
           ("a bot for emergency prep", None), ("family emergency prep", None), ("emergency-prep", None),
           ("an off-grid living bot", None), ("a doomsday prep bot", None), ("a hurricane prep bot", None),
           ("a bug-out bag bot", None), ("a homestead bot", None)]
PREP_OFF = ["a meal prep bot", "an SAT test prep bot", "a Survivor TV show fan bot", "a prepaid card tracker bot",
            "a disaster movie bot", "a survival horror game guide bot", "survival analysis study bot", "a chess bot",
            "a recipe bot"]


def _setup_build(goal, terms=None):
    jobs = [{"name": "Helper", "does": "helps", **({"subject": terms} if terms else {})}]
    return {"goal": goal, "jobs_in": jobs}


@pytest.mark.parametrize("goal,terms", PREP_ON)
def test_her_own_goal_turns_the_prep_rules_on_whatever_the_model_said(goal, terms):
    b = _setup_build(goal, terms)
    subject = store_mod.build_subject(b)[0]
    assert kmod.prep_on(b, subject), (goal, subject)
    assert kmod.offer_rules(b, subject) == (["preppers", "medical"], 24)
    assert "survival" in kmod.near_for(b, subject)


@pytest.mark.parametrize("goal", PREP_OFF)
def test_a_goal_that_is_not_prep_stays_off(goal):
    b = _setup_build(goal)
    subject = store_mod.build_subject(b)[0]
    assert not kmod.prep_on(b, subject), (goal, subject)
    assert kmod.offer_rules(b, subject) == ([], None) and kmod.near_for(b, subject) == []


def test_no_prep_key_is_inside_meal_test_or_sat_prep_or_prepaid():
    keys = kmod.find.sources()["near_words"]["subjects"]
    for said in ("meal prep", "test prep", "sat prep", "prepaid"):
        assert not any(f" {k} " in f" {said} " for k in keys), said
        assert not kmod.goal_says_prep(said)
    assert {"doomsday prep", "hurricane prep", "storm prep", "bug out bag", "homestead", "homesteading",
            "disaster readiness", "emergency readiness"} <= set(keys)


def test_the_goal_is_her_own_typed_text_on_the_setup_build(tmp_path, state):
    w = _core(tmp_path, state)
    b = w.host.draft("an emergency prep bot", [{"name": "Helper", "does": "helps", "sample_ask": "",
                                                "subject": ["emergency management", "preparedness", "self-reliance"]}])
    kept = w.host.store.read(b["id"])
    assert kept["goal"] == "an emergency prep bot" and kmod.prep_on(kept, store_mod.build_subject(kept)[0])


def test_a_chat_build_uses_only_her_subjects_never_near_words_or_prep_tags(tmp_path, state):
    """The checker's probe: a chat build reading "knots" inside an "emergency prep" job was offered 5 unrelated libraries."""
    w = _core(tmp_path, state)
    bid = _chat_build(w, ["knots"], subject=("emergency prep",))
    b = w.host.store.read(bid)
    assert kmod.near_for(b, ["emergency prep"]) == [] and kmod.offer_rules(b, ["emergency prep"]) == ([], None)
    w.host.agent_knowledge_find(bid, {"topics": ["x"]})
    b = w.host.store.read(bid)
    assert b["searches_by_place"]["kiwix"] == ["knots"] and not b.get("tag_asks")
    w.host.agent_plan(bid, {"jobs": [{"name": "First aid guide", "does": "answers", "plan": {}}], "knowledge": {"topics": ["x"]}})
    kp = w.host.view(bid)["knowledge_plan"]
    assert kp["topics"] == ["knots"] and not kp.get("offers")                          # no stand-in says "knots"


#: The checker's 27 new rows (kiwix6.py): (title, tags, author). With the round-5 off-kind words, these 7 are still offered
#: (unticked) to a prep bot: a title alone cannot tell them apart. Accepted as the limit of title and tag matching.
NEW27 = [("Fallout Shelter Vault Guide", ["preppers"], ""), ("Doomsday Preppers", ["preppers"], ""),
         ("The Walking Dead Wiki", ["preppers"], ""), ("Grey's Anatomy Wiki", ["medical"], ""),
         ("House M.D. Quotes", ["medical"], ""), ("Plague Inc. Strategy Guide", ["medical"], ""),
         ("Pandemic Legacy Rules", ["medical"], ""), ("Minecraft Survival Wiki", [], ""), ("DayZ Wiki", ["preppers"], ""),
         ("Rust Survival Wiki", ["survival"], ""), ("Zombie Apocalypse Film List", ["preppers"], ""),
         ("Top 100 Disaster Films", ["preppers"], ""), ("Survival of the Fittest: Evolution Quotes", [], ""),
         ("Survival Analysis in R", [], ""), ("Disaster Recovery for Linux Servers", [], ""),
         ("Medical Cannabis Dispensary Deals", ["medical"], ""), ("Medical Billing Codes ICD-10", [], ""),
         ("Wilderness Downtown Arcade", [], ""), ("Bear Grylls Quotes", ["preppers"], ""), ("Prepper Memes", ["preppers"], ""),
         ("Scrubs Episode Transcripts", ["medical"], ""), ("Survivor Library", ["preppers"], "Youtube Channel Survivor"),
         ("Lost (TV) Wiki", ["preppers"], ""), ("Homestead Act of 1862 Court Records", [], ""),
         ("Medical Marijuana Strain Reviews", ["medical"], ""), ("Survival Horror Video Gaming Wiki", ["preppers"], ""),
         ("Hunger Games Trivia", ["preppers"], "")]
STILL_OFFERED = {"Doomsday Preppers", "The Walking Dead Wiki", "Grey's Anatomy Wiki", "Pandemic Legacy Rules",
                 "Rust Survival Wiki", "Survival Analysis in R", "Disaster Recovery for Linux Servers"}


def test_the_new_off_kind_words_and_what_is_still_offered():
    got = set()
    for i, (title, tags, author) in enumerate(NEW27):
        row = {**_row(title, "A great library.", tags, rid=f"n{i}", size=50_000_000), "author": author}
        offers = kmod.best_offers({"kiwix": [row]}, PROBE_TOPICS, GOAL, SUBJECT, set(), ["preppers", "medical"], 24)
        assert all(o["ticked"] is False for o in offers)
        if offers:
            got.add(title)
    assert got == STILL_OFFERED


def test_a_tag_search_on_another_host_refuses_the_row(world, monkeypatch, caplog):
    src = kmod.find.sources()
    row = dict(src["catalogs"]["kiwix"], tag_search="https://evil.example/catalog?tag={tag}&count={n}")
    assert kmod.tag_host_ok("kiwix", src["catalogs"]["kiwix"]) is True
    with caplog.at_level("WARNING"):
        assert kmod.tag_host_ok("kiwix", row) is False
    assert "tag search is not on its own host" in caplog.text
    monkeypatch.setattr(kmod.find, "sources", lambda: dict(src, catalogs={"kiwix": row}))
    world.fetcher.find(BID, ["first aid"], ["preppers"])
    assert world.ports.calls == []                                                      # the row is not used at all
