"""D167: on the plan card, the websites the plan reads and the skills it found, each removable before her one Yes.

The owner: "I found these 10 skills that match your jobs, say yes to integrate these skills. Each of the items it finds can
be removed before saying yes." The card and the ticks on the real build store; a found skill added after her Yes through
the real Package Manager, read from a stand-in GitHub. Nothing about the Bridge or her Yes changes."""

from __future__ import annotations

import json

import pytest

from puffpai_core.zone3.toolsmith_host import settings as settings_mod, store as store_mod
from test_d152_composes import INSTRUCTIONS, Owner, Ports, Stand, _queries
from test_d121_find_loop import KEY, _web
from toolsmith_fakes import World
from puffpai_core.zone3.toolsmith_host import sender

TREE = "https://github.com/anthropics/skills/tree/HEAD/skills/party-planner"
RAW = "https://raw.githubusercontent.com/anthropics/skills/HEAD/skills/party-planner/SKILL.md"
CLAW = "https://clawhub.ai/someone/wedding"
# D181: skills the shortlist judge said fit the goal (an unjudged one is never offered).
LOOK = [{"name": "party planner", "source": "skill_collections", "url": TREE, "judged": True},
        {"name": "wedding", "source": "clawhub", "url": CLAW, "judged": True},
        {"name": "A list of party sites", "source": "codeberg", "url": "https://codeberg.org/x/list"}]


def _planned(w, topics=("party games",)):
    st = w.host.settings()
    b = w.host.store.create("A party", [{"name": "Party", "does": "plans the party"}, {"name": "Games", "does": "games to play"}], st)
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    b = w.host.store.set_plan(b["id"], {"jobs": [{"name": "Party", "does": "plans the party", "plan": {"candidates": [], "look": LOOK}},
                                                 {"name": "Games", "does": "games to play", "plan": {"candidates": []}}],
                                        "knowledge": {"topics": list(topics)}}, st, "")
    w.host.store.change(b["id"], lambda x: x.update(consent={"id": "c_plan"}))
    return w.host.store.read(b["id"])


@pytest.fixture
def bare(tmp_path, state):
    w = World(tmp_path, state)
    yield w
    w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: found skills are offered as ticks only with tries on (adding one is a make)
def test_the_card_lists_its_sites_and_its_skills_and_a_skill_with_no_file_by_hand(bare):
    b = _planned(bare)
    card = b["card"]
    hosts = [s["host"] for s in card["site_offers"]]
    assert "en.wikipedia.org" in hosts and all(s["line"].endswith(f"https://{s['host']}") for s in card["site_offers"])
    assert [s["url"] for s in card["skill_offers"]] == [TREE] and card["skill_offers"][0]["value"] == "skill:0"
    text = " ".join(card["lines"])
    assert "add by hand" in text and CLAW in text and "codeberg.org/x/list" in text      # nothing dropped silently
    assert TREE not in " ".join(ln for ln in card["lines"] if ln.startswith("Party: to look at"))


@pytest.mark.tries_on                          # D231: found skills are offered as ticks only with tries on (adding one is a make)
def test_her_ticks_are_fixed_at_her_yes(bare):
    b = _planned(bare)
    wiki = next(s for s in b["card"]["site_offers"] if s["host"] == "en.wikipedia.org")["value"].split(":", 1)[1]
    bare.host.store.set_use(b["id"], "c_plan", [f"siteoff:{wiki}", "skilloff:0"], pending=lambda cid: True)
    bare.host.store.fix_use(b["id"], "c_plan")
    fixed = bare.host.store.read(b["id"])["use_fixed"]
    assert fixed["sites_off"] == [wiki] and "hosts_off" not in fixed and "skills" not in fixed
    with pytest.raises(ValueError):
        bare.host.store.set_use(_planned(bare)["id"], "c_plan", ["siteoff:nowhere"], pending=lambda cid: True)


@pytest.mark.tries_on                          # D231: found skills are offered as ticks only with tries on (adding one is a make)
def test_a_kept_skill_is_fixed_with_the_address_the_card_showed(bare):
    b = _planned(bare)
    bare.host.store.set_use(b["id"], "c_plan", [], pending=lambda cid: True)
    bare.host.store.fix_use(b["id"], "c_plan")
    assert bare.host.store.read(b["id"])["use_fixed"]["skills"] == [{"url": TREE, "name": "party planner", "job": 0}]


@pytest.mark.parametrize("url,first", [(TREE, RAW), ("https://skills.sh/eachlabs/skills/wedding-invitation-generation",
                                        "https://raw.githubusercontent.com/eachlabs/skills/HEAD/skills/wedding-invitation-generation/SKILL.md")])
def test_where_a_found_skills_file_is(url, first):
    assert store_mod.skill_raws(url)[0] == first
    assert store_mod.skill_raws(CLAW) == [] and store_mod.skill_raws("https://github.com/a/b/tree/HEAD/../x") == []


@pytest.mark.tries_on                          # D231: found skills are offered as ticks only with tries on (adding one is a make)
def test_a_kept_skill_is_read_from_github_and_added_after_her_yes(tmp_path, state, drawbridge):
    """With no model at all: a local build, the skill's own file from a stand-in GitHub, the real Package Manager."""
    ports = Ports(tmp_path, brain=lambda system, user: None)
    web = _web(lambda body: pytest.fail("no company model"), [])
    found = ("---\nname: party\ndescription: x\n---\n\n" + INSTRUCTIONS).encode()
    ports.http_send_fn = lambda m, url, h, body: (200, {}, found) if url == RAW else web(m, url, h, body)
    ports.local_goal = lambda: {"talks": False, "makes": True}
    w = World(tmp_path, state, ports)
    ports.core = w.core
    owner = Owner(w.core)
    owner.start()
    try:
        b = _planned(w, topics=())
        cid = w.ports.consent.request("package", store_mod.bridge_target(b["id"]),
                                      {"build": b["id"], "plan_sha": b["plan_sha"], "tries_found": True})["consent_id"]
        w.ports.consent.say_yes(cid)

        def yes(x):
            x["consent"] = {"id": cid}
            x["yes"] = {"given": True, "consent_id": cid, "sha": x["plan_sha"], "use": {}}
            x["use_fixed"] = {"consent_id": cid, "jobs": {}, "at": settings_mod.now(),
                              "skills": [{"url": TREE, "name": "party planner", "job": 0}]}
            for j in x["jobs"]:
                j["run"]["state"] = "planned" if j["n"] == 0 else "said_no"
        w.host.store.change(b["id"], yes)
        w.host._launch("build", b["id"])
        skill = next((r for r in w.registry.list() if r["kind"] == "skill"), None)
        assert skill is not None and skill["origin"] == "made", [j["run"].get("lines") for j in w.host.view(b["id"])["jobs"]]
    finally:
        owner.done.set()
        owner.join(5)
        w.host.stop(timeout=10)
        w.core.caretaker.stop()
        w.core.steward.stop_all(remember=False)
