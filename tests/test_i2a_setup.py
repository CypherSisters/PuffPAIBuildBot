"""Integration lane I2a, as D172 left it: ``puffpai setup`` adds the built-in packages through the Package Manager with
no card and no question (running the installer is the owner's consent for the parts shipped inside BuildBot, X10);
Drawbridge still checks each one."""

import pytest

from puffpai_core.api import create_app
from puffpai_core.api.app import wire_core
from puffpai_core.packages.manager import INSTALLER_YES
from puffpai_core.wizard import terminal as term_mod


@pytest.fixture
def core(state):
    core = wire_core(create_app(state))
    core.packages.start_after_install = False        # nothing outlives the test; Steward starts them in a Core
    yield core
    core.steward.stop_all(remember=False)
    if core.zone3 is not None:
        core.zone3.stop()


def test_each_builtin_is_added_with_no_card_and_no_question(core):
    asked, out = [], []
    done = term_mod.builtins(core, lambda prompt: asked.append(prompt) or "y", out.append)
    assert done == list(term_mod.BUILTINS)
    assert asked == []                                                   # D172: nothing is asked
    for pid in term_mod.BUILTINS:
        row = core.registry.get(pid)
        assert row is not None and row["status"] in ("stopped", "running") and row["yes_record"] == INSTALLER_YES
        assert not [r for r in core.consent.list() if r["scope"] == {"kind": "package", "target": pid}]   # no card
    assert len([line for line in out if line.strip().startswith("Added ")]) == len(term_mod.BUILTINS)
    assert term_mod.builtins(core, lambda prompt: "y", out.append) == []   # installed ones are not added again
