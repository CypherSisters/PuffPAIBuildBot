"""The wizard engine's own rules: show_when, paths, examples, bundles, resume, the full run."""

import json

import pytest

from puffpai_core.wizard import StepListError, apply_bundle, example, expand_path, load_steps, visible
from puffpai_core.wizard.fields import PathError, synced_folder
from wizard_kit import CODE, KEY, Kit, TerminalRun, vault_inputs


def test_visible():
    f = {"id": "folder", "show_when": {"where": ["folder", "existing"]}}
    assert not visible(f, {"where": "here"}) and visible(f, {"where": "existing"}) and not visible(f, {})
    assert visible({"id": "x"}, {})


def test_examples_per_platform():
    f = {"examples": {"windows": "E:\\V", "linux": "/media/v", "jetson_agx_orin_64gb": "/mnt/nvme/v"}}
    assert example(f, "windows") == "E:\\V" and example(f, "linux") == "/media/v" and example(f, "mac") is None
    assert example(f, "linux", board="jetson_agx_orin_64gb") == "/mnt/nvme/v"
    assert example({"examples": "same"}, "mac") == "same"


def test_expand_path():
    env = {"USERPROFILE": "C:\\Users\\sam", "DATA": "D:\\stuff", "HOME": "/home/you"}
    assert expand_path("~\\Vault", "windows", env) == "C:\\Users\\sam\\Vault"
    assert expand_path("%userprofile%\\x", "windows", env) == "C:\\Users\\sam\\x"
    assert expand_path("${DATA}/a/../b", "windows", env) == "D:\\stuff\\b"
    assert expand_path("$HOME/v", "linux", env) == "/home/you/v"
    with pytest.raises(PathError, match="FOO"):
        expand_path("$FOO/v", "linux", env)
    with pytest.raises(PathError):
        expand_path("  ", "linux", env)
    assert synced_folder("C:\\Users\\r\\OneDrive\\Docs") == "OneDrive" and synced_folder("D:\\Data") is None


def test_onedrive_warning(state):
    kit = Kit(state, env={"USERPROFILE": "C:\\Users\\r"})
    eng = kit.engine()
    eng.submit("vault", {"where": "here", "pin": "482913", "pin_again": "482913"})
    eng.submit("vault", {"recovery_confirm": CODE})
    screen = eng.submit("places", {"data_folder": str(state / "OneDrive" / "PuffPAI")})   # D172: its own step
    assert any("inside OneDrive, which copies it to the internet" in line for line in screen["lines"])


def test_bundle_add_remove_preset(state):
    base, _, _ = load_steps(state)
    steps, preset = apply_bundle(base, {"remove": ["goal"], "preset": {"goal": "A home helper"},
                                        "add": [{"id": "ha", "title": "Connect Home Assistant", "after": "bridge",
                                                 "fields": [{"id": "url", "type": "text", "label": "Address"}]}]})
    ids = [s["id"] for s in steps]
    assert "goal" not in ids and ids[ids.index("bridge") + 1] == "ha" and preset == {"goal": "A home helper"}
    with pytest.raises(StepListError, match="can't remove the vault step"):
        apply_bundle(base, {"remove": ["vault"]})


def test_bundle_step_is_generic(state):
    base, _, _ = load_steps(state)
    steps, _ = apply_bundle(base, {"add": [{"id": "ha", "title": "Connect Home Assistant", "after": "bridge",
                                            "fields": [{"id": "url", "type": "text", "label": "Address"}]}]})
    eng = Kit(state).engine(steps=steps)
    assert eng.submit("ha", {})["field"]["label"] == "Address"
    assert eng.submit("ha", {"url": "http://homeassistant.local:8123"})["status"] == "done"


def test_resume_after_closing(state):
    kit = Kit(state)
    kit.vault._status = "locked"
    eng = kit.engine()
    eng.submit("vault", {"where": "existing"})
    again = kit.engine()                                 # a new window, a new engine: nothing lost
    screen = again.submit("vault", {})
    assert screen["field"]["id"] == "folder" and screen["answered"][0]["shown"] == "A vault I already have"


# -- D109, D111: a vault in a chosen folder, or from another folder, is hidden until v3 --
def saved_answer(kit, where):
    """A bot that picked the choice before it was hidden: the answer is on disk."""
    eng = kit.engine()
    eng._store(eng._progress(), "vault", {"where": where}, ["where"])
    return kit.engine()


@pytest.mark.parametrize("hidden", ["folder", "existing"])
def test_hidden_choice_is_not_offered_or_taken(state, hidden):
    eng = Kit(state).engine()
    sent = eng.submit("vault", {"where": hidden, "folder": "D:\\Vault"})
    assert sent["status"] == "ask" and sent["field"]["id"] == "where" and sent["error"]
    assert [o["value"] for o in sent["field"]["options"]] == ["here"]
    assert "where" not in eng.answers_of("vault")
    overview = json.dumps(eng.overview())
    assert "A drive or folder I choose" not in overview and "A vault I already have" not in overview
    fresh = Kit(state / "fresh").engine().submit("vault", {})
    # D172: one option left is no question: it is taken and shown, and the PIN comes first
    assert fresh["field"]["id"] == "pin" and fresh["answered"][0]["shown"] == "On this computer"


@pytest.mark.parametrize("status", ["open", "locked"])
def test_a_bot_with_a_vault_still_gets_back_in(state, status):
    """A second vault is refused, so hiding this from her too would loop at the PIN."""
    kit = Kit(state)
    kit.vault._status = status
    eng = kit.engine()
    assert [o["value"] for o in eng.submit("vault", {})["field"]["options"]] == ["here", "existing"]
    assert eng.submit("vault", {"where": "folder"})["field"]["id"] == "where"
    assert eng.submit("vault", {"where": "existing"})["field"]["label"] == "Which folder?"


def test_hidden_choice_is_not_in_the_terminal(state):
    run = TerminalRun(Kit(state))
    assert run.step("vault", vault_inputs())["status"] == "done"
    assert "A drive or folder I choose" not in run.all_text() and "A vault I already have" not in run.all_text()


def test_saved_folder_answer_keeps_working(state):
    kit = Kit(state)
    eng = saved_answer(kit, "folder")
    screen = eng.submit("vault", {})
    assert screen["field"]["id"] == "folder" and screen["answered"][0]["shown"] == "A drive or folder I choose"
    eng.submit("vault", {"folder": str(state / "kept"), "pin": "482913", "pin_again": "482913"})
    assert kit.vault.created == {"where": "folder", "folder": str(state / "kept")}


def test_saved_existing_answer_keeps_working(state):
    kit = Kit(state)
    eng = saved_answer(kit, "existing")
    screen = eng.submit("vault", {})
    assert screen["field"]["id"] == "folder" and screen["answered"][0]["shown"] == "A vault I already have"
    assert eng.submit("vault", {"folder": str(state), "pin": "482913"})["status"] == "done"   # D172: folders apart
    assert kit.vault.status() == "open"


@pytest.mark.parametrize("status, offered, pick, asked",
                         [("missing", ["here"], "here", "Pick a PIN for your vault"),
                          ("locked", ["here", "existing"], "existing", "Which folder?")])
def test_refused_folder_answer_asks_where_again(state, status, offered, pick, asked):
    """The real refusal (wiring.py) on a saved answer: she picks again, with nothing skipped after it."""
    from puffpai_core.wiring import WizardVault
    kit = Kit(state)
    kit.vault._status = status
    kit.vault.create = WizardVault(state).create
    eng = saved_answer(kit, "folder")
    screen = eng.submit("vault", {"folder": str(state / "kept"), "pin": "482913", "pin_again": "482913"})
    assert screen["field"]["id"] == "where" and "not built yet" in screen["error"]
    assert [o["value"] for o in screen["field"]["options"]] == offered
    assert eng.submit("vault", {"where": pick})["field"]["label"] == asked


def test_refused_existing_answer_asks_where_again(state):
    """The real refusal on a bot with no vault: not stuck at the PIN, and "On this computer" goes on."""
    from puffpai_core.wiring import WizardVault
    kit = Kit(state)
    kit.vault = WizardVault(state)
    eng = saved_answer(kit, "existing")
    screen = eng.submit("vault", {"folder": str(state / "another-bot"), "pin": "48291375"})
    assert screen["field"]["id"] == "where" and "not built yet" in screen["error"]
    assert [o["value"] for o in screen["field"]["options"]] == ["here"]
    assert eng.submit("vault", {"where": "here"})["field"]["label"] == "Pick a PIN for your vault"


def test_lost_code_gets_a_new_one(state):
    kit = Kit(state)
    eng = kit.engine()
    eng.submit("vault", {"where": "here", "pin": "482913", "pin_again": "482913"})
    resumed = kit.engine().submit("vault", {})
    assert resumed["field"]["id"] == "recovery_confirm"
    assert any("type new" in line for line in resumed["lines"])
    asked = eng.submit("vault", {"recovery_confirm": "new"})
    assert asked["status"] == "ask" and asked["field"]["label"] == "Type your vault's PIN" and asked["field"]["hidden"]
    shown = eng.submit("vault", {"recovery_confirm": "482913"})
    assert shown["status"] == "show" and shown["show"]["value"] == "NEWC-0DE0-0000-0000"
    assert eng.submit("vault", {"recovery_confirm": "NEWC-0DE0-0000-0000"})["clear"] is True


def test_bad_pin_asks_again(state):
    eng = Kit(state).engine()
    screen = eng.submit("vault", {"where": "here", "pin": "12"})
    assert screen["status"] == "ask" and screen["field"]["id"] == "pin" and "6 digits" in screen["error"]


def test_no_cloud_option_without_providers(state):
    kit = Kit(state, providers=False)
    screen = kit.engine().submit("toolsmith", {})
    assert screen["answered"][0]["shown"] == "This computer" and "field" not in screen   # D172: one option, not asked
    assert "No cloud model for Toolsmith is installed, so Toolsmith uses this computer." in screen["lines"]


def test_consent_no_is_not_a_yes(state):
    kit = Kit(state, vault="open")
    eng = kit.engine()
    screen = eng.submit("toolsmith", {"where": "cloud", "provider": "anthropic", "consent": "no"})
    # D202 (the lead authorised this change): a No asks "where" again, so she can go back; a No is still never a Yes.
    assert screen["field"]["id"] == "where" and "only after you agree" in screen["error"]
    assert not (state / "settings" / "toolsmith.json").exists()                  # nothing saved as cloud
    assert "consent" not in eng.answers_of("toolsmith") and not kit.vault.secrets   # no consent kept, no key taken
    assert all(a["field"] != "key" for a in screen["answered"])                    # and the key was never asked
    again = eng.submit("toolsmith", {"where": "cloud"})                            # cloud again: the consent again,
    if again["field"]["id"] == "provider":
        again = eng.submit("toolsmith", {"provider": "anthropic"})
    assert again["status"] == "ask" and again["field"]["id"] == "consent"         # never past it
    assert eng.submit("toolsmith", {"consent": "no"})["field"]["id"] == "where"
    done = eng.submit("toolsmith", {"where": "local"})                             # only this computer finishes it
    assert done["status"] in ("done", "waiting") and "this computer" in " ".join(done["lines"])   # waiting: no brain yet
    assert json.loads((state / "settings" / "toolsmith.json").read_text(encoding="utf-8")) == {"where": "local"}


def test_whole_wizard_in_the_terminal(state):
    """D172: goal first, then the plan screen: going online is answered (D179: 1, Yes), then Change opens Toolsmith."""
    kit = Kit(state)
    run = TerminalRun(kit)
    answers = {**vault_inputs(), "model": "", "posture": "search", "where": ["cloud"], "provider": "anthropic",
               "consent": "yes", "key": KEY, "goal": "a world news map", "online": ["1"], "change": ["3", ""], "phone": ""}
    run.inputs = {k: (list(v) if isinstance(v, list) else [v]) for k, v in answers.items()}
    code = run.term.run()                                # one terminal session, every step in order
    assert code == 0, run.all_text()[-2000:]
    prog = json.loads((state / "settings" / "wizard.json").read_text(encoding="utf-8"))
    assert prog["complete"] is True and all(v["state"] == "done" for v in prog["steps"].values())
    assert kit.bridge.posture == "search"
    assert json.loads((state / "settings" / "toolsmith.json").read_text(encoding="utf-8"))["where"] == "cloud"
    assert KEY not in run.all_text() and "482913" not in run.all_text()


def test_toolsmith_local_is_not_done_before_the_brain(state):
    """Toolsmith "this computer" can't say done while the brain step is not set up (L5 verifier)."""
    from dataclasses import replace
    kit = Kit(state, providers=False)
    no_models = kit.engine()
    no_models.services = replace(kit.services(), models=None)
    screen = no_models.submit("toolsmith", {"where": "local"})
    assert screen["status"] == "not_built" and screen["lane"] == "L2"
    assert any("Your choice is saved" in line for line in screen["lines"])
    assert json.loads((state / "settings" / "toolsmith.json").read_text(encoding="utf-8")) == {"where": "local"}
    eng = kit.engine()
    screen = eng.submit("toolsmith", {"where": "local"})
    assert screen["status"] == "waiting" and "brain step" in screen["lines"][-1]
    assert eng.submit("brain", {"model": ""})["status"] == "done"
    screen = eng.submit("toolsmith", {"where": "local"})
    assert screen["status"] == "done" and screen["lines"][-1] == "Toolsmith uses the brain on this computer."


def test_bridge_not_built_does_not_claim_it_is_used(state):
    from dataclasses import replace
    kit = Kit(state)
    eng = kit.engine()
    eng.services = replace(kit.services(), bridge=None)
    screen = eng.submit("bridge", {"posture": "search"})
    assert screen["status"] == "not_built" and screen["lane"] == "L4"
    assert "nothing uses it until the Bridge is built" in screen["lines"][-1]
    assert "kept and used" not in " ".join(screen["lines"])
    assert not (state / "settings" / "bridge.json").exists()          # the Desktop never shows a posture that isn't held


def test_setup_ends_after_the_plan_and_says_its_card_waits_on_the_desktop():
    """D165: an older wizard finds and plans, and the Yes is in the window, where she opens the vault and the Bridge.
    D172: the built-in wizard ends at the finish step; the finding runs after it."""
    from types import SimpleNamespace

    from puffpai_core.wizard import engine as engine_mod, lines as L
    from puffpai_core.wizard.steps import load_steps
    from conftest import REPO
    ids = [s["id"] for s in load_steps(REPO / "no-state-needed")[0]]
    assert ids[-1] == "done" and "plan" not in ids and "yes" not in ids and "build" not in ids
    ts = SimpleNamespace(results=lambda build: [{"name": "Recipes", "state": "planned"}])
    eng = SimpleNamespace(steps=[{"id": "plan"}, {"id": "done"}], build_id=lambda: "b1", services=SimpleNamespace(toolsmith=ts))
    assert engine_mod.DoneStep(eng)._said() == [L.CARDS_WAITING]
