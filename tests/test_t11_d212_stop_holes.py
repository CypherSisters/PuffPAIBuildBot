"""D212, the holes an independent verifier found in the first Stop, each pinned as it reproduced them: a try's install card
left waiting, and her Yes then installing; a store add's card raised as she stopped it; her plan Yes landing during the
stop and launching Toolsmith; a plan written after the stop; the store phase starting the build during the stop; and
"what it finished" naming jobs instead of the apps this build really installed. Fake ports, except the first test, which
uses the real Package Manager, consent store, Drawbridge and Steward (D61's world)."""

from __future__ import annotations

import threading
import time

import pytest

from puffpai_core.packages.manager import STOPPED_BUILD_LINE
from puffpai_core.zone3.toolsmith_host import service, store
from test_d61_allowlist import world  # noqa: F401 - the fixture real_world builds on
from test_i18e_check_again import _started, _world
from test_i2a_part_c import _adopted_manifest, _try_that_served, real_world  # noqa: F401
from test_t11_d212_stop_build import Bridge, _running, _unstarted, _waiting_card, _wire


# -- 1: every card of the build, found in the consent store; and the install side refuses ----------------------------
@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_trys_install_card_closes_and_her_yes_installs_nothing(real_world):  # noqa: F811
    w = real_world
    b, link, try_id, rec = _try_that_served(w)
    got = link.try_add(try_id, "local", _adopted_manifest(rec.pkg_id))
    cid = got.get("consent_id")
    assert cid and got.get("waiting") and not got.get("covered")
    assert w.core.consent.get(cid)["card"]["for_build"] == b["id"]          # the card names its build
    assert w.host.stop_by_owner(b["id"])["stopped"] is True
    assert w.core.consent.get(cid)["status"] != "pending"
    assert w.registry.get(rec.pkg_id) is None


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_yes_on_a_card_the_stop_missed_still_installs_nothing(real_world, monkeypatch):  # noqa: F811
    """Defence in depth: the Package Manager asks whether the card's build was stopped before it installs."""
    w = real_world
    b, link, try_id, rec = _try_that_served(w)
    cid = link.try_add(try_id, "local", _adopted_manifest(rec.pkg_id))["consent_id"]
    monkeypatch.setattr(w.host, "_close_build_cards", lambda bid: None)     # as if the sweep could not see it
    w.host.stop_by_owner(b["id"])
    card = w.core.consent.get(cid)
    assert card["status"] == "pending"
    w.core.consent.answer(cid, "yes", by="owner", card_sha=card["card_sha"])
    res = w.core.packages.wait(cid, 60)
    assert res["status"] == "failed" and res["problems"] == [STOPPED_BUILD_LINE]
    assert w.registry.get(rec.pkg_id) is None


# -- 2: a store add under way when she presses Stop -------------------------------------------------------------------
def test_a_store_add_in_flight_closes_its_card_the_moment_it_is_raised(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("planned",))
    w.host.store.change(b["id"], lambda x: x.pop("yes"))
    gate, entered = threading.Event(), threading.Event()
    cards, asked = [], []

    def slow_add(pkg, **kw):
        asked.append(kw.get("for_build"))
        entered.set()
        gate.wait(10)
        c = w.ports.consent_request("package", "store:" + pkg, {"x": 1})
        cards.append(c)
        return {"consent_id": c}
    monkeypatch.setattr(w.ports, "packages_add", slow_add, raising=False)
    monkeypatch.setattr(w.host, "store_adds", lambda bid: [{"package": "weather", "name": "Weather"}, {"package": "news", "name": "News"}])
    _wire(w, Bridge(), monkeypatch)
    w.host.store_phase.poll_s = 0.05
    assert w.host.store_phase.begin(b["id"], cid)
    assert entered.wait(5)
    assert w.host.stop_by_owner(b["id"])["stopped"] is True
    gate.set()
    end = time.monotonic() + 5
    while w.host.store_phase.alive() and time.monotonic() < end:
        time.sleep(0.05)
    assert asked == [b["id"]] and len(cards) == 1                       # no next add after the stop
    assert w.ports.consent_state(cards[0])["status"] != "pending"
    assert w.runner.runs == []


# -- 3: her Yes during the stop; the store phase's start during the stop; a plan written after it -------------------------
def test_her_plan_yes_landing_during_the_stop_launches_nothing(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b = _unstarted(w)
    cid = _waiting_card(w, b)
    _wire(w, Bridge(), monkeypatch)
    real, seen = w.host._stop_store_adds, {}

    def her_yes_now(bid):
        real(bid)
        w.ports.consent.say_yes(cid)
        try:
            seen["start"] = w.host.start(bid, cid).get("yes")
        except Exception as exc:  # noqa: BLE001
            seen["start"] = type(exc).__name__
    monkeypatch.setattr(w.host, "_stop_store_adds", her_yes_now)
    w.host.stop_by_owner(b["id"])
    after = w.host.store.read(b["id"])
    assert w.runner.runs == [] and seen["start"] == "PermissionError"
    assert not after.get("yes") and after["stopped"]["started"] is False


def test_a_start_already_inside_the_store_phase_launches_nothing(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("planned",))
    w.host.store.change(b["id"], lambda x: x.pop("yes"))
    _wire(w, Bridge(), monkeypatch)
    real_begin, hold, inside = w.host._begin_build, threading.Event(), threading.Event()

    def slow_begin(bid, c):
        inside.set()
        hold.wait(5)
        return real_begin(bid, c)
    monkeypatch.setattr(w.host, "_begin_build", slow_begin)
    w.host.store.change(b["id"], lambda x: x.update(store_adds={"consent_id": cid, "state": "adding", "apps": [], "said": [], "line": ""}))
    th = threading.Thread(target=lambda: w.host.store_phase._claim(b["id"], cid))
    th.start()
    assert inside.wait(5)
    w.host.stop_by_owner(b["id"])
    hold.set()
    th.join(5)
    end = time.monotonic() + 5
    while w.host.store_phase.alive() and time.monotonic() < end:
        time.sleep(0.05)
    after = w.host.store.read(b["id"])
    assert w.runner.runs == [] and not after.get("yes") and after["stopped"]["started"] is False


def test_a_launch_that_races_the_stop_is_ended_at_once(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("planned",))
    with w.host._lock:
        w.host._owner_stops.add(b["id"])
    assert w.host._launch("build", b["id"]) is None and w.runner.runs == []


def test_a_plan_written_after_the_stop_raises_no_card(tmp_path, state, monkeypatch):
    """Verifier's defect 9: agent_plan had no stop check."""
    w = _world(tmp_path, state)
    st = w.host.settings()
    jobs = [{"name": "Job 0", "does": "Shows the news", "sample_ask": "What is new?"}]
    b = w.host.store.create("daily news", jobs, st)
    w.host.store.change(b["id"], lambda x: x.update(planning=True))
    _wire(w, Bridge(), monkeypatch)
    assert w.host.stop_by_owner(b["id"])["stopped"] is True
    before = len(w.ports.consent.cards)
    cands = [{"name": "news-a", "full_name": "example/news-a", "ref": "github:example/news-a", "source": "github",
              "url": "https://github.com/example/news-a"}]
    with pytest.raises(service.Refused, match="Stopped by you"):
        w.host.agent_plan(b["id"], {"jobs": [{**jobs[0], "plan": {"candidates": cands}}]})
    assert len(w.ports.consent.cards) == before


def test_a_core_that_restarted_keeps_her_stop(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("building",))
    _wire(w, Bridge(), monkeypatch)
    w.host.stop_by_owner(b["id"])
    with w.host._lock:
        w.host._owner_stops.clear()                                     # a new Core: no memory, only the record
    with pytest.raises(service.Refused):
        w.host._build(b["id"])
    assert w.host.settle_after_restart() == [] and w.host.store_phase.resume() == []


# -- 6: what it finished, true ----------------------------------------------------------------------------------------
def test_what_it_finished_is_only_the_apps_it_installed(tmp_path, state, monkeypatch):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("working", "working", "working", "working", "building"))
    rows = {"weather": {"id": "weather", "name": "Weather Now", "status": "running"},
            "notes": {"id": "notes", "name": "Notes", "status": "running"}}
    monkeypatch.setattr(w.host.registry, "get", lambda i: rows.get(i))

    def fn(x):
        jobs = x["jobs"]
        jobs[0]["run"]["result"] = {"package": "weather"}                       # installed by this build
        jobs[1]["run"]["result"] = {"site": "https://example.org", "package": ""}  # a free site: nothing installed
        jobs[2]["run"]["result"] = {"by": "knowledge"}                            # library only
        jobs[3]["plan"]["reuse"] = "notes"
        jobs[3]["run"]["result"] = {"package": "notes"}                           # reused, already on her bot
        x["knowledge_plan"] = {"topics": ["weather"], "fetch": [{"source": "wikipedia", "name": "Wikipedia"}]}
        x["knowledge_run"] = {"state": "done", "counts": {"wikipedia": 12}}
    w.host.store.change(b["id"], fn)
    _wire(w, Bridge(), monkeypatch)
    _running(w, b["id"])
    w.host.stop_by_owner(b["id"])
    rec = w.host.store.read(b["id"])["stopped"]
    assert rec["apps"] == ["Weather Now"] and rec["library"] == 12 and rec["started"] is True
