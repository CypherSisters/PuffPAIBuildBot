"""D217: a try never reads, mounts or removes a Docker volume that it did not create itself in this try.

Fakes only (a small Docker stand-in that answers by labels): no real Docker. The real-Docker proofs are in
``test_t11_d217_live.py``."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import yes
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone
from puffpai_core.zone3.toolsmith_host import allowlist, trials as trials_mod

P = "puffpai-try-notes-0a1b2c3d"
OWN = {dl.OWNER: "1", dl.BOT: "mybot", dl.PACKAGE: "notes", dl.ROLE: "app"}


from d217_docker_fake import Docker  # noqa: E402  (D217: one format-aware stand-in for both files)


def _try_vol(project=P, **extra):
    return {cv.PROJECT: project, **OWN, **extra}


# -- the project name ---------------------------------------------------------------------------------------------------

def test_a_try_gets_its_own_project_that_no_installed_app_can_have():
    a, b = cv.try_project("notes"), cv.try_project("notes")
    assert a != b and a.startswith("puffpai-try-notes-") and len(a) == len("puffpai-try-notes-") + 8
    assert cv.is_try_project(a) and not cv.is_try_project("puffpai-notes") and not cv.is_try_project("puffpai-business")
    with pytest.raises(ValueError):
        cv.try_project("Bad Id")


def test_no_package_may_take_an_id_shaped_like_a_try():
    m = {"schema": "puffpai-package/1", "id": "try-notes", "kind": "tool", "name": "x", "version": "1.0.0",
         "description": "x", "provides_tools": []}
    assert any("shape BuildBot gives its own tries (try-...)" in p for p in manifest_mod.validate(m))
    assert not any("tries" in p for p in manifest_mod.validate({**m, "id": "tryout"}))
    assert trials_mod._slug("Try Hard") == "app-try-hard" and trials_mod._slug("tryout") == "tryout"


# -- a try's end: only what it made ------------------------------------------------------------------------------------

def test_a_try_end_takes_its_containers_with_their_anonymous_volumes_and_only_its_own_named_ones():
    d = Docker(volumes={"puffpai-notes_data": {cv.PROJECT: "puffpai-notes", **OWN},       # an uninstalled app's data
                        "puffpai-business_postgres_data": {cv.PROJECT: "puffpai-business"},   # her own stack
                        f"{P}_data": _try_vol(),                                       # made by this try
                        f"{P}_old": _try_vol(),                                        # there before (in the record)
                        f"{P}_used": _try_vol(),                                       # someone else mounts it
                        f"{P}_other": _try_vol(**{dl.INSTALL: "another-bots-id"}),
                        f"{P}_unlabelled": {cv.PROJECT: P},
                        "abc_anon": {}},
               containers={"aaa111bbb222": {"labels": {cv.PROJECT: P}, "volumes": [f"{P}_data", "abc_anon"],
                                            "anon": ["abc_anon"]},
                           "ccc333ddd444": {"labels": {cv.PROJECT: "someone"}, "volumes": [f"{P}_used"]}},
               networks={"fff000fff000": {cv.PROJECT: P}, "eee000eee000": {cv.PROJECT: "puffpai-notes"}})
    before = ["puffpai-notes_data", "puffpai-business_postgres_data", f"{P}_old"]
    assert cv.take_down_containers(d, "docker", P) == ["container aaa111bbb222"]
    removed, settled = cv.finish(d, "docker", P, before, install="mine")
    assert settled and sorted(removed) == ["network fff000fff000", f"volume {P}_data"]
    assert set(d.volumes) == {"puffpai-notes_data", "puffpai-business_postgres_data", f"{P}_old", f"{P}_used",
                              f"{P}_other", f"{P}_unlabelled"}
    assert "eee000eee000" in d.networks and "ccc333ddd444" in d.containers


def test_an_anonymous_volume_docker_left_after_rm_v_goes_only_when_nothing_uses_it():
    a, b = "a" * 64, "b" * 64
    d = Docker(volumes={a: {}, b: {}},
               containers={"aaa111bbb222": {"labels": {cv.PROJECT: P}, "volumes": [a, b], "anon": [a, b]},
                           "ccc333ddd444": {"labels": {cv.PROJECT: "puffpai-business"}, "volumes": [b]}})
    d.slow = {a, b}
    got = cv.take_down_containers(d, "docker", P)
    assert got == ["container aaa111bbb222", f"volume {a}"] and a not in d.volumes and b in d.volumes


def test_with_no_record_of_what_was_there_no_named_volume_goes():
    d = Docker(volumes={f"{P}_data": _try_vol()})
    removed, settled = cv.finish(d, "docker", P, None)
    assert removed == [] and settled and f"{P}_data" in d.volumes
    assert not any(c[:2] == ["volume", "rm"] for c in d.calls)


@pytest.mark.parametrize("project", ["puffpai-notes", "puffpai-business", "n8n", "", "puffpai-try-notes"])
def test_nothing_is_done_for_a_project_that_is_not_a_try(project):
    d = Docker(volumes={f"{project}_data": {cv.PROJECT: project, **OWN}},
               containers={"aaa111bbb222": {"labels": {cv.PROJECT: project}, "volumes": []}})
    assert cv.take_down_containers(d, "docker", project) == []
    assert cv.finish(d, "docker", project, []) == ([], True)
    assert d.calls == []


def test_docker_not_answering_keeps_the_record_for_the_next_sweep():
    d = Docker(volumes={f"{P}_data": _try_vol()}, fail={"volume"})
    removed, settled = cv.finish(d, "docker", P, [])
    assert removed == [] and settled is False


# -- the Core's record survives a hard stop ----------------------------------------------------------------------------

def test_the_ledger_keeps_open_tries_and_the_sweep_ends_only_recorded_ones(tmp_path):
    led = cv.Ledger(tmp_path / "toolsmith" / cv.LEDGER)
    other = "puffpai-try-web-11111111"
    live = "puffpai-try-live-22222222"
    led.add(P, ["keep_me"], "b1")
    led.add(other, None, "b2")
    led.add(live, [], "b1")
    led.add("puffpai-notes", [], "b1")                    # never recorded: not a try's project
    assert set(led.entries()) == {P, other, live}
    d = Docker(volumes={f"{P}_data": _try_vol(), "keep_me": _try_vol(), f"{other}_data": _try_vol(other),
                        f"{live}_data": _try_vol(live)})
    got = cv.sweep(led, d, "docker", "", build="b1", live=[live])
    assert got == [f"volume {P}_data"] and "keep_me" in d.volumes and f"{live}_data" in d.volumes
    assert set(led.entries()) == {other, live}            # its entry is done; another build's and an open one stay
    cv.sweep(led, d, "docker", "", live=[live])
    assert f"{other}_data" in d.volumes                    # recorded with no "before": no named volume goes
    assert set(led.entries()) == {live}


# -- rule 3: a volume that is not its own --------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"name": "puffpai-business_postgres_data"}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"external": True}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"external": {"name": "theirs"}}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"driver": "nfs"}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}},
     "volumes": {"d": {"driver_opts": {"type": "none", "o": "bind", "device": "C:/Users"}}}},
    {"services": {"web": {"image": "x", "volumes": ["theirs_data:/d"]}}},
    {"services": {"web": {"image": "x", "volumes": [{"type": "volume", "source": "theirs_data", "target": "/d"}]}}},
    {"services": {"web": {"image": "x", "volumes_from": ["container:puffpai-postgres"]}}},
    {"services": {"web": {"image": "x", "volumes_from": ["db"]}}},
    # D217 round seven (the lead's decision): any driver_opts, even tmpfs (overlay ignores the device)
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"driver": "local",
                                                                                 "driver_opts": {"device": "tmpfs"}}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}},
     "volumes": {"d": {"driver_opts": {"type": "overlay", "device": "tmpfs", "o": "lowerdir=/run/desktop/mnt/host/c/x"}}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}},
     "volumes": {"d": {"driver_opts": {"type": "cifs", "device": "tmpfs", "o": "unc=//host/share"}}}},
])
def test_a_volume_that_is_not_its_own_is_refused_as_written(model):
    assert cv.not_own(model)


@pytest.mark.parametrize("model", [
    {"services": {"web": {"image": "x", "volumes": ["d:/d", "./site:/site:ro", "/anon", "C:\\x\\y:/z"]}},
     "volumes": {"d": None}},
    {"services": {"web": {"image": "x", "volumes": [{"type": "volume", "target": "/anon"},
                                                    {"type": "bind", "source": "./x", "target": "/x"}]},
                  "db": {"image": "y", "volumes_from": ["web:ro"]}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"external": False}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"driver": "local"}}},
])
def test_its_own_volumes_pass(model):
    assert not cv.not_own(model)


def test_on_dockers_resolved_model_only_the_projects_own_name_passes():
    model = {"name": "pp-wallcheck-1a2b3c4d", "services": {"web": {"image": "x", "volumes": [
        {"type": "volume", "source": "data", "target": "/d"}]}}, "volumes": {"data": {"name": "pp-wallcheck-1a2b3c4d_data"}}}
    assert not cv.not_own(model, project="pp-wallcheck-1a2b3c4d")
    model["volumes"]["data"]["name"] = "puffpai-business_postgres_data"
    assert cv.not_own(model, project="pp-wallcheck-1a2b3c4d")


def test_the_wall_refuses_it_for_a_try_and_for_an_install(tmp_path):
    model = {"name": "pp-wallcheck-1a2b3c4d", "services": {"web": {"image": "x", "volumes": [
        {"type": "volume", "source": "d", "target": "/d"}]}}, "volumes": {"d": {"name": "vfi-victimproj_data"}}}
    assert dw.check(model, tmp_path, trying=True)[0] == [cv.NOT_OWN_TRY]
    assert dw.check(model, tmp_path)[0] == [cv.NOT_OWN_APP]
    assert cv.NOT_OWN_TRY == "This app's Docker file asks for a storage volume that is not its own, so it was not tried."
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, tmp_path / "compose.yaml", proxy_url="http://u:p@127.0.0.1:8421", model=model,
                    trying=True)
    assert e.value.problems == [cv.NOT_OWN_TRY]


def test_the_wall_reads_the_file_as_a_throwaway_project_so_a_name_can_never_pass_as_its_own(tmp_path):
    (tmp_path / "compose.yaml").write_text("services: {web: {image: x}}\n", encoding="utf-8")
    seen = []

    def runner(argv, **kw):
        seen.append(argv)
        p = argv[argv.index("-p") + 1]
        return subprocess.CompletedProcess(argv, 0, json.dumps({"name": p, "services": {"web": {"image": "x"}},
                                                                "volumes": {"d": {"name": f"{p}_d"}}}), "")
    got = dw.load_model(tmp_path / "compose.yaml", runner=runner)
    assert seen[0][:3] == ["docker", "compose", "-p"] and seen[0][3].startswith("pp-wallcheck-")
    assert got["name"] == seen[0][3] and not cv.not_own(got, project=got["name"])
    dw.load_model(tmp_path / "compose.yaml", runner=runner)
    assert seen[1][3] != seen[0][3]                        # random each time: a file can't name it in advance


def test_without_docker_the_file_is_never_read_another_way(tmp_path):
    """D217 round eight (the lead's decision): no fallback reader; without Docker the wall refuses in plain words."""
    (tmp_path / "compose.yaml").write_text("name: victim\nservices:\n  web: {image: x, volumes: ['d:/d']}\n"
                                           "volumes:\n  d: {name: victim_d}\n", encoding="utf-8")

    def none(argv, **kw):
        raise OSError("no docker")
    with pytest.raises(dw.WallRefused) as e:
        dw.load_model(tmp_path / "compose.yaml", runner=none, trying=True)
    assert e.value.problems[0].startswith("Docker could not read this app's Docker file, so it was not tried")


@pytest.mark.parametrize("tail, refused", [
    ("volumes:\n  data:\n    name: puffpai-business_postgres_data\n", True),
    ("volumes:\n  data:\n    external: true\n", True),
    ("volumes:\n  other:\n", True),                                     # data is not declared in this file
    ("volumes:\n  data:\n", False)])
def test_the_zone_check_refuses_it_before_docker_runs(tmp_path, tail, refused):
    app = tmp_path / "state" / "packages" / "notes"
    app.mkdir(parents=True)
    text = "services:\n  web:\n    image: x\n    volumes:\n      - data:/d\n      - ./site:/site\n" + tail
    got = toolsmith_zone.check(text, folder=str(app), kind="compose", cwd=str(app))
    assert (got.verdict, got.line) == (("deny", cv.NOT_OWN_TRY) if refused else ("allow", got.line))


def test_a_try_may_not_hand_compose_an_env_file_of_its_own():
    with pytest.raises(allowlist.Refusal) as e:
        allowlist.compose_rest(["--env-file", "evil.env", "up", "-d"])
    assert e.value.said == allowlist.COMPOSE_GLOBAL_LINE
    with pytest.raises(allowlist.Refusal):
        allowlist.compose_rest(["--env-file=evil.env", "up", "-d"])
    # round four: --profile <name> is the one global option a try may give (the Core re-emits it)
    assert allowlist.compose_rest(["--profile", "web", "up", "-d"]) == ["--profile", "web", "up", "-d"]
    assert allowlist.compose_rest(["up", "-d"]) == ["up", "-d"]


# -- the try's own calls, through the Core's Trials ----------------------------------------------------------------------

def _compose_try(world, tmp_path):
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    (t.folder / "compose.yaml").write_text("services:\n  web:\n    image: x\n", encoding="utf-8")
    world.ports.docker_wall = True
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}   # never real Docker
    return t, rec


@pytest.fixture
def world(tmp_path, state):
    from toolsmith_fakes import FIXTURES, World
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_every_compose_call_of_a_try_uses_its_one_recorded_project(world, tmp_path):
    t, rec = _compose_try(world, tmp_path)
    d = Docker(volumes={"puffpai-business_postgres_data": {}, "n8n_n8n_data": {}})
    world.ports.docker_runner = d
    a, _ = world.host.trials._compose(rec, ["up", "-d"])
    b, _ = world.host.trials._compose(rec, ["logs"])
    project = rec.compose["project"]
    assert a[3] == b[3] == project and cv.is_try_project(project) and project.startswith(f"puffpai-try-{rec.pkg_id}-")
    assert rec.compose["before"] == ["n8n_n8n_data", "puffpai-business_postgres_data"]
    assert sum(c[:2] == ["volume", "ls"] for c in d.calls) == 1              # recorded once, before anything ran
    led = cv.Ledger(world.host.state / "toolsmith" / cv.LEDGER).entries()
    assert led[project]["before"] == rec.compose["before"] and led[project]["build"] == rec.build_id
    assert project in world.host.trials.compose_projects()
    # its end: containers first (rm -f -v by its label), plain down, then only its own named volumes; the record goes
    d.volumes[f"{project}_db"] = _try_vol(project, **{dl.BOT: "x"})
    world.host.trials.end(rec)
    assert "puffpai-business_postgres_data" in d.volumes and f"{project}_db" not in d.volumes
    assert project not in cv.Ledger(world.host.state / "toolsmith" / cv.LEDGER).entries()


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_toolsmith_hears_the_project_and_files_never_her_volume_names(world, tmp_path, monkeypatch):
    t, rec = _compose_try(world, tmp_path)
    world.ports.docker_runner = Docker(volumes={"puffpai-business_postgres_data": {}})
    planned = SimpleNamespace(kind="compose", rest=["up", "-d"], line="docker compose up -d", cwd=rec.folder, argv=[])
    monkeypatch.setattr(world.host.trials, "_plan", lambda rec, req, port=None: planned)
    world.host.trials._compose(rec, ["up", "-d"])
    monkeypatch.setattr(world.host.trials, "_gate", lambda *a, **k: None)
    monkeypatch.setattr(world.host.trials, "_guarded", lambda rec, go: {"ok": True, "exit": 0, "said": "Started."})
    monkeypatch.setattr(trials_mod.setup_programs, "ask", lambda *a, **k: None)
    got = world.host.trials.run(rec, {"program": "docker", "args": ["compose", "up", "-d"]})
    assert got["compose"] == {"project": rec.compose["project"], "files": rec.compose["files"]}
    assert "puffpai-business" not in json.dumps(got)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_model_written_file_naming_another_projects_volume_never_reaches_docker(world, tmp_path):
    t, rec = _compose_try(world, tmp_path)
    world.ports.zone_check = lambda target, **kw: SimpleNamespace(
        verdict="deny" if toolsmith_zone.not_own_volume(__import__("yaml").safe_load(target)) else "allow",
        line=cv.NOT_OWN_TRY, outside=())
    (rec.folder / "compose.yaml").write_text("services:\n  web:\n    image: x\n    volumes: ['d:/d']\nvolumes:\n"
                                             "  d:\n    name: vfi-victimproj_data\n", encoding="utf-8")
    d = Docker()
    world.ports.docker_runner = d
    argv, refusal = world.host.trials._compose(rec, ["up", "-d"])
    assert argv == [] and refusal.startswith(cv.NOT_OWN_TRY) and d.calls == [] and rec.compose is None


# -- Remove: her choice reaches the app's Docker volumes ---------------------------------------------------------------

def test_app_volumes_are_found_by_project_and_buildbot_labels_never_by_name():
    mine = {cv.PROJECT: "puffpai-notes", **OWN}
    d = Docker(volumes={"puffpai-notes_data": mine,
                        "puffpai-notes_legacy": {cv.PROJECT: "puffpai-notes"},           # no BuildBot label
                        "puffpai-notes_x": {**mine, dl.BOT: "otherbot"},
                        "puffpai-notes_y": {**mine, dl.INSTALL: "another-bots-id"},
                        "puffpai-notes_z": {**mine, dl.INSTALL: "myid"},
                        "puffpai-notesy_data": {cv.PROJECT: "puffpai-notesy", **OWN, dl.PACKAGE: "notesy"},
                        "puffpai-business_postgres_data": {cv.PROJECT: "puffpai-business"}})
    assert cv.app_volumes(d, "docker", "notes", "mybot", "myid") == ["puffpai-notes_data", "puffpai-notes_z"]
    assert cv.app_volumes(Docker(fail={"volume"}), "docker", "notes", "mybot") is None
    assert cv.app_volumes(d, "docker", "business", "mybot") == []


def test_remove_app_volumes_never_takes_one_in_use():
    d = Docker(volumes={"a": {}, "b": {}}, containers={"aaa111bbb222": {"labels": {}, "volumes": ["b"]}})
    removed, kept, why = cv.remove_app_volumes(d, "docker", ["a", "b"])
    assert (removed, kept, why) == (["a"], ["b"], {"b": "aaa111bbb222"})   # D217: names the container that keeps it


def _compose_app(core, monkeypatch, hello_copy, d):
    yes(core, core.packages.add(str(hello_copy)))
    real = core.steward.manifest
    monkeypatch.setattr(core.steward, "manifest", lambda id: {**real(id), "run": {"default": {"type": "docker_compose",
                                                                                         "file": "compose.yaml"}}})
    import shutil as _sh
    monkeypatch.setattr(_sh, "which", lambda name, *a, **k: "docker" if "docker" in name else None)
    core.packages.docker_runner = d
    return "hello-tool"


def _hello_vols(state):
    labels = {cv.PROJECT: "puffpai-hello-tool", dl.OWNER: "1", dl.BOT: Path(state).name, dl.PACKAGE: "hello-tool",
              dl.ROLE: "app"}
    return {"puffpai-hello-tool_data": labels, "puffpai-business_postgres_data": {cv.PROJECT: "puffpai-business"}}


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


def test_remove_asks_and_says_what_happens_to_its_docker_storage(quiet, drawbridge, hello_copy, state, monkeypatch):
    d = Docker(volumes=_hello_vols(state))
    _compose_app(quiet, monkeypatch, hello_copy, d)
    out = quiet.packages.remove("hello-tool")
    assert out["removed"] is False and out["question"] == "keep_data"
    assert "Its data includes its Docker storage." in out["text"] and "adding the same app again uses it" in out["text"]


def test_remove_with_delete_removes_its_own_volumes_only(quiet, drawbridge, hello_copy, state, monkeypatch):
    d = Docker(volumes=_hello_vols(state))
    _compose_app(quiet, monkeypatch, hello_copy, d)
    out = quiet.packages.remove("hello-tool", keep_data="delete")
    assert out["removed"] and out["volumes_removed"] == ["puffpai-hello-tool_data"] and out["volumes_kept"] == []
    assert out["said"] == "Hello Tool is removed. Its data is deleted, its Docker storage too." or \
        out["said"].endswith("is removed. Its data is deleted, its Docker storage too.")
    assert set(d.volumes) == {"puffpai-business_postgres_data"} and out["data_kept"] is False


def test_remove_with_keep_leaves_its_volumes_and_says_so(quiet, drawbridge, hello_copy, state, monkeypatch):
    d = Docker(volumes=_hello_vols(state))
    _compose_app(quiet, monkeypatch, hello_copy, d)
    out = quiet.packages.remove("hello-tool", keep_data="keep")
    assert out["removed"] and out["data_kept"] and out["volumes_kept"] == ["puffpai-hello-tool_data"]
    assert "adding the same app again uses it" in out["said"]
    assert set(d.volumes) == set(_hello_vols(state)) and not any(c[:2] == ["volume", "rm"] for c in d.calls)


def test_remove_with_docker_silent_removes_no_volume_and_says_so(quiet, drawbridge, hello_copy, state, monkeypatch):
    d = Docker(volumes=_hello_vols(state), fail={"volume"})
    _compose_app(quiet, monkeypatch, hello_copy, d)
    out = quiet.packages.remove("hello-tool", keep_data="delete")
    assert out["removed"] and out["docker_unchecked"] and "Docker did not answer" in out["said"]
    assert not any(c[:2] == ["volume", "rm"] for c in d.calls)


def test_an_install_that_fails_its_own_check_never_removes_a_volume_left_before(quiet, drawbridge, hello_copy, state,
                                                                                monkeypatch):
    d = Docker(volumes=_hello_vols(state))
    _compose_app(quiet, monkeypatch, hello_copy, d)
    out = quiet.packages.remove("hello-tool", keep_data="delete", docker_volumes=False)
    assert out["removed"] and "puffpai-hello-tool_data" in d.volumes


# -- puffpai docker list says what a leftover volume is ---------------------------------------------------------------

def test_docker_list_says_a_removed_apps_kept_data_and_a_tries_leftover():
    rows = ("puffpai-gone_data\tmybot\tgone\tapp\t\t\tpuffpai-gone\n"
            "puffpai-here_data\tmybot\there\tapp\t\t\tpuffpai-here\n"
            f"{P}_data\tmybot\tnotes\tapp\t\t\t{P}\n"
            "puffpai-else_data\totherbot\telse\tapp\t\t\tpuffpai-else\n")

    def fake(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, rows if argv[1:3] == ["volume", "ls"] else "", "")
    code, lines = dl.listing(runner=fake, docker="docker", bot="mybot", installed={"here"})
    text = "\n".join(lines)
    assert f"puffpai-gone_data  (app, {dl.KEPT_VOLUME})" in text
    assert "puffpai-here_data  (app)" in text
    assert f"{P}_data  (app, {dl.TRY_VOLUME})" in text
    assert "puffpai-else_data  (app)" in text                     # another bot's: not said to be hers
    _code, unknown = dl.listing(runner=fake, docker="docker", bot="mybot", installed=None)
    assert dl.KEPT_VOLUME not in "\n".join(unknown)                # not known what is installed: never said
