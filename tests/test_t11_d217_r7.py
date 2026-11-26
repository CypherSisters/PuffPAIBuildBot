"""D217, round seven: volumes never name a kernel filesystem, a share or a place in Docker's own machine; capabilities
and the other powers are closed lists; BuildBot names every image it builds and never overwrites one; the wall's own
networks are its own; and the checks are never skipped (chains, anchors, empty files, any first command). Fakes only;
real Docker is ``test_t11_d217_live6.py``."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
import yaml

from d217_docker_fake import Docker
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
    (tmp_path / "outside").mkdir()
    return folder


def zone(text, folder):
    return tz.check(text, folder=str(folder), kind="compose", cwd=str(folder))


def both_refuse(svc_or_model, app, words=""):
    model = svc_or_model if "services" in svc_or_model else {"services": {"web": {"image": "x/web", **svc_or_model}}}
    got = zone(yaml.safe_dump(model), app)
    problems = dw.check({"name": PROJECT, **model}, app, trying=True)[0]
    with pytest.raises(dw.WallRefused):
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model={"name": PROJECT, **model},
                    trying=True, allow_floor=True)
    assert got.verdict == "deny", got.line
    assert problems, model
    if words:
        assert words in got.line and any(words in p for p in problems), (got.line, problems)
    return got.line, problems


# -- 1. volumes, kernel filesystems and places inside Docker's own machine -----------------------------------------------

@pytest.mark.parametrize("vol", [
    {"driver_opts": {"type": "overlay", "device": "tmpfs", "o": "lowerdir=/run/desktop/mnt/host/c/tmp/x:/y"}},
    {"driver_opts": {"type": "cifs", "device": "tmpfs", "o": "unc=//host/share,username=x"}},
    {"driver_opts": {"type": "tmpfs", "device": "tmpfs"}}, {"driver": "nfs"}, {"driver": "rexray/ebs"}])
def test_a_volume_definition_with_driver_opts_or_another_driver_is_refused(vol, app):
    both_refuse({"services": {"web": {"image": "x", "volumes": ["d:/d"]}}, "volumes": {"d": vol}}, app)


@pytest.mark.parametrize("svc", [
    {"volumes": ["/run/desktop/mnt/host/c/Users:/x"]}, {"volumes": ["/mnt/host/c:/c"]}, {"volumes": ["/host_mnt/c:/c"]},
    {"volumes": ["/var/lib/docker/volumes:/v"]}, {"volumes": ["/proc:/p"]}, {"volumes": ["/sys:/s"]},
    {"volumes": ["/dev:/d"]}, {"volumes": [{"type": "bind", "source": "/run/desktop/mnt/host/c/tmp", "target": "/x"}]},
    {"volumes": [{"type": "bind", "source": ".", "target": "/x", "bind": {"propagation": "rshared"}}]},
    {"volumes": [{"type": "bind", "source": ".", "target": "/x", "bind": {"propagation": "slave"}}]},
    {"volumes": ["./data:/x:rshared"]}, {"volumes": ["./data:/x:ro,slave"]},
    {"volumes": [{"type": "volume", "source": "d", "target": "/x", "volume": {"subpath": "../other"}}]},
    {"volumes": [{"type": "cluster", "source": "x", "target": "/x"}]},
    {"tmpfs": ["/run:exec,size=64m"]}, {"tmpfs": ["/run:suid"]}, {"tmpfs": "/run:dev"},
    {"storage_opt": {"size": "1G"}}, {"isolation": "process"}, {"build": {"context": ".", "isolation": "hyperv"}}])
def test_kernel_filesystems_and_dockers_own_machine_are_refused(svc, app):
    model = {"services": {"web": {"image": "x/web", **svc}}, "volumes": {"d": {}}}
    both_refuse(model, app)


@pytest.mark.skipif(os.name != "nt", reason="Windows reads a Linux-style path in Docker's own machine")
def test_on_windows_any_linux_style_source_is_dockers_own_machine(app):
    both_refuse({"volumes": ["/etc:/e"]}, app, "a place inside Docker's own machine")
    assert not cv._inside("/x/y", app)


def test_ordinary_storage_still_passes(app):
    model = {"services": {"web": {"image": "x/web", "tmpfs": ["/tmp", "/run:size=64m,mode=1777,noexec"],
                                  "volumes": ["cache:/d", "./data:/data",
                                              {"type": "bind", "source": "./x", "target": "/x",
                                               "bind": {"propagation": "rprivate", "create_host_path": True}},
                                              {"type": "volume", "source": "cache", "target": "/s",
                                               "volume": {"subpath": "sub/dir", "nocopy": True}},
                                              {"type": "tmpfs", "target": "/m", "tmpfs": {"size": 1000, "mode": 1777}}]}},
             "volumes": {"cache": {}}}
    (app / "data").mkdir()
    (app / "x").mkdir()
    assert zone(yaml.safe_dump(model), app).verdict == "allow"
    assert dw.check(model, app, trying=True) == ([], [])


# -- 2. capabilities and the other powers ---------------------------------------------------------------------------

@pytest.mark.parametrize("cap", ["DAC_READ_SEARCH", "SYS_MODULE", "SYS_ADMIN", "NET_ADMIN", "SYS_PTRACE", "NET_RAW",
                                 "MKNOD", "cap_sys_rawio", "ALL", "BPF", "PERFMON", "SYSLOG", "LINUX_IMMUTABLE"])
def test_a_capability_not_on_the_list_is_refused_in_her_words(cap, app):
    line, problems = both_refuse({"cap_add": [cap]}, app)
    words = "asks for a power over this computer's Docker that BuildBot does not give (web: cap_add"
    assert words in line and any(words in p for p in problems)
    assert line.endswith("so it was not tried.")
    assert dw.check({"services": {"web": {"image": "x", "cap_add": [cap]}}}, app)[0][0].endswith("not started.")


def test_the_allowed_capabilities_pass(app):
    caps = ["CHOWN", "dac_override", "CAP_FOWNER", "FSETID", "KILL", "SETGID", "SETUID", "SETPCAP", "NET_BIND_SERVICE",
            "SYS_CHROOT", "AUDIT_WRITE", "SETFCAP", "IPC_LOCK", "cap_sys_nice"]
    model = {"services": {"web": {"image": "x/web", "cap_add": caps}}}
    assert zone(yaml.safe_dump(model), app).verdict == "allow"
    assert dw.check(model, app, trying=True) == ([], [])


@pytest.mark.parametrize("svc", [
    {"privileged": True}, {"pid": "host"}, {"ipc": "host"}, {"uts": "host"}, {"userns_mode": "host"},
    {"security_opt": ["seccomp:unconfined"]}, {"security_opt": ["seccomp=./profile.json"]},
    {"security_opt": ["apparmor=docker-default"]}, {"security_opt": ["label=type:x"]},
    {"devices": ["/dev/sda"]}, {"devices": ["/dev/nvme0n1:/dev/nvme0n1"]}, {"devices": ["/dev/mapper/root"]},
    {"devices": ["/dev/mem"]}, {"devices": ["/dev/kmsg"]}, {"devices": ["/dev/loop0"]}, {"devices": ["/dev/port"]},
    {"devices": [{"source": "/dev/vda", "target": "/dev/vda", "permissions": "rwm"}]},
    {"devices": ["/run/desktop/x:/dev/x"]}, {"device_cgroup_rules": ["c 1:3 mr"]}, {"oom_score_adj": -500},
    {"volumes": ["/var/run/docker.sock:/var/run/docker.sock"]}])
def test_the_other_powers_are_refused_even_with_a_floor_yes(svc, app):
    both_refuse(svc, app)


@pytest.mark.parametrize("svc", [{"devices": ["/dev/ttyUSB0:/dev/ttyUSB0"]}, {"devices": ["/dev/video0"]},
                                 {"devices": ["/dev/net/tun"]}])
def test_a_device_that_is_not_a_disk_stays_a_floor_item(svc, app):
    model = {"services": {"web": {"image": "x", **svc}}}
    problems, floor = dw.check(model, app, trying=True)
    assert not problems and floor


def test_ordinary_values_pass(app):
    model = {"services": {"web": {"image": "x/web", "security_opt": ["no-new-privileges:true"], "oom_score_adj": 200,
                                  "ipc": "shareable", "pid": "", "ulimits": {"memlock": {"soft": -1, "hard": -1}}}}}
    assert zone(yaml.safe_dump(model), app).verdict == "allow"
    assert dw.check(model, app, trying=True) == ([], [])


def test_the_wall_drops_net_raw_and_mknod_from_every_app_service_keeping_its_own_drops():
    model = {"services": {"web": {"image": "x"}, "db": {"image": "y", "cap_drop": ["ALL"]},
                          "w2": {"image": "z", "cap_drop": ["cap_chown"]}}}
    doc = yaml.safe_load(dw.render("notes", model, URL).replace("!override", "").replace("!reset", ""))
    assert doc["services"]["web"]["cap_drop"] == ["MKNOD", "NET_RAW"]
    assert doc["services"]["db"]["cap_drop"] == ["ALL", "MKNOD", "NET_RAW"]
    assert doc["services"]["w2"]["cap_drop"] == ["CHOWN", "MKNOD", "NET_RAW"]
    assert "cap_drop: !override" in dw.render("notes", model, URL)


# -- 3. BuildBot names every image it builds -------------------------------------------------------------------------

def test_the_wall_names_each_built_image_and_build_tags_are_refused(app):
    model = {"name": PROJECT, "services": {"web": {"build": {"context": "."}, "image": "postgres:16.14"},
                                           "Admin": {"build": "."}, "db": {"image": "postgres:16"}}}
    doc = yaml.safe_load(dw.render("notes", model, URL, trying=True, project=PROJECT)
                         .replace("!override", "").replace("!reset", ""))
    assert doc["services"]["web"]["image"] == f"{PROJECT}-web" and doc["services"]["Admin"]["image"] == f"{PROJECT}-admin"
    assert "image" not in doc["services"]["db"]
    app_doc = yaml.safe_load(dw.render("notes", model, URL, project="puffpai-notes").replace("!override", "")
                             .replace("!reset", ""))
    assert app_doc["services"]["web"]["image"] == "puffpai-notes-web"
    assert "image: \"puffpai-try-notes-web\"" in dw.render("notes", model, URL, trying=True)      # never an app's name
    assert yaml.safe_load(dw.build_labels("notes", model).replace("!override", ""))["services"]["web"]["image"] == \
        "puffpai-notes-web"
    both_refuse({"build": {"context": ".", "tags": ["postgres:16.14"]}}, app, "build.tags")


def _img(labels=None, digests=None, id="sha256:" + "a" * 64):
    return {"id": id, "labels": labels, "digests": digests or []}


def ours(trying=True, install=""):
    return {dl.OWNER: "1", dl.BOT: "bot", dl.PACKAGE: "notes", dl.ROLE: "try" if trying else "app",
            **({dl.TRY: "1"} if trying else {}), **({dl.INSTALL: install} if install else {})}


def test_who_an_image_is():
    d = Docker(images={"a:latest": _img(ours()), "b:latest": _img({"x": "y"}), "c:latest": _img(None, ["c@sha256:1"]),
                       "d:latest": _img(ours(trying=False)), "e:latest": _img({**ours(), dl.PACKAGE: "other"})})
    who = lambda n, t=True: cv.image_owner(d, "docker", n, "bot", "notes", trying=t)   # noqa: E731
    assert who("a") == "ours" and who("b") == "theirs" and who("c") == "pulled" and who("zzz") == "absent"
    assert who("d") == "theirs" and who("d", False) == "ours" and who("e") == "theirs"
    assert cv.image_owner(Docker(fail={"image"}), "docker", "a", "bot", "notes", trying=True) == "unknown"
    other = Docker(images={"f:latest": _img(ours(install="otherbotid")), "g:latest": _img(ours(install="mine"))})
    assert cv.image_owner(other, "docker", "f", "bot", "notes", "mine", trying=True) == "theirs"     # another bot's
    assert cv.image_owner(other, "docker", "g", "bot", "notes", "mine", trying=True) == "ours"


def test_a_trys_end_removes_only_the_images_it_built():
    d = Docker(images={f"{PROJECT}-web:latest": _img(ours()), f"{PROJECT}-x:latest": _img({"a": "b"}),
                       "postgres:16.14": _img(None, ["p@sha256:1"]), "puffpai-notes-web:latest": _img(ours(False))})
    assert cv.remove_try_images(d, "docker", PROJECT) == [f"image {PROJECT}-web:latest"]
    assert set(d.images) == {f"{PROJECT}-x:latest", "postgres:16.14", "puffpai-notes-web:latest"}
    assert cv.remove_try_images(d, "docker", "puffpai-notes") == []            # never an installed app's


@pytest.fixture
def world(tmp_path, state):
    from toolsmith_fakes import FIXTURES, World
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


def _try_with(world, compose):
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    (t.folder / "compose.yaml").write_text(compose, encoding="utf-8")
    world.ports.docker_wall = True
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}   # never real Docker
    rec.compose = {"project": f"puffpai-try-{rec.pkg_id}-0a1b2c3d", "files": ["compose.yaml"], "before": [], "argv": []}
    return t, rec


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_never_overwrites_an_image_that_is_not_its_own(world):
    t, rec = _try_with(world, "services:\n  web:\n    build: .\n    image: postgres:16.14\n  db:\n    image: d217-own:1\n")
    (rec.folder / "Dockerfile").write_text("FROM postgres:16.14\n", encoding="utf-8")   # round 15: a build has text
    project = rec.compose["project"]
    world.ports.docker_runner = Docker(images={f"{project}-web:latest": _img({"x": "y"})})
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv == [] and said.startswith(f"Docker already has an image named {project}-web")
    world.ports.docker_runner = Docker(images={"d217-own:1": _img({"made": "here"})})        # made here, never pulled
    argv, said = world.host.trials._compose(rec, ["up", "-d"])
    assert argv == [] and "made on this computer, not downloaded" in said
    from puffpai_core import install_id
    mine = {**ours(install=dl.clean(install_id.get(world.host.state))), dl.BOT: dl.clean(world.host.state.name),
            dl.PACKAGE: rec.pkg_id}
    world.ports.docker_runner = Docker(images={"d217-own:1": _img(None, ["d217-own@sha256:1"]),
                                               f"{project}-web:latest": _img(mine)})
    argv, said = world.host.trials._compose(rec, ["up", "-d"])
    assert argv and not said, said


def test_an_install_never_overwrites_an_image_that_is_not_its_own(core, app, monkeypatch):
    from puffpai_core.steward.steward import StewardError
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    monkeypatch.setattr(dw, "load_model", lambda *a, **k: {"name": "puffpai-notes",
                                                           "services": {"web": {"build": {"context": str(app)}}}})
    core.steward.docker_runner = Docker(images={"puffpai-notes-web:latest": _img({"theirs": "1"})})
    with pytest.raises(StewardError) as e:
        core.steward._build_stays_inside("notes", app, {"name": "Notes"}, {"file": "compose.yaml"}, {})
    assert "already has an image named puffpai-notes-web" in str(e.value) and "Notes was not set up" in str(e.value)
    core.steward.docker_runner = Docker()
    core.steward._build_stays_inside("notes", app, {"name": "Notes"}, {"file": "compose.yaml"}, {})


# -- 4. the wall's own networks -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [
    {"services": {"web": {"image": "x", "networks": ["pp-notes-inner"]}}, "networks": {"pp-notes-inner": {}}},
    {"services": {"web": {"image": "x", "networks": {"pp-notes-out": {}}}},
     "networks": {"pp-notes-out": {"driver_opts": {"com.docker.network.bridge.enable_ip_masquerade": "true"}}}},
    {"services": {"web": {"image": "x"}}, "networks": {"pp-other": {"attachable": True}}}])
def test_a_network_named_like_the_walls_own_is_refused(model, app):
    both_refuse(model, app, "a name the wall keeps for its own")


def test_the_walls_own_networks_are_written_whole():
    text = dw.render("notes", {"services": {"web": {"image": "x"}}}, URL)
    assert "  pp-notes-inner: !override" in text and "  pp-notes-out: !override" in text


# -- 5. no check sits in a branch that can be skipped -------------------------------------------------------------------

def test_an_anchor_that_merges_a_power_in_is_seen_by_both(app):
    text = "x-p: &p\n  privileged: true\nservices:\n  web:\n    <<: *p\n    image: x\n"
    assert zone(text, app).verdict == "deny"
    with pytest.raises(dw.WallRefused):
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model=yaml.safe_load(text), trying=True)


@pytest.mark.parametrize("files", [
    {"compose.yaml": "include:\n  - a.yml\n", "a.yml": "include:\n  - {out}/b.yml\nservices:\n  a: {{image: x}}\n"},
    {"compose.yaml": "include:\n  - a.yml\n", "a.yml": "services:\n  a:\n    image: x\n    extends:\n"
                                                         "      file: {out}/b.yml\n      service: b\n"},
    {"compose.yaml": "include:\n  - sub/a.yml\n", "sub/a.yml": "include:\n  - ../../../outside/b.yml\n"},
    {"compose.yaml": "include:\n  - a.yml\n", "a.yml": "include:\n  - https://example.com/x.yml\n"},
    {"compose.yaml": "include:\n  - a.yml\n", "a.yml": "services:\n  a:\n    image: x\n    env_file: {out}/x.env\n"}])
def test_a_chain_reaching_outside_is_refused_by_both_checks(files, app, tmp_path):
    out = (tmp_path / "outside").as_posix()
    (tmp_path / "outside" / "b.yml").write_text("services:\n  b: {image: x}\n", encoding="utf-8")
    for rel, body in files.items():
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_text(body.format(out=out), encoding="utf-8")
    got = zone((app / "compose.yaml").read_text(encoding="utf-8"), app)
    assert got.verdict == "deny" and "not in its own folder" in got.line, got.line
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, trying=True, project=PROJECT,
                    out_dir=tmp_path / "snap", runner=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "x"))
    assert "not in its own folder" in str(e.value)


@pytest.mark.parametrize("text", ["", "   \n", "- just\n- a list\n", "services: [\n", "include:\n  - a.yml\n",
                                  "services: {}\n", "name: x\n"])
def test_an_empty_odd_or_service_less_file_is_never_passed(text, app, tmp_path):
    (app / "a.yml").write_text("services: {}\n", encoding="utf-8")
    (app / "compose.yaml").write_text(text, encoding="utf-8")
    got = zone(text, app)
    with pytest.raises(dw.WallRefused):
        dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, trying=True, project=PROJECT,
                    out_dir=tmp_path / "snap", runner=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "x"))
    assert got.verdict == "deny" or text.startswith(("include", "services: {}")), got


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("sub", [["down"], ["ps"], ["logs"], ["config"], ["config", "--services"], ["images"]])
def test_every_first_command_meets_both_checks(sub, world):
    """The zone check on the file and the wall's check run for the try's FIRST compose command, whatever it is."""
    t, rec = _try_with(world, "services:\n  web:\n    image: x\n")
    rec.compose = None
    world.ports.docker_runner = Docker()
    trials, seen = world.host.trials, []
    real_zone, real_wall = trials._zone, world.ports.docker_override
    trials._zone = lambda r, text, kind: seen.append(("zone", kind)) or real_zone(r, text, kind)
    world.ports.docker_override = lambda *a, **k: seen.append(("wall", k.get("project"))) or real_wall(*a, **k)
    argv, said = trials._compose(rec, sub)
    assert argv and ("zone", "compose") in seen and any(s[0] == "wall" and s[1] for s in seen), (seen, said)
    assert seen.index(("zone", "compose")) < next(i for i, s in enumerate(seen) if s[0] == "wall")
