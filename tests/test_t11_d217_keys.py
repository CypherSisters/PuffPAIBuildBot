"""D217, round six: closed lists. A compose key on no list is refused, naming it; a file the compose file reads
(env_file, label_file, include, extends) is inside the app's folder; ``-e``/``--build-arg`` only as KEY=VALUE and no
``config --environment``; every docker process of a try or a compose app gets only the system variables docker needs
plus BuildBot's own values; the card names a Dockerfile's frontend, mount images and ADD downloads. Fakes only; real
Docker is ``test_t11_d217_live5.py``."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

from d217_corpus import CORPUS
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.toolsmith_host import allowlist
from puffpai_core.zone3.toolsmith_host.allowlist import Refusal

try:                                                     # imported so: every test here fails, never errors, before
    from puffpai_core.zone3 import compose_keys as ck    # round six
except ImportError:                                      # pragma: no cover
    ck = None

FAKE_TOKEN = "ghp_D217FAKETOKEN0000"


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "state" / "packages" / "notes"
    folder.mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "x.env").write_text("D217_OUT=1\n", encoding="utf-8")
    return folder


def svc(**keys):
    return {"name": "p", "services": {"web": {"image": "x/web", **keys}}}


def zone(text, folder):
    return tz.check(text, folder=str(folder), kind="compose", cwd=str(folder))


# -- 3. the closed list ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model, where", [
    (svc(brand_new_setting=1), "web: brand_new_setting"),
    (svc(build={"context": ".", "future_build_key": 1}), "web: build.future_build_key"),
    (svc(deploy={"resources": {"limits": {"cpus": "1", "nvram": 1}}}), "web: deploy.resources.limits.nvram"),
    (svc(healthcheck={"test": ["CMD", "true"], "probe_host": "x"}), "web: healthcheck.probe_host"),
    (svc(logging={"driver": "json-file", "sink": "x"}), "web: logging.sink"),
    (svc(volumes=[{"type": "bind", "source": ".", "target": "/a", "remote": 1}]), "web: volumes[0].remote"),
    ({**svc(), "networks": {"n": {"driver": "bridge", "peer": "x"}}}, "networks.n.peer"),
    ({**svc(), "volumes": {"v": {"backup_to": "x"}}}, "volumes.v.backup_to"),
    ({**svc(), "secrets": {"s": {"file": "./s", "vault": "x"}}}, "secrets.s.vault"),
    ({**svc(), "agents": {"a": {}}}, "agents"),
    (svc(extends={"file": "base.yml", "service": "web"}), "web: extends"),          # never in a resolved file
    ({**svc(), "include": ["other.yml"]}, "include"),
])
def test_a_key_on_no_list_is_refused_naming_it(model, where, app):
    unknown, _ = ck.keys_problems(model)
    assert where in unknown, unknown
    problems = dw.check(model, app, trying=True)[0]
    assert problems[0] == ck.UNKNOWN_TRY.format(what="; ".join(unknown)[:300])
    assert problems[0].startswith("This app's Docker file uses a setting BuildBot does not know (")
    assert dw.check(model, app)[0][0].endswith("so it was not started.")


@pytest.mark.parametrize("model, what", [
    (svc(use_api_socket=True), "web: use_api_socket"), (svc(provider={"type": "x"}), "web: provider"),
    (svc(models=["m"]), "web: models"), ({**svc(), "models": {"m": {"model": "ai/x"}}}, "models"),
    (svc(credential_spec={"file": "x.json"}), "web: credential_spec"),
    (svc(blkio_config={"weight": 300}), "web: blkio_config"),
    (svc(logging={"driver": "syslog", "options": {"syslog-address": "udp://1.2.3.4:514"}}), "logging driver syslog"),
    (svc(labels={"com.docker.compose.project": "puffpai-x"}), "labels com.docker.compose"),
    (svc(labels=["com.docker.compose.oneoff=True"]), "labels com.docker.compose"),
    (svc(post_start=[{"command": ["id"], "privileged": True}]), "post_start privileged"),
    (svc(build={"context": ".", "network": "puffpai-x_default"}), "build network"),
    (svc(volumes=[{"type": "image", "source": "x/y", "target": "/a"}]), "volume type image"),
    (svc(volumes=[{"type": "npipe", "source": "\\\\.\\pipe\\other", "target": "/a"}]), "volume type npipe"),
    (svc(cgroup="host"), "cgroup host"),
    ({**svc(), "configs": {"c": {"file": "./c", "template_driver": "golang"}}}, "configs.c.template_driver"),
])
def test_a_refused_key_or_value_reaches_out(model, what, app):
    _unknown, refused = ck.keys_problems(model)
    assert any(what in r for r in refused), refused
    problems = dw.check(model, app, trying=True)[0]
    assert any(p.startswith("This app's Docker file reaches into") and what in p for p in problems), problems


def test_the_engine_pipe_is_refused_now(app):
    """D217 round seven (the lead's decision): it was a floor item; the Docker engine is refused outright."""
    model = svc(volumes=[{"type": "npipe", "source": "\\\\.\\pipe\\docker_engine", "target": "\\\\.\\pipe\\docker_engine"}])
    problems, _floor = dw.check(model, app)
    assert problems


def test_every_listed_key_is_known_and_x_keys_pass(app):
    for section, key, kind, note in ck.table_rows():
        assert kind in (ck.OK, ck.RULE, ck.NO) and note
    model = {"x-top": 1, "services": {"web": {"image": "x", "x-mine": {"anything": 1},
                                              "build": {"context": ".", "x-b": 1}}}}
    assert ck.keys_problems(model) == ([], [])


def test_written_only_keys_pass_the_zone_check_inside_the_folder(app):
    (app / "base.yml").write_text("services:\n  base:\n    image: x\n", encoding="utf-8")
    (app / "more.yml").write_text("services:\n  more:\n    image: y\n", encoding="utf-8")
    text = "include:\n  - more.yml\nservices:\n  web:\n    extends:\n      file: base.yml\n      service: base\n"
    assert zone(text, app).verdict == "allow"


# -- 1. files a compose file reads -----------------------------------------------------------------------------------

@pytest.mark.parametrize("snippet", [
    "    env_file: {out}/x.env\n", "    env_file:\n      - {out}/x.env\n",
    "    env_file:\n      - path: {out}/x.env\n        required: false\n", "    env_file: ../../../outside/x.env\n",
    "    label_file: {out}/x.env\n", "    label_file:\n      - {out}/x.env\n"])
def test_env_file_and_label_file_outside_are_refused_in_both_checks(snippet, app, tmp_path):
    out = (tmp_path / "outside").as_posix()
    text = "services:\n  web:\n    image: x\n" + snippet.format(out=out)
    got = zone(text, app)
    assert got.verdict == "deny" and "reads a file that is not in its own folder" in got.line, got.line
    model = yaml.safe_load(text)                        # the wall, on a file read without Docker
    problems = dw.check(model, app, trying=True)[0]
    assert any(p.startswith("This app's Docker file reads a file that is not in its own folder") for p in problems)


@pytest.mark.parametrize("text", [
    "include:\n  - {out}/c.yml\nservices:\n  web:\n    image: x\n",
    "include:\n  - path: c.yml\n    env_file: {out}/x.env\nservices:\n  web:\n    image: x\n",
    "include:\n  - path: c.yml\n    project_directory: {out}\nservices:\n  web:\n    image: x\n",
    "services:\n  web:\n    image: x\n    extends:\n      file: {out}/base.yml\n      service: b\n"])
def test_include_and_extends_outside_are_refused_by_the_zone_check(text, app, tmp_path):
    got = zone(text.format(out=(tmp_path / "outside").as_posix()), app)
    assert got.verdict == "deny" and "reads a file that is not in its own folder" in got.line, got.line


def test_an_env_file_inside_passes(app):
    (app / ".env.web").write_text("A=1\n", encoding="utf-8")
    text = "services:\n  web:\n    image: x\n    env_file:\n      - .env.web\n      - path: ./.env.web\n"
    assert zone(text, app).verdict == "allow"
    assert dw.check(yaml.safe_load(text), app, trying=True) == ([], [])


def test_the_wall_judges_env_and_label_files_on_dockers_own_paths_view(app, tmp_path):
    """Docker's resolved file has read env_file and label_file already; the wall asks for the view with nothing put in."""
    (app / "compose.yaml").write_text("services:\n  web:\n    image: x\n", encoding="utf-8")
    outside = str(tmp_path / "outside" / "x.env")
    asked = []

    def runner(argv, **kw):
        asked.append(argv)
        if "--no-interpolate" in argv:
            body = {"name": "p", "services": {"web": {"image": "x", "env_file": [{"path": outside}],
                                                      "label_file": [outside]}}}
        else:
            body = {"name": argv[argv.index("-p") + 1],
                    "services": {"web": {"image": "x", "environment": {"D217_OUT": "1"}}}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(body), "")
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                    runner=runner, project="puffpai-try-notes-0a1b2c3d", out_dir=tmp_path / "snap")
    assert e.value.problems[0].startswith("This app's Docker file reads a file that is not in its own folder")
    assert "env_file" in e.value.problems[0] and "label_file" in e.value.problems[0]
    assert any("--no-interpolate" in a for a in asked)
    assert not (tmp_path / "snap" / "resolved.json").exists()


def test_a_path_with_a_setting_left_in_it_counts_as_outside(app):
    got = ck.files_outside({"services": {"w": {"env_file": [{"path": "${ENVF}/x.env"}]}}}, app, inside=cv._inside)
    assert got and "ENVF" in got[0]


# -- 2. the docker program's environment -----------------------------------------------------------------------------

def test_docker_env_is_the_system_variables_plus_the_cores_own(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-d217-fake")
    monkeypatch.setenv("DOCKER_CONFIG", "C:/elsewhere")
    monkeypatch.setenv("COMPOSE_PROFILES", "evil")
    got = cv.docker_env({"HTTPS_PROXY": "http://u:p@127.0.0.1:9", "PUFFPAI_PORT": "1234"})
    assert FAKE_TOKEN not in got.values() and "OPENAI_API_KEY" not in got
    assert "DOCKER_CONFIG" not in got and "COMPOSE_PROFILES" not in got
    assert got["PUFFPAI_PORT"] == "1234" and got["HTTPS_PROXY"].startswith("http://u:")
    assert {k.upper() for k in got} <= cv._SYSTEM_ENV | {"HTTPS_PROXY", "PUFFPAI_PORT"}
    assert any(k.upper() == "PATH" for k in got)


def test_the_cores_own_docker_calls_get_docker_env(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: seen.append(kw.get("env")) or
                        subprocess.CompletedProcess(argv, 0, "", ""))
    cv.run(["docker", "ps"])
    dw._run(["docker", "ps"])
    from puffpai_core.zone3.toolsmith_host import try_box
    try_box._run(["docker", "ps"])
    assert len(seen) == 3 and all(e is not None and "GITHUB_TOKEN" not in e for e in seen)


def test_a_trys_compose_program_gets_docker_env(monkeypatch, tmp_path):
    from puffpai_core.zone3.toolsmith_host import broker as broker_mod
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    folder = tmp_path / "packages" / "notes"
    folder.mkdir(parents=True)
    b = broker_mod.Broker(folder, tmp_path / "scratch", {"command_wait_s": 5, "long_command_s": 5,
                                                         "build_command_s": 5, "build_quiet_s": 5},
                          proxy_env={"HTTPS_PROXY": "http://u:p@127.0.0.1:9"}, temp=tmp_path / "t")
    seen = {}

    def spawn(argv, cwd, env, log, **kw):
        seen["env"] = env
        raise OSError("not started in this test")
    monkeypatch.setattr(broker_mod, "spawn", spawn)
    b.core_run(["C:/Program Files/Docker/docker.exe", "compose", "ps"], folder, "docker compose ps")
    assert "GITHUB_TOKEN" not in seen["env"] and seen["env"]["HTTPS_PROXY"].startswith("http://u:")
    seen.clear()
    b.core_run(["python", "x.py"], folder, "python x.py")       # a try's own program: as before
    assert "GITHUB_TOKEN" in seen["env"]


def test_a_box_docker_program_gets_docker_env_and_its_names(monkeypatch, tmp_path):
    from puffpai_core.zone3.toolsmith_host import try_box
    box = try_box.Box.__new__(try_box.Box)
    box.gate_url = "http://u:p@pp-gate:3128"
    client, args = box.env_for({"PATH": "host", "GITHUB_TOKEN": FAKE_TOKEN}, None, extra={"APP_KEY": "k"})
    assert "GITHUB_TOKEN" not in client and client["PATH"] == "host" and client["APP_KEY"] == "k"
    assert FAKE_TOKEN not in " ".join(args)


def test_an_installed_compose_apps_docker_env(core, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    st = core.steward
    got = st.docker_env("notes", {"kind": "app"}, 18123)
    assert "GITHUB_TOKEN" not in got and got["PUFFPAI_PORT"] == "18123" and "PUFFPAI_DATA" in got
    given = st.given("notes", {"kind": "app"}, 18123, "tok-d217", {"PAIRED_KEY": "v"})
    got = st.docker_env("notes", {"kind": "app"}, 18123, given=given)
    assert got["PUFFPAI_TOKEN"] == "tok-d217" and got["PAIRED_KEY"] == "v" and "GITHUB_TOKEN" not in got
    assert "GITHUB_TOKEN" in st.with_base("notes", given)            # a native app's own program: unchanged


def test_load_model_puts_in_only_docker_env(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    seen = []

    def runner(argv, **kw):
        seen.append(kw.get("env") or {})
        return subprocess.CompletedProcess(argv, 0, json.dumps({"name": "p", "services": {"web": {}}}), "")
    dw.load_model(tmp_path / "compose.yaml", runner=runner, project="p", env={"PUFFPAI_PORT": "1"})
    dw.load_paths(tmp_path / "compose.yaml", runner=runner, project="p")
    assert len(seen) == 2 and all("GITHUB_TOKEN" not in e for e in seen) and seen[0]["PUFFPAI_PORT"] == "1"


# -- 2. -e and --build-arg; config --environment ----------------------------------------------------------------------

SERVICES = {"web"}


@pytest.mark.parametrize("rest", [
    ["exec", "-T", "-e", "GITHUB_TOKEN", "web", "printenv"], ["exec", "--env", "GITHUB_TOKEN", "web", "env"],
    ["exec", "-e=GITHUB_TOKEN", "web", "env"], ["run", "--rm", "-e", "VFM_API_KEY", "web", "env"],
    ["run", "--rm", "--env=X", "web", "env"], ["build", "--build-arg", "GITHUB_TOKEN"],
    ["build", "--build-arg", "VERSION=1.2"],                     # D217 (round eleven): no --build-arg at all
    ["config", "--environment"], ["run", "--rm", "--env-file", "x.env", "web", "env"],
    ["run", "--rm", "--env-from-file", "x.env", "web", "env"], ["up", "--watch"], ["exec", "-e", "1BAD=x", "web", "env"]])
def test_a_variable_with_no_value_and_config_environment_are_refused_in_both_passes(rest):
    with pytest.raises(Refusal):
        allowlist.compose_rest(rest, SERVICES)
    line = "docker compose " + " ".join(rest)
    assert tz.compose_command_refusal(json.dumps({"line": line, "services": sorted(SERVICES)})), line


@pytest.mark.parametrize("rest", [
    ["exec", "-T", "-e", "MODE=debug", "web", "printenv", "MODE"], ["exec", "--env=A=", "web", "env"],
    ["run", "--rm", "-T", "-e", "A=b c", "web", "env"], ["build", "--pull", "--no-cache"],
    ["config", "--variables"], ["config", "--services"], ["logs", "--since", "10m", "--tail", "20", "web"],
    ["ps", "--format", "{{.Name}} {{.Status}}"], ["exec", "-w", "/srv", "-u", "1000", "web", "ls"]])
def test_key_value_and_ordinary_options_still_pass_both_passes(rest):
    allowlist.compose_rest(rest, SERVICES)
    line = allowlist.join(["docker", "compose", *rest])
    assert tz.compose_command_refusal(json.dumps({"line": line, "services": sorted(SERVICES)})) == "", line


# -- 4. the card -------------------------------------------------------------------------------------------------------

def test_the_card_names_a_frontend_mount_images_and_add_downloads(tmp_path):
    from puffpai_core.zone3.toolsmith import docker_parts
    text = ("# syntax=docker/dockerfile:1.7\n# check=skip=all\nFROM python:3.12 AS base\n"
            "RUN --mount=type=bind,from=ghcr.io/astral-sh/uv:0.4,source=/uv,target=/bin/uv uv --version\n"
            "RUN --mount=type=cache,target=/root/.cache --mount=type=bind,from=base,target=/b true\n"
            "ADD https://downloads.example.org/tool.tar.gz /opt/\nADD --checksum=sha256:00 https://cdn.example.net/x /x\n"
            "ADD git@github.com:example/repo.git /src\nADD local.txt /l\n")
    images, unread, runs = docker_parts.dockerfile_images(text)
    assert "docker/dockerfile:1.7" in images and "ghcr.io/astral-sh/uv:0.4" in images and "base" not in images
    assert docker_parts.dockerfile_downloads(text) == ["downloads.example.org", "cdn.example.net", "github.com"]
    (tmp_path / "Dockerfile").write_text(text, encoding="utf-8")
    (tmp_path / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    got = docker_parts.parts(tmp_path, "compose.yaml")
    assert "ghcr.io" in got["registries"] and "downloads.example.org" in got["hosts"] and got["build_steps"]


# -- the corpus: nothing ordinary is refused --------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(CORPUS))
def test_the_corpus_of_ordinary_files(name, tmp_path):
    text, files, refused = CORPUS[name]
    folder = tmp_path / "d217-corpus"
    folder.mkdir()
    for rel, body in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(body, encoding="utf-8")
    got = zone(text, folder)
    problems, floor = dw.check(yaml.safe_load(text), folder, trying=True)
    print(f"[d217 corpus] {name}: zone {got.verdict} {got.line[:160]!r}; wall {problems} {floor}")
    if not refused:
        assert got.verdict == "allow", got.line
        assert problems == [] and floor == []
    elif refused.startswith("FLOOR:") and os.name != "nt" and "/dev/" in text:
        # D222: off Windows /dev is this computer's own (on Windows, Docker's machine's), so Toolsmith's zone check
        # refuses it outright, before the wall's floor item: stricter there, never looser
        assert got.verdict == "deny" and "system folder" in (got.line or ""), got.line
        assert problems == [] and any(refused[6:] in f for f in floor), (problems, floor)
    elif refused.startswith("FLOOR:"):                  # round seven: allowed with her floor Yes (no card yet)
        assert got.verdict == "allow" and problems == [] and any(refused[6:] in f for f in floor), (problems, floor)
    else:
        assert any(refused in p for p in problems), problems
        assert not any("does not know" in p for p in problems) and "does not know" not in (got.line or "")
