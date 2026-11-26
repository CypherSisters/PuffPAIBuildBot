"""D182: a build survives a slow brain and a vault lock, and a held job says its real cause.

The lead's dev build: 4 jobs on this computer's model while another program used it heavily. The vault locked as idle
31 minutes in (D153's 60 minutes run from her last real vault use, and a local build makes none), and one ask that
timed out on the Core's side became a bare 500 (``BrainError``), a ``LinkError`` in Toolsmith, and one ``_guarded``
held every job of the goal's conversation with "Drawbridge set an app aside". Fakes only: the suite's fake ports, a
scripted transport, injected clocks, no real model, no real sleep, no keyring."""

import threading

import pytest

from puffpai_core import wiring
from puffpai_core.zone1.vault import Locked
from puffpai_core.zone2.errors import BrainError
from puffpai_core.zone3.toolsmith import agent, held
from puffpai_core.zone3.toolsmith.errors import JobHeld, Refused
from puffpai_core.zone3.toolsmith.link import BASE, BRAIN_WAIT_S, Link
from puffpai_core.zone3.toolsmith_host import service
from test_d153_vault_keeps_open import LiveRunner, _wizard
from toolsmith_fakes import FakePorts, World, flask_transport
from z1kit import FakeClock, make

MIN = 60
CAND = {"ref": "github:example/app-a", "name": "app-a", "url": "https://github.com/example/app-a"}
ANSWER = {"content": [{"type": "text", "text": "ok"}], "stop": "end_turn", "usage": None}
BUSY = (409, {"error": "Your bot's brain did not answer in time.", "kind": "brain_busy", "code": "timed_out"})
PIN_WAIT = (409, {"error": held.VAULT_WAIT_LINE, "kind": "wait_vault", "code": "locked"})


# -- helpers --------------------------------------------------------------------------------------------------------

class Script:
    """A transport whose model and answer routes answer from a list; status writes are kept. Each ask takes *ask_s*
    on the clock, as a real ask that times out would."""

    def __init__(self, clock, answers, ask_s=0.0):
        self.clock, self.answers, self.ask_s = clock, list(answers), ask_s
        self.asks, self.status = 0, []

    def __call__(self, method, path, body, timeout):
        if path.endswith("/status"):
            self.status.append(dict(body or {}))
            return 200, {"ok": True}
        self.asks += 1
        self.clock.advance(self.ask_s)
        got = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return got if isinstance(got, tuple) else (200, got)


class Runner:
    """What ``agent._Hooks`` needs of a Builder: its link, its one slot, settings and sleep (a fake one)."""

    def __init__(self, link, clock):
        self.link, self.slot, self.settings = link, threading.Semaphore(1), {"timing": {"poll_s": 5}}
        self.free_while_waiting = []
        self.clock = clock

    def sleep(self, s):
        got = self.slot.acquire(blocking=False)           # could another job have run in this pause?
        if got:
            self.slot.release()
        self.free_while_waiting.append(got)
        self.clock.advance(s or 1)

    def _write_failed(self, *a):
        pass


def _link(clock, answers, ask_s=0.0):
    tr = Script(clock, answers, ask_s)
    link = Link(tr, "b1", sleep=clock.advance, clock=clock)
    return link, tr


def _hooks(link, clock, jid="b1-0"):
    runner = Runner(link, clock)
    hooks = agent._Hooks(runner, jid)
    return hooks, runner


# -- B: a slow or absent brain --------------------------------------------------------------------------------------

def test_an_ask_that_times_out_twice_then_answers_goes_on_and_frees_the_slot():
    clock = FakeClock()
    link, tr = _link(clock, [BUSY, BUSY, ANSWER], ask_s=180)
    hooks, runner = _hooks(link, clock)
    runner.slot.acquire()                                  # the job's thread holds the build's one slot, as in _guarded
    hooks.now("asking the model what to do next")          # a status write: this thread speaks for this job
    got = link.model_turn("sys", [], [])
    assert got == ANSWER and tr.asks == 3
    nows = [s.get("now") for s in tr.status if "now" in s]
    assert nows.count(held.BRAIN_RETRY_LINE) == 2
    assert runner.free_while_waiting and all(runner.free_while_waiting)   # another job could run in every pause
    assert not any(s.get("state") == "held" for s in tr.status)


def test_a_brain_that_never_answers_holds_after_the_named_total_with_its_words():
    clock = FakeClock()
    link, tr = _link(clock, [BUSY], ask_s=180)
    hooks, runner = _hooks(link, clock)
    runner.slot.acquire()
    hooks.now("asking")
    start = clock()
    with pytest.raises(JobHeld) as got:
        link.model_turn("sys", [], [])
    assert got.value.code == "brain"
    assert got.value.reason == held.BRAIN_GAVE_UP_LINE.format(n=tr.asks)
    assert clock() - start <= BRAIN_WAIT_S + 180           # never past the named total (the last ask included)
    assert tr.asks >= 3


def test_the_pauses_grow_and_her_stop_ends_the_wait():
    clock = FakeClock()
    link, _tr = _link(clock, [BUSY])
    pauses = []
    link.sleep = lambda s: (pauses.append(s), clock.advance(s))
    with pytest.raises(JobHeld):
        link.model_turn("sys", [], [])                     # no job speaks on this thread: plain sleeps
    assert pauses[:4] == [10.0, 30.0, 60.0, 120.0] and set(pauses[4:]) <= {120.0}

    class Stopped:
        def now(self, line): pass
        def wait_for(self, ready, limit): return None
        def stopped(self): return True
    link2, _ = _link(FakeClock(), [BUSY])
    link2.speaking(Stopped())
    with pytest.raises(Refused, match="Stopped by you"):
        link2.model_turn("sys", [], [])


@pytest.fixture
def world(tmp_path, state):
    w = World(tmp_path, state, ports=FakePorts(tmp_path))
    b = w.build_with_yes([CAND])
    w.bid, w.jid = b["id"], b["jobs"][0]["id"]
    w.token = w.core.tokens.issue_toolsmith(w.bid)
    return w


def _raw(w, path, body):
    return flask_transport(w.app, w.token)("POST", BASE + path, body, 30)


def test_the_core_answers_a_busy_brain_typed_and_a_real_error_as_before(world):
    world.ports.local_replies = lambda *a: (_ for _ in ()).throw(BrainError("slow", "timed_out", retry=True))
    status, data = _raw(world, "/model", {"system": "s", "messages": [], "tools": []})
    assert status == 409 and data["kind"] == "brain_busy" and data["code"] == "timed_out"
    assert "BrainError" not in data["error"]
    world.ports.local_replies = lambda *a: (_ for _ in ()).throw(BrainError("no gate", "no_gate"))
    status, _ = _raw(world, "/model", {"system": "s", "messages": [], "tools": []})
    assert status == 500                                   # not a wait: no retry for a refusal or a missing gate


def test_toolsmith_reads_the_busy_answer_as_retryable_through_the_real_route(world):
    calls = {"n": 0}

    def replies(*a):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise BrainError("slow", "timed_out", retry=True)
        return ANSWER
    world.ports.local_replies = replies
    clock = FakeClock()
    link = Link(flask_transport(world.app, world.token), world.bid, sleep=clock.advance, clock=clock)
    assert link.model_turn("s", [], [])["content"] == ANSWER["content"] and calls["n"] == 3


def test_ollama_marks_only_slow_busy_or_unreachable_as_retryable():
    import socket
    import urllib.error
    from puffpai_core.zone2 import ollama

    class Rt(ollama.OllamaRuntime):
        def __init__(self, exc, up=True):
            super().__init__("http://127.0.0.1:1", timeout_s=1)
            self.exc, self.up = exc, up

        def _request(self, *a, **kw):
            raise self.exc

        def is_available(self):
            return self.up
    for exc, retry in [(socket.timeout(), True), (urllib.error.URLError(ConnectionRefusedError()), True),
                       (urllib.error.HTTPError("x", 503, "busy", {}, None), True),
                       (urllib.error.HTTPError("x", 404, "model not found, try pulling", {}, None), False),
                       (urllib.error.HTTPError("x", 400, "does not support tools", {}, None), False)]:
        with pytest.raises(BrainError) as got:
            Rt(exc).chat([], model="m")
        assert got.value.retry is retry, exc


# -- C: the vault and a running build -------------------------------------------------------------------------------

@pytest.fixture
def bot(tmp_path, state):
    clock = FakeClock()
    arch, _bus, events, _code = make(tmp_path / "vaultbot", clock=clock)
    w = World(tmp_path, state, ports=FakePorts(tmp_path))
    w.runner = LiveRunner()
    w.host.runner = w.runner
    w.host._now = clock
    _wizard(state, complete=True)
    arch.vault.hold = wiring.vault_hold(w.core, w.app, now=clock)
    arch.vault.working = wiring.vault_working(w.core, w.app)
    b = w.build_with_yes([CAND])
    w.bid, w.jid = b["id"], b["jobs"][0]["id"]

    class Bot:
        pass
    x = Bot()
    x.w, x.arch, x.clock, x.events = w, arch, clock, events
    return x


def _reasons(b):
    return [m["payload"]["reason"] for m in b.events if m["type"] == "vault.locked"]


def _say(b, state, **more):
    b.w.host.agent_job_status(b.w.bid, b.w.jid, {"state": state, "line": "x", **more})


def test_the_lead_run_locked_31_minutes_in_under_d153_and_stays_open_now(bot):
    """Her last real use at 0; the build starts at 29 minutes. D153 alone: locked at 60, 31 minutes in. Now: the
    build at work keeps it open for as long as it works."""
    bot.clock.advance(29 * MIN)
    bot.w.host._launch("build", bot.w.bid)
    for _ in range(12):                                    # two hours of a working build, a status every 10 minutes
        bot.clock.advance(10 * MIN)
        _say(bot, "building")
        assert bot.arch.vault.watch_once() is False
    assert bot.arch.is_open() and _reasons(bot) == []
    bot.arch.vault.working = None                          # the same run under D153 alone
    assert bot.arch.vault.watch_once() is False            # still within 60 of the last moment seen at work
    bot.clock.advance(60 * MIN)
    assert bot.arch.vault.watch_once() is True and _reasons(bot) == ["idle"]


def test_when_every_job_waits_on_her_the_timer_starts_from_that_moment(bot):
    bot.w.host._launch("build", bot.w.bid)
    bot.clock.advance(70 * MIN)
    _say(bot, "building")
    assert bot.arch.vault.watch_once() is False            # 70 minutes with no use: open, the build works
    _say(bot, "waiting_you")                               # her card: nothing works without her now
    assert bot.w.host.works_now() is False
    bot.clock.advance(59 * MIN)
    assert bot.arch.vault.watch_once() is False            # D153's hold for a live build, from that moment
    bot.clock.advance(1 * MIN)
    assert bot.arch.vault.watch_once() is True and _reasons(bot) == ["idle"]


def test_a_quiet_process_is_not_at_work(bot):
    bot.w.host._launch("build", bot.w.bid)
    _say(bot, "building")
    assert bot.w.host.works_now() is True
    bot.clock.advance(service.WORK_QUIET_S + 1)
    assert bot.w.host.works_now() is False


def test_her_lock_during_a_working_build_locks_at_once(bot):
    bot.w.host._launch("build", bot.w.bid)
    _say(bot, "building")
    bot.arch.lock("owner")
    assert not bot.arch.is_open() and _reasons(bot) == ["owner"]


def test_no_build_and_a_build_that_ended_keep_her_setting(bot):
    bot.clock.advance(5 * MIN)
    assert bot.arch.vault.watch_once() is True             # no build: 5 minutes, as before
    assert bot.w.host.works_now() is False


def test_a_build_that_ends_hands_back_to_her_setting(bot):
    bot.w.host._launch("build", bot.w.bid)
    bot.clock.advance(30 * MIN)
    _say(bot, "building")
    assert bot.arch.vault.watch_once() is False
    bot.w.runner.children[0].finish(0)
    assert bot.w.host.works_now() is False and not bot.w.host._job_states
    bot.clock.advance(5 * MIN)
    assert bot.arch.vault.watch_once() is True             # her 5 minutes from the last moment it worked


def test_safe_mode_and_a_paused_host_hold_nothing(bot):
    bot.w.host._launch("build", bot.w.bid)
    _say(bot, "building")
    bot.w.host._stopping = True
    assert bot.w.host.works_now() is False
    bot.w.host._stopping = False
    bot.arch.vault._safe = "test"
    assert bot.arch.vault._works() is False
    bot.arch.vault._safe = None


def test_a_brain_ask_never_needs_her_vault_even_if_it_locks_mid_ask(tmp_path):
    """The one way a lock could break a local ask: the privacy gate holding a detail as the vault locks. It falls to
    the sealed inbox, as it would have while locked."""
    arch, *_ = make(tmp_path / "v")
    real = arch._find_same

    def lock_then_look(value, label):
        arch.vault.lock("idle")
        return real(value, label)
    arch._find_same = lock_then_look
    ref = arch.hold("415-555-0137", "person.phone")
    assert ref.startswith("h") and not arch.is_open()


def test_a_step_that_needs_the_vault_waits_for_her_pin_and_carries_on(world):
    """A Core step that hit the locked vault answers wait_vault (typed); the job says it waits for her PIN, gives up
    the slot while it waits, and goes on by itself when she unlocks. No job ends on an error."""
    calls = {"n": 0}

    def answer(question, context):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise Locked()
        return "It shows the weather."
    world.ports.answers = answer
    clock = FakeClock()
    link = Link(flask_transport(world.app, world.token), world.bid, sleep=clock.advance, clock=clock)
    hooks, runner = _hooks(link, clock, world.jid)
    runner.slot.acquire()
    hooks.now("proving it")
    assert link.brain_answer("What does it show?", "page") == "It shows the weather."
    run = world.host.view(world.bid)["jobs"][0]["run"]
    assert run["state"] == "building" and run["line"] == held.VAULT_BACK_LINE
    assert all(runner.free_while_waiting)
    states = [s for s in world.host.store.read(world.bid)["jobs"][0]["run"].get("lines") or []]
    assert not any("did not expect" in s for s in states)


def test_the_route_answers_a_locked_vault_typed(world):
    world.ports.answers = lambda q, c: (_ for _ in ()).throw(Locked())
    status, data = _raw(world, "/brain/answer", {"question": "q", "context": "c"})
    assert status == 409 and data["kind"] == "wait_vault" and data["error"] == held.VAULT_WAIT_LINE


# -- A: the held words say the real cause ---------------------------------------------------------------------------

def _builder(transport):
    b = agent.Builder.__new__(agent.Builder)
    b.link = Link(transport, "b1", sleep=lambda s: None)
    b.slot, b.settings = threading.Semaphore(1), {"timing": {"poll_s": 0}}
    return b


@pytest.mark.parametrize("exc, cause, line", [
    (JobHeld("brain", held.BRAIN_GAVE_UP_LINE.format(n=5)), "brain", held.BRAIN_GAVE_UP_LINE.format(n=5)),
    (JobHeld("vault", "x"), "vault", agent.VAULT_HELD_LINE),
    (JobHeld("cap", "Toolsmith reached your cost limit."), "cap", "Toolsmith reached your cost limit."),
    (JobHeld("closed", "The Bridge was closed."), "bridge", "The Bridge was closed."),
    (JobHeld("holds", "Drawbridge set an app aside."), "drawbridge", "Drawbridge set an app aside."),
    (Refused("No."), "other", "No. The job is held. Check again to retry."),
    (RuntimeError("LinkError: BrainError"), "other", held.UNEXPECTED_LINE),
])
def test_each_cause_is_said_with_its_own_words(exc, cause, line):
    tr = Script(FakeClock(), [ANSWER])
    b = _builder(tr)

    def work():
        raise exc
    b._guarded(lambda: [{"id": "b1-0"}, {"id": "b1-1"}], {"try": None}, work)
    held_writes = [s for s in tr.status if s.get("state") == "held"]
    assert [s["cause"] for s in held_writes] == [cause, cause] and held_writes[0]["line"] == line
    assert "LinkError" not in held_writes[0]["line"] and "BrainError" not in held_writes[0]["line"]
    if type(exc) is RuntimeError:
        assert held_writes[0]["detail"] == "RuntimeError"


@pytest.mark.parametrize("cause, heading", [
    ("drawbridge", "Held: Drawbridge set an app aside"), ("brain", held.HEADINGS["brain"]), ("vault", held.HEADINGS["vault"]),
    ("bridge", held.HEADINGS["bridge"]), ("cap", held.HEADINGS["cap"]), ("other", "Held"), ("made-up", "Held")])
def test_the_core_keeps_the_heading_for_the_real_cause_only(world, cause, heading):
    world.host.agent_job_status(world.bid, world.jid, {"state": "held", "line": "l", "cause": cause, "detail": "LinkError"})
    run = world.host.view(world.bid)["jobs"][0]["run"]
    assert run["heading"] == heading and run["detail"] == "LinkError"
    assert ("Drawbridge" in run["heading"]) is (cause == "drawbridge")
    world.host.agent_job_status(world.bid, world.jid, {"state": "building", "line": "l"})
    assert "heading" not in world.host.view(world.bid)["jobs"][0]["run"]


def test_a_detail_that_is_not_a_class_name_is_not_kept(world):
    world.host.agent_job_status(world.bid, world.jid, {"state": "held", "line": "l", "cause": "other",
                                                       "detail": "token Bearer abc and more words"})
    assert "detail" not in world.host.view(world.bid)["jobs"][0]["run"]


# -- D: one line at the top when every job left waits on her ---------------------------------------------------------

def _jobs(*runs):
    return [{"id": f"b-{i}", "run": r} for i, r in enumerate(runs)]


def test_the_top_line_says_once_what_to_do():
    assert held.todo(_jobs({"state": "held", "cause": "other"}, {"state": "held", "cause": "brain"})) == held.TODO_AGAIN
    assert held.todo(_jobs({"state": "waiting_vault"}, {"state": "waiting_vault"})) == held.TODO_UNLOCK
    assert held.todo(_jobs({"state": "held", "cause": "vault"}, {"state": "held"})) == held.TODO_UNLOCK_AGAIN
    assert held.todo(_jobs({"state": "held"}, {"state": "building"})) == ""          # one still works
    assert held.todo(_jobs({"state": "working"}, {"state": "not_yet"})) == ""        # nothing waits on her


def test_the_build_view_carries_the_top_line(world):
    world.host.agent_job_status(world.bid, world.jid, {"state": "held", "line": "l", "cause": "brain"})
    assert world.host.view(world.bid)["todo"] == held.TODO_AGAIN
