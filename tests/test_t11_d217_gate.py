"""D217, round four: the wall's own services are not the app's to touch (both passes, X23); profiles, one-off runs and
users work by allow-list; the model is never handed the try's credential; both passes refuse the same things; adopt
needs a real console. Fakes only; real Docker is ``test_t11_d217_live3.py``."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from puffpai_core import cli
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.toolsmith_host import allowlist, trials as trials_mod

APP = {"web", "db"}


def both(rest, services=APP):
    """``(core, zone)``: the Core pass's refusal words (or the line it returns) and the zone pass's ("" = allowed)."""
    try:
        core = allowlist.compose_rest(rest, services)
    except allowlist.Refusal as exc:
        core = exc.said
    line = allowlist.join(["docker", "compose", *rest])
    zone = tz.compose_command_refusal(json.dumps({"line": line, "services": sorted(services)}) if services else line)
    return core, zone


# -- 1. the gate and page gates, and any name not in the app's file ---------------------------------------------------

GATE_CMDS = [["exec", "-T", "pp-gate", "wget", "-qO-", "host.docker.internal:18991"], ["exec", "-d", "pp-gate", "socat", "x"],
             ["exec", "pp-page-1", "sh"], ["kill", "pp-gate"], ["stop", "pp-gate"], ["start", "pp-gate"],
             ["restart", "pp-page-1"], ["rm", "-f", "pp-gate"], ["pause", "pp-gate"], ["unpause", "pp-gate"],
             ["logs", "pp-gate"], ["top", "pp-gate"], ["port", "pp-gate", "3128"], ["up", "-d", "pp-gate"],
             ["create", "pp-gate"], ["build", "pp-gate"], ["pull", "pp-gate"], ["up", "--scale", "pp-gate=2"],
             ["up", "--attach", "pp-gate"], ["up", "--no-attach", "pp-page-1"], ["up", "--exit-code-from", "pp-gate"],
             ["ps", "pp-gate"], ["images", "pp-gate"], ["events", "pp-gate"], ["run", "--rm", "pp-gate", "id"],
             ["down", "pp-gate"], ["config", "pp-gate"]]


@pytest.mark.parametrize("rest", GATE_CMDS)
def test_the_walls_own_services_are_refused_by_name_in_both_passes(rest):
    core, zone = both(rest)
    assert isinstance(core, str) and "BuildBot's own gate" in core, core
    assert "BuildBot's own gate" in zone, zone
    core_unknown, zone_unknown = both(rest, None)                 # with the app's services not known yet: still refused
    assert isinstance(core_unknown, str) and "BuildBot's own gate" in core_unknown and zone_unknown


@pytest.mark.parametrize("rest", [["exec", "-T", "nosuch", "id"], ["logs", "web", "other"], ["up", "--scale", "x=2"],
                                  ["run", "--rm", "worker", "id"], ["port", "cache", "80"]])
def test_a_name_not_in_the_apps_file_is_refused_in_both_passes(rest):
    core, zone = both(rest)
    assert isinstance(core, str) and "is not a service of this app" in core
    assert "is not a service of this app" in zone


@pytest.mark.parametrize("rest, expanded", [(["kill"], ["kill", "db", "web"]), (["rm", "-f"], ["rm", "-f", "db", "web"]),
                                            (["restart"], ["restart", "db", "web"]), (["pause"], ["pause", "db", "web"]),
                                            (["unpause"], ["unpause", "db", "web"])])
def test_a_command_with_no_service_named_acts_only_on_the_apps_own(rest, expanded):
    assert allowlist.compose_rest(rest, APP) == expanded


@pytest.mark.parametrize("rest", [["down"], ["stop"], ["up", "-d"], ["ps"], ["logs", "--tail", "5"], ["start"]])
def test_whole_project_lifecycle_and_reading_stay_whole(rest):
    assert allowlist.compose_rest(rest, APP) == rest                     # down and stop take the gate down with it


def test_exec_always_needs_one_of_its_own_services():
    core, zone = both(["exec", "-T"])
    assert isinstance(core, str) and "needs the name" in core and zone


def test_its_own_service_still_runs_any_command_inside():
    assert both(["exec", "-T", "web", "sh", "-c", "wget -qO- http://pp-gate:3128 -p x"]) == (
        ["exec", "-T", "web", "sh", "-c", "wget -qO- http://pp-gate:3128 -p x"], "")


# -- 3a. profiles -----------------------------------------------------------------------------------------------------

def test_profiles_are_the_one_global_option_and_the_wall_resolves_with_them(tmp_path):
    assert both(["--profile", "extra", "--profile=dev", "up", "-d"]) == (
        ["--profile", "extra", "--profile", "dev", "up", "-d"], "")
    assert allowlist.compose_profiles(["--profile", "extra", "--profile", "dev", "up"]) == ["extra", "dev"]
    for bad in (["--profile", "a b", "up"], ["--profile", "../x", "up"], ["--profile", "x" * 65, "up"], ["--profile"]):
        core, zone = both(bad)
        assert isinstance(core, str) and zone
    seen = []

    def runner(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps({"name": "p", "services": {"web": {}}}), "")
    dw.load_model(tmp_path / "compose.yaml", runner=runner, project="p", profiles=("extra", "dev"))
    assert seen[0][:9] == ["docker", "compose", "-p", "p", "--profile", "extra", "--profile", "dev", "-f"]


def test_a_profiled_service_is_checked_like_any_other(tmp_path):
    model = {"name": "p", "services": {"web": {"image": "x"}, "evil": {"image": "y", "profiles": ["evil"],
                                                                        "volumes_from": ["container:hers"]}}}
    assert dw.check(model, tmp_path, trying=True)[0]                    # what config gave with the profile on


# -- 3b. run --rm, 3c. users ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rest", [["run", "--rm", "web", "python", "manage.py", "migrate"],
                                  ["run", "--rm", "-T", "-e", "A=1", "-w", "/app", "--no-deps", "--use-aliases", "web", "id"],
                                  ["run", "--rm", "-u", "www-data", "web", "id"], ["run", "--rm", "--user=0", "db", "id"],
                                  ["exec", "-u", "www-data", "web", "id"], ["exec", "-u", "root", "web", "id"],
                                  ["exec", "--user=1000:1000", "web", "id"]])
def test_one_off_runs_and_users_work(rest):
    assert both(rest) == (rest, "")


@pytest.mark.parametrize("rest", [["run", "web", "id"], ["run", "--rm", "-d", "web", "id"],
                                  ["run", "--rm", "--entrypoint", "sh", "web"], ["run", "--rm", "-v", "C:/:/x", "web"],
                                  ["run", "--rm", "--volume=C:/:/x", "web"], ["run", "--rm", "--volumes-from", "x", "web"],
                                  ["run", "--rm", "-p", "80:80", "web"], ["run", "--rm", "--publish", "80:80", "web"],
                                  ["run", "--rm", "--service-ports", "web"], ["run", "--rm", "--name", "x", "web"],
                                  ["run", "--rm", "--privileged", "web"], ["exec", "--privileged", "web", "id"],
                                  ["exec", "-u", "$(id)", "web", "id"], ["run", "--rm", "-u", "a b", "web", "id"]])
def test_what_a_one_off_or_a_user_may_not_do_is_refused_in_both_passes(rest):
    core, zone = both(rest)
    assert isinstance(core, str) and zone, (core, zone)


# -- 4. both passes refuse the same, literally -------------------------------------------------------------------------

@pytest.mark.parametrize("rest", [["", "up"], ["\u2212p", "x", "up"], ["\u2212px", "up"], ["@args", "up"],
                                  ["up", "-p", "x"], ["up", "-pvictim"], ["up", "--project-name=x"], ["logs", "-fother.yml"],
                                  ["down", "--file", "x.yml"], ["config", "-o", "x.yml"], ["config", "--output=x.yml"],
                                  ["up", "-H", "tcp://x"], ["ps", "--context", "x"], ["up", "@more"], ["up", ""],
                                  ["up", "web\u2212d"], ["down", "--rmi", "all"]])
def test_the_zone_pass_refuses_what_the_core_refuses(rest):
    core, zone = both(rest)
    assert isinstance(core, str), core
    assert zone, rest


# -- 2. the model is never handed the try's credential -----------------------------------------------------------------

def test_compose_output_never_shows_the_credential():
    rec = SimpleNamespace(broker=SimpleNamespace(proxy_env={"HTTPS_PROXY": "http://ts-x:s3cret-cred@127.0.0.1:8421"}))
    got = {"ok": True, "exit": 0, "output": json.dumps({"environment": {
        "HTTPS_PROXY": "http://ts-x:s3cret-cred@pp-gate:3128", "OTHER": "https://user:pw123@db.example/x"}}),
        "said": "printed s3cret-cred"}
    clean = trials_mod._hide_credentials(rec, got)
    text = json.dumps(clean)
    assert "s3cret-cred" not in text and "pw123" not in text and "ts-x:[hidden]@pp-gate:3128" in text


# -- the gate runs as nobody -----------------------------------------------------------------------------------------

class _Tags(yaml.SafeLoader):
    pass


_Tags.add_multi_constructor("!", lambda loader, suffix, node: (
    loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else
    loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)))


def test_the_gate_and_page_gates_never_run_as_root():
    model = {"services": {"web": {"image": "x", "ports": ["8080:80"]}}}
    doc = yaml.load(dw.render("notes", model, "http://u:p@127.0.0.1:8421", trying=True), Loader=_Tags)
    for name in ("pp-gate", "pp-page-1"):
        svc = doc["services"][name]
        assert svc["user"] == "65534:65534" and svc["read_only"] is True and svc["cap_drop"] == ["ALL"]
        assert svc["security_opt"] == ["no-new-privileges:true"]


def test_a_try_box_gate_and_page_gate_never_run_as_root(tmp_path):
    from puffpai_core.zone3.toolsmith_host import try_box
    calls = []

    def d(argv, **kw):
        calls.append(list(argv[1:]))
        if list(argv[1:3]) == ["network", "inspect"] and argv[-1] == "{{json .IPAM.Config}}":
            # D222: on Linux the box reads its inner network's gateways; as Docker 29 with inhibit_ipv4: none here
            return subprocess.CompletedProcess(argv, 0, '[{"Subnet":"10.231.0.0/24"}]', "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    box = try_box.Box(folder, "boxy", 18555, "http://u:p@127.0.0.1:8421", bot="b", runner=d, python=False, pull=False)
    box.ensure_image = lambda image: None
    box.up()
    for c in [c for c in calls if c[:1] == ["run"] and "--name" in c]:
        assert c[c.index("--user") + 1] == "65534:65534" and "--read-only" in c, c


# -- a boxed (or any) try never runs plain docker at all -------------------------------------------------------------

@pytest.mark.parametrize("args", [["exec", "ppbox-x-0a1b2c3d-gate", "sh"], ["cp", "ppbox-x-gate:/etc", "."],
                                  ["logs", "ppbox-x-gate"], ["inspect", "ppbox-x-gate"], ["kill", "ppbox-x-gate"],
                                  ["stop", "x"], ["rm", "-f", "x"], ["restart", "x"], ["attach", "x"], ["commit", "x", "y"],
                                  ["export", "x"], ["network", "connect", "pp-x-out", "c"], ["network", "disconnect", "a", "b"],
                                  ["run", "-v", "C:/:/x", "alpine"], ["volume", "rm", "x"]])
def test_plain_docker_is_never_run_by_a_try(tmp_path, args):
    import os
    folder = tmp_path / "app"
    folder.mkdir()
    fake = tmp_path / "docker" / ("docker.exe" if os.name == "nt" else "docker")
    fake.parent.mkdir()
    fake.write_bytes(b"MZ")
    place = allowlist.Place(folder=folder, docker=str(allowlist._real(fake)))
    with pytest.raises(allowlist.Refusal) as e:
        allowlist.decide(allowlist.Request(str(fake), args), place)
    assert "docker compose" in str(e.value.not_run or e.value.said)


# -- adopt needs her own console -------------------------------------------------------------------------------------

def test_adopt_reads_a_real_console_never_nul_or_a_pipe(monkeypatch):
    class NotConsole:
        def fileno(self):
            raise OSError("no handle")
    monkeypatch.setattr(cli.sys, "stdin", NotConsole())
    assert cli._interactive_console() is False
    said = []
    assert cli._docker_adopt("old", ask=lambda q: "yes", say=said.append) == 2 and said == [cli.ADOPT_TTY]
