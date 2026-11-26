"""D179: setup asks "go online?" on the plan screen, with the consent words and no default; the bot never leaves her
stuck offline; the Bridge's words say what is true. It still ships closed."""

import json
import re
import time
from pathlib import Path

import pytest

from conftest import REPO
from wizard_kit import RENDERERS, Kit, TerminalRun, first_run
from z3helpers import zone
from puffpai_core.wiring import WizardBridge
from puffpai_core.wizard import Engine
from puffpai_core.wizard import engine as engine_mod
from puffpai_core.wizard.services import Services
from puffpai_core.zone3 import bridge as bridge_mod
from puffpai_core.zone3.bridge import (CLOSED_LINE, OPEN_IDLE_LINE, SEARCH_BUILDING_LINE, SEARCH_ONLY_LINE,
                                       online_consent, plain)
from puffpai_core.zone3.policy import SEARCH_HOSTS

WEB = REPO / "packages" / "desktop" / "web"
CORE = REPO / "core" / "puffpai_core"


@pytest.fixture(params=RENDERERS, ids=lambda r: r.name)
def renderer(request):
    return request.param


def _wait(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _to_plan(run):
    for sid, inputs in first_run()[:5]:
        assert run.step(sid, inputs)["status"] == "done", sid


# -- A. the plan screen shows the plan ---------------------------------------------------------------------
def test_the_plan_screen_lists_each_part_with_its_setting_and_change(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    _to_plan(run)
    screen = run.engine.submit("review", {}, renderer=run.name)
    field = screen["field"]
    assert screen["status"] == "ask" and field["id"] == "online"
    assert field["label"] == "Can your bot go online to look for apps and knowledge?"
    plan = field["plan"]
    assert [r["id"] for r in plan["rows"]] == ["places", "toolsmith", "more"]
    assert [r["label"] for r in plan["rows"]] == ["Where your things are kept", "How Toolsmith thinks", "Extras"]
    said = {r["id"]: r["said"] for r in plan["rows"]}
    assert said["places"].startswith("Your things: ") and said["places"].endswith("Books and downloads: with your things.")
    assert str(state) not in said["places"]                        # a short path, never the whole one
    assert said["toolsmith"] == "On this computer"
    assert said["more"] == "GitHub key: none. A GitHub project: none."
    assert plan["change"] == "Change" and plan["ok"] == "Looks good"
    assert [o["label"] for o in field["options"]] == ["Yes, let it look", "No, stay offline"]


def test_change_opens_its_step_and_comes_back_to_the_plan(state):
    kit = Kit(state)
    eng = kit.engine()
    run = TerminalRun(kit)
    run.engine = eng
    _to_plan(run)
    opened = eng.submit("review", {"change": "toolsmith"})          # the window: Change before going online is answered
    assert opened["status"] == "open" and opened["open"] == "toolsmith"
    back = eng.submit("toolsmith", {"where": "local"})
    assert back["status"] == "done" and back["next"] == "review"
    again = eng.submit("review", {})
    assert again["field"]["id"] == "online" and "default" not in again["field"]
    assert kit.bridge.posture is None                              # Change answered nothing about going online


def test_looks_good_waits_until_she_answers_going_online(state):
    kit = Kit(state)
    run = TerminalRun(kit)
    _to_plan(run)
    eng = run.engine
    for _ in range(3):
        got = eng.submit("review", {"change": "ok"})
        assert got["status"] == "ask" and got["field"]["id"] == "online"
    got = eng.submit("review", {"online": "", "change": "ok"})    # Enter is no answer here
    assert got["status"] == "ask" and got["error"] == "Pick one of the choices shown."
    assert kit.bridge.posture is None
    assert eng.overview()["complete"] is False


def test_the_window_keeps_looks_good_off_until_she_picks():
    js = (WEB / "setup.js").read_text(encoding="utf-8")
    block = js[js.index("function planScreen("):js.index("function question(")]
    assert 'disabled: !P.ready' in block
    assert "if (P.ready && picked) answer({ change: \"ok\" })" in block
    assert "data-plan-needed" in block and "on.needed" in block
    # her click is the only thing that sends an online answer: it is sent in the buttons' own click handler
    assert block.count("send({ online: o.value })") == 1
    assert re.search(r"on: \{ click: \(\) => \{ typed\(o\.value\); send\(\{ online: o\.value \}\); \} \}", block)


def test_no_keeps_it_closed_and_the_finding_says_it_used_this_computer(state):
    kit = Kit(state)
    kit.bridge.search_on = lambda: kit.bridge.posture == "search"
    run = TerminalRun(kit)
    _to_plan(run)
    got = run.engine.submit("review", {"online": "closed"})
    assert got["status"] == "ask" and got["field"]["id"] == "change"
    assert got["field"]["plan"]["online"]["picked"] == "closed" and got["field"]["plan"]["ready"] is True
    assert kit.bridge.posture == "closed"
    assert run.engine.submit("review", {"change": "ok"})["status"] == "done"
    done = run.engine.submit("done", {"phone": ""})
    assert done["status"] == "done"
    from puffpai_core.wizard import lines as L
    assert L.FINDING_LATER_OFFLINE in done["lines"] and L.FINDING_LATER not in done["lines"]
    assert _wait(lambda: (run.engine.overview().get("finding") or {}).get("state") == "done")
    finding = run.engine.overview()["finding"]
    assert finding["offline"] is True and finding["line"] == L.CARDS_WAITING_OFFLINE
    assert "already on this computer and the PuffPAI store shelf" in finding["line"]


def test_finish_no_longer_repeats_the_plan(state, renderer):
    kit = Kit(state)
    run = renderer(kit)
    screens = [run.step(sid, inputs) for sid, inputs in first_run()]
    review = screens[5]
    assert review["status"] == "done" and review["lines"] == []        # nothing carried to Finish
    text = run.all_text() if hasattr(run, "all_text") else ""
    assert "Your data folder" not in json.dumps(screens[6].get("lines"))


# -- the real Bridge: her Yes goes through the existing path ------------------------------------------------
def _real(state):
    z = zone(state)
    services = Services(bridge=WizardBridge(z))
    eng = Engine(state, services, sleep=lambda s: None)
    return z, eng


def test_yes_opens_the_bridge_turns_on_search_and_keeps_her_yes_with_these_words(state):
    z, eng = _real(state)
    assert z.bridge.view()["setting"] == "closed"                     # ships closed
    got = eng.submit("bridge", {"posture": "search"})
    assert got["status"] == "done"
    view = z.bridge.view()
    assert view["setting"] == "open" and view["state"] == "open" and view["search"] is True
    assert view["switches"]["toolsmith:search"] is True
    recs = [r for r in z.consents.live("host") if r["scope"]["target"] == "toolsmith:search"]
    assert len(recs) == 1 and set(recs[0]["covers"]["hosts"]) == set(SEARCH_HOSTS)
    card = recs[0]["covers"]["card"]
    assert card["title"] == online_consent()["question"] and card["sentence"] == online_consent()["lines"][0]
    # the finding is not refused: while a build runs, every search host is allowed by the rules
    bid = "20261111-120000-abc123"
    z.bridge.open_build(bid)
    assert all(z.bridge.peek("toolsmith:search", h) for h in SEARCH_HOSTS)
    d = z.bridge.allowed("toolsmith:search", "api.github.com", phase="build")
    assert d.allowed, d
    assert z.bridge.view()["said"] == [SEARCH_BUILDING_LINE]
    z.bridge.end_build(bid)
    assert eng.online_answer() == "search" and eng.online_now() is True
    z.stop()


def test_no_through_the_real_bridge_keeps_it_closed(state):
    z, eng = _real(state)
    got = eng.submit("bridge", {"posture": "closed"})
    assert got["status"] == "done" and bridge_mod.ONLINE_NO_LINE in got["lines"]
    view = z.bridge.view()
    assert view["setting"] == "closed" and view["search"] is False and view["said"] == [CLOSED_LINE]
    assert not z.bridge.peek("toolsmith:search", "api.github.com")
    assert eng.online_now() is False
    z.stop()


# -- floor (X10, X24): no code answers "go online?" for her ------------------------------------------------
def test_no_code_path_answers_going_online_for_her(state):
    kit = Kit(state)
    eng = kit.engine()
    # Enter, a settle (what "Looks good" does for every other part) and Looks good itself never answer it
    assert engine_mod.L.NOT_SETTLED.split("{")[0] in " ".join(eng.settle("bridge"))
    assert eng.submit("bridge", {"posture": ""})["status"] == "ask"
    assert kit.bridge.posture is None and eng.online_answer() is None
    # the manifest marks both questions no_default, and the engine gives neither a default
    steps = json.loads((REPO / "packages" / "wizard" / "puffpai.json").read_text(encoding="utf-8"))["steps"]
    fields = {(s["id"], f["id"]): f for s in steps for f in s["fields"]}
    assert fields[("review", "online")]["no_default"] is True and fields[("bridge", "posture")]["no_default"] is True
    assert not any(o.get("note", "").startswith("Recommended") for o in fields[("bridge", "posture")]["options"])
    screen = eng.submit("bridge", {})
    assert "default" not in screen["field"] and screen["field"]["no_default"] is True
    # a preset or saved answer from an older setup never stands in for her pick
    prog = json.loads((state / "settings" / "wizard.json").read_text(encoding="utf-8"))
    prog.setdefault("answers", {})["bridge"] = {"posture": "search"}
    (state / "settings" / "wizard.json").write_text(json.dumps(prog), encoding="utf-8")
    assert eng.submit("review", {})["field"].get("default") is None
    # the only callers: her answer in the bridge step reaches set_posture, and set_posture is the only one that mints
    engine_src = (CORE / "wizard" / "engine.py").read_text(encoding="utf-8")
    assert engine_src.count("bridge.set_posture(") == 1 and engine_src.count("record_online(") == 2   # def + one call
    callers = [p for p in CORE.rglob("*.py") if "_grant_search(" in p.read_text(encoding="utf-8")]
    assert [p.name for p in callers] == ["wiring.py"]
    wiring = (CORE / "wiring.py").read_text(encoding="utf-8")
    assert wiring.count("self._grant_search()") == 1
    js = "\n".join(p.read_text(encoding="utf-8") for p in WEB.rglob("*.js"))
    assert js.count('answers: { posture: "search" }') == 1                                  # goOnline's Yes only
    win = (WEB / "online.js").read_text(encoding="utf-8")                                     # shared by both faces
    go = win[win.index("function goOnline("):win.index("const mod = {")]
    assert re.search(r'el\("button", \{ class: "primary", "data-online": "search".*?on: \{ click: async \(\) => \{', go, re.S)


# -- B. never stuck offline ------------------------------------------------------------------------------
def test_an_offline_finding_is_marked_and_her_yes_starts_it_again_online(state):
    kit = Kit(state)
    online = {"on": False}
    kit.bridge.search_on = lambda: online["on"]
    eng = kit.engine()
    eng.submit("goal", {"goal": "I want a space bot"})
    assert eng.find_later() == [engine_mod.L.FINDING_LATER_OFFLINE]
    assert _wait(lambda: (eng.overview().get("finding") or {}).get("state") == "done")
    assert eng.overview()["finding"]["offline"] is True
    # her Yes on Home's banner: the bridge step (as setup), then look again
    online["on"] = True
    assert eng.submit("bridge", {"posture": "search"})["status"] == "done" and kit.bridge.posture == "search"
    planned = len(kit.toolsmith.planned)
    again = eng.find_again()
    assert again["offline"] is False and again["line"] in (engine_mod.L.FINDING_NOW, engine_mod.L.CARDS_WAITING)
    assert _wait(lambda: len(kit.toolsmith.planned) > planned)
    assert _wait(lambda: (eng.overview().get("finding") or {}).get("state") == "done")
    assert eng.overview()["finding"]["offline"] is False


def test_home_shows_the_banner_with_one_way_forward_and_stay_offline_hides_it():
    js = (WEB / "pages" / "home.js").read_text(encoding="utf-8")
    block = js[js.index("async function offlineBanner("):js.index("async function draw(sec)")]
    assert '"Your bot is offline, so it could not look for apps and knowledge."' in block
    assert '"Let it go online and look again"' in block and '"Stay offline"' in block
    assert "find.offline !== true" in block and "b.data.search" in block
    assert "P.goOnline(box, b.data, { again: true" in block
    assert "localStorage.setItem(STAY_KEY, String(find.at))" in block and "banner.remove()" in block
    assert "await offlineBanner(sec)" in js
    win = (WEB / "online.js").read_text(encoding="utf-8")                                     # shared by both faces
    go = win[win.index("function goOnline("):win.index("const mod = {")]
    assert '"/v1/wizard/" + ONLINE_STEP' in go and 'const ONLINE_STEP = "bridge";' in win and 'if (o.again) await api("POST", "/v1/wizard/find", {})' in go


def test_an_offline_plan_card_offers_the_way_forward_and_no_paste_line():
    from puffpai_core.zone3.toolsmith_host import store
    logic = (WEB / "logic.js").read_text(encoding="utf-8")
    marker = re.search(r'const OFFLINE_PLAN = "([^"]+)";', logic).group(1)
    assert store.PLAN_BRIDGE_CLOSED_LINE.startswith(marker)
    assert "open it on the Bridge page" not in store.PLAN_BRIDGE_CLOSED_LINE
    assert "ask for this plan again" not in store.PLAN_BRIDGE_CLOSED_LINE
    win = (WEB / "window.js").read_text(encoding="utf-8")
    assert "l.indexOf(L.OFFLINE_PLAN) === 0" in win and '"Let it go online and look again"' in win
    job = {"name": "Space news", "plan": {"notes": [], "not_used": []}}
    assert "Paste a GitHub address" not in store.nothing_line(job, True)        # offline: what the card passes
    assert "Paste a GitHub address" in store.nothing_line(job, False)           # online: still on Builder's way
    src = (CORE / "zone3" / "toolsmith_host" / "store.py").read_text(encoding="utf-8")
    assert "find.pasted_any(jobs) or search_closed" in src


# -- C. the Bridge says what is true ----------------------------------------------------------------------
def test_one_function_words_the_three_states():
    closed = plain({"setting": "closed", "live": [], "search": False})
    idle = plain({"setting": "open", "live": [], "search": False})
    searching = plain({"setting": "open", "search": True, "search_hosts": list(SEARCH_HOSTS),
                       "live": [{"subject": "toolsmith:search", "from": "grant", "host": "api.github.com"}]})
    assert closed == {"shown": "closed", "lines": [CLOSED_LINE]}
    assert idle == {"shown": "open", "lines": [OPEN_IDLE_LINE]}
    assert searching == {"shown": "open", "lines": [SEARCH_BUILDING_LINE]}
    allowed = plain({"setting": "open", "search": True, "search_hosts": list(SEARCH_HOSTS),
                     "live": [{"subject": "toolsmith:search", "from": "yes"}]})
    assert allowed == {"shown": "open", "lines": [OPEN_IDLE_LINE, SEARCH_ONLY_LINE]}
    assert "closed" not in " ".join(idle["lines"] + allowed["lines"] + searching["lines"]).lower()
    assert OPEN_IDLE_LINE == "The Bridge is open. Nothing is using it right now."
    assert CLOSED_LINE == "The Bridge is closed. Nothing leaves your computer without your consent."


def test_every_surface_says_the_same_words(core, monkeypatch, capsys):
    """GET /v1/bridge, GET /v1/settings, the open answer, puffpai bridge status and the window's words (L.bridgeView
    joins ``said``; the rail and Home read ``state``), in each of the three states."""
    import argparse
    from puffpai_core import cli
    from puffpai_core.api.app import wire_core
    from puffpai_core.zone3.service import for_app
    wire_core(core)
    c = core.app.test_client()
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    z = for_app(core.app)
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 0})
    monkeypatch.setattr(cli, "_call", lambda info, method, path, body=None: (
        lambda r: (r.status_code, r.get_json()))(c.open(path, method=method, headers=owner, json=body)))

    def words():
        b = c.get("/v1/bridge", headers=owner).get_json()
        st = c.get("/v1/settings", headers=owner).get_json()
        assert cli._cmd_bridge(argparse.Namespace(action="status")) == 0
        printed = [x for x in capsys.readouterr().out.splitlines() if x]
        assert b["state"] == b["shown"] == b["setting"] == st["bridge"]
        assert b["said"] == st["bridge_said"] == printed
        return b["state"], b["said"]

    assert words() == ("closed", [CLOSED_LINE])                                       # ships closed
    opened = c.post("/v1/bridge/open", headers=owner, json={}).get_json()
    assert opened["state"] == "open" and opened["said"] == [OPEN_IDLE_LINE]           # open at once, never "closed"
    assert words() == ("open", [OPEN_IDLE_LINE])
    WizardBridge(z).set_posture("search")
    bid = "20261111-120000-def456"
    z.bridge.open_build(bid)
    assert words() == ("open", [SEARCH_BUILDING_LINE])
    z.bridge.end_build(bid)
    assert words() == ("open", [OPEN_IDLE_LINE, SEARCH_ONLY_LINE])
    assert c.get("/v1/bridge", headers=owner).get_json()["online"] == online_consent()


def test_the_bridge_page_shows_toolsmiths_search_as_its_own_switch_and_the_main_button_does_both():
    js = (WEB / "pages" / "outside.js").read_text(encoding="utf-8")
    assert '"Let Toolsmith search for apps and knowledge: "' in js and 'on ? "On" : "Off"' in js
    assert 'P.api("POST", "/v1/bridge/search", { on: false })' in js and 'P.api("POST", "/v1/bridge/search", { on: true })' in js
    assert '"Opening the Bridge also lets Toolsmith look for apps and knowledge."' in js
    assert "P.goOnline(box, b.data" in js
    assert 'bv.open ? "OPEN" : "CLOSED"' in js
    logic = (WEB / "logic.js").read_text(encoding="utf-8")
    view = logic[logic.index("function bridgeView("):logic.index("function iconUrl(")]
    assert "Turn off Toolsmith's search" not in view and "(v.setting || v.state) === \"open\"" in view


# -- the terminal asks the same question with the same words ------------------------------------------------
def test_the_terminal_asks_the_same_online_question_with_the_same_consent_words(state):
    kit = Kit(state)
    run = TerminalRun(kit)
    _to_plan(run)
    run.inputs = {"online": ["", "2"], "change": [""]}
    screen = run.term.run_step("review")
    assert screen["status"] == "done"
    text = run.all_text()
    c = online_consent()
    assert c["question"] in text
    for line in c["lines"]:
        assert line in text
    assert "Pick one of the choices shown." in text                 # Enter was no answer
    assert kit.bridge.posture == "closed"


def test_the_consent_words_come_from_the_search_host_list():
    c = online_consent()
    every = " ".join(c["places"])
    assert all(h in every for h in SEARCH_HOSTS)                       # every host the Yes grants, none more
    assert "en.wikipedia.org" not in every
    assert "GitHub" in c["lines"][1] and "Kiwix" in c["lines"][1]
    assert c["lines"][-1] == "You can turn this off any time on the Bridge page."
    for line in [c["question"], c["no_line"]] + c["lines"]:
        assert chr(0x2014) not in line and "posture" not in line and "grant" not in line.lower()
