"""D231: find-and-try is frozen; a build recommends what it finds. D233: a build that is not about knowledge adds none.

D231 (the owner's direction 11-16: Toolsmith is the integrator; for something new it finds and RECOMMENDS): one setting,
``budgets.tries`` (0 by default), read in one place (``toolsmith.recommend.tries_on``). Off: a job nothing on her bot or in
the store answers keeps at most three finds as "worth a look" (name, one line, link, where found); nothing is downloaded,
boxed, run or made; no tries or make card; no company model and no money line; the Core refuses a try even if asked.
D233: the knowledge step runs for the setup wizard's build and when her words ask for reading; "connect my ComfyUI" in chat
and an app asked for on Apps > Add read nothing, and the card says so. Fakes only; nothing reaches the internet.
"""

from __future__ import annotations

import ast
import json
import re

import pytest

from puffpai_core.zone3.toolsmith import agent, recommend
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith_host import knowledge as knowledge_mod, settings as settings_mod, store
from test_d121_find_loop import COMPANY, _item, _world
from toolsmith_fakes import World

GARDEN = [{"name": "Garden helper", "does": "plans what to sow", "sample_ask": ""}]


@pytest.fixture
def frozen(monkeypatch):
    """The switch as it ships: off (conftest turns it on for the suite's try tests)."""
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)


def _no(*_a, **_k):
    raise AssertionError("nothing may be asked of a company model or this computer's tool model here")


def _company_world(tmp_path, state, items, cloud=True):
    """She picked Anthropic for Toolsmith, with a key (*cloud*; else this computer's model); GitHub answers *items*; this
    computer's model could drive tools."""
    w = _world(tmp_path, state, lambda body: _no(), items, cloud=cloud)
    w.ports.local_goal = lambda: {"talks": True, "makes": True}
    w.ports.local_replies = _no
    return w


def _cand(name):
    return {"name": name, "full_name": f"ex/{name}", "runtime": "node", "source": "github",
            "description": f"{name} keeps a seed list and says what to sow each week."}


# -- the switch --------------------------------------------------------------------------------------------------------
def test_the_switch_is_one_setting_and_ships_off():
    src = (settings_mod.__file__)
    tree = ast.parse(open(src, encoding="utf-8").read())
    node = next(n for n in tree.body if isinstance(n, ast.AnnAssign) and getattr(n.target, "id", "") == "DEFAULTS")
    assert ast.literal_eval(node.value)["budgets"]["tries"] == 0          # as it ships, before conftest turns it on
    for off in (None, {}, {"budgets": {}}, {"budgets": {"tries": 0}}, {"budgets": {"tries": True}}, {"budgets": {"tries": "1"}}):
        assert recommend.tries_on(off) is False
    assert recommend.tries_on({"budgets": {"tries": 1}}) is True


def test_the_setting_file_turns_it_on_and_off(state, frozen):
    assert recommend.tries_on(settings_mod.read(state)) is False
    path = settings_mod.path(state)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"budgets": {"tries": 1}}), encoding="utf-8")
    assert recommend.tries_on(settings_mod.read(state)) is True


# -- D231: an app ask, with or without a company model picked: found, recommended, nothing tried, nothing spent --------------------
@pytest.mark.parametrize("cloud", [True, False], ids=["a company picked", "no company picked"])
def test_an_app_ask_recommends_three_and_tries_nothing(tmp_path, state, frozen, cloud):
    w = _company_world(tmp_path, state, [_item(n) for n in ("seedling", "sowplan", "gardenbook", "plotter")], cloud)
    try:
        b = w.host.plan("Add an app for my garden", GARDEN)
        assert w.runner.runs == [("plan", b["id"])]
        job = b["jobs"][0]
        assert job["plan"]["candidates"] == [] and job["tries"] == []
        worth = job["plan"]["recommend"]
        assert len(worth) == 3 and all(r["url"].startswith("https://github.com/ex/") and r["found"] == "GitHub" for r in worth)
        assert all(r["name"] and r["does"] for r in worth), worth
        assert job["run"]["state"] == "nothing_found"                        # nothing to say Yes to: no card at all
        assert job["run"]["line"] == recommend.job_line(job["plan"])
        assert job["run"]["line"].startswith("No app does this yet. Worth a look: ")
        assert job["run"]["line"].endswith(recommend.NOT_RUN_LINE)
        assert "Paste a GitHub address" not in job["run"]["line"]
        assert not (b.get("consent") or {}).get("id") and not b.get("parts")
        assert b["model"]["where"] == "local" and b["uses"]["where"] == "local"     # never "Using Anthropic, up to $5"
        # D241 narrows D231: with a company picked, only the plan's search word and topic asks may reach it
        assert all(json.loads(s["body"])["system"].split("\n", 1)[0] in ("TASK=search_queries", "TASK=knowledge_topics")
                   for s in w.ports.sent if COMPANY in str(s))
        assert not w.host.trials._tries
        assert w.host.status()["tries"] is False
    finally:
        w.host.stop(timeout=10)


def test_the_plan_card_says_worth_a_look_and_no_try_no_money(tmp_path, state, frozen, monkeypatch):
    w = _company_world(tmp_path, state, [])
    w.host._launch = lambda do, build_id: None
    try:
        b = w.host.draft("a garden bot", GARDEN)                             # the wizard's build: knowledge is read
        w.host.store.change(b["id"], lambda x: x.update(planning=True))
        look = [{"name": "Sow Calendar", "source": "awesome-selfhosted", "url": "https://example.org/sow"}]
        plan = {"candidates": [_cand(n) for n in ("seedling", "sowplan", "gardenbook", "plotter")], "look": look,
                "code": [{"name": "seedlib", "ref": "github:ex/seedlib", "why": "code"}]}
        got = w.host.agent_plan(b["id"], {"jobs": [{**GARDEN[0], "plan": plan}], "knowledge": {"topics": ["sowing"]}})
        assert got["consent"] and got["parts"] == {}                         # the plan's Yes only: no tries or make card
        v = w.host.view(b["id"])
        assert v["other_cards"] == [] and v["envelope"]["install_hosts"] == [] and v["envelope"]["jobs"][0]["candidates"] == []
        lines = v["card"]["lines"]
        text = " ".join(lines + [v["card"]["sentence"]])
        assert "Garden helper: nothing on your bot or in the PuffPAI store does this yet. Worth a look: seedling: " in text
        assert recommend.CARD_LINE in lines and "Toolsmith does not download or run them." in text
        assert "using the model on this computer" in v["card"]["sentence"]
        assert not re.search(r"\b(try|tries|trying)\b", text, re.I), text   # nothing on the card says it will try
        # D243: the one next-step line says she installs it herself; nothing else on the card says install
        assert lines.count(recommend.CONNECT_NEXT) == 1
        assert "$" not in text and "Anthropic" not in text and "install" not in text.replace(
            "does not download, install", "").replace(recommend.CONNECT_NEXT, "")
        assert "Knowledge: Toolsmith reads about sowing." in lines            # her Yes names what is read (D233)
        rec = w.ports.consent.cards[got["consent"]]
        assert "reads_public" not in rec["covers"] and "tries_found" not in rec["covers"]
        assert len(v["jobs"][0]["plan"]["recommend"]) == 3 and v["jobs"][0]["plan"]["code"] == []
    finally:
        w.host.stop(timeout=10)


def test_after_her_yes_the_build_ends_with_its_recommendations(tmp_path, state, frozen):
    w = _company_world(tmp_path, state, [])
    try:
        b = w.build_with_yes([_cand("seedling"), _cand("sowplan")], GARDEN[0])
        assert b["model"]["where"] == "local"
        w.host._launch("build", b["id"])                                    # Toolsmith's real build run, in a thread
        job = w.host.view(b["id"])["jobs"][0]
        assert job["run"]["state"] == "nothing_found", job["run"]
        assert job["run"]["line"] == recommend.job_line(job["plan"])
        assert "seedling" in job["run"]["line"] and "https://github.com/ex/sowplan" in job["run"]["line"]
        assert not job["run"]["tried"] and not job["run"].get("trying")
        assert not w.host.trials._tries and not w.ports.added
        assert not any(COMPANY in str(s) for s in w.ports.sent)
    finally:
        w.host.stop(timeout=10)


@pytest.mark.tries_on
def test_the_core_refuses_a_try_and_a_make_while_frozen(tmp_path, state, monkeypatch):
    w = World(tmp_path, state)
    try:
        b = w.build_with_yes([_cand("seedling")], GARDEN[0])                 # planned with tries on (this test's mark)
        job = b["jobs"][0]
        assert job["plan"]["candidates"] and "recommend" not in job["plan"]  # the switch on: the plan as it was
        monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)
        with pytest.raises(Refused, match="does not try or write apps now"):
            w.host.trials.open(b["id"], job["id"], job["plan"]["candidates"][0]["ref"])
        with pytest.raises(Refused, match="does not try or write apps now"):
            w.host.trials._part_gate(b, {"name": "made", "made": True, "ref": "made:x"}, True)
        assert not w.host.trials._tries
    finally:
        w.host.stop(timeout=10)


def test_the_process_neither_talks_nor_makes_while_frozen():
    b = agent.Builder.__new__(agent.Builder)
    b.settings, b.info = {"budgets": {"tries": 0}}, {"makes": True}
    assert b.may_make() is False
    b.settings = {"budgets": {"tries": 1}}
    assert b.may_make() is True


def test_a_library_proof_still_names_what_was_recommended():
    plan = {"recommend": [{"name": "seedling", "does": "", "url": "https://github.com/ex/seedling", "found": "GitHub"}]}
    assert recommend.short_line(plan) == f"Worth a look: seedling (https://github.com/ex/seedling). {recommend.NOT_RUN_LINE}"
    assert recommend.job_line({"recommend": [{"name": "x", "url": "javascript:alert(1)"}]}) == ""     # never a bad address


# -- D231: the setup wizard's Toolsmith row says no money for builds while frozen ----------------------------------------
def test_the_wizard_row_says_builds_use_this_computer(state, frozen):
    from test_d200_setup_window import _plan, _real_providers
    from wizard_kit import KEY, RENDERERS, Kit, first_run
    kit = Kit(state)
    kit.toolsmith.providers = _real_providers
    run = RENDERERS[0](kit)
    row = next(r for r in _plan(run)["plan"]["rows"] if r["id"] == "toolsmith")
    assert "write a connection" in row["add"] and "for its builds" not in row["add"]
    run.step("review", {"online": "closed", "change": "toolsmith"})
    run.step("toolsmith", {"where": "cloud", "provider": "anthropic", "consent": "yes", "key": KEY, "cost_cap": ""})
    row = next(r for r in run.engine.submit("review", {}, renderer=run.name)["field"]["plan"]["rows"] if r["id"] == "toolsmith")
    assert row["said"].startswith("With Anthropic") and "for each build" not in row["said"]
    assert row["said"].endswith("Builds use this computer's model.")
    assert first_run                                                         # (imported for the steps above)


# -- D233: knowledge only when the build is about it --------------------------------------------------------------------
@pytest.mark.parametrize("b, wanted", [
    ({"goal": "an emergency prep bot", "jobs_in": []}, True),                # the setup wizard's own build
    ({"goal": "make a study timer", "jobs_in": []}, True),                   # the wizard's: its own subject, whatever words
    ({"goal": "bees", "books_only": True, "chat": {}, "jobs_in": []}, True),
    # D233 (second round): the model's job text never turns reading on; only her own words can.
    # D233 (reading form): what is kept of them is the subjects (``read_subjects``), never her message
    ({"goal": "add a map app", "asked_as": "app", "jobs_in": [{"name": "Map", "does": "find books about maps"}]}, False),
    ({"goal": "find books about maps", "chat": {"c": 1}, "jobs_in": []}, False),                 # no words of hers kept
    ({"goal": "A map app", "chat": {"c": 1}, "read_subjects": ["maps"], "jobs_in": []}, True),
    ({"goal": "A map app", "chat": {"c": 1}, "her_words": "add some books about maps", "jobs_in": []}, False),
])
def test_the_knowledge_rule_is_code(b, wanted):
    assert knowledge_mod.wanted(b) is wanted


def test_connect_my_comfyui_in_chat_reads_no_knowledge(tmp_path, state, frozen, monkeypatch):
    asked = []
    monkeypatch.setattr(agent.knowledge, "topics", lambda *a, **k: asked.append(a) or ["image generation", "stable diffusion"])
    w = _company_world(tmp_path, state, [_item("comfy-mcp")])
    try:
        b = w.host.draft("Connect my ComfyUI", [{"name": "ComfyUI", "does": "Connect my ComfyUI", "sample_ask": ""}])
        w.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "c", "adds": [], "closed": False}))
        v = w.host.plan_build(b["id"])
        assert asked == []                                                   # the brain was never asked for topics
        assert not (v.get("knowledge_plan") or {}).get("topics") and not v.get("knowledge")
        assert not v.get("knowledge_find_asked")
        # and the Core keeps none even if a process sent some (a backstop)
        b2 = w.host.draft("Connect my ComfyUI", [{"name": "ComfyUI", "does": "Connect my ComfyUI", "sample_ask": ""}])
        w.host.store.change(b2["id"], lambda x: x.update(chat={"conversation": "c"}, planning=True))
        w.host._launch = lambda do, build_id: None
        w.host.agent_plan(b2["id"], {"jobs": [{"name": "ComfyUI", "does": "Connect my ComfyUI", "plan": {"store": {"package": "x"}}}],
                                     "knowledge": {"topics": ["artificial intelligence"]}})
        v2 = w.host.view(b2["id"])
        assert v2["knowledge_plan"]["topics"] == [] and v2["envelope"].get("knowledge") is None
        assert w.host.agent_knowledge_find(b2["id"], {"topics": ["artificial intelligence"]}) == {"ok": True, "found": {}}
    finally:
        w.host.stop(timeout=10)


def test_the_card_says_no_knowledge_is_added_for_an_app_ask():
    jobs = [{"n": 0, "name": "Plants", "pasted": [], "plan": {"reuse": None, "candidates": [], "recommend": [
        {"name": "plantkeeper", "does": "", "url": "https://github.com/ex/plantkeeper", "found": "GitHub"}]}}]
    c = store.card("add an app for my plants", jobs, [], {"where": "local"}, knowledge={"topics": []}, frozen=True,
                   knowledge_off=True)
    assert knowledge_mod.KNOWLEDGE_OFF_LINE in c["lines"] and knowledge_mod.NO_TOPICS_LINE not in c["lines"]


def test_the_wizard_build_still_asks_for_topics(tmp_path, state, frozen, monkeypatch):
    asked = []
    monkeypatch.setattr(agent.knowledge, "topics", lambda *a, **k: asked.append(a) or [])
    w = _company_world(tmp_path, state, [])
    try:
        b = w.host.draft("an emergency prep bot that works offline", [{"name": "Field medicine", "does": "first aid", "sample_ask": ""}])
        w.host.plan_build(b["id"])
        assert len(asked) == 1
    finally:
        w.host.stop(timeout=10)
