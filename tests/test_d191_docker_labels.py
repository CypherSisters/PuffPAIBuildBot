"""D191: every Docker thing BuildBot makes says it is BuildBot's, which bot and which package, and ``puffpai docker list``
finds them by that one label and removes nothing. Fakes only: no real Docker, no network."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from conftest import yes
from puffpai_core import cli
from puffpai_core.steward import steward as steward_mod
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import service
from puffpai_core.zone3.toolsmith_host import ports as ports_mod

URL = "http://lab:s3cr3t-for-tests@127.0.0.1:8421"
MODEL = {"services": {"web": {"build": {"context": "."}, "ports": ["8080:80"]},
                      "db": {"image": "x/db", "volumes": ["data:/var/lib/db"]}},
         "volumes": {"data": {}, "theirs": {"external": True, "name": "shared"}}}
MINE = {"com.puffpai.buildbot": "1", "com.puffpai.bot": "mybot", "com.puffpai.package": "lab"}


class _Tags(yaml.SafeLoader):
    pass


#: D214: a build behind the wall gets these names on its own loopback, written with !override (the merge of lanes
#: t11-d203 and t11-d206: labels and hosts in one build block).
HOSTS = ("override", ["host.docker.internal:127.0.0.1", "gateway.docker.internal:127.0.0.1"])

_Tags.add_multi_constructor("!", lambda loader, suffix, node: (
    suffix, loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
    else loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else loader.construct_scalar(node)))


def _net(doc: dict, name: str) -> dict:
    """D217 round seven: the wall writes its own networks with !override."""
    got = doc["networks"][name]
    return got[1] if isinstance(got, tuple) else got


def _parsed(model=MODEL, **kw) -> dict:
    return yaml.load(dw.render("lab", model, URL, bot="mybot", **kw), Loader=_Tags)


# -- the one helper ----------------------------------------------------------------------------------------------------
def test_the_label_set_names_buildbot_the_bot_the_package_and_the_role():
    assert dl.labels("mybot", "lab", "app") == {**MINE, "com.puffpai.role": "app"}
    assert dl.labels("mybot", "lab", "try", trying=True) == {**MINE, "com.puffpai.role": "try", "com.puffpai.try": "1"}
    with pytest.raises(ValueError):
        dl.labels("mybot", "lab", "anything")
    assert dl.argv({"a.b": "1", "c.d": "x"}) == ["--label", "a.b=1", "--label", "c.d=x"]


@pytest.mark.parametrize("hostile", ["--privileged", "x\n  privileged: true", 'a": "b', "a=b,c=d", "", "-" * 80,
                                     "evil bot; rm -rf /", "été"])
def test_floor_a_hostile_value_can_never_become_a_flag_or_a_yaml_key(hostile):
    found = dl.labels(hostile, hostile, "gate")
    for value in found.values():
        assert value and len(value) <= 63 and not value.startswith("-")
        assert all(c.isascii() and (c.isalnum() or c in "._-") for c in value)
    items = dl.argv(found)
    assert items[0::2] == ["--label"] * len(found)
    assert all(x.startswith("com.puffpai.") for x in items[1::2])          # never a flag of its own
    assert yaml.safe_load(dl.yaml_map(found)) == found                     # one mapping, exactly these keys


def test_floor_a_hostile_bot_name_or_volume_name_changes_nothing_but_a_label_value():
    model = {**MODEL, "volumes": {'x": 1\nservices: {}\n#': {}}}
    doc = yaml.load(dw.render("lab", model, URL, bot="bot\nservices: {}\n  privileged: true"), Loader=_Tags)
    assert set(doc) == {"services", "networks", "volumes"}
    assert set(doc["services"]) == {"web", "db", "pp-gate", "pp-page-1"}
    assert list(doc["volumes"]) == ['x": 1\nservices: {}\n#']
    assert doc["services"]["web"]["labels"]["com.puffpai.bot"] == "bot_services_______privileged__true"
    assert not any("privileged" in svc for svc in doc["services"].values())
    with pytest.raises(dw.WallRefused):
        dw.render("lab\n  privileged: true", MODEL, URL)                    # a package id is never cleaned: refused


# -- the override carries the labels, and nothing else changes ---------------------------------------------------------
#: D212: the wall writes every com.puffpai.* key, "" where it does not apply, so a project can set none of them
ALL = dict.fromkeys(dl.KEYS, "")


def test_the_override_labels_services_builds_gate_pages_networks_and_volumes():
    doc = _parsed()
    svcs = doc["services"]
    assert svcs["web"]["labels"] == svcs["db"]["labels"] == {**ALL, **MINE, "com.puffpai.role": "app"}
    assert svcs["web"]["image"] == "puffpai-lab-web"               # D217 round seven: BuildBot names it
    assert svcs["web"]["build"] == {"labels": {**ALL, **MINE, "com.puffpai.role": "app"},   # labels and hosts, never a context
                                    "extra_hosts": HOSTS}
    assert "build" not in svcs["db"]                                       # an image it downloads is not made buildable
    assert svcs["pp-gate"]["labels"]["com.puffpai.role"] == "gate"
    assert svcs["pp-page-1"]["labels"]["com.puffpai.role"] == "page"
    for net in ("pp-lab-inner", "pp-lab-out"):
        assert _net(doc, net)["labels"] == {**ALL, **MINE, "com.puffpai.role": "gate"}
    assert doc["volumes"] == {"data": {"labels": {**MINE, "com.puffpai.role": "app"}}}   # never an external one
    assert '"com.puffpai.try": "1"' not in json.dumps(doc)              # D212: present, and empty, on an install


def test_the_wall_s_rules_are_untouched_by_the_labels():
    doc = _parsed()
    web = doc["services"]["web"]
    assert web["networks"] == ("override", {"pp-lab-inner": {}})
    assert web["ports"] == ("reset", []) and web["extra_hosts"] == ("reset", []) and web["dns"] == ("reset", [])
    assert doc["networks"]["pp-lab-inner"][0] == "override" and _net(doc, "pp-lab-inner")["internal"] is True
    assert set(web) == {"networks", "ports", "extra_hosts", "dns", "labels", "build", "environment",
                        "security_opt", "cap_drop", "image"}   # D193: no-new-privileges; D217 r7: drops, its name
    assert web["cap_drop"] == ("override", ["MKNOD", "NET_RAW"])
    assert set(doc["services"]["pp-gate"]) == {"image", "command", "networks", "read_only", "cap_drop", "security_opt",
                                               "labels", "user"}                  # D217: never root


def test_a_try_labels_what_it_makes_as_a_try():
    doc = _parsed(trying=True)
    web = doc["services"]["web"]
    assert web["labels"]["com.puffpai.role"] == "try" and web["labels"]["com.puffpai.try"] == "1"
    assert web["build"]["labels"]["com.puffpai.try"] == "1"
    assert doc["services"]["pp-gate"]["labels"] == {**ALL, **MINE, "com.puffpai.role": "gate", "com.puffpai.try": "1"}
    assert _net(doc, "pp-lab-out")["labels"]["com.puffpai.try"] == "1"
    # A volume is shared by the try and the installed app, and Compose offers to empty one whose labels change.
    assert doc["volumes"] == _parsed()["volumes"] == {"data": {"labels": {**MINE, "com.puffpai.role": "app"}}}


def test_the_install_labels_file_has_only_build_labels_and_no_credential():
    text = dw.build_labels("lab", MODEL, bot="mybot")
    assert yaml.load(text, Loader=_Tags) == {"services": {"web": {"image": "puffpai-lab-web", "build": {
        "labels": {**MINE, "com.puffpai.role": "app"}, "extra_hosts": HOSTS}}}}
    assert "PROXY" not in text and "s3cr3t" not in text
    assert dw.build_labels("lab", {"services": {"db": {"image": "x/db"}}}) == ""


# -- direct docker calls carry --label ---------------------------------------------------------------------------------
def test_every_probe_container_is_labelled():
    seen = []

    def run(args, **kw):
        seen.append(args)
        if args[1:3] == ["network", "inspect"]:     # D222: read on Linux only; the bridge's address, none on the inner
            gw = '[{"Gateway":"172.18.0.1"}]' if args[3] == "bridge" else '[{"Subnet":"10.231.0.0/24"}]'
            return subprocess.CompletedProcess(args, 0, gw, "")
        return subprocess.CompletedProcess(args, 7, "", "")
    assert dw.probe("lab", bot="mybot", runner=run)["held"] is True
    runs = [a for a in seen if a[1:2] == ["run"]]
    assert runs
    for argv in runs:
        image_at = argv.index(dw.PROBE_IMAGE)
        flags = argv[:image_at]
        for key, value in {**MINE, "com.puffpai.role": "probe"}.items():
            assert flags[flags.index(f"{key}={value}") - 1] == "--label"


def _compose_config(argv, kw):
    """D217 round eight: the wall reads a compose file through Docker only, so a stand-in answers ``docker compose
    config --format json`` with the file's own content, as Compose would."""
    import json as _json
    import yaml as _yaml
    from pathlib import Path as _P
    if argv[1:2] != ["compose"] or "config" not in argv or "json" not in argv or "--images" in argv:
        return None
    path = _P(argv[argv.index("-f") + 1])
    path = path if path.is_absolute() else _P(kw.get("cwd") or ".") / path
    model = _yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    model["name"] = argv[argv.index("-p") + 1] if "-p" in argv else "x"
    return subprocess.CompletedProcess(argv, 0, _json.dumps(model), "")


# -- Steward: the install build and the start ----------------------------------------------------------------------
@pytest.fixture
def dock(core, tmp_path, monkeypatch):
    core.packages.start_after_install = False
    # D217: the read-only check that puffpai-dock is this app's alone, answered here: nothing else uses it
    # D217 round seven: and no image of BuildBot's name is here yet
    core.steward.docker_runner = lambda argv, **kw: subprocess.CompletedProcess(
        argv, *((1, "", "Error: No such image") if argv[1:3] == ["image", "inspect"] else (0, "", "")))
    src = tmp_path / "dock"
    src.mkdir()
    (src / "compose.yaml").write_text("services:\n  web: {build: .}\n  cache: {image: x/cache}\n", encoding="utf-8")
    (src / "Dockerfile").write_text("FROM python:3.12-slim\nCMD [\"python\"]\n", encoding="utf-8")
    (src / "puffpai.json").write_text(json.dumps({
        "schema": "puffpai-package/1", "id": "dock", "kind": "app", "name": "Dock", "version": "0.1.0",
        "description": "A tiny Docker app.", "author": "test", "license": "MIT",
        "run": {k: {"type": "docker_compose", "file": "compose.yaml"} for k in ("windows", "linux", "mac")},
        "needs": {"install_hosts": ["auth.docker.io"], "hardware": {"docker": True},
                  "docker_downloads": {"hosts": ["registry-1.docker.io"], "build_steps": False}},
        "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
        "ui": {"pages": [{"id": "main", "title": "Dock", "url": "http://127.0.0.1:{port}/", "show": "new_tab"}]},
        "consent": "A tiny Docker app."}), encoding="utf-8")
    calls: list = []

    def run(argv, cwd, env, log, timeout):
        wall = cwd / ".buildbot" / "compose.puffpai.yml"
        calls.append((argv, wall.read_text(encoding="utf-8") if wall.is_file() else None))
        return 0

    def sub(argv, **kw):                       # D217 round eight: docker compose config answers (no fallback)
        got = _compose_config(argv, kw)
        return got if got is not None else subprocess.CompletedProcess(
            argv, 0 if argv[1:3] == ["image", "inspect"] else 1, "", "")
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, **kw: "/usr/bin/docker")
    monkeypatch.setattr(steward_mod.jobs, "run", run)
    monkeypatch.setattr(steward_mod.subprocess, "run", sub)
    core.steward.proxy_env = lambda id, phase: {"HTTPS_PROXY": f"http://{id}:{phase}@127.0.0.1:9"}
    return core, src, calls


def test_the_images_an_install_builds_are_labelled_and_the_labels_file_goes_after(dock):
    core, src, calls = dock
    assert yes(core, core.packages.add(str(src)))["status"] == "installed"
    build = next((a, text) for a, text in calls if a[-2:] == ["build", "--pull"])      # round nine: --pull
    assert build[0][-4:] == ["-f", ".buildbot/compose.puffpai.yml", "build", "--pull"]
    bot = core.steward.state.name
    from puffpai_core import install_id
    assert yaml.load(build[1], Loader=_Tags) == {"services": {"web": {"image": "puffpai-dock-web", "build": {"labels": {
        "com.puffpai.buildbot": "1", "com.puffpai.bot": dl.clean(bot), "com.puffpai.package": "dock",
        "com.puffpai.role": "app", "com.puffpai.install": install_id.get(core.state)},       # D212
        "extra_hosts": HOSTS}}}}                                                              # D214
    folder = core.steward.folder("dock")
    assert not (folder / ".buildbot" / "compose.puffpai.yml").exists()          # no wall file is left from install
    assert yaml.safe_load(src.joinpath("compose.yaml").read_text(encoding="utf-8")) == {
        "services": {"web": {"build": "."}, "cache": {"image": "x/cache"}}}     # the app's own file is never edited


def test_a_start_passes_the_bot_name_to_the_wall(dock, monkeypatch):
    core, src, calls = dock
    yes(core, core.packages.add(str(src)))
    got = {}

    def override(manifest, path, **kw):
        got.update(kw)
        out = path.parent / ".buildbot" / "compose.puffpai.yml"
        out.parent.mkdir(exist_ok=True)
        out.write_text("services: {}\n", encoding="utf-8")
        return out
    monkeypatch.setattr(steward_mod.seams, "find", lambda name: override)
    monkeypatch.setattr(core.steward, "_missing_parts", lambda *a: [])
    core.steward._compose_up("dock", core.steward.folder("dock"), {"id": "dock"}, {"file": "compose.yaml"},
                             {"HTTPS_PROXY": "x"}, 18555, None)
    assert got["bot"] == core.steward.state.name and "trying" not in got


def test_a_try_s_wall_says_try_and_names_the_bot(tmp_path, monkeypatch):
    (tmp_path / "compose.yaml").write_text("services:\n  web: {image: x/web}\n", encoding="utf-8")
    monkeypatch.setattr(dw, "load_model", lambda *a, **k: {"services": {"web": {"image": "x/web"}}})
    # D222: the second read (env_file paths) too, so no real docker is asked (none on a Linux test machine)
    monkeypatch.setattr(dw, "load_paths", lambda *a, **k: {"services": {"web": {"image": "x/web"}}})
    real = ports_mod.find
    monkeypatch.setattr(ports_mod, "find", lambda name: None if name.endswith("wall_kw") else real(name))
    zone = SimpleNamespace(proxy=None, credentials=SimpleNamespace(issue=lambda pid: URL))
    monkeypatch.setattr(service, "_CURRENT", zone)
    state = tmp_path / "trybot"
    state.mkdir()
    got = ports_mod.Ports(state, zone=zone).docker_override({"id": "lab"}, tmp_path / "compose.yaml")
    doc = yaml.load(got.read_text(encoding="utf-8"), Loader=_Tags)
    from puffpai_core import install_id
    assert doc["services"]["web"]["labels"] == {**ALL, "com.puffpai.buildbot": "1", "com.puffpai.bot": "trybot",
                                                "com.puffpai.package": "lab", "com.puffpai.role": "try",
                                                "com.puffpai.try": "1", "com.puffpai.install": install_id.get(state)}   # D212


# -- puffpai docker list ------------------------------------------------------------------------------------------
class FakeDocker:
    def __init__(self, *, ps="", images="", inspect="", networks="", volumes="", ps_code=0):
        self.out = {"ps": (ps_code, ps), "images": (0, images), "image": (0, inspect), "network": (0, networks),
                    "volume": (0, volumes)}
        self.calls: list[list[str]] = []

    def __call__(self, args, **kw):
        self.calls.append(args)
        code, out = self.out[args[1]]
        return subprocess.CompletedProcess(args, code, out, "")


def test_docker_list_groups_by_bot_and_package_with_sizes():
    fake = FakeDocker(ps="puffpai-dock-web-1\trunning\tmybot\tdock\tapp\t\npuffpai-lab-web-1\texited\tmybot\tlab\ttry\t1\n",
                      images="abc123\tpuffpai-dock-web:latest\t52.3MB\n",
                      inspect="mybot\tdock\tapp\t<no value>\n",
                      networks="pp-dock-inner\tmybot\tdock\tgate\t\n",
                      volumes="puffpai-dock_data\tmybot\tdock\tapp\t\n")
    code, lines = dl.listing(runner=fake, docker="docker")
    text = "\n".join(lines)
    assert code == 0
    assert "Bot mybot, package dock:" in lines and "Bot mybot, package lab:" in lines
    assert "  container  puffpai-dock-web-1  running  (app)" in lines
    assert "  image      puffpai-dock-web:latest  52.3MB  (app)" in lines
    assert "  network    pp-dock-inner  (gate)" in lines and "  volume     puffpai-dock_data  (app)" in lines
    assert "  container  puffpai-lab-web-1  exited  (try)" in lines
    assert lines[-1] == dl.CLOSING and "com.puffpai.buildbot=1" in lines[-1]
    assert text.isascii()
    for argv in fake.calls:                                                   # list and inspect only, by the label
        assert argv[1:3] in (["ps", "-a"], ["images", "--filter"], ["image", "inspect"], ["network", "ls"],
                             ["volume", "ls"])
        assert argv[1:3] == ["image", "inspect"] or dl.FILTER in argv
        assert not {"rm", "rmi", "prune", "down", "stop", "kill", "-f", "--force"} & set(argv)


def test_docker_list_with_nothing_says_so_plainly():
    code, lines = dl.listing(runner=FakeDocker(), docker="docker")
    assert code == 0 and lines == ["BuildBot has no Docker items on this computer.", dl.CLOSING]


def test_docker_list_without_docker_is_one_plain_sentence():
    assert dl.listing(runner=FakeDocker(), docker="") == (1, [dl.NOT_INSTALLED])
    assert dl.listing(runner=FakeDocker(ps_code=1), docker="docker") == (1, [dl.NOT_RUNNING])

    def broken(args, **kw):
        raise subprocess.TimeoutExpired(args, 30)
    assert dl.listing(runner=broken, docker="docker") == (1, [dl.NOT_RUNNING])


def test_docker_list_shows_what_docker_said_as_plain_ascii_only():
    fake = FakeDocker(ps="evil\x1b[2Jname\trunning\tboït\tdock\tapp\t\n")
    _code, lines = dl.listing(runner=fake, docker="docker")
    assert all(line.isascii() and "\x1b" not in line for line in lines)


def test_the_cli_command_lists_and_has_no_way_to_remove(monkeypatch, capsys):
    monkeypatch.setattr(dl, "listing", lambda **kw: (0, ["one", dl.CLOSING]))     # D212: given this bot's install id
    assert cli.main(["docker", "list"]) == 0
    assert capsys.readouterr().out.splitlines() == ["one", dl.CLOSING]
    for word in ("rm", "prune", "remove", "delete", "clean"):
        with pytest.raises(SystemExit):
            cli.main(["docker", word])
