"""D192: every program Toolsmith asks for takes the same steps, each once, in one fixed order, by each of the three
routes that start one (``run``, ``start_server`` and the MCP ask, D124): the broker's own deny rules on the line as
asked and the allowlist (``Trials._plan``), then the zone check through the port (``Trials._gate``: her Yes for a place
outside the app), then the program inside the HookGuard (``Trials._guarded``).

The union of the refusal fixtures of both rule passes goes through that path, by all three routes:
- the broker's pass (``test_i2a_kill_and_machine_rules``: stops by name, stops that can't be checked, stops of a
  process that is not the try's own, changes to the computer) with the zone port allowing everything (X23: they hold
  "with Toolsmith's own check turned off");
- the zone port's own rules (paths: the vault, the bot's own folder, another app, sign-in keys, written plainly and
  with a variable to fill in) with the real zone behind the port.

Nothing here starts a shell or stops a real process: each refused line names a program that does not exist or never
runs, and the allowed program is the try's own Python running a file that only prints.
"""

from __future__ import annotations

import os
import sys

import pytest

from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.toolsmith_host import allowlist
from toolsmith_fakes import FIXTURES, World, make_venv
from test_i2a_kill_and_machine_rules import BY_NAME, MACHINE, NOT_OURS, UNCHECKABLE, RealZonePorts, _checked_try

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")

BROKER_PASS = [*BY_NAME, *UNCHECKABLE, *NOT_OURS, *MACHINE]


def _routes(link, try_id, world, monkeypatch):
    """The three Toolsmith routes that start a program. The MCP ask is a cloud build's
    (D124): this build counts as one, which changes nothing else here."""
    monkeypatch.setattr(world.host, "_cloud_for", lambda *a, **k: True)
    return {"run": lambda r: link.try_run(try_id, r),
            "start": lambda r: link.try_start(try_id, r),
            "mcp": lambda r: link.try_mcp(try_id, r, "", {})}


def _not_run(got):
    return not got.get("ok") and "exit" not in got and "pid" not in got and "tools" not in got


def _broker_line(command, rec):
    """What the broker's pass says for *command* as the Core reads it: the parser's own refusal when it is not one
    plain program line, else the zone's deny rules on that line (with this try's own job pids)."""
    try:
        line = allowlist.request_from(command).line()
    except allowlist.Refusal as exc:
        return exc.said
    return (tz.process_refusal(line, rec.broker.own_pids())
            or tz.machine_refusal(line, folder=str(rec.folder), cwd=str(rec.folder)))


@pytest.fixture
def plain_world(tmp_path, state):
    """The fake zone port allows everything: only the broker's own pass stands between a line and a run."""
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


@pytest.fixture
def real_world(tmp_path, state):
    w = World(tmp_path, state, ports=RealZonePorts(tmp_path))
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_broker_pass_refuses_its_whole_list_by_every_route_with_the_zone_port_off(plain_world, monkeypatch):
    _b, link, try_id, rec = _checked_try(plain_world)
    for route, call in _routes(link, try_id, plain_world, monkeypatch).items():
        for command in BROKER_PASS:
            want = _broker_line(command, rec)
            assert want, ("each fixture is refused by the broker's pass", command)
            got = call(command)
            assert _not_run(got) and got.get("refused"), (route, command, got)
            assert got["said"] == want, (route, command, got["said"], want)
    assert not rec.broker.started, "nothing was started"
    reached = [v for k, v in plain_world.ports.zone_calls if k == "command"]
    assert reached == ["python -m venv --without-pip .venv"], ("a line the broker refused never reaches the port", reached)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_zone_port_pass_refuses_paths_by_every_route(real_world, state, monkeypatch):
    _b, link, try_id, rec = _checked_try(real_world)
    assert link.try_write(try_id, "p.py", "print(1)\n")["ok"]
    vault = state / "vault"
    vault.mkdir(parents=True, exist_ok=True)
    places = [(str(vault / "x"), tz.VAULT), (str(state / "settings" / "toolsmith_model.json"), tz.STATE),
              (str(state / "packages" / "freshtable" / ".env"), tz.OTHER_APP)]
    if os.name == "nt":
        places.append(("%USERPROFILE%\\.ssh\\id_rsa", tz.KEYS))      # filled in by the zone before it is judged
    for route, call in _routes(link, try_id, real_world, monkeypatch).items():
        for path, category in places:
            got = call({"program": "python", "args": ["p.py", path]})
            assert _not_run(got), (route, path, got)
            assert got["said"] == tz.refused_line(category), (route, path, got["said"])
    assert link.try_run(try_id, {"program": "python", "args": ["p.py"]})["ok"], "the same program alone runs"


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_card_for_a_place_outside_comes_only_after_the_allowlist(plain_world):
    _b, link, try_id, rec = _checked_try(plain_world)
    plain_world.ports.zone_ask = ["SOMEWHERE_OUTSIDE"]
    assert link.try_write(try_id, "p.py", "print(1)\n")["ok"]
    before = len(plain_world.ports.checklist.steps)
    refused = link.try_run(try_id, {"program": "not-a-program-here", "args": ["SOMEWHERE_OUTSIDE"]})
    assert _not_run(refused) and refused.get("not_run"), refused
    assert len(plain_world.ports.checklist.steps) == before, "a program the allowlist refuses raises no card"
    asked = link.try_run(try_id, {"program": "python", "args": ["p.py", "SOMEWHERE_OUTSIDE"]})
    assert _not_run(asked) and asked.get("ask"), asked
    assert len(plain_world.ports.checklist.steps) == before + 1, "an allowed program's outside place asks her once"


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_each_route_takes_the_same_steps_once_in_the_same_order(plain_world, monkeypatch):
    _b, link, try_id, rec = _checked_try(plain_world)
    trials = plain_world.host.trials
    seen: list = []

    def spy(name):
        real = getattr(trials, name)

        def step(*a, **k):
            seen.append(name)
            return real(*a, **k)
        monkeypatch.setattr(trials, name, step)
    for name in ("_plan", "_gate", "_guarded"):
        spy(name)
    assert link.try_write(try_id, "p.py", "print(1)\n")["ok"]
    for route, call in _routes(link, try_id, plain_world, monkeypatch).items():
        seen.clear()
        call({"program": "python", "args": ["p.py"]})
        assert seen == ["_plan", "_gate", "_guarded"], (route, seen)
        seen.clear()
        refused = call("setx PUFFPAI_TEST_NEVER 1")                  # the broker's pass: no gate, no guard
        assert _not_run(refused) and seen == ["_plan"], (route, seen)
    seen.clear()
    make_venv(link, try_id)                                           # the .venv step is a command too
    assert seen == ["_plan", "_gate", "_guarded"], seen
