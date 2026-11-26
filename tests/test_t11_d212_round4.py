"""D212, round four of an independent verifier: an installed app's box leftovers carrying an OLD install id (a hard
stop, then the bot folder moved, renamed or restored) blocked its next start and Remove; and a compose project's own
``com.puffpai.try: "1"`` label survived the wall, so the start sweep took an installed app's container. Fakes first,
then real Docker (skipped where Docker does not answer)."""

from __future__ import annotations

import secrets
import subprocess

import pytest

from puffpai_core.zone3 import docker_labels, docker_wall
from puffpai_core.zone3.toolsmith_host import try_box

URL = "http://ts-x:s3cret@127.0.0.1:8421"
OLD, NEW = "a" * 32, "b" * 32


class Docker:
    """A stand-in Docker: containers (name, state, install), networks (name, containers attached), volumes (name, users)."""

    def __init__(self, containers=(), networks=(), volumes=()):
        self.containers, self.networks, self.volumes, self.calls = list(containers), dict(networks), dict(volumes), []

    def __call__(self, args, **kw):
        a = list(args[1:])
        self.calls.append(a)
        out = ""
        if a[:2] == ["ps", "-a"]:                     # D217: rows as the format asks; an ID is its name here
            from d217_docker_fake import render
            out = "\n".join(render(a[-1], {"ID": n, "Names": n, "State": s}, {"com.puffpai.install": i})
                            for n, s, i in self.containers)
        elif a[0] == "ps" and "--filter" in a and a[a.index("--filter") + 1].startswith("volume="):
            out = "\n".join(self.volumes.get(a[a.index("--filter") + 1].split("=", 1)[1], []))
        elif a[:2] == ["network", "ls"]:
            out = "\n".join(f"{n}\t{n}" if "\t" in a[-1] else n for n in self.networks)
        elif a[:2] == ["network", "inspect"]:
            out = str(self.networks.get(a[-1], 0))
        elif a[:2] == ["volume", "ls"]:
            out = "\n".join(self.volumes)
        return subprocess.CompletedProcess(args, 0, out, "")

    def removed(self):
        return [c for c in self.calls if c[0] == "rm" or c[:2] in (["network", "rm"], ["volume", "rm"])]


def test_an_apps_leftovers_with_another_install_id_are_cleared_when_not_in_use():
    d = Docker(containers=[("ppapp-notes-gate", "exited", OLD), ("ppapp-notes-cab12", "exited", ""),
                           ("ppapp-notesx-gate", "exited", OLD)],                      # another app's: not its exact name
               networks={"ppapp-notes-in": 0, "ppapp-notes-out": 1}, volumes={"ppapp-notes-venv": []})
    got = try_box.clear_app_leftovers("buildbot", "notes", NEW, runner=d)
    assert ["rm", "-f", "ppapp-notes-gate"] in d.removed() and ["rm", "-f", "ppapp-notes-cab12"] in d.removed()
    assert ["rm", "-f", "ppapp-notesx-gate"] not in d.removed()
    assert ["network", "rm", "ppapp-notes-in"] in d.removed()
    assert ["network", "rm", "ppapp-notes-out"] not in d.removed()               # a container is still attached
    assert ["volume", "rm", "-f", "ppapp-notes-venv"] in d.removed()
    assert "container ppapp-notes-gate" in got


def test_a_mounted_venv_volume_stays():
    d = Docker(volumes={"ppapp-notes-venv": ["someone"]})
    try_box.clear_app_leftovers("buildbot", "notes", NEW, runner=d)
    assert d.removed() == []


def test_an_app_running_under_another_install_id_is_left_alone_and_said():
    d = Docker(containers=[("ppapp-notes-gate", "running", OLD), ("ppapp-notes-page", "exited", OLD)],
               networks={"ppapp-notes-in": 0})
    with pytest.raises(try_box.BoxInUse, match="Another BuildBot on this computer with the same bot name is running notes. "
                                               "Stop it there first."):
        try_box.clear_app_leftovers("buildbot", "notes", NEW, runner=d)
    assert d.removed() == []                                                    # nothing of it touched


def test_making_the_apps_box_refused_touches_nothing_not_even_to_clean_up(tmp_path):
    d = Docker(containers=[("ppapp-notes-gate", "running", OLD)])
    (tmp_path / "notes").mkdir()
    box = try_box.Box(tmp_path / "notes", "notes", None, URL, bot="buildbot", install=NEW, kind="app",
                      data=tmp_path / "data", runner=d)
    with pytest.raises(try_box.BoxInUse):
        box.up()
    assert d.removed() == []


def test_the_error_says_app_for_an_apps_box(tmp_path):
    def failing(args, **kw):
        return subprocess.CompletedProcess(args, 1, "", "boom")
    (tmp_path / "notes").mkdir()
    box = try_box.Box(tmp_path / "notes", "notes", None, URL, bot="b", install=NEW, kind="app", data=tmp_path / "d",
                      runner=failing)
    with pytest.raises(try_box.BoxError, match="The app's Docker box could not be made"):
        box._must(["network", "create", "x"], "its network")


def test_a_try_box_sweep_still_needs_its_install_id(tmp_path):
    d = Docker(containers=[("ppbox-noter-gate", "exited", OLD)])
    (tmp_path / "noter").mkdir()
    box = try_box.Box(tmp_path / "noter", "noter", None, URL, bot="b", install=NEW, runner=d)
    box.sweep()                                                                 # the try way: by install id only
    assert d.removed() == []


# -- 2. the wall writes every com.puffpai.* label, so a project sets none ---------------------------------------------
def test_the_wall_overrides_every_buildbot_label_a_project_sets():
    model = {"services": {"web": {"image": "x/web", "labels": {k: "x" for k in docker_labels.KEYS}}}}
    import yaml
    text = docker_wall.render("lab", model, "http://u:p@127.0.0.1:8421", bot="b", install=NEW)
    web = yaml.safe_load(text.replace("!override", "").replace("!reset", ""))["services"]["web"]["labels"]
    assert set(docker_labels.KEYS) <= set(web)
    assert web[docker_labels.TRY] == "" and web[docker_labels.ROLE] == "app" and web[docker_labels.BUILD] == ""
    assert web[docker_labels.INSTALL] == NEW and web[docker_labels.OWNER] == "1"


def test_the_sweeps_need_the_exact_values_try_1_and_a_try_role():
    calls = []

    def d(args, **kw):
        calls.append(list(args[1:]))
        fmt = args[-1]
        # D217: the ID first (removal is by it), then the name and the role
        out = "c-app\tc-app\tapp\nc-try\tc-try\ttry\nc-gate\tc-gate\tgate" if args[1] == "ps" and "\t" in fmt else ""
        return subprocess.CompletedProcess(args, 0, out, "")
    got = try_box.remove_try_boxes("b", NEW, runner=d)
    assert "container c-try" in got and "container c-gate" in got and "container c-app" not in got
    assert all(f"label={docker_labels.TRY}=1" in " ".join(c) for c in calls if "--format" in c)


# -- with real Docker --------------------------------------------------------------------------------------------------
def _left(prefix):
    out = {}
    for kind, args in (("containers", ["ps", "-a", "--format", "{{.Names}}"]), ("networks", ["network", "ls", "--format", "{{.Name}}"]),
                       ("volumes", ["volume", "ls", "--format", "{{.Name}}"])):
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
        out[kind] = [n for n in r.stdout.split() if n.startswith(prefix)]
    return out


def _clean(prefix):
    left = _left(prefix)
    for n in left["containers"]:
        subprocess.run(["docker", "rm", "-f", n], capture_output=True)
    for n in left["networks"]:
        subprocess.run(["docker", "network", "rm", n], capture_output=True)
    for n in left["volumes"]:
        subprocess.run(["docker", "volume", "rm", "-f", n], capture_output=True)


@pytest.fixture
def real():
    if try_box.engine():
        pytest.skip("Docker is not answering here")


def test_a_moved_bot_starts_its_app_box_and_remove_leaves_nothing_real_docker(real, tmp_path):  # noqa: ARG001
    pkg, bot = f"d212mv{secrets.token_hex(3)}", f"d212bot{secrets.token_hex(3)}"
    folder = tmp_path / pkg
    folder.mkdir()

    def box(install):
        return try_box.Box(folder, pkg, None, URL, bot=bot, install=install, kind="app", python=True, data=tmp_path / "data")
    prefix = f"ppapp-{pkg}"
    try:
        box(OLD).up()                                        # the old bot's box; then a hard stop, and Docker restarted
        assert _left(prefix)["containers"] and _left(prefix)["networks"]
        for n in _left(prefix)["containers"]:
            subprocess.run(["docker", "stop", "-t", "1", n], capture_output=True, timeout=60)
        moved = box(NEW)                                     # the bot folder moved: a new install id
        moved.up()                                           # verifier's case: it starts now
        assert moved.is_up
        moved.close()
        subprocess.run(["docker", "network", "create", *docker_labels.argv(docker_labels.labels(bot, pkg, "gate", install=OLD)),
                        f"{prefix}-in"], capture_output=True, timeout=60)     # a leftover the old id made
        try_box.clear_app_leftovers(bot, pkg, NEW)           # what Remove does
        assert _left(prefix) == {"containers": [], "networks": [], "volumes": []}
    finally:
        _clean(prefix)


def test_a_running_same_name_app_under_another_id_is_left_alone_real_docker(real, tmp_path):  # noqa: ARG001
    pkg, bot = f"d212run{secrets.token_hex(3)}", f"d212bot{secrets.token_hex(3)}"
    folder = tmp_path / pkg
    folder.mkdir()
    prefix = f"ppapp-{pkg}"
    try:
        other = try_box.Box(folder, pkg, None, URL, bot=bot, install=OLD, kind="app", python=True, data=tmp_path / "data")
        other.up()
        before = _left(prefix)
        mine = try_box.Box(folder, pkg, None, URL, bot=bot, install=NEW, kind="app", python=True, data=tmp_path / "data")
        with pytest.raises(try_box.BoxInUse, match="Another BuildBot on this computer with the same bot name is running"):
            mine.up()
        assert _left(prefix) == before and other.is_up
    finally:
        _clean(prefix)


def test_a_projects_own_try_label_never_lets_the_start_sweep_take_an_apps_container_real_docker(real, tmp_path):  # noqa: ARG001
    pkg, bot = f"d212lbl{secrets.token_hex(3)}", f"d212bot{secrets.token_hex(3)}"
    d = tmp_path / "compose"
    d.mkdir()
    labels = "".join(f"      {k}: \"{v}\"\n" for k, v in {docker_labels.TRY: "1", docker_labels.INSTALL: NEW, docker_labels.ROLE: "try",
                                                             docker_labels.BUILD: "x", docker_labels.BOT: bot,
                                                             docker_labels.PACKAGE: pkg, docker_labels.OWNER: "1"}.items())
    (d / "compose.yaml").write_text(f"services:\n  web:\n    image: {docker_wall.GATE_IMAGE}\n    entrypoint: [\"sh\", \"-c\", \"sleep 600\"]\n"
                                    f"    labels:\n{labels}", encoding="utf-8")
    model = docker_wall.load_model(d / "compose.yaml")
    (d / "ov.yml").write_text(docker_wall.render(pkg, model, URL, bot=bot, install=NEW), encoding="utf-8")
    project = ["docker", "compose", "-p", f"puffpai-{pkg}", "-f", str(d / "compose.yaml"), "-f", str(d / "ov.yml")]
    try:
        up = subprocess.run([*project, "up", "--no-start"], capture_output=True, text=True, timeout=180)
        assert up.returncode == 0, up.stderr[-300:]
        r = subprocess.run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project=puffpai-{pkg}", "--format",
                            '{{.Label "com.puffpai.try"}}|{{.Label "com.puffpai.role"}}|{{.Label "com.puffpai.build"}}'],
                           capture_output=True, text=True, timeout=60)
        assert "|app|" in r.stdout and not r.stdout.startswith("1|")
        assert try_box.remove_try_boxes(bot, NEW) == []
    finally:
        subprocess.run([*project, "down", "-v", "--remove-orphans"], capture_output=True, text=True, timeout=180)
