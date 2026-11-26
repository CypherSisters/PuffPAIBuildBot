"""D217, round nine: a try uses no image already on this computer (it fetches every image from its registry; a
Dockerfile frontend is Docker's own); two builders of one image; Docker's words; the zone check reads the app's own
.env; rewrite instead of refuse (container_name, name:, host-gateway, the time-zone files, net.* sysctls, a service
sharing its own service's network). Fakes only; real Docker is ``test_t11_d217_live8.py``."""

from __future__ import annotations

import json
import os

import pytest
import yaml

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.toolsmith_host import allowlist
from puffpai_core.zone3.toolsmith_host.allowlist import Refusal

URL = "http://u:p@127.0.0.1:8421"
PROJECT = "puffpai-try-notes-0a1b2c3d"


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "state" / "packages" / "notes"
    folder.mkdir(parents=True)
    return folder


def zone(text, folder):
    return tz.check(text, folder=str(folder), kind="compose", cwd=str(folder))


def doc_of(model, **kw):
    text = dw.render("notes", model, URL, project=kw.pop("project", PROJECT), **kw)
    return yaml.safe_load(text.replace("!override", "").replace("!reset", "")), text


def both_pass(model, folder):
    got = zone(yaml.safe_dump(model), folder)
    assert got.verdict == "allow", got.line
    assert dw.check(model, folder, trying=True) == ([], [])


# -- 1. a try uses no image already on this computer ---------------------------------------------------------------

def test_a_try_fetches_every_image_and_builds_only_from_the_registry():
    model = {"services": {"web": {"build": {"context": "."}, "image": "myapp:latest"}, "db": {"image": "postgres:16"},
                          "worker": {"image": "myapp"}}}
    doc, _ = doc_of(model, trying=True)
    assert doc["services"]["db"]["pull_policy"] == "always"
    assert doc["services"]["web"]["build"]["pull"] is True and "pull_policy" not in doc["services"]["web"]
    assert doc["services"]["worker"]["pull_policy"] == "never"                  # the try's own build
    app_doc, _ = doc_of(model, project="puffpai-notes")                         # an installed app starts as before
    assert "pull_policy" not in app_doc["services"]["db"] and "pull" not in app_doc["services"]["web"]["build"]


@pytest.mark.parametrize("rest", [["up", "-d", "--pull", "never"], ["up", "--pull=missing"], ["create", "--pull", "build"],
                                  ["pull", "--policy", "missing"]])
def test_a_try_may_not_ask_docker_to_skip_the_fetch(rest):
    with pytest.raises(Refusal):
        allowlist.compose_rest(rest, {"web"})
    assert tz.compose_command_refusal(json.dumps({"line": "docker compose " + " ".join(rest), "services": ["web"]}))


@pytest.mark.parametrize("rest", [["up", "-d", "--pull", "always"], ["build", "--pull"], ["pull", "--policy", "always"],
                                  ["up", "-d", "--build"]])
def test_fetching_always_still_passes(rest):
    allowlist.compose_rest(rest, {"web"})
    assert tz.compose_command_refusal(json.dumps({"line": "docker compose " + " ".join(rest), "services": ["web"]})) == ""


@pytest.mark.parametrize("dockerfile, refused", [
    ("# syntax=d217-mine:latest\nFROM python:3.12\n", True), ("#syntax = registry.example/x:1\nFROM python:3.12\n", True),
    ("# syntax=docker/dockerfile:1.7\nFROM python:3.12\n", False), ("# syntax=docker.io/docker/dockerfile:1\nFROM x\n", False),
    ("# check=skip=all\n# syntax=her/frontend\nFROM x\n", True), ("FROM x\n# syntax=her/frontend\n", True)])          # round twelve: anywhere
def test_a_dockerfile_frontend_is_dockers_own_or_refused(dockerfile, refused, app):
    (app / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    model = {"services": {"web": {"build": {"context": "."}}}}
    got, problems = zone(yaml.safe_dump(model), app), dw.check(model, app, trying=True)[0]
    words = "asks for its own build program"
    assert (got.verdict == "deny" and words in got.line) is refused, got.line
    assert any(words in p for p in problems) is refused
    inline = {"services": {"web": {"build": {"context": ".", "dockerfile_inline": dockerfile}}}}
    assert any(words in p for p in dw.check(inline, app, trying=True)[0]) is refused


# -- 2. two services that build one image ---------------------------------------------------------------------------

def test_two_builders_with_the_same_build_build_once():
    model = {"services": {"web": {"build": {"context": "C:/a"}, "image": "myapp"},
                          "worker": {"build": {"context": "C:/a"}, "image": "myapp:latest", "command": ["w"]}}}
    assert ck.shared_images(model) == ({"worker": "web"}, [])
    doc, text = doc_of(model, trying=True)
    assert doc["services"]["worker"]["image"] == f"{PROJECT}-web" and doc["services"]["worker"]["pull_policy"] == "never"
    assert "worker:" in text and "    build: !reset null" in text
    install = yaml.safe_load(dw.build_labels("notes", model).replace("!override", "").replace("!reset", ""))
    assert install["services"]["worker"]["image"] == "puffpai-notes-web" and set(install["services"]) == {"web", "worker"}


def test_two_builders_with_different_builds_each_build_their_own(app):
    model = {"services": {"web": {"build": {"context": "C:/a"}, "image": "myapp"},
                          "worker": {"build": {"context": "C:/a", "target": "worker"}, "image": "myapp"}}}
    assert ck.shared_images(model) == ({}, [])
    doc, _ = doc_of(model, trying=True)
    assert doc["services"]["web"]["image"] == f"{PROJECT}-web" and doc["services"]["worker"]["image"] == f"{PROJECT}-worker"
    assert not any("build the same image" in p for p in dw.check(model, app, trying=True)[0])


# -- 3. Docker's words ------------------------------------------------------------------------------------------------

def test_dockers_words_skip_its_log_lines_and_hide_her_paths(app):
    home = os.path.expanduser("~")
    text = (f'time="2026-11-13T20:00:00-06:00" level=warning msg="The \\"DB_PASS\\" variable is not set."\n'
            f"service web refers to undefined volume x in {app}\\compose.yaml and {home}\\Documents\\other: invalid "
            "compose project " + "word " * 80)
    got = dw.docker_words(text, app)
    assert got.startswith("Docker could not read this app's Docker file, so it was not tried: service web refers")
    assert str(app) not in got and home not in got and "the app's folder" in got and "~" in got
    assert got.endswith(" ...") and not got[:-4].endswith(("wor", "wo", "w"))


def test_a_missing_settings_file_with_an_example_is_said_as_the_step(app):
    (app / ".env.example").write_text("A=1\n", encoding="utf-8")
    # D222: Docker's own line names the path as this computer writes it
    text = (f'level=warning msg="x"\nenv file {app}\\.env not found: GetFileAttributesEx {app}\\.env: The system cannot'
            if os.name == "nt" else
            f'level=warning msg="x"\nenv file {app}/.env not found: stat {app}/.env: no such file or directory')
    assert dw.docker_words(text, app) == ("This app needs a settings file named .env. It ships an example (.env.example); "
                                          "copy it first, then try again.")


# -- 4. the zone check reads the app's own .env ---------------------------------------------------------------------

def test_an_immich_style_bind_from_the_apps_env_passes_the_zone_check(app):
    (app / ".env").write_text("UPLOAD_LOCATION=./library\nexport DB='pw # not a comment'\n", encoding="utf-8")
    (app / "library").mkdir()
    text = ("services:\n  server:\n    image: ghcr.io/immich-app/immich-server:v1\n    volumes:\n"
            "      - ${UPLOAD_LOCATION}:/usr/src/app/upload\n      - ${CACHE:-./cache}:/cache\n")
    assert zone(text, app).verdict == "allow", zone(text, app).line


@pytest.mark.parametrize("env, text", [
    ("X=//d217-nowhere.invalid/share\n", "services:\n  web:\n    build: ${X}\n"),
    ("X=~/.ssh\n", "services:\n  web:\n    image: x\n    volumes: [\"${X}:/x\"]\n"),
    ("", "services:\n  web:\n    image: x\n    volumes: [\"${NOT_SET}:/x\"]\n"),
    ("X=${HOME}\n", "services:\n  web:\n    image: x\n    env_file: ${X}/.ssh/id_rsa\n")])
def test_what_the_env_puts_in_is_judged_and_what_it_cannot_stays_refused(env, text, app):
    if env:
        (app / ".env").write_text(env, encoding="utf-8")
    assert zone(text, app).verdict == "deny", zone(text, app).line


def test_an_env_that_is_a_link_or_outside_is_never_read(app, tmp_path):
    outside = tmp_path / "outside.env"
    outside.write_text("UPLOAD_LOCATION=./library\n", encoding="utf-8")
    try:
        os.symlink(outside, app / ".env")
    except OSError:
        pytest.skip("no links here")
    assert ck.read_dotenv(app) == {}


def test_compose_interpolation_rules():
    env = {"A": "a", "E": ""}
    for raw, want in [("${A}", "a"), ("${E:-d}", "d"), ("${E-d}", ""), ("${N-d}", "d"), ("${A:+x}", "x"),
                      ("${E:+x}", ""), ("${N+x}", ""), ("$A/b", "a/b"), ("$$A", "$A"), ("${N}", "${N}"),
                      ("${N:?must}", "${N:?must}"), ("${N:-${A}}", "a")]:
        assert ck.interpolate(raw, env) == want, raw


# -- 5. rewrite instead of refuse -----------------------------------------------------------------------------------

def test_a_trys_container_name_and_its_own_name_are_dropped_not_refused(app):
    model = {"name": "immich", "services": {"web": {"image": "x/web", "container_name": "jellyfin"}}}
    got = zone(yaml.safe_dump(model), app)
    assert got.verdict == "allow", got.line
    assert dw.check({**model, "name": PROJECT}, app, trying=True) == ([], [])
    _doc, text = doc_of(model, trying=True)
    assert "    container_name: !reset null" in text
    app_model = {"services": {"web": {"image": "x/web", "container_name": "puffpai-business-db"}}}
    assert dw.check(app_model, app)[0]                                          # an app: BuildBot's prefixes stay refused


def test_host_gateway_is_dropped_with_a_note(app, tmp_path):
    from puffpai_core.zone3.toolsmith_host.trials import GATEWAY_NOTE, _gateway_note
    model = {"services": {"webui": {"image": "x/webui", "extra_hosts": ["host.docker.internal:host-gateway"]}}}
    both_pass(model, app)
    doc, text = doc_of(model, trying=True)
    assert "    extra_hosts: !reset []" in text
    (tmp_path / "snap").mkdir()
    (tmp_path / "snap" / "resolved.json").write_text(json.dumps(model), encoding="utf-8")
    assert _gateway_note(tmp_path / "snap") == GATEWAY_NOTE


@pytest.mark.parametrize("vol", ["/etc/localtime:/etc/localtime:ro", "/etc/localtime:/etc/localtime",
                                 "/etc/timezone:/etc/timezone:ro",
                                 {"type": "bind", "source": "/etc/localtime", "target": "/etc/localtime"}])
def test_the_time_zone_files_pass_and_are_always_read_only(vol, app):
    model = {"services": {"web": {"image": "x/web", "volumes": [vol]}}}
    both_pass(model, app)
    doc, _ = doc_of(model, trying=True)
    v = doc["services"]["web"]["volumes"][0]
    assert v["read_only"] is True and v["source"].startswith("/etc/")


@pytest.mark.parametrize("vol", ["/etc/passwd:/x:ro", "/etc:/e:ro", "/etc/localtime/../shadow:/x:ro"])
def test_nothing_else_under_etc_passes(vol, app):
    model = {"services": {"web": {"image": "x/web", "volumes": [vol]}}}
    if os.name == "nt":
        assert dw.check(model, app, trying=True)[0]
    assert zone(yaml.safe_dump(model), app).verdict == "deny" or dw.check(model, app, trying=True) != ([], [])


@pytest.mark.parametrize("sysctls, ok", [({"net.core.somaxconn": 1024}, True), (["net.ipv4.ip_forward=1"], True),
                                         ({"kernel.shmmax": 1}, False), ({"vm.overcommit_memory": 1}, False),
                                         (["fs.mqueue.msg_max=1"], False)])
def test_only_net_sysctls_pass(sysctls, ok, app):
    model = {"services": {"web": {"image": "x/web", "sysctls": sysctls}}}
    assert (dw.check(model, app, trying=True)[0] == []) is ok
    assert (zone(yaml.safe_dump(model), app).verdict == "allow") is ok


def test_a_service_sharing_its_own_services_network_passes_and_keeps_it(app):
    model = {"services": {"vpn": {"image": "x/vpn"}, "torrent": {"image": "x/t", "network_mode": "service:vpn"}}}
    both_pass(model, app)
    doc, text = doc_of(model, trying=True)
    t = doc["services"]["torrent"]
    assert "networks" not in t and "network_mode" not in t and "ports" not in t
    assert "pp-notes-inner" in doc["services"]["vpn"]["networks"]
    for bad in ({"network_mode": "service:other"}, {"network_mode": "container:x"}, {"network_mode": "service:torrent"}):
        m = {"services": {"vpn": {"image": "x"}, "torrent": {"image": "x", **bad}}}
        assert dw.check(m, app, trying=True)[0], bad
