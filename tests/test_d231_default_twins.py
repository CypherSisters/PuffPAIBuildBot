"""D231 (second fix round): unmarked twins of tests that need tries on, so the same promises are proven on the default path
(tries off) with no try as setup. Each names the marked test it stands beside."""

from __future__ import annotations

import json

import pytest

from puffpai_core.wizard import lines as WL
from test_d135_own_projects import _plan as d135_plan, _world as d135_world
from test_d200_setup_window import _plan as d200_plan, _real_providers
from test_i10c_name_theme import LINE, SHOP, store_world  # noqa: F401 - the fixture
from toolsmith_fakes import World, part_card
from wizard_kit import RENDERERS, Kit, TerminalRun, first_run


def test_a_toolsmith_token_opens_only_its_own_routes_on_the_default_path(tmp_path, state):
    """Twin of test_toolsmith_process::test_a_toolsmith_token_opens_only_its_own_routes_for_its_own_build."""
    w = World(tmp_path, state)
    try:
        a = w.build_with_yes([{"name": "Hello Page", "full_name": "example/hello-page"}])
        b = w.build_with_yes([{"name": "Hello Page", "full_name": "example/hello-page"}])
        tok_a = w.core.tokens.issue_toolsmith(a["id"])
        tok_b = w.core.tokens.issue_toolsmith(b["id"])
        c = w.app.test_client()
        ha, hb = {"Authorization": f"Bearer {tok_a}"}, {"Authorization": f"Bearer {tok_b}"}
        assert c.get("/v1/toolsmith/agent/build", headers=ha).json["build"]["id"] == a["id"]
        assert c.get("/v1/toolsmith/agent/build", headers=hb).json["build"]["id"] == b["id"]
        for path in ("/v1/toolsmith", "/v1/registry", "/v1/toolsmith/providers"):
            assert c.get(path, headers=ha).status_code == 403                   # no owner route
        assert c.put("/v1/toolsmith/model", headers=ha, json={"where": "local"}).status_code == 403
        assert c.get("/v1/health", headers=ha).status_code == 200
        assert c.post(f"/v1/toolsmith/agent/jobs/{a['jobs'][0]['id']}/status", headers=hb, json={}).status_code == 404
        owner = {"Authorization": "Bearer " + w.core.tokens.issue_owner_key()}
        pkg = {"Authorization": "Bearer " + w.core.tokens.issue_package_token("freshtable")}
        assert c.get("/v1/toolsmith/agent/build", headers=owner).status_code == 403
        assert c.get("/v1/toolsmith/agent/build", headers=pkg).status_code == 403
        c.set_cookie("puffpai_device", tok_a)                                    # never by cookie
        assert c.get("/v1/toolsmith/agent/build").status_code == 401
        w.core.tokens.revoke_toolsmith(a["id"])
        assert c.get("/v1/toolsmith/agent/build", headers=ha).status_code == 401
        assert not w.host.trials._tries
    finally:
        w.host.stop(timeout=10)


def test_her_private_archived_and_junk_projects_reach_nothing_on_the_default_path(tmp_path, state):
    """Twin of test_d135_own_projects::test_private_archived_and_junk_are_dropped_and_a_private_name_reaches_nothing:
    with tries off her own projects become recommendations; none dropped is recommended, and a private name is nowhere."""
    world = d135_world(tmp_path, state)
    bid, _link, plan = d135_plan(world, tmp_path)
    assert plan["candidates"] == []
    names = [r["name"] for r in plan.get("recommend") or []]
    assert "dogphone" in names                                             # D175: a phone app is not junk
    for gone in ("secretpens", "dogold", "dogcopy", "dogdocs", "dogorders"):
        assert gone not in names
    b = world.host.store.read(bid)
    assert "secretpens" not in json.dumps(b)
    assert not any(n in " ".join(b["card"]["lines"]) for n in ("secretpens", "dogold", "dogcopy", "dogdocs", "dogorders"))
    for path in (tmp_path / "cache").rglob("*"):
        if path.is_file():
            assert b"secretpens" not in path.read_bytes()


def test_the_store_card_is_unchanged_under_the_freeze(store_world):  # noqa: F811 - the fixture
    """Twin of test_i10c_name_theme::test_the_card_shows_the_store_app_unticked_in_its_own_words."""
    w = store_world
    b = w.host.store.create("meals", [SHOP], w.host.settings())
    shop = {"package": "freshtable", "name": "Fake Name", "tool": "freshtable.add_shopping", "judged": False,
            "picked": [{"ask": SHOP["sample_ask"], "tool": "freshtable.add_shopping"}]}
    w.host.agent_plan(b["id"], {"jobs": [{**SHOP, "plan": {"candidates": [], "store": shop}}]})
    b = w.host.view(b["id"])
    lines = b["card"]["lines"]
    assert "Shopping list: FreshTable from the PuffPAI store, on its own card." in lines and "add_shopping" not in " ".join(lines)
    assert not b["card"].get("offers") and not b["card"].get("tool_offers")
    shop_card = w.ports.consent.cards[part_card(w.host, b["id"], "store")]["covers"]["card"]
    assert LINE in shop_card["lines"] and "add_shopping" not in " ".join(shop_card["lines"])
    assert b["envelope"]["jobs"][0]["store"] == "freshtable"
    assert [c["part"] for c in b["other_cards"]] == ["store"]                   # no tries or make card


FROZEN_ADD = WL.PLAN_TOOLSMITH_ADD_FROZEN.format(companies="Anthropic, Google, OpenAI")


@pytest.mark.parametrize("renderer", RENDERERS, ids=lambda r: r.name)
def test_the_toolsmith_row_says_where_a_key_goes_on_the_default_path(state, renderer):
    """Twin of test_d200_setup_window::test_the_toolsmith_row_says_where_a_cloud_model_key_goes."""
    kit = Kit(state)
    kit.toolsmith.providers = _real_providers
    run = renderer(kit)
    field = d200_plan(run)
    ts = {r["id"]: r for r in field["plan"]["rows"]}["toolsmith"]
    assert ts["said"] == "On this computer" and ts["add"] == FROZEN_ADD and ts["change"] == "Add a cloud model key"
    change = next(f for f in run.engine.step("review")["fields"] if f["id"] == "change")
    opts = run.engine.resolve(run.engine.step("review"), change, {}, run.name)["options"]
    t = next(o for o in opts if o["value"] == "toolsmith")
    assert t["label"] == "How Toolsmith thinks: On this computer. " + FROZEN_ADD


def test_the_terminal_prints_the_toolsmith_row_words_on_the_default_path(state):
    """Twin of test_d200_setup_window::test_the_terminal_prints_the_toolsmith_row_words."""
    kit = Kit(state)
    kit.toolsmith.providers = _real_providers
    run = TerminalRun(kit)
    for sid, inputs in first_run()[:6]:
        run.step(sid, inputs)
    assert "How Toolsmith thinks: On this computer. " + FROZEN_ADD + "  (Add a cloud model key)" in run.all_text()
