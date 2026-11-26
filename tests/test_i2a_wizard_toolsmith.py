"""Integration lane I2a: the wizard's Toolsmith steps for real, in BOTH renderers (03 1.6).

Toolsmith's model (step 5), the goal on the local brain (6), the plan with the owner's four questions (7), the
ONE Yes (8), the build with its "Your turn" step (9) and prove (10) run on lane L6's real host, lane L1's
Package Manager, consent store and Steward, lane L4's Zone 3 (Drawbridge, HookGuard, toolsmith_zone) and the
Checklist. Recorded only: GitHub, the model's turns and the page reader (``MainPorts``), so nothing reaches
the internet and no real model runs. The adopted app installs under the plan's Yes (no new card)."""

import json
import threading

import pytest

from puffpai_core.api import create_app
from puffpai_core.api.app import wire_core
from puffpai_core.zone3.toolsmith import agent
from puffpai_core.zone3.toolsmith.link import Link
from puffpai_core.zone3.toolsmith_host import ToolsmithHost, sender
from test_toolsmith_main_e2e import MainPorts
from toolsmith_fakes import flask_transport
from wizard_kit import CONSENT, KEY, RENDERERS, BrowserRun, Kit, TerminalRun


class Ports(MainPorts):
    """MainPorts, and a pasted project's README read at HEAD (it has no default branch from a search)."""

    def http_get(self, url, **kw):
        return super().http_get(url.replace("/HEAD/", "/main/"), **kw)


class _Child:
    def __init__(self) -> None:
        self.done = threading.Event()

    def wait(self, timeout=None) -> bool:
        return self.done.wait(timeout)

    def stop(self) -> None:
        pass


class ThreadRunner:
    """Toolsmith's process body in a background thread (the real one is a child process), through the real
    Core API routes and auth gate, so the wizard's build step sees it run, pause and go on."""

    def __init__(self, app) -> None:
        self.app = app
        self.runs = []

    def launch(self, do, build_id, token, *, cache, on_exit):
        self.runs.append((do, build_id))
        child = _Child()

        def go():
            code = 1
            try:
                code = agent.run({"do": do, "build": build_id, "cache": str(cache)},
                                 Link(flask_transport(self.app, token), build_id))
            except Exception:  # noqa: BLE001 - as a crashed process
                code = 1
            finally:
                on_exit(code)
                child.done.set()
        threading.Thread(target=go, daemon=True).start()
        return child


@pytest.fixture
def real(state):
    app = create_app(state)
    core = wire_core(app)
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "toolsmith.json").write_text(json.dumps({"timing": {"poll_s": 0.1}}), encoding="utf-8")
    ports = Ports(state, registry=core.registry, checklist=app.extensions.get("puffpai.checklist"),
                      consent=core.consent, bus=core.bus, zone=lambda: app.extensions.get("puffpai.zone3"),
                      packages=core.packages, steward=core.steward, caretaker=core.caretaker)
    host = ToolsmithHost(state, ports, core.registry, core.tokens, runner=ThreadRunner(app), sleep=lambda s: None)
    app.extensions["puffpai_toolsmith"] = host
    try:
        yield app, core, host
    finally:
        host.stop(timeout=10)
        core.steward.stop_all(remember=False)
        if app.extensions.get("puffpai.zone3") is not None:
            app.extensions["puffpai.zone3"].stop()


def _kit(state, core, **kw):
    kit = Kit(state, vault="open", **kw)
    kit.toolsmith = core.toolsmith                       # lane L6's real host, through the wiring
    return kit


def _found(eng, seconds=60.0):
    """D172: setup's finding runs after Finish, in the background: its state, once it has ended."""
    import time
    end = time.monotonic() + seconds
    while time.monotonic() < end and (eng.overview().get("finding") or {}).get("state") == "looking":
        time.sleep(0.1)
    return eng.overview().get("finding") or {}


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("Run", RENDERERS, ids=lambda r: r.name)
def test_the_goal_is_planned_after_setup_and_its_card_waits(real, state, Run):
    """D172: the goal is kept at step 1; after Finish, the real host finds the plan, and its one card waits for her Yes
    on Your turn and Builder (D165), where the build starts."""
    app, core, host = real
    run = Run(_kit(state, core, providers=False))
    assert run.step("goal", {"goal": "daily news headlines"})["status"] == "done"
    assert run.step("brain", {"model": ""})["status"] == "done"
    assert run.step("toolsmith", {"where": "local"})["status"] == "done"
    assert json.loads((state / "settings" / "toolsmith.json").read_text(encoding="utf-8"))["where"] == "local"
    run.engine.find_later()
    assert _found(run.engine)["state"] == "done", run.engine.overview().get("finding")
    b = host.view(run.engine.build_id())
    assert b["plan_sha"] and b["consent"]["id"]
    assert b["jobs"][0]["plan"]["candidates"][0]["full_name"] == "example/hello-page"
    assert core.consent.get(b["consent"]["id"])["status"] == "pending"          # her Yes, not setup's


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_pasted_project_goes_first_in_a_new_plan(real, state):
    app, core, host = real
    eng = _kit(state, core, providers=False).engine()
    eng.submit("goal", {"goal": "daily news headlines"})
    eng.submit("brain", {"model": ""})
    assert eng.submit("more", {"github": "", "project": "https://github.com/example/hello-page"})["status"] == "done"
    eng.find_later()
    assert _found(eng)["state"] == "done"
    cand = host.view(eng.build_id())["jobs"][0]["plan"]["candidates"][0]
    assert cand["source"] == "pasted" and cand["full_name"] == "example/hello-page"


def test_no_plan_says_why_and_try_again_plans_again(real, state, monkeypatch):
    app, core, host = real
    monkeypatch.setattr(agent, "plan", lambda link, cache: (_ for _ in ()).throw(OSError("down")))  # no plan comes
    eng = _kit(state, core, providers=False).engine()
    eng.submit("goal", {"goal": "daily news headlines"})
    eng.submit("brain", {"model": ""})
    eng.find_later()
    first = eng.build_id()
    said = _found(eng)
    assert said["state"] == "failed" and said["line"].startswith("Toolsmith could not make a plan for your goal:")
    eng.find_again()
    _found(eng)
    assert eng.build_id() != first


def test_the_cloud_choice_goes_through_toolsmiths_own_check(real, state):
    app, core, host = real
    kit = _kit(state, core)
    eng = kit.engine()
    providers = core.toolsmith.providers()
    anthropic = next(p for p in providers if p["id"] == "anthropic")
    screen = eng.submit("toolsmith", {"where": "cloud", "provider": "anthropic"})
    assert screen["field"]["id"] == "consent" and screen["field"]["help"] == anthropic["consent"]      # word for word
    assert screen["field"]["label"] == "Do you agree to send this to Anthropic?"                       # D201: short
    screen = eng.submit("toolsmith", {"consent": "yes", "key": KEY, "cost_cap": "", "github": ""})
    assert screen["status"] == "done", screen
    st = host.settings()
    assert st["where"] == "cloud" and st["provider"] == "anthropic" and st["cost_cap_usd"] == 5
    assert st["consent"]["sha"] == sender.consent_sha(host.providers()["anthropic"])
    assert kit.vault.secrets == {"toolsmith.anthropic": KEY}                         # the vault, by the field's home
    assert CONSENT                                                                  # (the kit's sentence is v1's)
