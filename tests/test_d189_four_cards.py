"""D189: four separate Yes cards for a build: the plan, tries, made apps, store.

Each kind is its own risk, so each has its own card with no default answer, and the Core (never the page) refuses a step
of a kind until that kind's card has her live Yes for this build and this plan. A No on one leaves the others alone; a
kind with nothing in it has no card; a newer plan or her No on the plan closes all of that build's cards. Goals used: a
meal planner, a garden helper and a home inventory. Nothing here reaches the internet.
"""

from __future__ import annotations

import pytest

from puffpai_core.consent import shown
from puffpai_core.zone3.toolsmith import agent, held
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith_host import store
from toolsmith_fakes import World

JOBS = {
    "meals": {"name": "Meal planner", "does": "plans the week's dinners", "sample_ask": "What is for dinner Friday?"},
    "garden": {"name": "Garden helper", "does": "plans what to sow", "sample_ask": "What do I sow in March?"},
    "home": {"name": "Basement catalog", "does": "lists the boxes in the basement", "sample_ask": "Where are the skis?"},
}
SHOP_APP = {"package": "fitfam", "name": "FitFam", "tool": "", "picked": []}


def _cand(name: str) -> dict:
    return {"name": name, "full_name": f"example/{name}", "runtime": "node", "source": "github"}


@pytest.fixture
def w(tmp_path, state):
    world = World(tmp_path, state)
    world.ports.local_goal = lambda: {"makes": True}      # this computer can write a simple app (D154): a make card
    world.host._launch = lambda do, build_id: None        # the build "starts" without running Toolsmith's process
    yield world
    world.host.stop(timeout=10)


def _plan(w, key: str = "meals", store_item: bool = False, monkeypatch=None) -> dict:
    """A planned build of one job with two found apps, its cards raised by the Core (agent_plan)."""
    job = JOBS[key]
    b = w.host.store.create(f"a {key} bot", [job], w.host.settings())
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    plan = {"candidates": [_cand(f"{key}-one"), _cand(f"{key}-two")]}
    if store_item:
        monkeypatch.setattr(store, "_store_offer", lambda o, shop, *a, **k: dict(SHOP_APP) if o else None)
        plan["store"] = {"package": "fitfam"}
    got = w.host.agent_plan(b["id"], {"jobs": [{**job, "plan": plan}]})
    assert got["consent"]
    return w.host.view(b["id"])


def _cards(w, b) -> dict:
    return {c["part"]: c["consent_id"] for c in b["other_cards"]}


# -- the cards ----------------------------------------------------------------------------------------------------------

def test_part_cards_shape_and_never_an_empty_card():
    jobs = [{"n": 0, "name": "Garden helper", "pasted": [], "plan": {"reuse": None, "candidates": [store._candidate(_cand("sow-it"))]}}]
    local = store.part_cards(jobs, {"where": "local"})
    assert list(local) == ["tries"]                                  # nothing else in it: no make, no store card
    looks = store.part_cards(jobs, {"where": "local", "looks": True})
    assert list(looks) == ["tries", "make", "store"]               # it may add from the store while it builds
    reuse = [{"n": 0, "name": "Garden helper", "pasted": [], "plan": {"reuse": "garden", "candidates": []}}]
    assert store.part_cards(reuse, {"where": "local", "looks": True}) == {}
    shop = [{"n": 0, "name": "Meal planner", "pasted": [], "plan": {"reuse": None, "candidates": [], "store": SHOP_APP}}]
    got = store.part_cards(shop, {"where": "local"})
    assert list(got) == ["store"] and got["store"]["packages"] == ["fitfam"]
    cloud = store.part_cards(jobs, {"where": "cloud", "provider": "anthropic", "model": "m", "cost_cap_usd": 5}, "Anthropic")
    assert "Anthropic" in " ".join(cloud["make"]["lines"]) and "$5" in " ".join(cloud["make"]["lines"])
    for cards in (looks, got, cloud):
        for part, c in cards.items():
            assert c["title"] == store.PART_TITLES[part] and c["sentence"]
            yes = [ln for ln in c["lines"] if ln.startswith("If you say Yes")]
            no = [ln for ln in c["lines"] if ln.startswith("If you say No")]
            assert len(yes) == 1 and len(no) == 1                      # one sentence each, no more
            assert yes[0].count(". ") == 0 and no[0].count(". ") == 0
    assert "sow-it (https://github.com/example/sow-it)" in " ".join(local["tries"]["lines"])   # where each comes from


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_plan_raises_its_other_cards_with_it(w):
    b = _plan(w)
    cards = _cards(w, b)
    assert list(cards) == ["tries", "make", "store"]                 # a build that looks further may add store apps
    plan_rec = w.ports.consent.cards[b["consent"]["id"]]
    assert "tries_found" not in plan_rec["covers"]                   # the plan's Yes does not cover trying
    assert b["card"]["parts"] == ["tries", "make", "store"]
    lines = b["card"]["lines"]
    assert store.PLAN_YES_LINE in lines and store.PLAN_NO_LINE in lines
    assert "Trying found apps, writing apps and adding PuffPAI store apps each have their own card." in lines
    assert not any("try other apps" in ln or "put together a simple app" in ln for ln in lines)
    for part, cid in cards.items():
        rec = w.ports.consent.cards[cid]
        assert rec["scope"] == {"kind": "package", "target": store.bridge_target(b["id"])}
        assert rec["covers"]["part"] == part and rec["covers"]["of_build"] == b["id"]
        assert rec["covers"]["of_plan"] == b["plan_sha"] and rec["bound"] == {"plan_sha": b["plan_sha"]}
        assert "build" not in rec["covers"] and "plan_sha" not in rec["covers"]   # never read as a plan card
        assert not any(rec["covers"].get(k) for k in ("hosts", "install_hosts", "knowledge_hosts"))   # grants nothing
        view = shown.view(rec)
        assert view["title"] == store.PART_TITLES[part] and view["lines"][0] == rec["covers"]["card"]["sentence"]
    assert w.ports.consent.cards[cards["tries"]]["covers"].get("tries_found") is True
    assert b["parts_waiting"] == ["tries", "make", "store"] and b["start_ready"] is False


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_store_card_only_when_the_plan_has_store_items(w, monkeypatch):
    b = _plan(w, "garden", store_item=True, monkeypatch=monkeypatch)
    cards = _cards(w, b)
    assert list(cards) == ["tries", "make", "store"]
    rec = w.ports.consent.cards[cards["store"]]
    assert rec["covers"]["card"]["title"] == "Add these from the PuffPAI store?"
    assert "Garden helper: FitFam is in the PuffPAI store, with a tool for this job." in rec["covers"]["card"]["lines"]
    assert not b["card"].get("offers")                              # never a tick on the plan card any more


# -- start: every shown card answered, the plan Yes, in any order ------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_build_waits_for_every_card_and_her_last_answer_starts_it(w):
    b = _plan(w, "home")
    cid, cards = b["consent"]["id"], _cards(w, b)
    w.ports.consent.say_yes(cid, parts=False)
    got = w.host.start(b["id"], cid)
    assert not got.get("yes") and got["parts_waiting"] == ["tries", "make", "store"]
    with pytest.raises(PermissionError):
        w.host.start_now(b["id"], cid)                              # the store phase's own start waits too
    w.ports.consent.say_yes(cards["tries"], parts=False)
    assert not w.host.store.read(b["id"]).get("yes")
    w.ports.consent.say_no(cards["store"])
    assert not w.host.store.read(b["id"]).get("yes")
    w.ports.consent.say_no(cards["make"])                           # her last answer: the Core starts it
    w.host._auto_starts[b["id"]].join(10)
    after = w.host.view(b["id"])
    assert after["yes"] and after["parts_waiting"] == []
    assert [c["status"] for c in after["other_cards"]] == ["granted", "declined", "declined"]


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_card_with_no_answer_in_time_counts_as_no_and_the_build_still_starts(w):
    b = _plan(w, "garden")
    cid, cards = b["consent"]["id"], _cards(w, b)
    w.ports.consent.say_yes(cards["make"], parts=False)
    w.ports.consent.say_no(cards["store"])
    w.ports.consent.say_yes(cid, parts=False)
    w.ports.consent.say_no(cards["tries"], "expired")
    w.host._auto_starts[b["id"]].join(10)
    after = w.host.view(b["id"])
    assert after["yes"]
    j = after["jobs"][0]
    assert j["plan"]["candidates"] == [] and j["plan"]["tries_said_no"] is True
    assert {n["why"] for n in j["plan"]["not_used"] if n["ref"].startswith("github:example/garden")} == {store.TRIES_NO_WHY}


# -- the gates, in the Core ---------------------------------------------------------------------------------------------

def _started(w, tries: str, make: str, key: str = "meals") -> dict:
    b = _plan(w, key)
    cid, cards = b["consent"]["id"], _cards(w, b)
    for part, answer in (("tries", tries), ("make", make), ("store", "no")):
        (w.ports.consent.say_yes(cards[part], parts=False) if answer == "yes" else w.ports.consent.say_no(cards[part]))
    w.ports.consent.say_yes(cid, parts=False)
    w.host.start(b["id"], cid)
    got = w.host.view(b["id"])
    assert got["yes"]
    return got


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_is_refused_without_her_yes_on_the_tries_card(w):
    b = _started(w, tries="no", make="yes")
    job = b["jobs"][0]
    with pytest.raises(Refused, match="not on this job's plan"):
        w.host.trials.open(b["id"], job["id"], "github:example/meals-one")    # moved off the plan at her No
    # Even with the app put back on the plan, no try opens: the Core reads her answer, not the plan.
    w.host.store.change(b["id"], lambda x: x["jobs"][0]["plan"].update(candidates=[store._candidate(_cand("meals-one"))]))
    with pytest.raises(Refused, match="trying found apps"):
        w.host.trials.open(b["id"], job["id"], "github:example/meals-one")
    with pytest.raises(Refused, match="trying found apps"):
        w.host.agent_found(b["id"], job["id"], {"url": "https://github.com/example/meals-three", "name": "meals-three"})


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_an_unanswered_tries_card_refuses_a_try_too(w):
    b = _plan(w)
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": x["consent"]["id"]}))
    job = w.host.store.read(b["id"])["jobs"][0]
    with pytest.raises(Refused, match="did not say Yes to trying"):
        w.host.trials.open(b["id"], job["id"], "github:example/meals-one")


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_no_on_tries_leaves_making_running_and_yes_on_tries_tries(w):
    b = _started(w, tries="no", make="yes", key="garden")
    job = b["jobs"][0]
    made = w.host.agent_found(b["id"], job["id"], {"made": True, "what": "A sowing calendar for the garden"})["cand"]
    assert w.host.trials.open(b["id"], job["id"], made["ref"])["try_id"]       # her make Yes stands on its own
    info = w.host.agent_build(b["id"])
    assert info["tries_found"] is False and info["makes"] is True and info["make_said_no"] is False
    b2 = _started(w, tries="yes", make="no", key="home")
    j2 = b2["jobs"][0]
    assert w.host.trials.open(b2["id"], j2["id"], "github:example/home-one")["try_id"]
    with pytest.raises(Refused, match="writing apps"):
        w.host.agent_found(b2["id"], j2["id"], {"made": True, "what": "A box list"})
    info2 = w.host.agent_build(b2["id"])
    assert info2["tries_found"] is True and info2["makes"] is False and info2["make_said_no"] is True


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_made_app_already_on_the_job_is_still_refused_after_a_no(w):
    b = _started(w, tries="yes", make="no")
    job = b["jobs"][0]
    cand = w.host._made_cand({"what": "A dinner list"})
    w.host.store.change(b["id"], lambda x: x["jobs"][0]["run"].setdefault("found", []).append(cand))
    with pytest.raises(Refused, match="writing apps"):
        w.host.trials.open(b["id"], job["id"], cand["ref"])


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_yes_taken_back_stops_the_next_try(w):
    b = _started(w, tries="yes", make="yes")
    job = b["jobs"][0]
    assert w.host.trials.open(b["id"], job["id"], "github:example/meals-one")
    w.ports.consent_revoke(_cards(w, b)["tries"])
    with pytest.raises(Refused, match="trying found apps"):
        w.host.trials.open(b["id"], job["id"], "github:example/meals-two")


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_try_again_on_a_made_app_needs_her_live_make_yes(w, tmp_path):
    b = _started(w, tries="yes", make="yes", key="garden")
    job = b["jobs"][0]
    made = w.host.agent_found(b["id"], job["id"], {"made": True, "what": "A sowing calendar for the garden"})["cand"]
    rec = w.host.trials.get(b["id"], w.host.trials.open(b["id"], job["id"], made["ref"])["try_id"])
    rec.folder = tmp_path / "made"
    rec.folder.mkdir()
    w.host.trials.keep(rec)                                          # it ended not done: kept for Try again
    body = {"job_id": job["id"], "resume": True}
    assert w.host.agent_try_open(b["id"], body)["try_id"] == rec.id
    w.host.trials.keep(rec)
    w.ports.consent_revoke(_cards(w, b)["make"])                     # she takes the make Yes back
    with pytest.raises(Refused, match="writing apps"):
        w.host.agent_try_open(b["id"], body)
    assert rec.kept is True                                          # still kept, not handed back


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_yes_taken_back_stops_the_next_step_of_an_open_try(w):
    b = _started(w, tries="yes", make="yes")
    job = b["jobs"][0]
    tid = w.host.trials.open(b["id"], job["id"], "github:example/meals-one")["try_id"]
    w.ports.consent_revoke(_cards(w, b)["tries"])
    for step in (lambda: w.host.agent_try_download(b["id"], tid), lambda: w.host.agent_try_check(b["id"], tid),
                 lambda: w.host.agent_try_run(b["id"], tid, {"command": "node --version"}),
                 lambda: w.host.agent_try_start(b["id"], tid, {"command": "node index.js"}),
                 lambda: w.host.agent_try_write(b["id"], tid, {"path": "a.txt", "text": "x"}),
                 lambda: w.host.agent_try_add(b["id"], tid, {})):
        with pytest.raises(Refused, match="trying found apps"):
            step()
    assert w.host.agent_try_end(b["id"], tid, {})                    # ending it needs no Yes


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_skill_her_plan_kept_is_the_plans_and_any_other_write_is_a_make(w):
    b = _started(w, tries="yes", make="no")
    job = b["jobs"][0]
    url = "https://github.com/example/skills/tree/HEAD/dinner"
    w.host.store.change(b["id"], lambda x: x["use_fixed"].update(skills=[{"url": url, "name": "dinner", "job": 0}]))
    got = w.host.agent_found(b["id"], job["id"], {"made": True, "what": "dinner, a skill found for this goal", "skill_url": url})
    assert got["cand"]["plan_skill"] == url
    assert w.host.trials.open(b["id"], job["id"], got["cand"]["ref"])
    with pytest.raises(Refused, match="writing apps"):           # an address her plan did not keep is a make
        w.host.agent_found(b["id"], job["id"], {"made": True, "what": "x", "skill_url": url + "-other"})


def test_store_adds_need_the_store_cards_yes_and_only_what_it_listed(w, monkeypatch):
    b = _plan(w, "meals", store_item=True, monkeypatch=monkeypatch)
    cid, cards = b["consent"]["id"], _cards(w, b)
    job = b["jobs"][0]
    monkeypatch.setattr(w.host, "_store_rows", lambda: [{"id": "fitfam", "package": "fitfam", "name": "FitFam"},
                                                        {"id": "other", "package": "other", "name": "Other"}])
    monkeypatch.setattr(w.ports, "packages_add", lambda pkg, **k: {"consent_id": "c_pkg"}, raising=False)
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": cid}))
    with pytest.raises(Refused, match="PuffPAI store apps"):     # her card is still waiting
        w.host.agent_store_add(b["id"], job["id"], {"id": "fitfam"})
    assert w.host.store_adds(b["id"]) == []
    w.ports.consent.say_no(cards["store"])
    with pytest.raises(Refused, match="PuffPAI store apps"):
        w.host.agent_store_add(b["id"], job["id"], {"id": "fitfam"})
    assert w.host.store_adds(b["id"]) == []


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_her_store_yes_adds_what_the_card_listed_and_nothing_else(w, monkeypatch):
    b = _plan(w, "meals", store_item=True, monkeypatch=monkeypatch)
    cid, cards = b["consent"]["id"], _cards(w, b)
    job = b["jobs"][0]
    monkeypatch.setattr(w.host, "_store_rows", lambda: [{"id": "fitfam", "package": "fitfam", "name": "FitFam"},
                                                        {"id": "other", "package": "other", "name": "Other"}])
    monkeypatch.setattr(w.ports, "packages_add", lambda pkg, **k: {"consent_id": "c_pkg"}, raising=False)
    w.ports.consent.say_yes(cards["store"], parts=False)
    assert w.host.store_adds(b["id"]) == [{"package": "fitfam", "name": "FitFam", "job_name": "Meal planner"}]
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": cid}))
    assert w.host.agent_store_add(b["id"], job["id"], {"id": "fitfam"})["consent_id"] == "c_pkg"
    # This build looks further, so its store card said it may add others: her Yes covers them, each on its own card.
    assert w.host.agent_store_add(b["id"], job["id"], {"id": "other"})["consent_id"] == "c_pkg"
    # A build that does not look further: its store card names only its own apps, and that is all her Yes covers.
    w.ports.local_goal = lambda: {}
    b2 = _plan(w, "garden", store_item=True, monkeypatch=monkeypatch)
    w.ports.consent.say_yes(_cards(w, b2)["store"], parts=False)
    assert "store_more" not in w.ports.consent.cards[_cards(w, b2)["store"]]["covers"]
    w.host.store.change(b2["id"], lambda x: x.update(yes={"given": True, "consent_id": x["consent"]["id"]}))
    with pytest.raises(Refused, match="not on the store card"):
        w.host.agent_store_add(b2["id"], b2["jobs"][0]["id"], {"id": "other"})


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_library_reads_need_the_plans_own_yes(w):
    b = _plan(w)
    with pytest.raises(Refused):
        w.host.agent_knowledge(b["id"])                          # no Yes, no build: nothing is read


# -- closing: her No on the plan, a newer plan ------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_her_no_on_the_plan_closes_its_other_cards(w):
    b = _plan(w)
    cards = _cards(w, b)
    w.ports.consent.say_yes(cards["tries"], parts=False)
    w.ports.consent.say_no(b["consent"]["id"])
    states = {p: w.ports.consent_state(c)["status"] for p, c in cards.items()}
    assert states["tries"] != "granted" and states["make"] != "pending", states
    assert not w.host.store.read(b["id"]).get("yes")


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_newer_plan_retires_all_of_the_older_builds_cards(w):
    old = _plan(w, "garden")
    new = _plan(w, "home")
    assert w.host.replace(old["id"], new["id"])
    gone = w.host.view(old["id"])
    assert all(c["status"] != "pending" for c in gone["other_cards"])
    assert w.ports.consent_state(old["consent"]["id"])["status"] != "pending"
    assert all(c["status"] == "pending" for c in w.host.view(new["id"])["other_cards"])


# -- a build from before D189, and the words a job ends with ------------------------------------------------------------

def test_a_build_from_before_d189_keeps_its_one_yes(w):
    b = w.build_with_yes([_cand("old-app")])
    assert "parts" not in b and w.host.part_why_not(b, "tries") == "" and w.host.part_why_not(b, "store") == ""


def test_the_jobs_own_words_after_a_no():
    job = {"plan": {"tries_said_no": True}, "pasted": []}
    assert held.said_no_line(job, {"make_said_no": True}) == f"{held.TRIES_NO_LINE} {held.MAKE_NO_LINE}"
    assert held.said_no_line({"plan": {}}, {"make_said_no": True}) == held.MAKE_NO_LINE
    assert held.said_no_line({"plan": {}}, {}) == ""
    assert held.said_no_line({"plan": {}, "pasted": ["x"]}, {"make_said_no": True}) == ""


def test_the_builder_asks_the_core_whether_it_may_make():
    b = agent.Builder.__new__(agent.Builder)
    b.settings = {"budgets": {"tries": 1}}                     # D231: the make runs only with tries on
    b.info = {"makes": False, "tries_found": True}
    assert b.may_make() is False
    b.info = {"makes": True}
    assert b.may_make() is True


# -- the lead's decision: a store add the plan did not list (D152) needs the store card's Yes ------------------------------

def _no_store_items(w, monkeypatch):
    """A plan with no store item on a build that looks further: its store card says it may add store apps."""
    b = _plan(w, "garden")
    monkeypatch.setattr(w.host, "_store_rows", lambda: [{"id": "calendar", "package": "calendar", "name": "Calendar"}])
    monkeypatch.setattr(w.ports, "packages_add", lambda pkg, **k: {"consent_id": "c_pkg"}, raising=False)
    return b, _cards(w, b)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_store_card_shows_on_a_build_that_may_add_from_the_store(w, monkeypatch):
    b, cards = _no_store_items(w, monkeypatch)
    assert list(cards) == ["tries", "make", "store"]
    rec = w.ports.consent.cards[cards["store"]]
    assert "It may also add other PuffPAI store apps that fit these jobs." in rec["covers"]["card"]["lines"]
    assert rec["covers"]["store_more"] is True and not any(k in rec["covers"] for k in ("hosts", "install_hosts"))
    assert w.host.store_adds(b["id"]) == []                    # nothing is listed, so nothing is added before the build
    local = store.part_cards([{"n": 0, "name": "Garden helper", "pasted": [], "plan": {"reuse": None, "candidates": []}}],
                             {"where": "local"})
    assert "store" not in local                                # a plain build adds no store app: no card


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_store_add_not_on_the_plan_is_allowed_after_her_store_yes(w, monkeypatch):
    b, cards = _no_store_items(w, monkeypatch)
    w.ports.consent.say_yes(cards["store"], parts=False)
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": x["consent"]["id"]}))
    got = w.host.agent_store_add(b["id"], b["jobs"][0]["id"], {"id": "calendar"})
    assert got["consent_id"] == "c_pkg"                        # still its own install card for her


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("answer", ["declined", "expired", "pending"])
def test_a_store_add_not_on_the_plan_is_refused_after_her_no_or_no_answer(w, monkeypatch, answer):
    b, cards = _no_store_items(w, monkeypatch)
    if answer != "pending":
        w.ports.consent.say_no(cards["store"], answer)
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": x["consent"]["id"]}))
    with pytest.raises(Refused, match="PuffPAI store apps"):
        w.host.agent_store_add(b["id"], b["jobs"][0]["id"], {"id": "calendar"})


# -- the Bridge: a try's install grants need the tries card's Yes too ----------------------------------------------------

def test_the_bridge_grants_no_install_hosts_without_her_tries_yes(state):
    from z3helpers import zone
    from puffpai_core.zone3.bridge import build_target
    bid = "20261112-210000-abcdef"
    z = zone(state)
    z.bridge.open()
    card = z.consents.ask("package", build_target(bid), {"build": bid, "plan_sha": "a" * 64,
                                                        "install_hosts": ["github.com", "pypi.org"]},
                          bound={"plan_sha": "a" * 64})
    rec = z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])
    subject = f"pkg:{build_target(bid)}"
    assert z.bridge.open_build(bid, plan_consent=rec["consent_id"], installs=False) == 0
    assert z.bridge.allowed(subject, "pypi.org", phase="install").verdict != "allow"
    assert z.bridge.allowed(subject, "github.com", phase="install").verdict != "allow"
    z.bridge.end_build(bid)


def test_with_her_tries_yes_the_same_plan_yes_grants_its_install_hosts(state):
    from z3helpers import zone
    from puffpai_core.zone3.bridge import build_target
    bid = "20261112-210000-fedcba"
    z = zone(state)
    z.bridge.open()
    card = z.consents.ask("package", build_target(bid), {"build": bid, "plan_sha": "a" * 64,
                                                        "install_hosts": ["github.com", "pypi.org"]},
                          bound={"plan_sha": "a" * 64})
    rec = z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])
    assert z.bridge.open_build(bid, plan_consent=rec["consent_id"], installs=True) == 2
    assert z.bridge.allowed(f"pkg:{build_target(bid)}", "pypi.org", phase="install").verdict == "allow"
    z.bridge.end_build(bid)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("tries", ["yes", "no"])
def test_the_build_asks_the_bridge_for_install_hosts_only_with_her_tries_yes(w, tries):
    seen = []
    w.ports.bridge_build_open = lambda build_id, plan_consent, installs=True: seen.append(installs)
    w.host._launch = type(w.host)._launch.__get__(w.host)       # the real launch: it opens the build's grants
    child = type("C", (), {"wait": lambda self, timeout=None: True, "stop": lambda self: None})()
    w.host.runner = type("R", (), {"launch": lambda self, *a, **k: child})()
    _started(w, tries=tries, make="yes")
    assert seen and seen[-1] is (tries == "yes")
