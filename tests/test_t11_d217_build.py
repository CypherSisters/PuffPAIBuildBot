"""D217, round five: a build reads only the app's own folder; container names; what a try's file is interpolated with;
one-off runs never outlive their command. Fakes only; real Docker is ``test_t11_d217_live4.py``."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from d217_docker_fake import Docker
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz

URL = "http://u:p@127.0.0.1:8421"


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "state" / "packages" / "notes"
    (folder / "sub").mkdir(parents=True)
    (folder / "docker").mkdir()
    (tmp_path / "outside").mkdir()
    return folder


def model_with(build, folder):
    return {"name": "p", "services": {"web": {"build": build}, "db": {"image": "x/db"}}}


INSIDE = [".", "./sub", {"context": "."}, {"context": "sub"}, {"context": ".", "dockerfile": "docker/Dockerfile"},
          {"context": "sub", "dockerfile": "Dockerfile"}, {"context": ".", "dockerfile_inline": "FROM x\nCOPY . /a\n"},
          {"context": ".", "additional_contexts": {"more": "./sub", "img": "docker-image://alpine:3", "svc": "service:db"}},
          {"context": ".", "additional_contexts": ["more=./sub", "img=docker-image://python:3.12"]},
          {"context": ".", "args": {"A": "1"}, "target": "prod", "labels": {"x": "y"}, "platforms": ["linux/amd64"],
           "tags": ["x/y:1"], "shm_size": "1g", "ulimits": {"nofile": 1024}, "pull": True, "no_cache": True},
          {"context": ".", "cache_from": ["x/app:cache", "type=registry,ref=x/app:cache", "type=local,src=./sub"]},
          {"context": ".", "additional_contexts": {"layout": "oci-layout://./sub@sha256:abc"}}]


@pytest.mark.parametrize("build", INSIDE)
def test_a_build_inside_its_own_folder_passes(build, app):
    assert cv.build_reaches(model_with(build, app), app) == ([], [])


@pytest.mark.parametrize("build, which", [
    ("..", "outside"), ({"context": ".."}, "outside"), ({"context": "{out}"}, "outside"),
    ({"context": ".", "additional_contexts": {"sec": "{out}"}}, "outside"),
    ({"context": ".", "additional_contexts": {"sec": "../.."}}, "outside"),
    ({"context": ".", "additional_contexts": ["sec={out}"]}, "outside"),
    ({"context": ".", "additional_contexts": {"lay": "oci-layout://{out}"}}, "outside"),
    ({"context": "sub", "dockerfile": "../Dockerfile"}, "outside"), ({"context": ".", "dockerfile": "{out}/Dockerfile"}, "outside"),
    ({"context": ".", "cache_from": ["type=local,src={out}"]}, "outside"),
    ({"context": "https://github.com/example/x.git"}, "other"), ({"context": "git@github.com:example/x.git"}, "other"),
    ({"context": ".", "additional_contexts": {"r": "https://example.com/x.tar"}}, "other"),
    ({"context": ".", "additional_contexts": {"s": "service:not-here"}}, "other"),
    ({"context": ".", "secrets": ["s1"]}, "other"), ({"context": ".", "ssh": ["default"]}, "other"),
    ({"context": ".", "entitlements": ["network.host"]}, "other"), ({"context": ".", "privileged": True}, "other"),
    ({"context": ".", "cache_to": ["type=local,dest=./sub"]}, "other"), ({"context": ".", "cache_to": ["x/app:cache"]}, "other"),
    ({"context": ".", "cache_from": ["type=gha"]}, "other")])
def test_a_build_reaching_outside_is_refused_in_both_checks(build, which, app, tmp_path):
    out = str(tmp_path / "outside")
    build = json.loads(json.dumps(build).replace("{out}", out.replace("\\", "\\\\")))
    far, odd = cv.build_reaches(model_with(build, app), app)
    assert (far if which == "outside" else odd), (far, odd)
    problems = dw.check(model_with(build, app), app, trying=True)[0]
    assert problems and (problems[-1].startswith("This app's Docker file builds from a folder that is not its own")
                         if which == "outside" else "reaches into" in problems[-1])
    assert dw.check(model_with(build, app), app)[0][-1].endswith("so it was not started.")
    import yaml
    text = yaml.safe_dump({"services": {"web": {"build": build}, "db": {"image": "x/db"}}})
    got = tz.check(text, folder=str(app), kind="compose", cwd=str(app))
    assert got.verdict == "deny", (build, got.line)


def test_the_words(app, tmp_path):
    far, _ = cv.build_reaches(model_with({"context": ".", "additional_contexts": {"sec": str(tmp_path / "outside")}}, app), app)
    assert cv.BUILD_OUTSIDE_TRY.format(what=far[0]).startswith(
        "This app's Docker file builds from a folder that is not its own (web: build context sec ")
    assert cv.BUILD_OUTSIDE_TRY.endswith("so it was not tried.") and cv.BUILD_OUTSIDE_APP.endswith("so it was not started.")


def test_a_junction_inside_the_folder_to_outside_counts_as_outside(app, tmp_path):
    link = app / "linked"
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(tmp_path / "outside")], check=True,
                           capture_output=True)
        else:
            os.symlink(tmp_path / "outside", link)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no link here")
    assert cv.build_reaches(model_with({"context": "./linked"}, app), app)[0]


def test_an_installed_apps_build_is_judged_before_anything_is_built(core, app, tmp_path, monkeypatch):
    from puffpai_core.steward.steward import StewardError
    monkeypatch.setattr(dw, "load_model", lambda *a, **k: model_with(
        {"context": ".", "additional_contexts": {"sec": str(tmp_path / "outside")}}, app))
    with pytest.raises(StewardError) as e:
        core.steward._build_stays_inside("notes", app, {"name": "Notes"}, {"file": "compose.yaml"}, {})
    assert "builds from a folder that is not its own" in str(e.value) and "Notes was not set up" in str(e.value)


def test_the_card_names_a_docker_image_build_context(app):
    from puffpai_core.zone3.toolsmith import docker_parts
    (app / "Dockerfile").write_text("FROM python:3.12\n", encoding="utf-8")
    (app / "compose.yaml").write_text(
        "services:\n  web:\n    build:\n      context: .\n      additional_contexts:\n        img: docker-image://ghcr.io/x/y:1\n",
        encoding="utf-8")
    got = docker_parts.parts(app, "compose.yaml")
    assert "ghcr.io" in got["registries"]


# -- 2. container names ----------------------------------------------------------------------------------------------

# round nine (the lead's decision): a try's container_name is dropped by the wall, never refused
@pytest.mark.parametrize("name, try_refused, app_refused", [("pp-gate", False, True), ("ppbox-x-gate", False, True),
                                                            ("puffpai-business-db-1", False, True), ("myapp-db", False, False)])
def test_a_try_names_no_container_and_an_app_takes_none_of_buildbots(name, try_refused, app_refused, app):
    model = {"name": "p", "services": {"web": {"image": "x", "container_name": name}}}
    assert bool(dw.check(model, app, trying=True)[0]) is try_refused
    assert bool(dw.check(model, app)[0]) is app_refused


# -- what a try's file is interpolated with --------------------------------------------------------------------------

def test_a_trys_file_is_interpolated_with_system_variables_only(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-d217-not-a-real-key")
    monkeypatch.setenv("COMPOSE_FILE", "evil.yml")
    seen = {}

    def runner(argv, **kw):
        seen.update(kw.get("env") or {})
        return subprocess.CompletedProcess(argv, 0, json.dumps({"name": "p", "services": {"web": {}}}), "")
    dw.load_model(tmp_path / "compose.yaml", runner=runner, project="p", minimal=True)
    assert "OPENAI_API_KEY" not in seen and "COMPOSE_FILE" not in seen and any(k.upper() == "PATH" for k in seen)
    seen.clear()
    dw.load_model(tmp_path / "compose.yaml", runner=runner, project="p")          # round six: an installed app too
    assert "OPENAI_API_KEY" not in seen and "COMPOSE_FILE" not in seen


# -- 3. a one-off never outlives its command --------------------------------------------------------------------------

def test_a_one_off_left_after_its_command_is_removed_by_id():
    project = "puffpai-try-notes-0a1b2c3d"
    d = Docker(containers={
        "aaa111bbb222": {"labels": {cv.PROJECT: project, "com.docker.compose.oneoff": "True"}},
        "ccc333ddd444": {"labels": {cv.PROJECT: project, "com.docker.compose.oneoff": "False"}},
        "eee555fff666": {"labels": {cv.PROJECT: "puffpai-business", "com.docker.compose.oneoff": "True"}}})
    assert cv.remove_one_offs(d, "docker", project) == ["aaa111bbb222"]
    assert set(d.containers) == {"ccc333ddd444", "eee555fff666"}
    assert cv.remove_one_offs(d, "docker", "puffpai-business") == []          # never for a project that is not a try's


@pytest.mark.parametrize("rest, sub", [(["run", "--rm", "web"], "run"), (["--profile", "dev", "run", "web"], "run"),
                                       (["--profile=dev", "run", "web"], "run"),
                                       (["--profile", "a", "--profile=b", "run", "web"], "run"),
                                       (["up", "-d"], "up"), (["--profile", "run"], ""), ([], "")])
def test_the_one_off_hook_finds_run_past_every_profile_spelling(rest, sub):
    from puffpai_core.zone3.toolsmith_host.trials import _compose_sub
    assert _compose_sub(rest) == sub
