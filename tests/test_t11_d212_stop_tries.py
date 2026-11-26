"""D212 with real tries: her Stop on a build ends a boxed try's Docker box (every container, network and volume, a
recording Docker) and a native try's own running program (a real process, by the try's own job objects), and the try
folders go as a failed try's do. Uses D193's world and stand-in Docker."""

from __future__ import annotations

import sys
import time

import pytest

from test_d193_try_box import FakeDocker, _open, world  # noqa: F401 - the fixture
from puffpai_core.zone3.toolsmith_host import try_box

PY = r".venv\Scripts\python" if sys.platform == "win32" else ".venv/bin/python"


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_her_stop_takes_a_boxed_try_down_whole(world):  # noqa: F811
    d = FakeDocker()
    world.ports.box_engine = lambda: ""
    world.ports.box_runner = d
    b, rec = _open(world, box=True)
    world.host.trials.check(rec)
    assert rec.box is not None and rec.box.is_up
    folder = rec.folder
    got = world.host.stop_by_owner(b["id"])
    assert got["stopped"] is True and rec.ended and not folder.exists()
    calls = d.joined()
    # D217: removed by its ID after its own labels were read (the fake's IDs are id-<name>)
    assert f"network rm id-{rec.box.inner}" in calls and f"volume rm -f {rec.box.venv_vol}" in calls
    assert world.host.trials.of_build(b["id"]) == []


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_her_stop_ends_a_native_trys_running_program(world):  # noqa: F811
    world.ports.box_engine = lambda: try_box.NOT_ANSWERING
    b, rec = _open(world, box=False)
    world.host.trials.check(rec)
    assert world.host.trials.run(rec, {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]}).get("ok")
    assert world.host.trials.write(rec, "wait.py", "import time\ntime.sleep(120)\n").get("ok")
    started = world.host.trials.start(rec, {"program": PY, "args": ["wait.py"]})
    assert started.get("ok"), started
    assert rec.broker is not None and rec.broker.alive()
    folder = rec.folder
    world.host.stop_by_owner(b["id"])
    end = time.monotonic() + 15
    while rec.broker.alive() and time.monotonic() < end:
        time.sleep(0.1)
    assert rec.broker.alive() == [] and rec.ended and not folder.exists()
