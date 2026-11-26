"""Lane t11-punch: her Yes on an offline plan card ("Let it go online and look again") makes a new plan for the same
goal (POST /v1/toolsmith/plan). The older card must not stay on Your turn beside it: it closes with "Replaced by a
newer plan.", and a Yes on it is refused with that line. Drafts with no card and other goals are left alone."""

import pytest

from puffpai_core.consent import ConsentError
from puffpai_core.zone3.toolsmith_host import store
from test_i2a_wizard_toolsmith import _kit, real  # noqa: F401 - the real Core fixture
from wizard_kit import TerminalRun


@pytest.mark.tries_on                          # D231: its plan card exists only because found apps would be tried
def test_a_new_plan_for_the_same_goal_retires_the_older_card(real, state):  # noqa: F811 - the fixture
    app, core, host = real
    run = TerminalRun(_kit(state, core, providers=False))
    run.step("brain", {"model": ""})
    run.step("toolsmith", {"where": "local"})
    first = core.toolsmith.interpret("daily news headlines", False)["build"]
    assert core.toolsmith.plan(first)["summary"]
    old = host.view(first)
    cid = old["consent"]["id"]
    assert cid and core.consent.get(cid)["status"] == "pending"
    draft = host.draft(old["goal"])["id"]                   # a draft with no card yet: not hers to lose
    other = host.draft("a recipe box")["id"]

    new = host.plan("  " + old["goal"].upper() + " ")["id"]  # what the window's "look again" asks: the same goal
    assert new != first

    rec = core.consent.get(cid)
    assert rec["status"] == "expired" and rec["note"] == store.REPLACED_LINE
    assert cid not in [r["consent_id"] for r in core.consent.list("pending")]          # gone from Your turn
    with pytest.raises(ConsentError) as e:                                            # a Yes there starts nothing
        core.consent.answer(cid, "yes", "tap", by="owner", card_sha=rec["card_sha"])
    assert str(e.value) == store.REPLACED_LINE
    with pytest.raises(PermissionError) as e:
        host.start(first, cid)
    assert str(e.value) == store.REPLACED_LINE
    assert host.view(first)["replaced_by"] == new
    assert "replaced_by" not in host.view(draft) and "replaced_by" not in host.view(other)
    new_cid = host.view(new)["consent"]["id"]
    if new_cid:                                                                       # the new card is hers
        assert core.consent.get(new_cid)["status"] == "pending"
