"""D200, D201, D202 (the owner's test 11): Setup in the window scrolls by itself; the Toolsmith consent step asks a short
question with the whole consent text under it; the plan's Toolsmith row says where a cloud model key goes. The Core's
words run through BOTH renderers (the terminal and the browser's Core API); setup.js runs under node."""

import re
import shutil
import subprocess

import pytest

from conftest import REPO
from puffpai_core.wizard import lines as L
from puffpai_core.zone3.toolsmith_host import sender
from wizard_kit import CONSENT, KEY, RENDERERS, Kit, first_run

WEB = REPO / "packages" / "desktop" / "web"
NODE = shutil.which("node")


@pytest.fixture(params=RENDERERS, ids=lambda r: r.name)
def renderer(request):
    return request.param


def _rule(css: str, selector: str) -> str:
    """The body of the one rule whose selector is exactly *selector* (comments taken out first)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    found = [m.group(1) for m in re.finditer(r"(?:^|})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", css)]
    assert len(found) == 1, (selector, found)
    return re.sub(r"\s+", " ", found[0])


def _real_providers() -> list[dict]:
    """The provider manifests that ship with PuffPAI, as the running Core gives them to the wizard (wiring.py)."""
    return [sender.describe(p) for p in sender.load_providers().values() if not sender.provider_problems(p)]


# -- D200: Setup scrolls in the window ----------------------------------------------------------------------------
def test_setup_in_the_window_scrolls_by_itself_and_stays_centred():
    desktop = (WEB / "desktop.css").read_text(encoding="utf-8")
    window = (WEB / "window.css").read_text(encoding="utf-8")
    html = (WEB / "window.html").read_text(encoding="utf-8")
    assert '<main class="w-setup" id="setup"' in html
    assert "overflow: hidden" in _rule(window, "html, body.w-body")       # the window's body never scrolls...
    rule = _rule(desktop, ".w-setup")                                       # ...so Setup scrolls by itself
    assert "height: 100%" in rule and "overflow-y: auto" in rule
    assert "max-width: none" in rule and "margin: 0" in rule               # it fills the window: the wheel works anywhere
    assert "max(20px, calc((100% - 38em) / 2 + 20px))" in rule             # the 38em column, centred, by its padding
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="view-setup"' in index and not re.search(r'class="[^"]*\bw-setup\b', index)   # the dashboard's is not this


def test_sign_in_in_the_window_scrolls_by_itself_too():
    rule = _rule((WEB / "window.css").read_text(encoding="utf-8"), ".w-signin")
    assert "height: 100%" in rule and "overflow-y: auto" in rule and "100vh" not in rule


# -- D201: the consent step -----------------------------------------------------------------------------------------
def test_the_consent_step_asks_a_short_question_with_the_whole_consent_under_it(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    for sid, inputs in first_run()[:5]:
        run.step(sid, inputs)
    run.step("review", {"online": "closed", "change": "toolsmith"})
    done = run.step("toolsmith", {"where": "cloud", "provider": "anthropic", "consent": "yes", "key": KEY, "cost_cap": ""})
    assert done["status"] == "done"
    text = run.all_text()
    assert "Do you agree to send this to Anthropic?" in text
    assert CONSENT in text and KEY not in text                                # every word, never the key
    if renderer.name == "terminal":                                         # the question, then the consent, then yes/no
        assert text.index("Do you agree to send this to Anthropic?") < text.index(CONSENT) < text.index("Type yes or no.")


def test_every_shipped_provider_consent_is_the_help_word_for_word(state):
    providers = _real_providers()
    assert {p["company"] for p in providers} >= {"Anthropic", "Google", "OpenAI"}
    for p in providers:
        kit = Kit(state / p["id"])                                          # a fresh bot for each company
        kit.toolsmith.providers = lambda: providers
        screen = kit.engine().submit("toolsmith", {"where": "cloud", "provider": p["id"]})
        f = screen["field"]
        assert f["id"] == "consent"
        assert f["label"] == f"Do you agree to send this to {p['company']}?" and len(f["label"]) <= 140
        assert f["help"] == p["consent"] and len(p["consent"]) > 140           # the long text is help, unchanged


def test_setup_js_draws_a_long_label_at_reading_size():
    js = (WEB / "setup.js").read_text(encoding="utf-8")
    css = (WEB / "desktop.css").read_text(encoding="utf-8")
    assert "const LONG_LABEL = 140;" in js and '" long"' in js
    rule = _rule(css, ".wiz .q label.lab.long, .w-setup .wiz .q label.lab.long")   # beats the large question size
    assert "16px" in rule and "var(--body)" in rule and "400" in rule


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_setup_js_long_label_and_the_toolsmith_row_with_node():
    got = subprocess.run([NODE, str(REPO / "tests" / "js" / "d200.test.js")], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stdout + got.stderr


# -- D202: the Toolsmith row and the key step -------------------------------------------------------------------------
ADD = ("Have a key for a cloud model (Anthropic, Google, OpenAI)? Add it here. You pick the company and say Yes to "
       "what is sent to it, then Toolsmith can use it for its builds.")


def _plan(run):
    for sid, inputs in first_run()[:5]:
        assert run.step(sid, inputs)["status"] == "done", sid
    return run.engine.submit("review", {}, renderer=run.name)["field"]


@pytest.mark.tries_on                          # D231: the Toolsmith row's words for a bot with tries on (its default-path twin: test_d231_default_twins)
def test_the_toolsmith_row_says_where_a_cloud_model_key_goes(state, renderer):
    kit = Kit(state)
    kit.toolsmith.providers = _real_providers
    run = renderer(kit)
    field = _plan(run)
    rows = {r["id"]: r for r in field["plan"]["rows"]}
    ts = rows["toolsmith"]
    assert ts["said"] == "On this computer" and ts["add"] == ADD and ts["change"] == "Add a cloud model key"
    assert "add" not in rows["places"] and "change" not in rows["places"]       # the other rows keep Change
    assert field["plan"]["change"] == "Change"
    # the terminal's plan list (the change question's options) says the same words
    change = next(f for f in run.engine.step("review")["fields"] if f["id"] == "change")
    opts = run.engine.resolve(run.engine.step("review"), change, {}, run.name)["options"]
    t = next(o for o in opts if o["value"] == "toolsmith")
    assert t["label"] == "How Toolsmith thinks: On this computer. " + ADD and t["note"] == "Add a cloud model key"


@pytest.mark.tries_on                          # D231: the Toolsmith row's words for a bot with tries on (its default-path twin: test_d231_default_twins)
def test_the_terminal_prints_the_toolsmith_row_words(state):
    from wizard_kit import TerminalRun
    kit = Kit(state)
    kit.toolsmith.providers = _real_providers
    run = TerminalRun(kit)
    for sid, inputs in first_run()[:6]:
        run.step(sid, inputs)
    text = run.all_text()
    assert "How Toolsmith thinks: On this computer. " + ADD + "  (Add a cloud model key)" in text


def test_no_cloud_model_installed_no_key_line(state, renderer):
    run = renderer(Kit(state, providers=False))
    ts = next(r for r in _plan(run)["plan"]["rows"] if r["id"] == "toolsmith")
    assert "add" not in ts and "change" not in ts                              # nothing to add a key for: plain Change


def test_with_a_cloud_model_picked_the_row_says_so_and_keeps_change(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    for sid, inputs in first_run()[:5]:
        run.step(sid, inputs)
    run.step("review", {"online": "closed", "change": "toolsmith"})
    run.step("toolsmith", {"where": "cloud", "provider": "anthropic", "consent": "yes", "key": KEY, "cost_cap": ""})
    ts = next(r for r in run.engine.submit("review", {}, renderer=run.name)["field"]["plan"]["rows"] if r["id"] == "toolsmith")
    assert ts["said"].startswith("With Anthropic") and "add" not in ts and "change" not in ts


def test_the_key_step_says_what_to_paste_and_where_to_get_it(state):
    providers = _real_providers()
    for p in providers:
        kit = Kit(state / p["id"], vault="open")                            # a vault, so the key is asked
        kit.toolsmith.providers = lambda: providers
        eng = kit.engine()
        eng.submit("toolsmith", {"where": "cloud", "provider": p["id"]})
        f = eng.submit("toolsmith", {"consent": "yes"})["field"]
        assert f["id"] == "key" and f["hidden"] is True                       # still a hidden secret, as before
        assert f["label"] == f"Paste your {p['company']} API key"
        # D245 round 2: what goes before her Yes, in the consent sentence's own words (D241), then where to get one
        at = p["consent"].index(". ")
        first = p["consent"][:p["consent"].index(". ", at + 2) + 1]    # D251: and what goes when she asks it to find
        assert first.startswith(f"While Toolsmith makes a plan, it sends {p['company']} your goal")
        assert first[at + 2:].startswith(f"When you ask Toolsmith to find something, it sends {p['company']} your ask")
        assert f["help"] == (f"It goes into your vault. {first} Anything more is sent only after your Yes to a plan or "
                             "a card. "
                             f"No key yet? Make one at {p['key']['get_it']}")


def test_a_provider_with_no_link_keeps_the_plain_key_help(state):
    eng = Kit(state, vault="open").engine()                                  # the kit's provider has no key link
    eng.submit("toolsmith", {"where": "cloud", "provider": "anthropic"})
    f = eng.submit("toolsmith", {"consent": "yes"})["field"]
    assert f["label"] == "Paste your Anthropic API key"
    # D245 round 2: the kit's provider sentence decides the middle; no link, so nothing after it
    assert f["help"].startswith("It goes into your vault. ") and "No key yet" not in f["help"]
    assert f["help"].endswith(" your Yes to a plan or a card.")
    assert "Nothing is sent to the company before you say Yes to a plan." not in f["help"]


def test_the_new_words_are_plain():
    for s in (L.PLAN_TOOLSMITH_ADD, L.PLAN_TOOLSMITH_ADD_LINK, L.TOOLSMITH_CONSENT_ASK, L.TOOLSMITH_KEY_LABEL,
              L.TOOLSMITH_KEY_GET, L.TOOLSMITH_CONSENT_NO, L.BRAIN_LOOK, L.BRAIN_LOOK_FIT, L.BRAIN_LOOK_DISK, L.NOT_READ,
              *L.LOOK_FIT_MESSAGES.values(), *[v for v in L.LOOK_NOTES.values() if v]):
        assert s.isascii() and chr(0x2014) not in s and " -- " not in s


# -- D205: the brain step says what this computer has, above the pick ------------------------------------------------
LOOK = ["Let's see what we're working with here.", "Memory: 31.7 GB", "Processor: Test CPU, 8 cores",
        "Graphics card: NVIDIA GeForce RTX 4070, with 12 GB of its own memory", "Free disk space: 410 GB of 900 GB",
        "Room for a brain: about 25.4 GB of memory",
        "Docker is not on this computer. Toolsmith can install it later if a job needs it.",
        "For this computer, BuildBot recommends Qwen3.5 9B."]
#: Every note the census can write (wizard/census.py and zone2/census.py), word for word.
CENSUS_NOTES = ["Could not read total RAM automatically, so the wizard will ask.",
                "No NVIDIA GPU detected via nvidia-smi. If this box has a discrete GPU (AMD/Intel, or NVIDIA without "
                "drivers on the PATH), detection missed it, and you can tell the wizard.",
                "This board shares one pool of memory between CPU and GPU, so the RAM figure already covers the "
                "accelerator.",
                "Docker is not installed. Toolsmith can install it later if a job needs it."]
#: Words that promise a question the wizard never asks, or are jargon, and must not reach her on the brain step.
NOT_SAID = ("we'll ask", "will ask", "tell the wizard", "nvidia-smi", "path", " box", "vram", "accelerator", "headroom",
            "detected", "ram figure")


def _brain_kit(state, **census):
    kit = Kit(state)
    kit.census = dict(kit.census, **{"accelerator": {"kind": "nvidia_dgpu", "name": "NVIDIA GeForce RTX 4070", "vram_gb": 12},
                                     "notes": ["Docker is not installed. Toolsmith can install it later if a job needs it."],
                                     **census})
    return kit


def _brain_lines(kit, renderer="browser"):
    eng = kit.engine()
    eng.submit("goal", {"goal": "A bot that knows everything about space"})
    return eng.submit("brain", {}, renderer=renderer)["lines"]


def test_the_brain_step_shows_this_computer_then_the_pick(state, renderer):
    kit = _brain_kit(state)
    run = renderer(kit)
    run.step("goal", {"goal": "A bot that knows everything about space"})
    screen = run.engine.submit("brain", {}, renderer=run.name)
    assert screen["status"] == "ask" and screen["field"]["id"] == "model"           # still one screen, one question
    assert screen["lines"] == LOOK
    assert run.step("brain", {})["status"] == "done"
    text = run.all_text()
    for line in LOOK:
        assert line in text, line
    if renderer.name == "terminal":                                                 # above the question
        assert text.index(LOOK[0]) < text.index(LOOK[-1]) < text.index(screen["field"]["label"])


def test_the_brain_look_names_only_what_the_fit_recommends(state):
    kit = _brain_kit(state)
    kit.models.fit = lambda census: {"options": [{"id": "x", "label": "X"}], "recommended": None, "message": "M."}
    lines = _brain_lines(kit)
    assert lines[0] == "Let's see what we're working with here." and not any("recommends" in ln for ln in lines)
    assert lines[-1] == "M."


def test_what_was_not_read_is_said_plainly_with_no_promise_of_a_question(state):
    """The verifier's probe4 and probe5: unknown memory, no graphics card found, every census note, the real fit."""
    from puffpai_core.zone2 import catalog
    kit = Kit(state)
    kit.census = {"schema": "hardware_census/v1", "os": {"system": "Windows"}, "memory": {"total_gb": None},
                  "cpu": {"model": None, "logical_cores": None}, "accelerator": {"kind": "unknown"}, "soc": {},
                  "disk": {}, "model_budget_gb": None, "notes": list(CENSUS_NOTES), "programs": {"docker": False}}
    kit.models.fit = lambda c: catalog.fit_menu(c)
    lines = _brain_lines(kit)
    assert lines == ["Let's see what we're working with here.", "Memory: BuildBot could not read it.",
                     "Processor: BuildBot could not read it.", "Graphics card: BuildBot did not find one it can use.",
                     "Free disk space: BuildBot could not read it.",
                     "Docker is not on this computer. Toolsmith can install it later if a job needs it.",
                     "BuildBot could not read this computer's memory, so it can't pick a brain for you. You can type "
                     "a model's name below."]
    for line in lines:
        assert not any(w in line.lower() for w in NOT_SAID), line


def test_a_board_with_shared_memory_and_a_note_says_it_once(state):
    kit = _brain_kit(state, accelerator={"kind": "jetson_integrated", "name": "Orin", "unified_memory": True},
                     soc={"is_jetson": True, "model": "NVIDIA Jetson AGX Orin Developer Kit"})
    kit.census["notes"] = [CENSUS_NOTES[2]]
    lines = _brain_lines(kit)
    assert "Board: NVIDIA Jetson AGX Orin Developer Kit" in lines
    assert "Graphics: Orin, sharing the computer's memory" in lines
    assert not any("pool" in ln or "accelerator" in ln.lower() for ln in lines)


def test_too_little_disk_for_the_pick_is_said(state):
    kit = _brain_kit(state, disk={"total_gb": 100, "free_gb": 0.5})
    lines = _brain_lines(kit)
    i = lines.index("For this computer, BuildBot recommends Qwen3.5 9B.")
    assert lines[i + 1] == "It needs about 6.6 GB of disk and this computer has 0.5 GB free."
    assert "It needs about" not in " ".join(_brain_lines(_brain_kit(state / "roomy")))       # room: no such line


def test_a_name_with_escape_codes_is_printed_clean_in_the_terminal(state):
    from wizard_kit import TerminalRun
    kit = _brain_kit(state, cpu={"model": "Evil\x1b[31mRED\x1b[0m\x1b]0;title\x07 CPU\x07\x7f\x08", "logical_cores": 4})
    run = TerminalRun(kit)
    run.step("goal", {"goal": "A bot"})
    run.step("brain", {})
    text = run.all_text()
    assert "Processor: EvilRED CPU, 4 cores" in text
    assert "\x1b" not in text and "\x07" not in text and "\x7f" not in text and "\x08" not in text


def test_the_brain_look_has_nothing_personal_in_it(state):
    """This computer's real census, through the same lines: hardware only, never a path or her user name."""
    import getpass
    import os
    from puffpai_core.wizard import census as census_mod
    from puffpai_core.wizard.engine import brain_look
    home = str(state / "home")
    lines = brain_look(census_mod.run_census(home))
    user = getpass.getuser().lower()
    for line in lines:
        low = line.lower()
        assert home.lower() not in low and os.path.expanduser("~").lower() not in low
        assert ":\\" not in line and "/home/" not in low and "/users/" not in low
        assert not (len(user) >= 3 and user in low), line
        assert not any(w in low for w in NOT_SAID), line


# -- D202: the link is words and a page-only hint; the Core's default for "where" is base's in every path ----------------
def _where(run, engine=None):
    return (engine or run.engine).submit("toolsmith", {}, renderer=run.name)["field"]


def test_the_link_leaves_the_cores_default_alone(state, renderer):
    """The verifier's probe7 (window: link, leave through the step list, Looks good) ends as on base."""
    kit = Kit(state, vault="open")
    kit.toolsmith.providers = _real_providers
    run = renderer(kit)
    _plan(run)
    eng = run.engine
    eng.submit("review", {"online": "closed", "change": "toolsmith"}, renderer=run.name)   # "Add a cloud model key"
    field = _where(run)
    assert field["id"] == "where" and field["default"] == "local"
    if renderer.name == "terminal":
        assert field["hint"] == "Type a number, or press Enter for This computer."
    eng.submit("review", {}, renderer=run.name)                                    # she leaves by "Here's the plan"
    eng.submit("review", {"online": "closed"}, renderer=run.name)
    eng.submit("review", {"change": "ok"}, renderer=run.name)                      # Looks good
    assert eng.answers_of("toolsmith").get("where") in (None, "local")
    assert "provider" not in eng.answers_of("toolsmith")
    row = next(r for r in eng.submit("review", {}, renderer=run.name)["field"]["plan"]["rows"] if r["id"] == "toolsmith")
    assert row["said"] == "On this computer"
    assert "toolsmith_add_key" not in (eng._progress().get("notes") or {})
    eng2 = kit.engine()                                                            # nothing of the link lives on
    eng2.submit("review", {"online": "closed", "change": "toolsmith"}, renderer=run.name)
    assert _where(run, eng2)["default"] == "local"


def test_enter_in_the_terminal_keeps_this_computer(state):
    """The verifier's probe6: pick the Toolsmith row, press Enter: this computer, as on base."""
    from wizard_kit import TerminalRun
    kit = Kit(state, vault="open")
    run = TerminalRun(kit)
    _plan(run)
    eng = run.engine
    eng.submit("review", {"online": "closed", "change": "toolsmith"}, renderer="terminal")
    done = eng.submit("toolsmith", {"where": ""}, renderer="terminal")
    assert done["status"] == "done" and done["lines"] == ["Toolsmith uses the brain on this computer."]
    assert eng.answers_of("toolsmith")["where"] == "local"


def test_no_to_the_consent_asks_where_again(state, renderer):
    """Broken on base too: a No looped on the consent question, and where=local was not taken."""
    kit = Kit(state, vault="open")
    run = renderer(kit)
    _plan(run)
    eng = run.engine
    eng.submit("review", {"online": "closed", "change": "toolsmith"}, renderer=run.name)
    eng.submit("toolsmith", {"where": "cloud"}, renderer=run.name)
    assert eng.submit("toolsmith", {"provider": "anthropic"}, renderer=run.name)["field"]["id"] == "consent"
    s = eng.submit("toolsmith", {"consent": False}, renderer=run.name)
    assert s["status"] == "ask" and s["field"]["id"] == "where" and s["field"]["default"] == "local"
    assert s["error"] == 'Toolsmith can use Anthropic only after you agree to what it sends. You can pick "This computer" instead.'
    s = eng.submit("toolsmith", {"where": "local"}, renderer=run.name)
    assert s["status"] == "done" and s["lines"] == ["Toolsmith uses the brain on this computer."]
    assert not (state / "settings" / "toolsmith.json").exists() or \
        '"cloud"' not in (state / "settings" / "toolsmith.json").read_text(encoding="utf-8")


def test_the_window_hint_lives_in_the_page_only():
    """D202's convenience is setup.js's alone: held in the page, for one drawing, after her click on the link."""
    js = (WEB / "setup.js").read_text(encoding="utf-8")
    assert "cloudHint" in js and "toolsmith_add_key" not in js
    from puffpai_core.wizard import engine as engine_mod
    src = (REPO / "core" / "puffpai_core" / "wizard" / "engine.py").read_text(encoding="utf-8")
    assert "toolsmith_add_key" not in src and not hasattr(engine_mod, "ADD_KEY_NOTE")


# -- D200: the keys scroll Setup without a click, and the column keeps its width ----------------------------------------
def test_the_setup_view_takes_the_keys_and_keeps_its_width():
    html = (WEB / "window.html").read_text(encoding="utf-8")
    assert '<main class="w-setup" id="setup" hidden aria-label="Setup" tabindex="-1">' in html
    assert "scroller: host" in (WEB / "window.js").read_text(encoding="utf-8")
    js = (WEB / "setup.js").read_text(encoding="utf-8")
    assert "view.focus({ preventScroll: true })" in js and "INPUT|TEXTAREA|SELECT" in js
    rule = _rule((WEB / "desktop.css").read_text(encoding="utf-8"), ".w-setup")
    assert "scrollbar-gutter: stable both-edges" in rule


def test_the_fits_own_message_for_unread_memory_is_true_everywhere():
    """catalog.fit_menu's message reaches GET /v1/model/menu too: no promise that the wizard asks."""
    from puffpai_core.zone2 import catalog
    msg = catalog.fit_menu({"memory": {"total_gb": None}, "disk": {"free_gb": 100}})["message"]
    assert msg == ("BuildBot could not read this computer's memory, so it can't pick a brain that fits. "
                   "You can still pick a model by its name in Setup.")
    assert "wizard" not in msg.lower() and "ram" not in msg.lower().split()


def test_with_no_model_to_pick_the_screen_says_type_a_name(state, renderer):
    """The verifier's probe9: unknown memory leaves only "Use another model", so the name is asked at once."""
    from puffpai_core.zone2 import catalog
    kit = Kit(state)
    kit.census = dict(kit.census, memory={"total_gb": None})
    kit.models.fit = lambda c: catalog.fit_menu(c)
    run = renderer(kit)
    run.step("goal", {"goal": "A bot"})
    s = run.engine.submit("brain", {}, renderer=run.name)
    assert s["field"]["id"] == "other"                                              # asked at once: no list to pick from
    assert s["lines"][-1].endswith("You can type a model's name below.")
    assert "Use another model" not in " ".join(s["lines"])


def test_with_models_here_the_message_names_use_another_model(state):
    from puffpai_core.zone2 import catalog
    kit = Kit(state)
    kit.census = dict(kit.census, memory={"total_gb": None})
    kit.models.fit = lambda c: dict(catalog.fit_menu(c), options=[{"id": "llama3:8b", "label": "llama3:8b", "installed": True}])
    lines = _brain_lines(kit)
    assert lines[-1].endswith("You can still pick \"Use another model\" and type a model's name.")


def test_damaged_hardware_numbers_are_said_as_not_read():
    """The verifier's probe8: a hand-edited or damaged hardware.json."""
    from puffpai_core.wizard.engine import brain_look
    nr = "BuildBot could not read it."
    got = brain_look({"memory": {"total_gb": float("nan")}, "cpu": {"model": "", "logical_cores": "8"},
                      "accelerator": {"kind": "nvidia_dgpu", "name": "", "vram_gb": "12"},
                      "disk": {"free_gb": 900, "total_gb": 100}, "model_budget_gb": -3})
    assert got == ["Memory: " + nr, "Processor: 8 cores", "Graphics card: an NVIDIA card, with 12 GB of its own memory",
                   "Free disk space: " + nr]                                   # digits as text read alike; -3 left out
    got = brain_look({"memory": {"total_gb": float("inf")}, "cpu": {"logical_cores": -1}, "disk": {"free_gb": "x", "total_gb": 5}})
    assert got[:2] == ["Memory: " + nr, "Processor: " + nr] and got[-1] == "Free disk space: " + nr
    got = brain_look({"memory": {"total_gb": "16"}, "cpu": {"logical_cores": 4.5}, "disk": {"free_gb": "0", "total_gb": "100"}})
    assert got[0] == "Memory: 16 GB" and got[1] == "Processor: " + nr and got[-1] == "Free disk space: 0 GB of 100 GB"
    assert brain_look([]) == brain_look({}) == ["Memory: " + nr, "Processor: " + nr,
                                                "Graphics card: BuildBot did not find one it can use.", "Free disk space: " + nr]
    assert brain_look({"memory": "x", "cpu": 3, "disk": None})[0] == "Memory: " + nr


def test_names_lose_invisible_and_turning_characters_and_keep_their_letters():
    from puffpai_core.wizard.engine import _plain
    assert _plain("\u534e\u4e3a \u9cb2\u9e4f 920") == "\u534e\u4e3a \u9cb2\u9e4f 920"         # non-Latin names survive
    assert _plain("\u041f\u0440\u043e\u0446\u0435\u0441\u0441\u043e\u0440 \u042d\u043b\u044c\u0431\u0440\u0443\u0441-8\u0421") ==         "\u041f\u0440\u043e\u0446\u0435\u0441\u0441\u043e\u0440 \u042d\u043b\u044c\u0431\u0440\u0443\u0441-8\u0421"
    assert _plain("Intel\xae Core\u2122 i7 \xe9") == "Intel\xae Core\u2122 i7 \xe9"
    assert _plain("A\u202eB\u200bC\u200fD\u2066E\u2069F\ufeffG\u2060H") == "ABCDEFGH"
    assert _plain("\x9b31mC1\x9b0m") == "C1"                                       # a C1 introducer and its parameters
    assert _plain("\x9d0;title\x9cName") == "Name" and _plain("\x90q\x9cX") == "X"
    assert _plain("\x1b]0;pwned\x07Evil\x1b[2J") == "Evil"
