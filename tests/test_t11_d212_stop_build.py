"""D212 (the owner's test 11: "I should be able to manually stop each build also."): her Stop on one build.

Toolsmith's process for it ends (a stand-in child whose stop ends it the way a real Job Object's end does, through
``on_exit``), every try of it ends through ``Trials.end`` (the one teardown: programs, Docker box, folder), its Bridge
grants close, its token goes, its keys go back, what a cloud call holds against the cap is released, its cards close,
its store adds stop. Apps it added stay. Other builds go on. Twice, or on an ended build, changes nothing. Check again
goes on with a build that had started; one stopped before it started never starts. Fake ports, no network."""

from __future__ import annotations

import threading

import pytest

from puffpai_core.zone3.toolsmith_host import service, store
from test_i18e_check_again import _started, _world


class Child:
    """Toolsmith's process, held running until stopped; its stop ends it and runs on_exit, as the real watcher does."""

    def __init__(self, on_exit):
        self.done, self.on_exit, self.stops = threading.Event(), on_exit, 0

    def wait(self, timeout=None):
        return self.done.wait(timeout)

    def stop(self):
        self.stops += 1
        if not self.done.is_set():
            self.on_exit(1)
            self.done.set()


def _running(w, bid):
    child = Child(lambda code: w.host._child_done(bid, "build", code))
    with w.host._lock:
        w.host._children[bid] = child
    return child


class Bridge:
    def __init__(self):
        self.ended, self.knowledge_ended = [], []


@pytest.fixture
def bridge(monkeypatch):
    return Bridge()


def _wire(w, bridge, monkeypatch):
    monkeypatch.setattr(w.ports, "bridge_build_end", lambda bid: bridge.ended.append(bid), raising=False)
    monkeypatch.setattr(w.ports, "bridge_knowledge_end", lambda bid: bridge.knowledge_ended.append(bid), raising=False)
    ended = []
    monkeypatch.setattr(w.host.trials, "end", lambda rec, remove=True: ended.append(rec.id) or {"ok": True})
    return ended


class Rec:
    def __init__(self, rid, build_id, kept=False):
        self.id, self.build_id, self.kept, self.ended = rid, build_id, kept, False


def test_her_stop_ends_that_build_and_only_that_build(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("building", "working", "planned"))
    other, _ = _started(w, ("building",))
    ended = _wire(w, bridge, monkeypatch)
    tries = [Rec("t1", b["id"]), Rec("t2", b["id"], kept=True)]      # a made app kept for Try again ends too
    monkeypatch.setattr(w.host.trials, "of_build", lambda bid: [r for r in tries if r.build_id == bid and r.id not in ended])
    child, other_child = _running(w, b["id"]), _running(w, other["id"])
    w.host._ledger(b["id"]).reserve(1.0, 5.0)                       # a cloud call's worst case held against the cap
    got = w.host.stop_by_owner(b["id"])
    assert b["id"] not in w.host._senders and b["id"] not in w.host._gh_leases     # its keys went back
    assert got["stopped"] is True and got["said"] == "Stopped by you."
    assert child.stops == 1 and other_child.stops == 0 and w.host.running(other["id"])     # other builds go on
    assert sorted(ended) == ["t1", "t2"]                              # every try, through the one teardown
    assert bridge.ended.count(b["id"]) == 1 and bridge.knowledge_ended.count(b["id"]) == 1
    assert other["id"] not in bridge.ended
    assert w.host._ledger(b["id"])._pending == 0.0                   # nothing held against the cap
    after = w.host.view(b["id"])
    states = [(j["run"]["state"], j["run"].get("line")) for j in after["jobs"]]
    assert states == [("held", "Stopped by you."), ("working", states[1][1]), ("held", "Stopped by you.")]
    assert after["stopped"]["by"] == "owner" and after["stopped"]["started"] is True
    assert after["stopped"]["apps"] == []                            # "Job 1" works, but no app of this build is in the Registry
    assert [j["run"].get("heading") for j in after["jobs"]] == ["Stopped by you", None, "Stopped by you"]
    # a step already on its way is refused
    with pytest.raises(service.Refused):
        w.host._build(b["id"])
    # twice: nothing more
    again = w.host.stop_by_owner(b["id"])
    assert again["stopped"] is False and again["said"] == "This build had already ended, so nothing was stopped."
    assert child.stops == 1 and bridge.ended.count(b["id"]) == 1


@pytest.mark.tries_on                          # D231: Check again relaunches a job that has apps to try
def test_check_again_goes_on_with_a_build_she_stopped(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    b, cid = _started(w, ("building",))
    _wire(w, bridge, monkeypatch)
    _running(w, b["id"])
    w.host.stop_by_owner(b["id"])
    with w.host._lock:
        w.host._children.pop(b["id"], None)
    got = w.host.again(b["id"])
    assert got["again"]["state"] == "started" and "stopped" not in got and w.runner.runs[-1] == ("build", b["id"])
    w.host._build(b["id"])                                            # her stop is lifted


def test_a_build_stopped_before_it_started_closes_its_card_and_never_starts(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    st = w.host.settings()
    jobs = [{"name": "Job 0", "does": "Shows the news", "sample_ask": "What is new?"}]
    b = w.host.store.create("daily news", jobs, st)
    b = w.host.store.set_plan(b["id"], {"jobs": [{**jobs[0], "plan": {"candidates": []}}]}, st, "")
    cid = _waiting_card(w, b)
    _wire(w, bridge, monkeypatch)
    assert w.ports.consent_state(cid)["status"] == "pending"
    got = w.host.stop_by_owner(b["id"])
    assert got["stopped"] is True and got["build"]["said"] == "Stopped by you."
    assert w.ports.consent_state(cid)["status"] != "pending"
    assert got["build"]["stopped"]["started"] is False
    with pytest.raises(PermissionError):
        w.host.start(b["id"], cid)
    assert w.runner.runs == []


def _waiting_card(w, b):
    """Her plan card waiting, the jobs as agent_plan writes them (waiting_yes)."""
    covers = {"build": b["id"], "plan_sha": b["plan_sha"], "card": b["card"], "install_hosts": []}
    cid = w.ports.consent_request("package", store.bridge_target(b["id"]), covers, bound={"plan_sha": b["plan_sha"]})

    def fn(x):
        x["consent"]["id"] = cid
        for j in x["jobs"]:
            j["run"]["state"] = "waiting_yes"
    w.host.store.change(b["id"], fn)
    return cid


def _unstarted(w):
    st = w.host.settings()
    jobs = [{"name": "Job 0", "does": "Shows the news", "sample_ask": "What is new?"}]
    b = w.host.store.create("daily news", jobs, st)
    return w.host.store.set_plan(b["id"], {"jobs": [{**jobs[0], "plan": {"candidates": []}}]}, st, "")


def test_a_stop_while_her_plan_card_waits_says_stopped_by_you_everywhere(tmp_path, state, monkeypatch, bridge):
    """Verifier's defect 4: closing the card made the answer listener write "no answer in time" and a "no Yes" chip."""
    w = _world(tmp_path, state)
    b = _unstarted(w)
    cid = _waiting_card(w, b)
    _wire(w, bridge, monkeypatch)
    w.host.stop_by_owner(b["id"])
    v = w.host.view(b["id"])
    assert [(j["run"]["state"], j["run"]["line"], j["run"]["heading"]) for j in v["jobs"]] == [("held", "Stopped by you.", "Stopped by you")]
    assert v["said"] == "Stopped by you." and v["consent"]["said"] == "Stopped by you, so this card is closed."
    assert "no answer" not in str(v["jobs"]).lower() and "got no answer" not in str(v.get("said")).lower()
    summary = next(x for x in w.host.status()["builds"] if x["id"] == b["id"])
    assert summary["stopped"]["by"] == "owner" and summary["stopped"]["started"] is False
    assert w.host.stop_by_owner(b["id"])["stopped"] is False


def test_store_adds_stop_before_the_next_and_their_cards_close(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("planned",))
    card = w.ports.consent_request("package", "store:x", {"x": 1})
    w.host.store.change(b["id"], lambda x: x.update(store_adds={"consent_id": "c", "state": "adding", "owner": "t", "said": [], "line": "",
                                                                "apps": [{"package": "a", "name": "A", "state": "added"},
                                                                         {"package": "b", "name": "B", "state": "asking", "card": card}]}))
    _wire(w, bridge, monkeypatch)
    w.host.stop_by_owner(b["id"])
    rec = w.host.store.read(b["id"])["store_adds"]
    assert rec["state"] == "done" and rec["owner"] == "stopped" and rec["apps"][0]["state"] == "added"
    assert rec["apps"][1]["state"] == "not_added" and w.ports.consent_state(card)["status"] != "pending"
    assert w.host.store.read(b["id"])["stopped"]["apps"] == []     # "A" was never in the Registry: never said as installed


def test_an_ended_build_is_left_as_it_is(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("working", "held"))
    _wire(w, bridge, monkeypatch)
    before = w.host.store.read(b["id"])
    got = w.host.stop_by_owner(b["id"])
    assert got["stopped"] is False and bridge.ended == [] and "stopped" not in w.host.store.read(b["id"])
    assert w.host.store.read(b["id"])["jobs"] == before["jobs"]


def test_the_route_is_hers_and_in_the_contract(tmp_path, state, monkeypatch, bridge):
    w = _world(tmp_path, state)
    b, _ = _started(w, ("building",))
    _wire(w, bridge, monkeypatch)
    client = w.app.test_client()
    path = f"/v1/toolsmith/builds/{b['id']}/stop"
    assert client.post(path).status_code == 401
    tool = w.core.tokens.issue_toolsmith(b["id"])
    assert client.post(path, headers={"Authorization": f"Bearer {tool}"}).status_code == 403
    owner = {"Authorization": "Bearer " + w.core.tokens.issue_owner_key()}
    r = client.post(path, headers=owner)
    assert r.status_code == 200 and r.get_json()["stopped"] is True
    assert client.post("/v1/toolsmith/builds/nope/stop", headers=owner).status_code == 404
    from conftest import REPO
    assert "/v1/toolsmith/builds/{build_id}/stop:" in (REPO / "contracts" / "openapi.yaml").read_text(encoding="utf-8")


# -- the terminal: puffpai stop-build [id], and /stop-build in the chat --------------------------------------------------
def test_the_terminal_stops_one_build_by_its_id_or_the_one_going():
    from puffpai_core import cli, termchat
    from test_d133_dev_cli import Answers, _chat
    builds = {"builds": [{"id": "20261113-010101-aaaaaa", "goal": "news", "jobs": [{"status": "building: x"}]},
                         {"id": "20261113-020202-bbbbbb", "goal": "old", "jobs": [{"status": "working"}]}]}
    stopped = {"stopped": True, "said": "Stopped by you.", "build": {"stopped": {"apps": ["Weather"], "library": 12, "started": True}}}
    api = Answers({"/v1/toolsmith": builds, "/v1/toolsmith/builds/20261113-010101-aaaaaa/stop": stopped})
    chat, out = _chat(api)
    assert chat.command("/stop-build") == 0
    assert api.calls[-1][:2] == ("POST", "/v1/toolsmith/builds/20261113-010101-aaaaaa/stop")
    text = out.getvalue()
    assert 'Build 20261113-010101-aaaaaa "news": Stopped by you.' in text and "Apps it added before the stop: Weather. It stays installed." in text and "It also downloaded 12 items to your library." in text
    assert "Check again on Builder starts its unfinished jobs again." in text
    chat, out = _chat(Answers({"/v1/toolsmith": builds}))
    assert chat.cmd_stop_build("nope") == 1 and "No build has that id." in out.getvalue()
    two = {"builds": builds["builds"] + [{"id": "20261113-030303-cccccc", "goal": "x", "jobs": [{"status": "planned"}]}]}
    chat, out = _chat(Answers({"/v1/toolsmith": two}))
    assert chat.cmd_stop_build("") == 1 and "Say which: /stop-build <id>" in out.getvalue()
    assert any(c["name"] == "stop-build" and c["here"] for c in termchat.all_commands())
    assert cli.build_parser().parse_args(["stop-build", "2026"]).fn is cli._cmd_verb
    assert "stop-build" in cli.build_parser().format_help()


def test_builder_draws_the_model_lines_and_her_stop():
    """tests/js/d212_builder.test.js: the dashboard's Builder on a stand-in page (D209's lines, D212's Stop)."""
    import shutil
    import subprocess
    from conftest import REPO
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    proc = subprocess.run([node, str(REPO / "tests" / "js" / "d212_builder.test.js")], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and proc.stdout.strip() == "ok", proc.stderr


def test_the_window_has_its_own_ask_for_something_new_and_stop_build_by_real_clicks(state, tmp_path, monkeypatch, drawbridge):
    """The window's own Builder: "Ask for something new" (what /build does), and /stop-build in its chat."""
    test_i10a = pytest.importorskip("test_i10a_desktop_clicks")
    if test_i10a.EDGE is None or __import__("os").name != "nt":
        pytest.skip("Windows Job Objects and Microsoft Edge")
    with test_i10a._desktop(state, tmp_path, monkeypatch, complete=True) as b:
        b.js("location.href = '/window/'")
        assert b.wait("document.getElementById('win') && !document.getElementById('win').hidden", 40)
        assert b.wait("!!document.querySelector('[data-rail=building]')", 30)
        b.js("document.querySelector('[data-rail=building]').click()")
        assert b.wait("!!document.querySelector('[data-ask-new=go]') && !!document.querySelector('[data-ask-new=words]')", 30)
        assert "Ask for something new" in b.js("document.querySelector('[data-ask-new]').innerText")
        b.js("(() => { document.getElementById('input').value = '/stop-build'; document.getElementById('composer').requestSubmit(); })()")
        assert b.wait("document.body.innerText.indexOf('No build is going now.') >= 0", 30)


def test_the_terminal_says_her_stop_in_watch_and_plan():
    from puffpai_core import termchat
    from test_d133_dev_cli import Answers, _chat
    b = {"id": "20261113-010101-aaaaaa", "goal": "news", "said": "Stopped by you.", "stopped": {"by": "owner", "started": False},
         "jobs": [{"name": "News", "status": "held", "run": {"heading": "Stopped by you", "line": "Stopped by you."}}]}
    lines = termchat._build_lines(b)
    assert "News: Stopped by you" in lines and not any("Drawbridge" in x or "no answer" in x for x in lines)
    api = Answers({"/v1/toolsmith": {"builds": [b]}, "/v1/consent": {"pending": []}, "/v1/consent/pending": []})
    chat, out = _chat(api)
    chat.cmd_plan("20261113")
    assert "You stopped that build, so its plan card is closed." in out.getvalue()
    chat, out = _chat(Answers({f"/v1/toolsmith/builds/{b['id']}": b}))
    assert chat.watch(b["id"]) == 0
    assert "You stopped this build." in out.getvalue() and "News: Stopped by you" in out.getvalue()
