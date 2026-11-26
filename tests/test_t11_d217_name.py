"""D217 (second part): an installed compose app never joins a Docker project it does not own, and ``puffpai uninstall``
lists what it leaves in Docker. Fakes only; the real-Docker proof is ``test_t11_d217_live.py`` (vi)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import yes
from puffpai_core.packages.manager import AddError
from puffpai_core.steward import steward as steward_mod
from puffpai_core.steward.steward import StewardError
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl

FIELDS = (dl.OWNER, dl.BOT, dl.PACKAGE, dl.INSTALL, cv.PROJECT)


from d217_docker_fake import Docker as _Fake  # noqa: E402


def Docker(containers=None, networks=None, volumes=None, fail=False):
    """{name: labels} for each kind, as these tests write them; ``fail``: Docker does not answer."""
    return _Fake(volumes=volumes, networks=networks,
                 containers={n: {"labels": lab, "name": n} for n, lab in (containers or {}).items()},
                 fail={"all"} if fail else ())


def own(pkg="notes", bot="mybot", install="myid", project=None):
    out = {dl.OWNER: "1", dl.BOT: bot, dl.PACKAGE: pkg, cv.PROJECT: project or f"puffpai-{pkg}"}
    if install:
        out[dl.INSTALL] = install
    return out


# -- the rule -----------------------------------------------------------------------------------------------------------

def test_only_this_apps_own_parts_or_nothing_is_free():
    assert cv.foreign(Docker(), "docker", "notes", "mybot", "myid") == []
    d = Docker(containers={"puffpai-notes-web-1": own()}, networks={"pp-notes-inner": own()},
               volumes={"puffpai-notes_data": own(install="")})          # a volume made before install ids: still its own
    assert cv.foreign(d, "docker", "notes", "mybot", "myid") == []
    assert d.changes() == []                                              # read-only: list calls only


@pytest.mark.parametrize("kind, name, labels", [
    ("containers", "puffpai-notes-db-1", {cv.PROJECT: "puffpai-notes"}),                 # her own compose project
    ("networks", "puffpai-notes_default", {cv.PROJECT: "puffpai-notes"}),
    ("volumes", "puffpai-notes_pgdata", {cv.PROJECT: "puffpai-notes"}),
    ("volumes", "puffpai-notes_data", own(bot="otherbot")),                             # another bot of hers
    ("volumes", "puffpai-notes_data", own(pkg="other", project="puffpai-notes")),
    ("containers", "puffpai-notes-web-1", own(install="another-bots-id")),
    ("volumes", "puffpai-notes_x", {}),                                                  # hand-made, the colliding name
    ("volumes", "puffpai-notes_y", {cv.PROJECT: "theirs"}),                              # another project took that name
])
def test_anything_else_with_that_name_refuses(kind, name, labels):
    d = Docker(**{kind: {name: labels}})
    assert cv.foreign(d, "docker", "notes", "mybot", "myid") == [f"{kind.rstrip('s')} {name}"]
    assert d.changes() == []


def test_another_buildbot_apps_volume_that_only_shares_the_start_of_the_name_is_not_a_collision():
    d = Docker(volumes={"puffpai-notes_x_data": own(pkg="notes_x")})       # app "notes_x", its own project label
    assert cv.foreign(d, "docker", "notes", "mybot", "myid") == []


def test_docker_silent_is_not_free():
    assert cv.foreign(Docker(fail=True), "docker", "notes", "mybot") is None


# -- Steward: start, set up and stop never run compose on a name it does not own ---------------------------------------

@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


def test_steward_says_why_and_touches_nothing(quiet, monkeypatch):
    s = quiet.steward
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, *a, **k: "docker")
    s.docker_runner = Docker(containers={"puffpai-notes-db-1": {cv.PROJECT: "puffpai-notes"}})
    line = s.docker_name_taken("notes", "Notes", "started")
    assert line == ("Something else on this computer already uses the Docker name puffpai-notes, and it is not this app. "
                    "So Notes was not started, and nothing of the other one was touched.")
    s.docker_runner = Docker(fail=True)
    assert "Docker did not answer" in s.docker_name_taken("notes", "Notes", "started")
    s.docker_runner = Docker()
    assert s.docker_name_taken("notes", "Notes", "started") == ""


def test_start_setup_and_stop_refuse_before_any_compose_call(quiet, monkeypatch, tmp_path):
    s = quiet.steward
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, *a, **k: "docker")
    ran = []
    monkeypatch.setattr(steward_mod.jobs, "run", lambda argv, *a, **k: ran.append(argv) or 0)
    s.docker_runner = Docker(volumes={"puffpai-notes_data": {cv.PROJECT: "puffpai-notes"}})
    m = {"name": "Notes", "run": {"default": {"type": "docker_compose", "file": "compose.yaml"}}}
    with pytest.raises(StewardError) as e:
        s._compose_up("notes", tmp_path, m, m["run"]["default"], {}, 18000, None)
    assert "was not started" in str(e.value)
    with pytest.raises(StewardError) as e:
        s._docker_parts("notes", tmp_path, m, m["run"]["default"])
    assert "was not set up" in str(e.value)
    s._running["notes"] = steward_mod.Running("notes", "docker_compose", 18000, None, 0.0,
                                              compose=["docker", "compose", "-p", "puffpai-notes"])
    # D217 (item 5): no compose down on a name it does not own; only its own provable containers stop (none here)
    assert s.stop("notes") is True
    assert ran == []


# -- the Package Manager: told at add, and Remove leaves Docker alone ----------------------------------------------------

def _compose_folder(root: Path, pkg: str) -> Path:
    src = root / pkg
    src.mkdir(parents=True)
    (src / "compose.yaml").write_text("services:\n  web: {image: x/web}\n", encoding="utf-8")
    (src / "puffpai.json").write_text(json.dumps({
        "schema": "puffpai-package/1", "id": pkg, "kind": "app", "name": "Notes App", "version": "0.1.0",
        "description": "A tiny Docker app.", "author": "test", "license": "MIT",
        "run": {"default": {"type": "docker_compose", "file": "compose.yaml"}},
        "needs": {"hardware": {"docker": True}},
        "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
        "ui": {"pages": [{"id": "main", "title": "Notes", "url": "http://127.0.0.1:{port}/", "show": "new_tab"}]},
        "consent": "A tiny Docker app."}), encoding="utf-8")
    return src


def test_an_add_is_refused_before_installing(quiet, drawbridge, tmp_path, monkeypatch):
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, *a, **k: "docker")
    quiet.steward.docker_runner = Docker(containers={"puffpai-notes-db-1": {cv.PROJECT: "puffpai-notes"}})
    with pytest.raises(AddError) as e:
        quiet.packages.add(str(_compose_folder(tmp_path, "notes")))
    assert any("So Notes App was not added, and nothing of the other one was touched." in p for p in e.value.problems), \
        e.value.problems
    assert quiet.registry.get("notes") is None


def test_remove_with_delete_leaves_a_shared_name_alone(quiet, drawbridge, hello_copy, state, monkeypatch):
    yes(quiet, quiet.packages.add(str(hello_copy)))
    real = quiet.steward.manifest
    monkeypatch.setattr(quiet.steward, "manifest", lambda id: {**real(id), "run": {"default": {
        "type": "docker_compose", "file": "compose.yaml"}}})
    import shutil as _sh
    monkeypatch.setattr(_sh, "which", lambda name, *a, **k: "docker" if "docker" in name else None)
    d = Docker(containers={"puffpai-hello-tool-db-1": {cv.PROJECT: "puffpai-hello-tool"}},
               volumes={"puffpai-hello-tool_data": own(pkg="hello-tool", bot=Path(state).name, install="")})
    quiet.packages.docker_runner = d
    out = quiet.packages.remove("hello-tool", keep_data="delete")
    # D217 (item 5): no BuildBot label on any of it (an app from before D191 looks the same): said as it is
    assert out["removed"] and out["docker_taken"] and out["said"] == ("Hello Tool is removed. " + cv.CANT_TELL.format(
        id="hello-tool", app="Hello Tool"))
    assert d.changes() == []


# -- a try picks another id when the Docker name is taken ---------------------------------------------------------------

def test_a_found_compose_app_gets_the_next_id_whose_docker_name_is_free(tmp_path):
    from puffpai_core.zone3.toolsmith_host import allowlist, trials as trials_mod
    staging = tmp_path / "s"
    staging.mkdir()
    (staging / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    d = Docker(containers={"puffpai-notes-db-1": {cv.PROJECT: "puffpai-notes"}},
               volumes={"puffpai-notes-2_data": {}})
    fake = SimpleNamespace(ports=SimpleNamespace(docker_runner=d), host=SimpleNamespace(state=tmp_path / "bot"))
    import pytest as _p
    mp = _p.MonkeyPatch()
    mp.setattr(allowlist, "known_docker", lambda: "docker")
    try:
        got = trials_mod.Trials._docker_names_taken(fake, SimpleNamespace(staging=staging), "notes")
    finally:
        mp.undo()
    assert got == {"notes", "notes-2"} and d.changes() == []
    (staging / "compose.yaml").unlink()
    assert trials_mod.Trials._docker_names_taken(fake, SimpleNamespace(staging=staging), "notes") == set()


# -- puffpai uninstall lists what it leaves in Docker ----------------------------------------------------------------

def test_uninstall_lists_this_bots_docker_parts_and_removes_nothing():
    rows = {"ps": "puffpai-notes-web-1\tmyid\nother-web\tanother\n", "network": "pp-notes-inner\tmyid\n",
            "volume": "puffpai-notes_data\t\n"}
    calls = []

    def fake(argv, **kw):
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, rows[argv[1]], "")
    found = dl.owned("mybot", "myid", runner=fake, docker="docker")
    assert found == {"container": ["puffpai-notes-web-1"], "network": ["pp-notes-inner"], "volume": ["puffpai-notes_data"]}
    assert all(c[0] == "ps" or c[1] == "ls" for c in calls)
    lines = dl.left_lines(found, "mybot")
    assert lines[0] == ("These Docker parts of your bot are still on this computer: containers puffpai-notes-web-1; "
                        "networks pp-notes-inner; volumes puffpai-notes_data.")
    assert lines[1] == ("Remove them with: docker rm -f puffpai-notes-web-1; docker network rm pp-notes-inner; "
                        "docker volume rm puffpai-notes_data")
    assert lines[2] == dl.VOLUME_WARNING
    assert dl.left_lines({}, "mybot") == [] and "did not answer" in dl.left_lines(None, "mybot")[0]
