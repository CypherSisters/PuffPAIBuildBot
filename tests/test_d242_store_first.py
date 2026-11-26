"""D242 (lane h-store): a plan looks in the PuffPAI store first.

The owner's test of 11-18: "when I asked for an app, it doesn;t seem to be searching the store first. it went startight to
toolsmith." Her fresh bot had no saved copy of the store's list when setup planned, and her ask "add a weather app and a
calendar app ..., plus agents ..." was one job. Here: (A) the Core brings the store's list up to date before a plan, under
Toolsmith's own search Yes, and says so when it could not; (B) one job per thing her words ask for; (C) a store item the job
names outright is offered whatever the judge says; (D) agents are offered too; (E) the card names the store items first.

No network: the store's index GET is a fake (``store_index.http_get`` patched) and every other send is the fakes'.
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from puffpai_core import wiring
from puffpai_core.packages import store_index
from puffpai_core.packages.store_apps import store_apps
from puffpai_core.packages.store_index import Store
from puffpai_core.zone3.toolsmith import find, recommend
from puffpai_core.zone3.toolsmith_host import interpret, service, settings as settings_mod, store as build_store
from test_d89_store import _row
from test_d96_store_read import IndexPorts, _yes, part_card
from test_i16_store_phase import _until
from toolsmith_fakes import World

C1 = "b" * 40
HOST = "raw.githubusercontent.com"
HER_WORDS = ("add a weather app and a calendar app for emergency preparedness tracking, plus agents that can help "
             "with emergency prep tasks")


def _tools(**tools):
    return {"tools": tools}


#: A store list like hers (no real item's id or words are needed: the Core special-cases none).
ROWS = [
    _row(C1, id="weather", kind="tool", path="weather", name="Weather",
         description="The weather where you live: right now, a forecast for up to 7 days, and severe weather alerts.",
         abilities=_tools(forecast="The forecast for the next days where you live.")),
    _row(C1, id="prep-calculator", kind="tool", path="prep-calculator", name="Prep Calculator",
         description="Works out how much water and food your household needs for an emergency, and tracks it.",
         abilities=_tools(water_needed="How much water your household needs for some days.")),
    _row(C1, id="prep-supplies", kind="app", path="prep-supplies", name="Prep Supplies",
         description="Track your emergency supplies: food, water, medicine, first aid, batteries and fuel.",
         abilities=_tools(add_supply="Add an emergency supply with its amount and date.")),
    _row(C1, id="drill-coach", kind="agent", path="drill-coach", name="Drill Coach",
         description="An agent that runs emergency drills with your household and coaches each emergency prep task.",
         abilities=_tools(start_drill="Start an emergency drill and coach each prep task, step by step.")),
    _row(C1, id="plant-keeper", kind="agent", path="plant-keeper", name="Plant Keeper",
         description="An agent that waters and tracks your house plants.",
         abilities=_tools(water_plant="Say which plant needs water today.")),
    _row(C1, id="look-dusk", kind="look", path="look-dusk", name="Dusk", description="A dark look."),
]


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)        # the switch as it ships (D231)


@pytest.fixture
def index(monkeypatch):
    """The official store's index as a fake GET: counted, and it can fail, or wait until released."""
    s = SimpleNamespace(rows=list(ROWS), calls=[], args=[], fail="", hold=None, before=[], watch=lambda: [])

    def get(url, **kw):
        s.calls.append(url)
        s.args.append(dict(kw))
        s.before.append(s.watch())                                           # what the Bridge was asked before this GET
        if s.hold is not None:
            s.hold.wait(30)
        if s.fail:
            raise store_index.Unreachable(s.fail)
        return json.dumps({"schema": store_index.INDEX_SCHEMA, "packages": s.rows}).encode()
    monkeypatch.setattr(store_index, "http_get", get)
    assert store_index.OFFICIAL_SOURCE.startswith(f"https://{HOST}/")       # the real address: only its GET is fake
    yield s
    if s.hold is not None:
        s.hold.set()


@pytest.fixture
def world(tmp_path, state, index, frozen):
    w = World(tmp_path, state, ports=IndexPorts(tmp_path))
    w.ports.packages = SimpleNamespace(store=Store(state, w.registry))
    w.ports.household_names = lambda: ["Rosa"]
    w.decided = []
    real = w.ports.bridge_decision

    def decided(subject, host, phase="build"):
        w.decided.append((subject, host))
        return real(subject, host, phase)
    w.ports.bridge_decision = decided
    index.watch = lambda: list(w.decided)
    yield w
    w.ports.release.set()
    w.host.stop(timeout=10)


def _copy(w):
    st = w.ports.packages.store
    return st.saved_index(st.sources()[0])


def _plan(w, words):
    """Her typed words on an owner page (Apps > Add, Builder, /build), planned for real by Toolsmith's own steps."""
    got = w.host.plan(words[:600], None, words=words)
    return w.host.view(got["id"])


def _text(b):
    return " ".join(((b.get("card") or {}).get("lines") or []) + [str((b.get("consent") or {}).get("said") or "")])


def _store_of(b):
    return {j["name"]: (j["plan"].get("store") or {}).get("package") for j in b["jobs"]}


# -- A: the store's list is there before the plan --------------------------------------------------------------------

def test_a_fresh_bot_reads_the_store_first_and_offers_what_it_has(world, index):
    assert _copy(world)["ok"] is False                                       # a fresh bot: no saved copy
    b = _plan(world, "add a weather app")
    assert index.calls == [store_index.OFFICIAL_SOURCE]                      # read once, before the plan
    assert set(index.before[0]) == {(service.STORE_SUBJECT, HOST)}          # the Bridge decided it first (a line in its log)
    assert _copy(world)["ok"] is True and b["store_read"] is True
    assert _store_of(b) == {"add a weather app": "store:weather"}            # one thing: one job named as before
    assert _text(b).startswith(build_store.STORE_OFFERS_LINE.format(names="Weather"))
    assert build_store.STORE_UNREAD_LINE not in _text(b)


def test_a_fresh_saved_copy_is_not_read_again(world, index):
    st = world.ports.packages.store
    st.index(st.sources()[0])                                                # the store page opened a moment ago
    assert index.calls == [store_index.OFFICIAL_SOURCE]
    _plan(world, "add a weather app")
    assert index.calls == [store_index.OFFICIAL_SOURCE]


def _age(w, seconds):
    """The saved copy as if it was fetched *seconds* ago (the store page's own memory of it forgotten)."""
    from datetime import datetime, timedelta, timezone
    from puffpai_core import jsonfile
    st = w.ports.packages.store
    path = st._cache_file(st.sources()[0]["source"])
    saved = jsonfile.read(path, {})
    when = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    jsonfile.write(path, {**saved, "fetched_at": when.replace(microsecond=0).isoformat().replace("+00:00", "Z")})
    st._mem.clear()
    return saved


def test_a_copy_under_an_hour_old_is_not_read_again_and_an_older_one_is(world, index):
    st = world.ports.packages.store
    st.index(st.sources()[0])
    _age(world, 600)                                                         # past the store page's 60 s, under an hour
    _plan(world, "add a weather app")
    assert len(index.calls) == 1                                             # one GET on every plan would be too many
    _age(world, store_index.PLAN_FRESH_S + 60)
    b = _plan(world, "add a weather app")
    assert len(index.calls) == 2 and "store_old" not in b                    # read anew: no "old list" line
    assert build_store.STORE_OLD_LINE.split(",")[0] not in _text(b)


@pytest.mark.parametrize("how", ["bridge_closed", "fails", "slow"])
def test_no_store_list_the_plan_goes_on_and_says_so_truly(world, index, monkeypatch, how):
    if how == "bridge_closed":
        world.ports.allowed_hosts.discard(HOST)                              # offline, or her search Yes off
    elif how == "fails":
        index.fail = "it could not be reached (no network, or the address is wrong)"
    else:
        monkeypatch.setattr(service, "STORE_WAIT_S", 0.2)
        index.hold = threading.Event()                                       # answers only after the plan went on
    b = _plan(world, "add a weather app")
    assert index.calls == ([] if how == "bridge_closed" else [store_index.OFFICIAL_SOURCE])
    assert b["store_read"] is False and "store" not in b["jobs"][0]["plan"]
    text = _text(b)
    assert build_store.STORE_UNREAD_LINE in text
    assert "in the PuffPAI store does" not in text


@pytest.mark.parametrize("how", ["bridge_closed", "fails"])
def test_an_old_copy_is_used_and_the_card_says_it_may_be_out_of_date(world, index, how):
    st = world.ports.packages.store
    st.index(st.sources()[0])
    _age(world, 2 * store_index.PLAN_FRESH_S)
    when = st.saved_index(st.sources()[0])["fetched_at"]
    if how == "bridge_closed":
        world.ports.allowed_hosts.discard(HOST)
    else:
        index.fail = "it answered 503"
    b = _plan(world, "add a weather app")
    assert b["store_read"] is True and b["store_old"] == when
    assert _store_of(b) == {"add a weather app": "store:weather"}            # the old list still offers what it has
    line = build_store.STORE_OLD_LINE.format(when=when)
    assert line.endswith("which may be out of date.") and line in _text(b)   # the store page's own words for an old copy
    assert build_store.STORE_UNREAD_LINE not in _text(b)


def test_the_card_never_says_nothing_in_the_store_when_it_was_not_read():
    job = {"n": 0, "name": "Garden helper", "pasted": [], "plan": {
        "reuse": None, "candidates": [], "look": [], "code": [],
        "recommend": [{"name": "seedling", "does": "plans a garden", "url": "https://github.com/ex/seedling", "found": "GitHub"}]}}
    unread = build_store.card("a garden bot", [job], [], {"where": "local"}, store_read=False)["lines"]
    assert build_store.STORE_UNREAD_LINE in unread
    assert "Garden helper: nothing on your bot does this yet. Worth a look: seedling" in " ".join(unread)
    assert "in the PuffPAI store does" not in " ".join(unread)
    read = build_store.card("a garden bot", [job], [], {"where": "local"}, store_read=True)["lines"]
    assert build_store.STORE_UNREAD_LINE not in read and "in the PuffPAI store does this yet" in " ".join(read)
    assert recommend.card_line(job["plan"]) == recommend.card_line(job["plan"], True)       # as before by default


def test_a_reading_ask_offers_no_store_app(world, index):
    # D249: the store list is brought up to date before the ask loop decides (its one fixed GET carries nothing of
    # hers); a reading card still looks for no store app
    b = _plan(world, "find more for my knowledge library about field medicine")
    assert b.get("books_only") and b["jobs"] == []


# -- B: one job per thing she asks for ---------------------------------------------------------------------------------

def test_her_compound_ask_is_three_jobs_each_offered_from_the_store(world, index):
    b = _plan(world, HER_WORDS)
    assert [(j["name"], j["does"]) for j in b["jobs"]] == [
        ("Weather app", "weather app"), ("Calendar app", "calendar app for emergency preparedness tracking"),
        ("Agents that can help with emergency prep tasks", "agents that can help with emergency prep tasks")]
    got = _store_of(b)
    assert got["Weather app"] == "store:weather"
    assert got["Calendar app"] == "calendar"                                 # the Calendar that ships with PuffPAI
    assert got["Agents that can help with emergency prep tasks"] == "store:drill-coach"
    assert _text(b).startswith(build_store.STORE_OFFERS_LINE.format(names="Weather, Calendar, Drill Coach"))


#: Each is ONE job, exactly as before D242: some piece says none of app, tool, agent or bot.
ONE_JOB = ["an app to plan meals and make a shopping list", "a notes app with tags, folders and a list view",
           "an app that shows the weather and lists my appointments", "an app to track my runs and sync them",
           "an app that can sort, filter and list my books", "a recipe app that lets me scale, convert and list ingredients",
           "a tracker for blood pressure and heart rate app", "connect my calendar app and my email app",
           "an app to track food, water and fuel", "rock and roll trivia app", "search and rescue log",
           "add a weather app", "add weather and calendar", 'an app called "Rock and Roll" and a timer app',
           "add a weather app and find articles about storms for my knowledge library",
           "add https://github.com/example/tool and a weather app", "find more for my knowledge library about field medicine"]


@pytest.mark.parametrize("words", ONE_JOB)
def test_these_stay_one_job_exactly_as_before(words, world, index):
    assert interpret.her_asks(words) == [] and world.host.her_jobs(words) == ([], [])
    if "github.com" in words:
        return                                                               # D231: her project is added, not planned
    b = world.host.store.read(_plan(world, words)["id"])
    assert len(b["jobs"]) <= 1 and len(b["jobs_in"]) == 0 and "asks_left" not in b   # base's one job named for the goal


@pytest.mark.parametrize("words,want", [
    (HER_WORDS, [("Weather app", "weather app"), ("Calendar app", "calendar app for emergency preparedness tracking"),
                 ("Agents that can help with emergency prep tasks", "agents that can help with emergency prep tasks")]),
    ("a weather app and a notes app", [("Weather app", "weather app"), ("Notes app", "notes app")]),
    ("an app for my mom and an app for my dad", [("App for my mom", "app for my mom"), ("App for my dad", "app for my dad")]),
    ("an agent that helps with taxes and a tool for receipts",           # each its own words: never "taxes for receipts"
     [("Agent that helps with taxes", "agent that helps with taxes"), ("Tool for receipts", "tool for receipts")]),
])
def test_these_split_each_from_its_own_words(words, want):
    assert [(j["name"], j["does"]) for j in interpret.her_asks(words)] == want


SEVEN = "add a weather app, a notes app, a timer app, a radio app, a recipe app, a garden app, and a budget tracker app"


def test_past_six_the_rest_is_said_on_the_card_and_in_chat_never_dropped(world, index):
    b = _plan(world, SEVEN)
    assert len(b["jobs"]) == 6 and b["asks_left"] == ["budget tracker app"]
    line = "I planned the first 6 things. Ask again for: budget tracker app."
    assert line in _text(b)
    got = _chat(world, "Weather app", {"her_device": True, "her_words": SEVEN, "notify": lambda c: None,
                                       "conversation": "seven"})
    said = str(got.get("said") or got.get("error") or "")
    b = world.host.store.all()[-1]
    assert b["asks_left"] == ["budget tracker app"] and (line in said or line in " ".join(b["card"]["lines"]))


def test_a_piece_with_a_household_name_keeps_the_ask_as_before(world):
    assert world.host.her_jobs("add a weather app and a Rosa diary app") == ([], [])
    assert len(world.host.her_jobs("add a weather app and a diary app")[0]) == 2
    assert world.host.her_jobs(SEVEN.replace("budget tracker", "Rosa tracker")) == ([], [])    # the rest is screened too
    world.ports.screen_missing = True                                        # no privacy screen: nothing of hers is kept
    assert world.host.her_jobs("add a weather app and a diary app") == ([], [])


def _chat(w, job_text, ctx):
    return wiring.chat_toolsmith(w.core, w.app, wait_s=0.2, every_s=0.01)(job_text, ctx)


def test_in_chat_her_own_words_are_split_and_another_askers_are_not(world, index):
    _chat(world, "Weather app and a calendar app", {"her_device": True, "her_words": HER_WORDS, "notify": lambda c: None})
    hers = world.host.store.all()[-1]
    assert [j["name"] for j in hers["jobs_in"]] == ["Weather app", "Calendar app",
                                                     "Agents that can help with emergency prep tasks"]
    _chat(world, "Weather app and a calendar app", {"her_device": False, "her_words": HER_WORDS, "notify": lambda c: None,
                                                    "conversation": "another"})
    other = world.host.store.all()[-1]
    assert other["id"] != hers["id"] and len(other["jobs_in"]) == 1          # who asked is unchanged: the model's one job


def test_any_askers_plan_may_refresh_an_old_copy_with_one_fixed_get_only_under_the_go_online_yes(world, index):
    """True for every asker: a plan, whoever asked for it, may refresh a missing or old copy, with one fixed GET of the
    store's own address that carries nothing of anyone's, and only while the go-online Yes lets Toolsmith's search reach
    the store's host and the Bridge is open."""
    other = {"her_device": False, "her_words": "add a weather app with my secret word zebra", "notify": lambda c: None}
    world.ports.allowed_hosts.discard(HOST)                                  # Bridge closed or no go-online Yes for it
    _chat(world, "Weather app with my secret word zebra", other)
    assert index.calls == []
    world.ports.allowed_hosts.add(HOST)
    _chat(world, "Weather app with my secret word zebra", {**other, "conversation": "another"})
    assert index.calls == [store_index.OFFICIAL_SOURCE]                      # exactly the store's own address
    assert index.args == [{}]                                                # nothing else sent with it
    _chat(world, "Weather app with my secret word zebra", {**other, "conversation": "third"})
    assert len(index.calls) == 1                                             # a fresh copy is not read again


# -- C: a store item the job names outright ----------------------------------------------------------------------------

@pytest.mark.parametrize("name,want", [("Weather", "weather"), ("Weather app", "weather"), ("weather tool", "weather"),
                                       ("Prep supplies", "prep-supplies"), ("the prep-supplies app", "prep-supplies"),
                                       ("Supplies", "prep-supplies"), ("Drill coach agent", "drill-coach"),
                                       ("Prep", None), ("Storm alerts", None), ("App", None),
                                       ("Weather agent", None), ("Drill coach app", None), ("Drill coach tool", None)])
def test_named_item(name, want):
    got = find.named_item({"name": name}, [store_index.clean_row(r) for r in ROWS])
    assert (got or {}).get("id") == want


def _shop():
    return [{**store_index.clean_row(r), "package": f"store:{r['id']}",
             "abilities": [{"tool": f"{r['id']}.{t}", "description": d} for t, d in r["abilities"]["tools"].items()]}
            for r in ROWS if r["kind"] in store_index.SUGGESTED]


@pytest.mark.parametrize("job,want", [
    ({"name": "Emergency drills agent", "does": "an agent for emergency drills and prep tasks"}, "drill-coach"),
    ({"name": "Emergency drills app", "does": "an app for emergency drills and prep tasks"}, "prep-calculator"),   # an app or a tool, never the agent
    ({"name": "Water tool", "does": "a tool for how much water and food we need in an emergency"}, "prep-calculator"),
    ({"name": "Supplies tool", "does": "a tool to track first aid, batteries and fuel"}, "prep-supplies"),  # no tool fits: an app
])
def test_the_kind_her_words_ask_for(job, want):
    got = find.store_by_words(job, _shop())
    assert got.get("package") == want
    assert all(find.kind_fits(job, r) == (r["kind"] in (find.job_kinds(job) or {r["kind"]})) for r in _shop())


def test_the_brain_fallback_keeps_to_the_kind_asked_for():
    def brain(pid):
        return lambda _text: {"ok": True, "asked": True, "package": pid, "called": [f"{pid}.x"]}
    job = {"name": "Sky watcher agent", "does": "an agent that tells me about the sky"}
    for pid, want in (("weather", {}), ("drill-coach", "drill-coach")):        # a tool picked for an agents job: none
        f = _finder(_shop())
        f.subject, f.link, f._now = [], SimpleNamespace(fits_store=brain(pid)), lambda _line: None
        got = f.store_reuse(job)
        assert (got.get("package") if want else got) == want


def test_the_core_offers_no_agent_for_an_app_job(world):
    st = world.ports.packages.store
    st.index(st.sources()[0])
    job = {"name": "Emergency drills app", "does": "an app for emergency drills", "sample_ask": "Start a drill"}
    b = world.host.store.create("emergency prep", [job], world.host.settings())
    offer = {"package": "store:drill-coach", "name": "Drill Coach", "tool": "drill-coach.start_drill", "picked": [],
             "judged": True}
    world.host.agent_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [], "store": offer}}]})
    assert "store" not in world.host.view(b["id"])["jobs"][0]["plan"]


def _finder(rows):
    f = find.Finder.__new__(find.Finder)
    f.store_rows, f.subject, f.other, f.link = rows, ["emergency"], set(), SimpleNamespace()
    f.over = lambda: False
    f.judge = lambda _job, items: {"yes": set(), "best": None}                # a judge that says no to all
    return f


def test_a_named_item_survives_a_judge_that_says_no_and_a_loose_one_does_not():
    shop = store_apps(SimpleNamespace(get=lambda _id: None))
    shop += [{**store_index.clean_row(r), "package": f"store:{r['id']}",
              "abilities": [{"tool": f"{r['id']}.{t}", "description": d} for t, d in r["abilities"]["tools"].items()]}
             for r in ROWS if r["kind"] in store_index.SUGGESTED]
    f = _finder(shop)
    named = {"name": "Weather app", "plan": {"store": f.store_reuse({"name": "Weather app", "does": "weather app"})}}
    loose = {"name": "Water stock", "plan": {"store": find.store_by_words(
        {"name": "Water stock", "does": "how much water we have for an emergency"}, shop)}}
    assert named["plan"]["store"]["named"] is True and loose["plan"]["store"]["package"]
    f.judge_offers([named, loose])
    assert named["plan"]["store"]["package"] == "weather"
    assert "store" not in loose["plan"]                                      # the judge decides every looser match


def _core_plan(w, job, sent, judged=None):
    st = w.ports.packages.store
    st.index(st.sources()[0])
    b = w.host.store.create("emergency prep", [job], w.host.settings())
    offer = {"package": "store:weather", "name": "Weather", "tool": "weather.forecast", "picked": [],
             **({"judged": judged} if judged is not None else {})}
    w.host.agent_plan(b["id"], {"jobs": [{**sent, "plan": {"candidates": [], "store": offer}}]})
    return w.host.view(b["id"])


def test_the_core_keeps_a_named_item_with_no_judge_word_and_works_named_out_itself(world):
    job = {"name": "Weather app", "does": "weather app", "sample_ask": "Is a storm coming?"}
    b = _core_plan(world, job, job)                                          # no judge word on it: named
    assert b["jobs"][0]["plan"]["store"]["package"] == "store:weather" and b["jobs"][0]["plan"]["store"]["named"]
    loose = {"name": "Storm alerts", "does": "tell me when a storm comes", "sample_ask": "Any storm?"}
    assert "store" not in _core_plan(world, loose, loose)["jobs"][0]["plan"]     # loose, no judge yes: none
    # Toolsmith's process can't make a job of the Core's "named" by renaming it
    assert "store" not in _core_plan(world, loose, {**loose, "name": "Weather"})["jobs"][0]["plan"]


# -- D: agents and tools, offered and added through the store's own path --------------------------------------------------

def test_agents_and_tools_are_offered_but_not_skills_looks_or_community(world):
    st = world.ports.packages.store
    st.index(st.sources()[0])
    kinds = {a["id"]: a["kind"] for a in store_apps(world.registry, st) if a.get("package")}
    assert kinds == {"weather": "tool", "prep-calculator": "tool", "prep-supplies": "app", "drill-coach": "agent",
                     "plant-keeper": "agent"}                                # no look; built-ins stay as before


@pytest.mark.parametrize("job,pkg", [
    ({"name": "Weather app", "does": "weather app", "sample_ask": "Is a storm coming?"}, "store:weather"),
    ({"name": "Agents that can help with emergency prep tasks", "does": "agents that can help with emergency prep tasks",
      "sample_ask": "Start a drill"}, "store:drill-coach")])
def test_a_tool_and_an_agent_are_added_only_after_her_yes_on_the_store_card(world, job, pkg):
    w = world
    st = w.ports.packages.store
    st.index(st.sources()[0])
    w.ports.release.clear()
    got = w.host.plan(job["name"], [job])
    b = w.host.view(got["id"])
    assert _store_of(b) == {job["name"]: pkg}
    assert w.ports.store_added == [] and w.host.store_adds(b["id"]) == []    # nothing before her Yes
    cid = b["consent"]["id"]
    w.ports.consent.say_no(part_card(w.host, b["id"], "store"))              # her No on the store card
    w.ports.consent.say_yes(cid)
    assert w.host.store_adds(b["id"]) == [] and w.ports.store_added == []
    got = w.host.plan(job["name"], [job])                                    # again, and this time her Yes
    b = w.host.view(got["id"])
    _yes(w, b)
    assert _until(lambda: w.ports.store_added == [pkg]), w.ports.store_added   # the store's own add, with its own card
