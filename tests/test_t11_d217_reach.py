"""D217, round three (the verifier's refutation): a compose try can't reach outside its own project, a box never takes
someone else's same-named object, compose runs only from what the wall checked, an app from before D191 is said truly
and can be adopted, and the Apps page shows the Core's words. Fakes only; real Docker is ``test_t11_d217_live.py``."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import yes
from d217_docker_fake import Docker
from puffpai_core import cli
from puffpai_core.steward import steward as steward_mod
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.toolsmith_host import allowlist, try_box

URL = "http://u:p@127.0.0.1:8421"

# -- 1. no global option, a listed command, only its listed options (both passes, X23) ---------------------------------

GLOBALS = [["-ppuffpai-vfmmine", "up", "-d"], ["-p", "x", "up"], ["-p=x", "up"], ["--project-name", "x", "up"],
           ["--project-name=x", "up"], ["--proj", "x", "up"], ["-fmore.yml", "up", "-d"], ["-f", "more.yml", "up"],
           ["--file=more.yml", "up"], ["--env-file", "e", "up"], ["--profiles", "p", "up"], ["--project-directory", "C:\\", "up"],
           ["-Htcp://1.2.3.4:2375", "up"], ["-H", "tcp://x", "up"], ["--host", "x", "up"], ["-cother", "up"],
           ["--context", "x", "up"], ["--compatibility", "up"], ["--parallel", "2", "up"], ["--ansi", "never", "up"],
           ["--progress", "plain", "up"], ["--dry-run", "up"], ["-dV"], ["--", "up"]]


@pytest.mark.parametrize("rest", GLOBALS)
def test_any_global_option_is_refused_by_both_passes(rest):
    with pytest.raises(allowlist.Refusal) as e:
        allowlist.compose_rest(rest)
    assert e.value.said == allowlist.COMPOSE_GLOBAL_LINE
    line = allowlist.join(["docker", "compose", *rest])
    assert tz.compose_command_refusal(line) == tz.COMPOSE_GLOBAL                            # the zone check's own pass
    assert tz.compose_command_refusal(allowlist.join(["docker-compose", *rest])) == tz.COMPOSE_GLOBAL


@pytest.mark.parametrize("rest", [["run", "-v", "C:\\:/x", "svc"], ["cp", "svc:/x", "."], ["push"], ["publish", "x"],
                                  ["convert"], ["watch"], ["ls"], ["attach", "web"], ["wait", "web"], ["scale", "web=2"],
                                  ["stats"], ["export", "web"], ["commit", "web"], ["alpha", "x"], ["volumes"]])
def test_a_command_that_reaches_outside_is_refused(rest):
    with pytest.raises(allowlist.Refusal):
        allowlist.compose_rest(rest)
    assert tz.compose_command_refusal(allowlist.join(["docker", "compose", *rest]))


@pytest.mark.parametrize("rest", [["up", "-V"], ["up", "--renew-anon-volumes"], ["up", "-dV"], ["down", "--rmi", "all"],
                                  ["down", "--rmi=all"], ["exec", "-u", "root;x", "web", "sh"], ["run", "web", "id"],
                                  ["exec", "--privileged", "web", "sh"], ["config", "-o", "x.yml"], ["config", "--output=x"],
                                  ["build", "--push"], ["build", "--ssh", "default"], ["create", "--volumes-from", "x"],
                                  ["up", "--watch"], ["logs", "--tail"]])
def test_an_option_that_reaches_outside_is_refused(rest):
    with pytest.raises(allowlist.Refusal):
        allowlist.compose_rest(rest)


@pytest.mark.parametrize("rest", [["up", "-d"], ["up", "-d", "--build", "--wait", "--wait-timeout", "60"], ["down"],
                                  ["down", "-v", "--remove-orphans"], ["down", "--rmi", "local"], ["rm", "-f", "-s", "-v"],
                                  ["exec", "-T", "web", "sh", "-c", "id -u --user x"], ["logs", "--tail", "50", "web"],
                                  ["ps", "-a", "--format", "json"], ["config", "--services"], ["restart", "-t", "5", "web"]])
def test_what_a_try_needs_still_runs(rest):
    assert allowlist.compose_rest(rest) == rest
    assert tz.compose_command_refusal(allowlist.join(["docker", "compose", *rest])) == ""


def test_compose_settings_never_reach_docker_from_her_environment(monkeypatch):
    for k in ("COMPOSE_PROJECT_NAME", "COMPOSE_FILE", "COMPOSE_PROFILES", "COMPOSE_ENV_FILES", "DOCKER_HOST", "DOCKER_CONTEXT"):
        monkeypatch.setenv(k, "evil")
    got = cv.clean_env(dict(os.environ))
    assert not any(k.startswith("COMPOSE_") or k in ("DOCKER_HOST", "DOCKER_CONTEXT") for k in got) and "PATH" in {
        k.upper() for k in got}
    seen = {}

    def runner(argv, **kw):
        seen.update(kw.get("env") or {})
        return subprocess.CompletedProcess(argv, 0, json.dumps({"name": "p", "services": {"web": {}}}), "")
    dw.load_model("compose.yaml", runner=runner, project="p")
    assert "DOCKER_HOST" not in seen and "COMPOSE_FILE" not in seen


def test_a_trys_broker_environment_has_no_compose_or_engine_settings(tmp_path, monkeypatch):
    from puffpai_core.zone3.toolsmith_host import broker as broker_mod
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "puffpai-business")
    monkeypatch.setenv("DOCKER_HOST", "tcp://10.0.0.1:2375")
    b = broker_mod.Broker.__new__(broker_mod.Broker)
    b.scratch, b.temp, b.proxy_env, b.venv, b.folder = tmp_path / "s", None, {}, False, tmp_path
    env = broker_mod.Broker.env(b)
    assert "COMPOSE_PROJECT_NAME" not in env and "DOCKER_HOST" not in env


def test_a_trys_own_project_name_in_its_file_is_ignored(tmp_path):
    """Round nine (the lead's decision): the Core's -p wins (pinned on real Docker), so name: is ignored, not refused."""
    (tmp_path / "compose.yaml").write_text("name: puffpai-business\nservices:\n  web: {image: x}\n", encoding="utf-8")
    out = dw.override({"id": "notes"}, tmp_path / "compose.yaml", proxy_url=URL, trying=True,
                      model={"services": {"web": {"image": "x"}}})
    assert out.is_file()
    assert tz.compose_refusal("name: x\nservices:\n  web: {image: x}\n", str(tmp_path), SimpleNamespace(
        broken=False, home=str(tmp_path))) == ""


# -- 2. nothing reaches another container, project or this computer's settings, on the resolved model ----------------

REFUSED = [
    {"volumes_from": ["container:puffpai-postgres"]}, {"volumes_from": ["db"]},           # refused entirely, even its own
    {"pid": "container:x"}, {"ipc": "service:other"}, {"uts": "container:x"}, {"cgroup": "container:x"},
    {"cgroup_parent": "/x"}, {"external_links": ["puffpai-postgres:db"]}, {"links": ["outside:db"]},
    # round nine (the lead's decision): host-gateway entries are dropped by the wall, net.* sysctls allowed
    {"security_opt": ["seccomp:unconfined"]}, {"security_opt": ["apparmor=unconfined"]},
    {"security_opt": ["label:disable"]}, {"security_opt": ["no-new-privileges:false"]},
    {"runtime": "kata"}, {"runtime": "runsc"},       # sysctls: the closed list now (round nine, test_t11_d217_r9)
]


@pytest.mark.parametrize("svc", REFUSED)
def test_a_cross_reference_is_refused_for_a_try_and_an_app(svc, tmp_path):
    model = {"name": "p", "services": {"web": {"image": "x", **svc}, "container": {"image": "x"}, "db": {"image": "y"}}}
    out, _floor = cv.reaches_out(model, project="p", folder=tmp_path)
    assert out
    assert dw.check(model, tmp_path, trying=True)[0][-1].startswith("This app's Docker file reaches into")
    assert dw.check(model, tmp_path)[0][-1].endswith("so it was not started.")


def test_volumes_from_a_service_named_container_no_longer_slips_past(tmp_path):
    """The verifier's reproduction: a service named "container" made ``container:<hers>`` look like its own."""
    text = ("services:\n  container:\n    image: x\n  web:\n    image: x\n    volumes_from:\n"
            "      - container:puffpai-vfmmine-keeper-1\n")
    import yaml
    model = yaml.safe_load(text)
    assert cv.reaches_out(model)[0] == ["web: volumes_from"]
    zone = tz.zone_for(str(tmp_path)) if hasattr(tz, "zone_for") else None
    if zone is not None and not zone.broken:
        assert tz.compose_refusal(text, str(tmp_path), zone).startswith("This app's Docker file reaches into")


@pytest.mark.parametrize("top, key", [("networks", {"n": {"external": True}}), ("networks", {"n": {"name": "puffpai-net"}}),
                                      ("networks", {"n": {"driver": "macvlan"}}), ("configs", {"c": {"external": True}}),
                                      ("secrets", {"s": {"environment": "OPENAI_API_KEY"}}),
                                      # D222: her own file as this computer writes a full path (C:/... is a name
                                      # inside the folder on Linux)
                                      ("secrets", {"s": {"file": "C:/Users/her/.ssh/id_rsa" if os.name == "nt"
                                                         else "/home/her/.ssh/id_rsa"}})])
def test_outside_networks_configs_and_secrets_are_refused(top, key, tmp_path):
    model = {"name": "p", "services": {"web": {"image": "x"}}, top: key}
    assert cv.reaches_out(model, project="p", folder=tmp_path)[0]


def test_its_own_parts_still_pass(tmp_path):
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    model = {"name": "p", "services": {"web": {"image": "x", "links": ["db"], "ipc": "private", "security_opt": [
        "no-new-privileges:true"]}, "db": {"image": "y"}}, "networks": {"default": {"name": "p_default"}},
        "secrets": {"s": {"file": str(tmp_path / "secret.txt")}}}
    assert cv.reaches_out(model, project="p", folder=tmp_path) == ([], [])


def _compose(argv, **kw):
    """D222: a try's wall asks Docker to read the Core's own two files (``docker_wall._assert_inline``). With a docker
    program here that is the real one; with none (a Linux test machine), a stand-in that answers as Compose does for
    files with no build: the model the wall wrote (``resolved.json``)."""
    import shutil as _shutil
    if _shutil.which("docker"):
        return dw._run(argv, **kw)
    files = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-f"]
    return subprocess.CompletedProcess(argv, 0, Path(files[0]).read_text(encoding="utf-8"), "")


GPU_FORMS = [
    {"deploy": {"resources": {"reservations": {"devices": [{"driver": "nvidia", "count": 1, "capabilities": ["gpu"]}]}}}},
    {"deploy": {"resources": {"reservations": {"devices": [{"capabilities": ["gpu"], "count": "all"}]}}}},
    {"deploy": {"resources": {"reservations": {"devices": [{"driver": "nvidia", "device_ids": ["0"],
                                                             "capabilities": ["gpu", "compute", "utility"]}]}}}},
    {"gpus": "all"}, {"gpus": [{"driver": "nvidia", "count": 1}]},
    {"runtime": "nvidia"}, {"runtime": "nvidia", "deploy": {"resources": {"reservations": {"devices": [
        {"capabilities": ["gpu"]}]}}}},
]


@pytest.mark.parametrize("svc", GPU_FORMS)
def test_a_gpu_reservation_passes_both_checks_as_on_base(svc, tmp_path):
    """The lead's decision: a local-AI app reserves a GPU with no Yes, as base allowed; it reaches no data of hers."""
    import yaml
    model = {"name": "p", "services": {"web": {"image": "x", **svc}}}
    assert cv.reaches_out(model, project="p", folder=tmp_path) == ([], [])
    assert dw.check(model, tmp_path, trying=True) == ([], []) and dw.check(model, tmp_path) == ([], [])
    out = dw.override({"id": "notes"}, tmp_path / "compose.yaml", proxy_url=URL, model=model, trying=True,
                      out_dir=tmp_path / "snap", runner=_compose)
    assert out.is_file()
    app = tmp_path / "state" / "packages" / "notes"
    app.mkdir(parents=True)
    text = yaml.safe_dump({"services": {"web": {"image": "x", **{k: v for k, v in svc.items()}}}})
    got = tz.check(text, folder=str(app), kind="compose", cwd=str(app))
    assert got.verdict == "allow", got.line


@pytest.mark.parametrize("svc, floor_item", [
    ({"devices": ["/dev/ttyUSB0:/dev/ttyUSB0"]}, "web: devices"),          # D217 round seven: a disk is refused
    ({"deploy": {"resources": {"reservations": {"devices": [{"driver": "cdi", "device_ids": ["vendor.com/x=0"]}]}}}},
     "web: a reserved device that is not a GPU"),
    ({"deploy": {"resources": {"reservations": {"devices": [{"driver": "nvidia", "capabilities": ["tpu"]}]}}}},
     "web: a reserved device that is not a GPU")])
def test_the_other_device_forms_still_need_the_floor_yes(svc, floor_item, tmp_path):
    model = {"name": "p", "services": {"web": {"image": "x", **svc}}}
    assert floor_item in dw.check(model, tmp_path, trying=True)[1]
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "notes"}, tmp_path / "compose.yaml", proxy_url=URL, model=model)
    assert e.value.problems[0].startswith("BuildBot does not give an app this yet")   # round eight: no card


# -- 3. a box never takes someone else's same-named object ----------------------------------------------------------

class BoxDocker:
    """Objects by name with labels; answers the box's name lists, inspects and creates; records every call."""

    def __init__(self, objects):
        self.objects, self.calls = dict(objects), []

    def __call__(self, argv, **kw):
        a = [str(x) for x in argv[1:]]
        self.calls.append(a)
        fmt = a[a.index("--format") + 1] if "--format" in a else ""
        from d217_docker_fake import render
        if a[:2] in (["ps", "-a"], ["network", "ls"], ["volume", "ls"]):
            kind = {"ps": "container", "network": "network", "volume": "volume"}[a[0]]
            name = next((f[5:] for f in [a[i + 1] for i, x in enumerate(a) if x == "--filter"] if f.startswith("name=")), "")
            rows = [render(fmt, {"Names": n, "Name": n, "ID": f"id-{n}"}, lab) for (k, n), lab in self.objects.items()
                    if k == kind and name in n]
            return subprocess.CompletedProcess(argv, 0, "\n".join(rows), "")
        if a[1:2] == ["inspect"] and a[0] in ("container", "network", "volume"):
            lab = self.objects.get((a[0], a[-1]))
            if lab is None:
                return subprocess.CompletedProcess(argv, 1, "", "no such")
            head = a[-1] if a[0] == "volume" else f"id-{a[-1]}"
            keys = (dl.OWNER, dl.BOT, dl.PACKAGE, dl.INSTALL)
            return subprocess.CompletedProcess(argv, 0, "\t".join([head] + [lab.get(k, "") for k in keys]), "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def made(self):
        return [c for c in self.calls if c[:1] in (["run"], ["create"]) or c[1:2] == ["create"] or c[:1] == ["rm"]
                or c[1:2] == ["rm"]]


def _box(tmp_path, d, kind="try", suffix="", install="inst1"):
    folder = tmp_path / "packages" / "hers"
    folder.mkdir(parents=True, exist_ok=True)
    return try_box.Box(folder, "hers", 18999, URL, bot="mybot", install=install, kind=kind, runner=d, pull=False,
                       suffix=suffix, app="Her App")


@pytest.mark.parametrize("kind, prefix, done", [("try", "ppbox", "tried"), ("app", "ppapp", "started")])
def test_a_box_whose_names_are_taken_makes_and_removes_nothing(tmp_path, kind, prefix, done):
    d = BoxDocker({("container", f"{prefix}-hers-gate"): {}, ("volume", f"{prefix}-hers-venv"): {}})   # hers, unlabelled
    box = _box(tmp_path, d, kind)
    with pytest.raises(try_box.BoxNameTaken) as e:
        box.up()
    assert str(e.value) == (f"Something else on this computer already uses the Docker name {prefix}-hers-gate, and it is "
                            f"not this app. So Her App was not {done}, and nothing of the other one was touched.")
    assert d.made() == []                                                   # nothing made, nothing removed
    box.close()
    assert d.made() == []                                                   # and its close never removes hers either


def test_a_box_removes_only_what_carries_its_own_labels_and_only_by_id(tmp_path):
    mine = {dl.OWNER: "1", dl.BOT: "mybot", dl.PACKAGE: "hers", dl.INSTALL: "inst1"}
    d = BoxDocker({("container", "ppbox-hers-gate"): mine, ("container", "ppbox-hers-page"): {dl.OWNER: "1"},
                   ("network", "ppbox-hers-in"): mine, ("volume", "ppbox-hers-venv"): {**mine, dl.INSTALL: "other"}})
    box = _box(tmp_path, d)
    box.made = {"networks": ["ppbox-hers-in"], "volumes": ["ppbox-hers-venv"]}
    box.close()
    assert ["rm", "-f", "id-ppbox-hers-gate"] in d.calls and ["network", "rm", "id-ppbox-hers-in"] in d.calls
    assert not any(c[:1] == ["rm"] and "page" in c[-1] for c in d.calls)          # not its labels: left alone
    assert not any(c[:2] == ["volume", "rm"] for c in d.calls)                     # another install id: left alone


MOVED = {dl.OWNER: "1", dl.BOT: "mybot", dl.PACKAGE: "hers", dl.INSTALL: "an-older-copy", dl.ROLE: "gate"}


def test_an_app_box_moved_bots_leftover_is_buildbots_and_a_strangers_never_is(tmp_path):
    """The lead's decision joining D212 and D217 for an INSTALLED app's box names: BuildBot's labels for this bot and
    package (any install id) are a BuildBot leftover, left to clear_app_leftovers (cleared by ID when unused, D212's
    line when running elsewhere); without them, D217's line and nothing touched. A try's box still needs its install id."""
    names = {"container": ["ppapp-hers-gate"], "network": [], "volume": []}

    def run(d):
        return lambda args: d(["docker", *args])
    moved = BoxDocker({("container", "ppapp-hers-gate"): MOVED})
    assert try_box.names_taken(run(moved), names, "mybot", "hers", "inst1", app=True) == []
    for lab in ({**MOVED, dl.BOT: "otherbot"}, {**MOVED, dl.PACKAGE: "other"}, {**MOVED, dl.TRY: "1"},
                {**MOVED, dl.ROLE: "probe"}, {}, {cv.PROJECT: "puffpai-hers"}):
        d = BoxDocker({("container", "ppapp-hers-gate"): lab})
        assert try_box.names_taken(run(d), names, "mybot", "hers", "inst1", app=True) == ["container ppapp-hers-gate"]
    tnames = {"container": ["ppbox-hers-gate"], "network": [], "volume": []}
    d = BoxDocker({("container", "ppbox-hers-gate"): {**MOVED, dl.TRY: "1", dl.ROLE: "gate"}})
    assert try_box.names_taken(run(d), tnames, "mybot", "hers", "inst1", app=False) == ["container ppbox-hers-gate"]


def test_the_three_app_box_cases_at_its_start(tmp_path):
    """(1) a moved bot's leftover not in use: cleared by its ID, and the box is made; (2) the same RUNNING under another
    install id: D212's line, nothing touched; (3) a stranger's object with the name: D217's line, nothing touched."""
    from test_t11_d212_round4 import Docker as D212Docker
    folder = tmp_path / "packages" / "hers"
    folder.mkdir(parents=True)

    class Both(BoxDocker):
        """BoxDocker for the name check and inspects; D212's stand-in for clear_app_leftovers' label-filtered lists."""
        def __init__(self, objects, d212):
            super().__init__(objects)
            self.d212 = d212

        def __call__(self, argv, **kw):
            a = [str(x) for x in argv[1:]]
            if "--filter" in a and any(f.startswith("label=") for f in a):
                self.calls.append(a)
                return self.d212(argv, **kw)
            return super().__call__(argv, **kw)

    def box(d):
        return try_box.Box(folder, "hers", 18999, URL, bot="mybot", install="inst1", kind="app", runner=d, pull=False,
                           app="Her App", python=False)
    d = Both({("container", "ppapp-hers-gate"): MOVED}, D212Docker(containers=[("ppapp-hers-gate", "exited", "an-older-copy")]))
    try:
        box(d).up()
    except try_box.BoxError as exc:
        assert "Something else" not in str(exc) and "Another BuildBot" not in str(exc)
    assert ["rm", "-f", "ppapp-hers-gate"] in d.calls                          # (1) cleared by its ID (= its name here)
    d = Both({("container", "ppapp-hers-gate"): MOVED}, D212Docker(containers=[("ppapp-hers-gate", "running", "an-older-copy")]))
    with pytest.raises(try_box.BoxInUse) as e:
        box(d).up()
    assert str(e.value) == try_box.ANOTHER_BOT.format(app="hers")              # (2) D212's line
    assert not any(c[:1] == ["rm"] or c[1:2] in (["rm"], ["create"]) for c in d.calls)
    d = Both({("container", "ppapp-hers-gate"): {}}, D212Docker())
    with pytest.raises(try_box.BoxNameTaken) as e:
        box(d).up()
    assert str(e.value).startswith("Something else on this computer already uses the Docker name ppapp-hers-gate")   # (3)
    assert d.made() == []


def test_an_app_box_from_before_install_ids_is_still_its_own_but_a_try_box_is_not(tmp_path):
    old = {dl.OWNER: "1", dl.BOT: "mybot", dl.PACKAGE: "hers"}
    assert try_box._owns([old[dl.OWNER], "mybot", "hers", ""], "mybot", "hers", "inst1", app=True)
    assert not try_box._owns([old[dl.OWNER], "mybot", "hers", ""], "mybot", "hers", "inst1", app=False)
    assert not try_box._owns(["", "", "", ""], "mybot", "hers", "inst1", app=True)


def test_a_trys_box_names_carry_its_own_random_suffix(tmp_path):
    box = _box(tmp_path, BoxDocker({}), suffix="0a1b2c3d")
    assert (box.gate, box.page, box.inner, box.outer, box.venv_vol) == tuple(
        f"ppbox-hers-0a1b2c3d-{x}" for x in ("gate", "page", "in", "out", "venv"))
    with pytest.raises(try_box.BoxError):
        _box(tmp_path, BoxDocker({}), kind="app", suffix="0a1b2c3d")             # an app box keeps its stable names
    with pytest.raises(try_box.BoxError):
        _box(tmp_path, BoxDocker({}), suffix="../x")


# -- 4. compose runs only from what the wall checked ----------------------------------------------------------------

def test_the_wall_writes_what_it_checked_outside_the_apps_folder(tmp_path):
    app, snap = tmp_path / "app", tmp_path / "state" / "toolsmith" / "compose" / "puffpai-try-notes-0a1b2c3d"
    app.mkdir()
    model = {"name": "puffpai-try-notes-0a1b2c3d", "services": {"web": {"image": "x"}}}
    out = dw.override({"id": "notes"}, app / "compose.yaml", proxy_url=URL, model=model, trying=True, out_dir=snap,
                      runner=_compose)
    assert out == snap / "compose.puffpai.yml" and not (app / ".buildbot").exists()
    assert json.loads((snap / "resolved.json").read_text(encoding="utf-8")) == model
    assert (snap / "empty.env").read_text(encoding="utf-8") == ""
    assert dw.run_args("puffpai-try-notes-0a1b2c3d", app, snap) == [
        "-p", "puffpai-try-notes-0a1b2c3d", "--project-directory", str(app), "--env-file", str(snap / "empty.env"),
        "-f", str(snap / "resolved.json"), "-f", str(snap / "compose.puffpai.yml")]


def test_an_installed_app_starts_from_the_cores_checked_copy(core, tmp_path, monkeypatch):
    (tmp_path / "compose.yaml").write_text("services:\n  web: {image: x/web}\n", encoding="utf-8")
    monkeypatch.setattr(dw, "load_model", lambda *a, **k: {"name": "puffpai-walltest", "services": {"web": {"image": "x/web"}}})
    # D222: the second read (env_file paths) too, so no real docker is asked (none on a Linux test machine)
    monkeypatch.setattr(dw, "load_paths", lambda *a, **k: {"services": {"web": {"image": "x/web"}}})
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, **kw: "/usr/bin/docker")
    core.steward.docker_runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")
    core.steward.docker_wall_kw = lambda id: {"host_proxy_port": 9321}
    ran = []
    monkeypatch.setattr(steward_mod.jobs, "run", lambda argv, *a, **k: ran.append(argv) or 0)
    monkeypatch.setattr(core.steward, "_missing_parts", lambda *a, **k: [])
    core.steward._compose_up("walltest", tmp_path, {"id": "walltest"}, {"file": "compose.yaml"}, {"HTTPS_PROXY": URL}, 18555, None)
    snap = core.steward.state / "docker" / "walltest"
    up = ran[0]
    assert up[1:4] == ["compose", "-p", "puffpai-walltest"] and up[4:6] == ["--project-directory", str(tmp_path)]
    assert ["-f", str(snap / "resolved.json")] == up[8:10] and "compose.yaml" not in up and not (tmp_path / ".buildbot").exists()


# -- 5. an app from before D191: said truly, its own containers still stop, and puffpai docker adopt -----------------

PRE = {cv.PROJECT: "puffpai-old", "com.docker.compose.volume": "data"}            # all Compose gave it before D191


def test_its_items_carry_no_buildbot_label_so_the_words_say_so(quiet, monkeypatch, drawbridge, hello_copy):
    yes(quiet, quiet.packages.add(str(hello_copy)))
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, *a, **k: "docker")
    quiet.steward.docker_runner = Docker(volumes={"puffpai-hello-tool_data": {cv.PROJECT: "puffpai-hello-tool"}})
    assert quiet.steward.docker_name_taken("hello-tool", "Hello Tool", "started") == cv.CANT_TELL.format(
        id="hello-tool", app="Hello Tool")
    assert cv.CANT_TELL.format(id="hello-tool", app="Hello Tool") == (
        "BuildBot can't tell whether the Docker storage named puffpai-hello-tool belongs to Hello Tool or to something "
        "else on this computer, so it left it alone. To give it to Hello Tool, run: puffpai docker adopt hello-tool")


def test_a_refused_stop_still_stops_its_own_containers_only(quiet, monkeypatch):
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, *a, **k: "docker")
    bot = quiet.steward.state.name
    own = {cv.PROJECT: "puffpai-old", dl.OWNER: "1", dl.BOT: bot, dl.PACKAGE: "old"}
    d = Docker(containers={"aaa111bbb222": {"labels": own}, "ccc333ddd444": {"labels": {cv.PROJECT: "puffpai-old"}}},
               volumes={"puffpai-old_data": PRE})
    quiet.steward.docker_runner = d
    quiet.steward._running["old"] = steward_mod.Running("old", "docker_compose", 1, None, 0.0, compose=["docker", "compose"])
    assert quiet.steward.stop("old") is True
    assert ["stop", "-t", "10", "aaa111bbb222"] in d.calls and not any("ccc333ddd444" in c for c in d.changes())
    assert not any("compose" in c for c in d.calls)                                     # never a compose down


def test_adoption_is_sealed_and_counts_only_the_same_item_made_at_the_same_time(tmp_path):
    a = cv.Adoptions(tmp_path)
    a.add("old", [("volume", "puffpai-old_data", "2025-01-01T00:00:00Z")])
    assert a.of("old") == {("volume", "puffpai-old_data", "2025-01-01T00:00:00Z")}
    d = Docker(volumes={"puffpai-old_data": PRE}, created={"puffpai-old_data": "2025-01-01T00:00:00Z"})
    assert cv.foreign(d, "docker", "old", "mybot", "", a.of("old")) == []
    assert cv.app_volumes(d, "docker", "old", "mybot", "", a.of("old")) == ["puffpai-old_data"]
    d2 = Docker(volumes={"puffpai-old_data": PRE}, created={"puffpai-old_data": "2026-11-13T00:00:00Z"})   # made again
    assert cv.foreign(d2, "docker", "old", "mybot", "", a.of("old")) == ["volume puffpai-old_data"]
    assert cv.app_volumes(d2, "docker", "old", "mybot", "", a.of("old")) == []
    data = json.loads(a.path.read_text(encoding="utf-8"))
    data["apps"]["old"].append(["volume", "puffpai-business_postgres_data", "x"])       # written by anything but the Core
    a.path.write_text(json.dumps(data), encoding="utf-8")
    assert a.of("old") == set()                                                          # the seal fails: nothing counts


def _adopt(monkeypatch, d, answer="yes", tty=True, state=None):
    monkeypatch.setattr(cv, "run", d)
    import shutil as _sh
    monkeypatch.setattr(_sh, "which", lambda name, *a, **k: "docker")
    said = []
    code = cli._docker_adopt("old", ask=lambda q: said.append(q) or answer, say=said.append, tty=lambda: tty)
    return code, said


def test_adopt_needs_a_terminal_and_a_typed_yes(monkeypatch, state):
    d = Docker(volumes={"puffpai-old_data": PRE}, created={"puffpai-old_data": "2025-01-01T00:00:00Z"})
    code, said = _adopt(monkeypatch, d, tty=False)
    assert code == 2 and said == [cli.ADOPT_TTY] and not cv.Adoptions(state).of("old")
    code, said = _adopt(monkeypatch, d, answer="y")
    assert code == 1 and said[-1] == cli.ADOPT_NO and not cv.Adoptions(state).of("old")
    assert any("volume     puffpai-old_data  made 2025-01-01T00:00:00Z" in s for s in said)
    code, said = _adopt(monkeypatch, d, answer="yes")
    assert code == 0 and cv.Adoptions(state).of("old") == {("volume", "puffpai-old_data", "2025-01-01T00:00:00Z")}
    assert d.changes() == []                                                 # it changes nothing in Docker


def test_adopt_refuses_a_running_container_buildbot_did_not_make(monkeypatch, state):
    d = Docker(containers={"aaa111bbb222": {"labels": {cv.PROJECT: "puffpai-old"}, "name": "puffpai-old-db-1"}},
               volumes={"puffpai-old_data": PRE})
    code, said = _adopt(monkeypatch, d)
    assert code == 1 and said == [cli.ADOPT_RUNNING.format(id="old", names="puffpai-old-db-1")]
    assert not cv.Adoptions(state).of("old")


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


# -- 6. a volume stays only for another container, and the words say which -----------------------------------------

def test_its_own_unstopped_container_is_taken_first_and_another_is_named(tmp_path):
    own = {cv.PROJECT: "puffpai-notes", dl.OWNER: "1", dl.BOT: "mybot", dl.PACKAGE: "notes"}
    d = Docker(volumes={"puffpai-notes_a": own, "puffpai-notes_b": own},
               containers={"aaa111bbb222": {"labels": own, "volumes": ["puffpai-notes_a"]},
                           "ccc333ddd444": {"labels": {}, "volumes": ["puffpai-notes_b"], "name": "hers-1"}})
    removed, kept, why = cv.remove_app_volumes(d, "docker", ["puffpai-notes_a", "puffpai-notes_b"], "notes", "mybot")
    assert removed == ["puffpai-notes_a"] and kept == ["puffpai-notes_b"] and why == {"puffpai-notes_b": "hers-1"}
    assert cv.IN_USE_BY.format(volume="puffpai-notes_b", container=why["puffpai-notes_b"]) == (
        "Its Docker storage puffpai-notes_b is used by the container hers-1, which is not this app, so it stays.")


def test_the_apps_page_node_test():
    import shutil as _sh
    node = _sh.which("node")
    if node is None:
        pytest.skip("node is not installed")
    got = subprocess.run([node, str(Path(__file__).parent / "js" / "d217.test.js")], capture_output=True, text=True,
                         timeout=60)
    assert got.returncode == 0, got.stderr
