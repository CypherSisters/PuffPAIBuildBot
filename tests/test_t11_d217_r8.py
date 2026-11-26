"""D217, round eight: services sharing a built image; two-slash sources; Docker as the only reader; true words where no
floor card exists; owned labels in every labels map; and the checks' limits (size, aliases, chains, cycles). Fakes
only; real Docker is ``test_t11_d217_live7.py``."""

from __future__ import annotations

import json
import os
import subprocess
import time

import pytest
import yaml

from d217_docker_fake import Docker
from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz

URL = "http://u:p@127.0.0.1:8421"
PROJECT = "puffpai-try-notes-0a1b2c3d"


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "state" / "packages" / "notes"
    folder.mkdir(parents=True)
    return folder


def zone(text, folder):
    return tz.check(text, folder=str(folder), kind="compose", cwd=str(folder))


def unwrap(text):
    return yaml.safe_load(text.replace("!override", "").replace("!reset", ""))


# -- 1. services sharing one built image ------------------------------------------------------------------------------

@pytest.mark.parametrize("ref", ["myapp:latest", "myapp", "docker.io/library/myapp:latest", "docker.io/myapp",
                                 "index.docker.io/library/myapp"])
def test_a_service_that_runs_the_image_another_one_builds_runs_it_under_buildbots_name(ref):
    model = {"services": {"web": {"build": {"context": "./app"}, "image": "myapp:latest"},
                          "worker": {"image": ref, "command": ["python", "worker.py"]},
                          "db": {"image": "postgres:16"}}}
    doc = unwrap(dw.render("notes", model, URL, trying=True, project=PROJECT))
    assert doc["services"]["web"]["image"] == f"{PROJECT}-web"
    assert doc["services"]["worker"]["image"] == f"{PROJECT}-web" and doc["services"]["worker"]["pull_policy"] == "never"
    assert "image" not in doc["services"]["db"] and doc["services"]["db"]["pull_policy"] == "always"   # round nine
    install = unwrap(dw.build_labels("notes", model))
    assert install["services"]["worker"] == {"image": "puffpai-notes-web", "pull_policy": "never"}


def test_two_built_services_declaring_one_image_are_not_refused_any_more(app):
    """Round nine (the lead's decision): each builds its own (or, with the same build, the second runs the first's)."""
    model = {"services": {"a": {"build": ".", "image": "same:1"}, "b": {"build": "./b", "image": "docker.io/same:1"}}}
    problems = dw.check(model, app, trying=True)[0]
    assert not any("build the same image" in p for p in problems)


def test_the_image_check_follows_a_shared_image_to_its_builder():
    from test_t11_d217_r7 import _img
    model = {"services": {"web": {"build": ".", "image": "myapp:latest"}, "worker": {"image": "myapp:latest"}}}
    assert ck.shared_images(model) == ({"worker": "web"}, [])
    d = Docker(images={"myapp:latest": _img({"made": "here"})})     # her own local myapp is never the one run
    who = cv.image_owner(d, "docker", dw.built_image(PROJECT, "web"), "bot", "notes", trying=True)
    assert who == "absent"


# -- 2. sources with two slashes ------------------------------------------------------------------------------------

TWO_SLASH = ["//c/tmp/x:/x", "//host_mnt/c/Users:/x", "//localhost/C$/Users:/x", "//server/share:/x",
             "///run/desktop/mnt/host/c:/x"]


@pytest.mark.parametrize("vol", TWO_SLASH + [{"type": "bind", "source": "//c/tmp", "target": "/x"},
                                             {"type": "bind", "source": "//host_mnt/c", "target": "/x"}])
def test_a_two_slash_source_is_refused_outright_never_a_floor_item(vol, app):
    source = vol if isinstance(vol, str) else vol["source"]          # D222: the long form's source the same way
    if os.name != "nt" and not source.startswith(("///run", "//host_mnt")):
        pytest.skip("a share or drive spelling is Windows' own")
    model = {"services": {"web": {"image": "x", "volumes": [vol]}}}
    problems, _floor = dw.check(model, app, trying=True)
    assert any("Docker's own machine" in p for p in problems), problems
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model=model, trying=True, allow_floor=True)
    assert "Docker's own machine" in str(e.value)
    assert zone(yaml.safe_dump(model), app).verdict == "deny"


# -- 3. Docker is the only reader -----------------------------------------------------------------------------------

def test_when_docker_refuses_the_file_the_wall_refuses_with_dockers_first_line(app, tmp_path):
    (app / "compose.yaml").write_text("services:\n  web:\n    image: x\n    cap_add: [SYS_ADMIN]\n    cap_add: []\n",
                                      encoding="utf-8")
    fail = lambda *a, **k: subprocess.CompletedProcess(a, 15, "", "yaml: mapping key \"cap_add\" already defined\nx")  # noqa: E731
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, trying=True, project=PROJECT,
                    out_dir=tmp_path / "snap", runner=fail)
    assert e.value.problems == ["Docker could not read this app's Docker file, so it was not tried: "
                                "yaml: mapping key \"cap_add\" already defined"]
    assert not (tmp_path / "snap" / "resolved.json").exists()


@pytest.mark.parametrize("text", [
    "services:\n  web:\n    image: x\n    cap_add: [SYS_ADMIN]\n    cap_add: []\n",
    "services:\n  web:\n    image: x\n  web:\n    image: y\n    cap_add: [CHOWN]\n",
    "services:\n  web:\n    image: x\n    labels:\n      a: 1\n      a: 2\n",
    "services:\n  web: {image: x}\n---\nservices:\n  web: {privileged: true}\n"])
def test_the_zone_check_refuses_a_setting_written_twice_or_a_second_document(text, app):
    got = zone(text, app)
    assert got.verdict == "deny" and "can't be read as a compose file" in got.line, got.line


def test_a_merge_key_is_not_a_duplicate(app):
    text = "x-a: &a\n  restart: always\nservices:\n  web:\n    <<: *a\n    image: x\n    restart: unless-stopped\n"
    assert zone(text, app).verdict == "allow"


# -- 4. true words while no floor card exists ---------------------------------------------------------------------

@pytest.mark.parametrize("svc, what", [({"devices": ["/dev/net/tun"]}, "devices"),
                                       ({"devices": ["/dev/ttyUSB0:/dev/ttyUSB0"]}, "devices"),
                                       ({"devices": ["/dev/video0"]}, "devices"),
                                       ({"volumes": ["../../../elsewhere:/x"]}, "binds a place on this computer"),
                                       ({"deploy": {"resources": {"reservations": {"devices": [
                                           {"driver": "cdi", "device_ids": ["x"]}]}}}}, "not a GPU")])
def test_a_floor_item_says_buildbot_does_not_give_it_yet(svc, what, app):
    model = {"services": {"web": {"image": "x", **svc}}}
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model=model, trying=True)
    words = str(e.value)
    assert words.startswith("BuildBot does not give an app this yet (") and what in words
    assert words.endswith("so it was not tried.") and "PIN" not in words and "Windows Hello" not in words
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model=model)
    assert str(e.value).endswith("so it was not started.")


# -- 5. owned labels in every labels map ---------------------------------------------------------------------------

@pytest.mark.parametrize("model", [
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": {"labels": {"com.puffpai.buildbot": "1"}}}},
    {"services": {"web": {"image": "x", "volumes": ["d:/d"]}},
     "volumes": {"d": {"labels": ["com.docker.compose.project=puffpai-business"]}}},
    {"services": {"web": {"image": "x"}}, "networks": {"n": {"labels": {"com.docker.compose.network": "x"}}}},
    {"services": {"web": {"build": {"context": ".", "labels": {"com.docker.compose.project": "x"}}}}},
    {"services": {"web": {"build": {"context": ".", "labels": ["com.puffpai.try=1"]}}}},
    {"services": {"web": {"image": "x", "deploy": {"labels": {"com.puffpai.package": "other"}}}}},
    {"services": {"web": {"image": "x", "labels": {"com.puffpai.install": "other"}}}},
    {"services": {"web": {"image": "x"}}, "configs": {"c": {"file": "./c", "labels": {"com.docker.compose.x": "1"}}}},
    {"services": {"web": {"image": "x"}}, "secrets": {"s": {"file": "./s", "labels": {"COM.PUFFPAI.bot": "x"}}}}])
def test_an_owned_label_is_refused_in_every_labels_map(model, app):
    problems = dw.check(model, app, trying=True)[0]
    assert any("labels" in p and ("com.puffpai" in p.lower() or "com.docker.compose" in p) for p in problems), problems
    assert zone(yaml.safe_dump(model), app).verdict == "deny"


def test_ordinary_labels_pass(app):
    model = {"services": {"web": {"image": "x", "labels": {"traefik.enable": "true"},
                                  "volumes": ["data:/d"]}}, "volumes": {"data": {"labels": {"backup": "daily"}}}}
    assert dw.check(model, app, trying=True) == ([], [])


# -- 7(f). the checks' limits ---------------------------------------------------------------------------------------

def test_a_file_too_large_or_an_alias_bomb_is_refused_quickly(app):
    big = "services:\n  web:\n    image: x\n    environment:\n" + "".join(f"      K{i}: '{'v' * 60}'\n" for i in range(80_000))
    bomb = "a: &a [x, x, x, x, x, x, x, x, x]\n" + "".join(
        f"{chr(98 + i)}: &{chr(98 + i)} [{', '.join('*' + chr(97 + i) for _ in range(9))}]\n" for i in range(8)) + \
        "services:\n  web:\n    image: x\n    labels: *i\n"
    for text in (big, bomb):
        t = time.monotonic()
        got = zone(text, app)
        assert got.verdict == "deny" and time.monotonic() - t < 5, (got.line, time.monotonic() - t)
    assert len(big) > 5_000_000 // 2


def test_a_chain_longer_than_the_limit_or_a_cycle_ends_cleanly(app):
    n = ck.CHAIN_LIMIT + 5
    (app / "compose.yaml").write_text("include:\n  - f0.yml\n", encoding="utf-8")
    for i in range(n):
        (app / f"f{i}.yml").write_text(f"include:\n  - f{i + 1}.yml\nservices:\n  s{i}: {{image: x}}\n", encoding="utf-8")
    (app / f"f{n}.yml").write_text("services:\n  last: {image: x}\n", encoding="utf-8")
    t = time.monotonic()
    got = ck.chain_outside(app, inside=cv._inside, start=app / "compose.yaml")
    assert got == [f"more than {ck.CHAIN_LIMIT} files"] and time.monotonic() - t < 5
    (app / "a.yml").write_text("include:\n  - b.yml\n", encoding="utf-8")
    (app / "b.yml").write_text("include:\n  - a.yml\n", encoding="utf-8")
    (app / "compose.yaml").write_text("include:\n  - a.yml\n", encoding="utf-8")
    t = time.monotonic()
    assert ck.chain_outside(app, inside=cv._inside, start=app / "compose.yaml") == []
    assert time.monotonic() - t < 2
    assert zone((app / "compose.yaml").read_text(encoding="utf-8"), app).verdict == "allow"   # the wall: Docker's


# -- 7(b). a try killed hard mid-build: the next start's sweep removes what it built ---------------------------------

def test_the_sweep_after_a_hard_stop_removes_the_trys_images(tmp_path):
    from test_t11_d217_r7 import _img, ours
    led = cv.Ledger(tmp_path / "compose_tries.json")
    led.add(PROJECT, [], "build1")
    d = Docker(images={f"{PROJECT}-web:latest": _img(ours()), "postgres:16": _img(None, ["p@sha256:1"])})
    gone = cv.sweep(led, d, "docker", "")
    assert f"image {PROJECT}-web:latest" in gone and set(d.images) == {"postgres:16"} and led.entries() == {}


# -- 7(e). what the allowed read-only commands show ---------------------------------------------------------------

def test_the_snapshot_folder_a_label_names_is_not_one_a_try_may_read(tmp_path):
    from puffpai_core.zone3.toolsmith_host import trials as tr
    rec = type("R", (), {"broker": type("B", (), {"proxy_env": {"HTTPS_PROXY": "http://ts-x:s3cret-cred@127.0.0.1:9"}})()})()
    shown = {"output": "ok http://ts-x:s3cret-cred@pp-gate:3128 and HTTPS_PROXY=http://ts-x:s3cret-cred@x\n",
             "said": "Done."}
    got = tr._hide_credentials(rec, shown)
    assert "s3cret-cred" not in json.dumps(got)


# -- round eight, found while testing: a share a file names is never looked up ---------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="Windows contacts the host a share path names")
def test_a_share_path_in_a_file_is_judged_without_contacting_its_host(app, tmp_path, monkeypatch):
    """realpath() of //host/share makes Windows reach that host (and offer her sign-in); nothing here may do it."""
    from pathlib import Path as _P
    from puffpai_core.zone3.toolsmith import docker_parts
    real_realpath, real_resolve = os.path.realpath, _P.resolve

    def no_share(p, *a, **k):
        assert not str(p).replace("\\", "/").startswith("//"), f"a share was looked up: {p}"
        return real_realpath(p, *a, **k)

    def no_share_resolve(self, *a, **k):
        assert not str(self).replace("\\", "/").startswith("//"), f"a share was looked up: {self}"
        return real_resolve(self, *a, **k)
    monkeypatch.setattr(os.path, "realpath", no_share)
    monkeypatch.setattr(_P, "resolve", no_share_resolve)
    model = {"services": {"web": {"build": {"context": "//d217-nowhere.invalid/share"},
                                  "volumes": ["//d217-nowhere.invalid/s:/x"], "env_file": ["//d217-nowhere.invalid/e"]}}}
    t = time.monotonic()
    assert dw.check(model, app, trying=True)[0]
    assert not cv._inside("//d217-nowhere.invalid/x", app) and not cv._inside(r"\\d217-nowhere.invalid\x", app)
    assert dw.outside_binds(model["services"]["web"], app) == ["//d217-nowhere.invalid/s"]
    (app / "compose.yaml").write_text(yaml.safe_dump(model), encoding="utf-8")
    assert "//d217-nowhere.invalid/share/Dockerfile" in docker_parts.parts(app, "compose.yaml")["unread"]
    assert zone(yaml.safe_dump(model), app).verdict == "deny"
    assert time.monotonic() - t < 1.5, time.monotonic() - t


def test_a_local_build_is_told_from_a_download_by_the_engines_own_record():
    """Docker's containerd image store gives a build made here a RepoDigest of its own (seen on this PC, 11-13), so
    the round-seven rule never fired there; the engine's Identity (Build or Pull) decides."""
    from test_t11_d217_r7 import _img
    d = Docker(images={
        "made:1": {**_img({"x": "y"}, ["made@sha256:" + "1" * 64]), "identity": {"Build": [{"Ref": "r"}]}},
        "pulled:1": {**_img(None, ["pulled@sha256:" + "2" * 64]), "identity": {"Pull": [{"Repository": "docker.io/p"}]}},
        "old:1": _img(None, ["old@sha256:" + "3" * 64])})               # an engine with no Identity: as before
    who = lambda n: cv.image_owner(d, "docker", n, "bot", "notes", trying=True)   # noqa: E731
    assert who("made:1") == "theirs" and who("pulled:1") == "pulled" and who("old:1") == "pulled"
