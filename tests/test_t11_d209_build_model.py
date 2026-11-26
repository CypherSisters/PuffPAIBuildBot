"""D209 (the owner's test 11: "but i put my key into the setting page"): a build keeps the model it was planned with
(``ToolsmithHost._cloud_for``, unchanged), and the Core now says which, so the pages can say it. These tests also pin the
facts the pages' words rest on: Check again never moves a build planned on this computer to a company; a build planned
with a company, after this computer is picked, asks ONE new Yes on Check again and then runs on this computer's model.
The words are checked in tests/js/logic.test.js. Fake ports, no network, no real key."""

from __future__ import annotations
import pytest

import json

from puffpai_core.zone3.toolsmith_host import sender
from test_i18e_check_again import _settings, _started, _world


def _summary(w, bid):
    return next(b for b in w.host.status()["builds"] if b["id"] == bid)


@pytest.mark.tries_on                          # D231: a cloud build exists only with tries on
def test_a_build_planned_here_says_so_and_a_company_picked_later_does_not_move_it(tmp_path, state):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("held",))
    s = _summary(w, b["id"])
    assert s["planned_with"] == {"where": "local"} and s["uses"] == {"where": "local"} and s["books_only"] is False
    # she picks a company after the plan (the setting file, as Settings' Save leaves it)
    prov = w.host.providers()["anthropic"]
    (state / "settings" / "toolsmith.json").write_text(json.dumps({
        "where": "cloud", "provider": "anthropic", "model": "claude-opus-5-5", "cost_cap_usd": 5.0,
        "consent": {"sha": sender.consent_sha(prov), "at": "2026-11-13T20:00:00+00:00", "by": "owner"}}), encoding="utf-8")
    w.ports.keys = {"toolsmith.anthropic": "sk-ant-" + "Q" * 40}
    st = w.host.status()
    assert st["where"] == "cloud"
    s = _summary(w, b["id"])
    assert s["planned_with"] == {"where": "local"} and s["uses"] == {"where": "local"}
    view = w.host.view(b["id"])
    assert view["planned_with"] == {"where": "local"} and view["uses"] == {"where": "local"}
    # Check again keeps it here: her Yes is reused (no new card) and the run is on this computer's model
    cards = len(w.ports.consent.cards)
    got = w.host.again(b["id"])
    assert len(w.ports.consent.cards) == cards and got["again"]["state"] == "started"
    assert w.host._choice_now(w.host.store.read(b["id"]), w.host.settings()) == {"where": "local"}
    assert w.host.view(b["id"])["uses"] == {"where": "local"}


@pytest.mark.tries_on                          # D231: a cloud build exists only with tries on
def test_a_build_planned_with_a_company_says_its_cap_then_this_computer_after_she_picks_it(tmp_path, state):
    w = _world(tmp_path, state, cloud=True)
    b, cid = _started(w, ("held",))
    s = _summary(w, b["id"])
    assert s["planned_with"] == {"where": "cloud", "provider": "anthropic", "company": "Anthropic"}
    assert s["uses"] == {"where": "cloud", "provider": "anthropic", "company": "Anthropic", "cost_cap_usd": 5.0}
    _settings(state, where="local")
    s = _summary(w, b["id"])
    assert s["planned_with"]["where"] == "cloud" and s["uses"] == {"where": "local"}
    # Check again asks ONE new Yes whose terms are this computer; after it, nothing goes to the company
    got = w.host.again(b["id"])
    assert got["again"]["state"] == "asking" and w.runner.runs == []
    card = w.ports.consent.cards[got["again"]["consent_id"]]
    assert card["covers"]["terms"] == {"where": "local"}


def test_a_books_only_build_is_marked(tmp_path, state):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("held",))
    w.host.store.change(b["id"], lambda x: x.update(books_only=True))
    assert _summary(w, b["id"])["books_only"] is True


def test_the_contract_names_the_fields():
    from conftest import REPO
    spec = (REPO / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
    assert "planned_with (D209)" in spec and "planned_with and uses (D209)" in spec
