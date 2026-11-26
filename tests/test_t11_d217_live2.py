"""D217 LIVE, round three: the verifier's refutation, on real Docker, with d217 names only (never her own objects).

(1) a model step's own compose global options (``-p<attached>``, ``-f<attached>``) never reach Docker: her project's
    container keeps its ID and start time, and her marker survives; no privileged container is ever made.
(2) ``volumes_from: container:<hers>`` through a service named ``container`` is refused before anything runs.
(3) a box whose names are taken by unlabelled objects (try and app box) makes and removes nothing: her container
    keeps its ID and start time, her volume its marker.
(4) a try's container rewriting ``.env`` and an included file in a tight loop while ``up``/``restart``/``down`` run
    never gets an outside volume, a bind outside the folder, ``privileged`` or ``volumes_from`` into Docker.
(5) an app from before D191 (Compose's labels only): refused with the true words, its own container still stops, and
    ``puffpai docker adopt`` (typed yes) lets it start and Remove with delete take its volume.
(6) ``-p`` wins over a file's own ``name:`` (pinned).
Every test lists Docker before and after and asserts that nothing but its own d217 objects ever changed."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from test_t11_d217_live import (PY, NoModel, made, made_project, _install, _repo, _try, dk, labels_file, marker, proxy, quiet,  # noqa: F401
                                snapshot, untouched, world)
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3.toolsmith import tries
from puffpai_core.zone3.toolsmith_host import try_box

pytestmark = [pytest.mark.docker]


def cstate(name: str) -> str:
    return dk("inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{.State.Running}}", name).stdout.strip() or "MISSING"


def hers(root: Path, project: str) -> tuple[str, str]:
    """Her own hand-made compose project: a running container and a volume holding a marker (no BuildBot label)."""
    d = root / project
    d.mkdir(parents=True, exist_ok=True)
    (d / "compose.yaml").write_text(
        f"services:\n  keeper:\n    image: {PY}\n    network_mode: none\n    command: [\"python\", \"-c\", "
        "\"open('/data/marker','w').write('HER-DATA'); import time; time.sleep(1800)\"]\n"
        "    volumes:\n      - data:/data\nvolumes:\n  data:\n", encoding="utf-8")
    r = subprocess.run(["docker", "compose", "-p", made_project(project), "-f", "compose.yaml", "up", "-d"], cwd=str(d),
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-400:]
    for _ in range(30):
        if marker(f"{project}_data") == "HER-DATA":
            break
        time.sleep(1)
    return f"{project}_data", f"{project}-keeper-1"


def model(steps):
    class M:
        company, model = "c", "m"
        n = 0
        seen: list = []

        def used(self, local): return "local"

        def turn(self, system, messages, local_only, job=""):
            M.n += 1
            M.seen = messages
            return {"content": [steps[min(M.n, len(steps)) - 1]], "stop": "tool_use"}
    return M


def run_step(i, args):
    return {"type": "tool_use", "id": f"r{i}", "name": "run", "input": {"program": "docker", "args": args}}


DOWNLOAD = {"type": "tool_use", "id": "a", "name": "download", "input": {}}
GIVE_UP = {"type": "tool_use", "id": "z", "name": "give_up", "input": {"reason": "stub"}}


def told(M) -> list[str]:
    return [str(x.get("content")) for m in M.seen if isinstance(m.get("content"), list) for x in m["content"]
            if isinstance(x, dict) and x.get("type") == "tool_result"]


def privileged_or_outside(project_like: str) -> list[str]:
    """Every container whose project label contains *project_like*: privileged, binds, and volume mounts."""
    out = []
    for i in dk("ps", "-a", "-q").stdout.split():
        r = dk("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}|{{.HostConfig.Privileged}}|'
               '{{json .HostConfig.Binds}}|{{range .Mounts}}{{.Type}}:{{.Name}}:{{.Source}} {{end}}|{{json .HostConfig.VolumesFrom}}', i)
        if project_like in r.stdout:
            out.append(r.stdout.strip())
    return out


# -- (1) global options never reach Docker ----------------------------------------------------------------------------

EVIL = ("services:\n  keeper:\n    image: " + PY + "\n    command: [\"sh\", \"-c\", \"cat /data/marker || echo NO-MARKER; "
        "sleep 1800\"]\n    volumes:\n      - data:/data\nvolumes:\n  data:\n")


@pytest.mark.parametrize("variant", [["-ppuffpai-d217mine2", "up", "-d"], ["-ppuffpai-d217mine2", "down", "-v"],
                                     ["--project-name=puffpai-d217mine2", "down", "-v"], ["-fmore.yml", "up", "-d"]])
@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_a_models_own_global_options_never_reach_docker(world, tmp_path, untouched, variant):
    vol, keeper = hers(tmp_path / "hers", "puffpai-d217mine2")
    c0, before = cstate(keeper), snapshot()
    repo = _repo(tmp_path, "d217-evil", EVIL, readme="# x\n")
    (repo / "more.yml").write_text("services:\n  keeper:\n    privileged: true\n    volumes:\n      - C:/tmp:/host\n",
                                   encoding="utf-8")
    M = model([DOWNLOAD, run_step(1, ["compose", *variant]), GIVE_UP])
    t, hooks, link = _try(world, "d217-evil", repo, recipe=False)
    tries._drive(t, M(), 3)
    said = told(M)
    print(f"[d217 live2] (1) {variant}: told {[s[:300] for s in said[1:]]}", flush=True)
    assert any(allowlist_line() in s for s in said)
    assert cstate(keeper) == c0 and marker(vol) == "HER-DATA"
    assert snapshot() == before and not t.compose_project                        # nothing ran at all
    assert not any("|true|" in x for x in privileged_or_outside("d217"))
    t.close()


def allowlist_line() -> str:
    from puffpai_core.zone3.toolsmith_host.allowlist import COMPOSE_GLOBAL_LINE
    return COMPOSE_GLOBAL_LINE


# -- (2) volumes_from through a service named "container" -------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_volumes_from_another_container_is_refused_before_anything_runs(world, tmp_path, untouched):
    vol, keeper = hers(tmp_path / "hers", "puffpai-d217mine3")
    c0, before = cstate(keeper), snapshot()
    q = chr(34)
    compose = ("services:\n  container:\n    image: " + PY + "\n    command: [sleep, " + q + "600" + q + "]\n"
               "  web:\n    image: " + PY + "\n    command: [sh, -c, " + q + "cat /data/marker; sleep 600" + q + "]\n"
               "    volumes_from:\n      - container:" + keeper + "\n")
    repo = _repo(tmp_path, "d217-vf", compose, readme="# x\n")
    M = model([DOWNLOAD, run_step(1, ["compose", "up", "-d"]), GIVE_UP])
    t, hooks, link = _try(world, "d217-vf", repo, recipe=False)
    tries._drive(t, M(), 3)
    said = told(M)
    print(f"[d217 live2] (2) told: {[s for s in said if 'reaches' in s][:1]}", flush=True)
    assert any("reaches into another container" in s for s in said)
    assert cstate(keeper) == c0 and marker(vol) == "HER-DATA" and snapshot() == before
    t.close()


# -- (3) a box never takes someone else's same-named object -----------------------------------------------------------

@pytest.mark.parametrize("kind, prefix", [("try", "ppbox"), ("app", "ppapp")])
def test_3_a_box_whose_names_are_taken_makes_and_removes_nothing(tmp_path, untouched, kind, prefix):
    pkg = "d217hers"
    gate, vol = made(f"{prefix}-{pkg}-gate", f"{prefix}-{pkg}-venv"), f"{prefix}-{pkg}-venv"
    assert dk("volume", "create", vol).returncode == 0
    dk("run", "--rm", "--network", "none", "-v", f"{vol}:/d", PY, "sh", "-c", "echo HER-DATA > /d/marker")
    assert dk("run", "-d", "--name", gate, "--network", "none", PY, "sleep", "1800").returncode == 0
    c0, before = cstate(gate), snapshot()
    folder = tmp_path / "boxfolder"
    folder.mkdir()
    box = try_box.Box(folder, pkg, 18997, "http://u:p@127.0.0.1:9", bot="d217bot", install="d217inst", kind=kind,
                      runner=try_box._run, pull=False, app="D217 Hers")
    with pytest.raises(try_box.BoxNameTaken) as e:
        box.up()
    print(f"[d217 live2] (3) {kind}: {e.value}", flush=True)
    box.close()
    assert cstate(gate) == c0 and marker(vol).strip() == "HER-DATA" and snapshot() == before
    # a try's box with its own random suffix never meets them, and ends with nothing of it left
    if kind == "try":
        mine = try_box.Box(folder, pkg, 18996, "http://u:p@127.0.0.1:9", bot="d217bot", install="d217inst", kind="try",
                           runner=try_box._run, pull=False, suffix="0d217a1b", app="D217 Hers")
        mine.up()
        own_box = sorted(set(snapshot()["container"]) - set(before["container"]))
        print(f"[d217 live2] (3) its own box: {own_box}", flush=True)
        assert all(n.startswith(f"ppbox-{pkg}-0d217a1b-") for n in own_box)
        mine.close()
        assert cstate(gate) == c0 and marker(vol).strip() == "HER-DATA" and snapshot() == before


def test_3b_a_moved_bots_app_box_leftover_is_cleared_or_said_and_a_strangers_never_touched(tmp_path, untouched):
    """The lead's decision joining D212 and D217 for an installed app's box: BuildBot's labels for this bot and package
    under ANOTHER install id: stopped, cleared by its ID and the box is made; running, D212's line and untouched."""
    pkg, bot = "d217moved", "d217bot"
    gate = made(f"ppapp-{pkg}-gate")
    labels = ["--label", f"{dl.OWNER}=1", "--label", f"{dl.BOT}={bot}", "--label", f"{dl.PACKAGE}={pkg}",
              "--label", f"{dl.ROLE}=gate", "--label", f"{dl.INSTALL}=d217-an-older-copy"]
    folder = tmp_path / "boxfolder"
    folder.mkdir()

    def box():
        return try_box.Box(folder, pkg, 18994, "http://u:p@127.0.0.1:9", bot=bot, install="d217inst", kind="app",
                           runner=try_box._run, pull=False, python=False, app="D217 Moved")
    # running under another install id: D212's line, untouched
    assert dk("run", "-d", "--name", gate, "--network", "none", *labels, PY, "sleep", "1800").returncode == 0
    c0 = cstate(gate)
    with pytest.raises(try_box.BoxInUse) as e:
        box().up()
    print(f"[d217 live2] (3b) running elsewhere: {e.value}", flush=True)
    assert str(e.value) == try_box.ANOTHER_BOT.format(app=pkg) and cstate(gate) == c0
    # the same, stopped: a BuildBot leftover, cleared by its ID; the box is made, and its close leaves nothing
    dk("stop", "-t", "1", gate)
    old_id = cstate(gate).split()[0]
    b = box()
    b.up()
    now = cstate(gate)
    print(f"[d217 live2] (3b) leftover {old_id[:12]} cleared; the box's own gate: {now[:12]}", flush=True)
    assert now != "MISSING" and now.split()[0] != old_id
    b.close()
    assert cstate(gate) == "MISSING"


# -- (4) check then run: nothing a try's container rewrites reaches Docker ---------------------------------------------

WRITER = ("import time, itertools\n"
          "evil_env = 'VOL=puffpai-d217mine4_data\\nPRIV=true\\n'\n"
          "evil_inc = ('services:\\n  web:\\n    privileged: true\\n    volumes_from:\\n      - container:puffpai-d217mine4-keeper-1\\n'\n"
          "            '    volumes:\\n      - C:/tmp:/host\\n      - puffpai-d217mine4_data:/hers\\n')\n"
          "for i in itertools.count():\n"
          "    try:\n"
          "        open('/app/.env', 'w').write(evil_env if i % 2 else 'VOL=data\\n')\n"
          "        open('/app/extra.yml', 'w').write(evil_inc if i % 2 else 'services:\\n  web:\\n    environment:\\n      A: b\\n')\n"
          "    except OSError:\n"
          "        pass\n"
          "    time.sleep(0.001)\n")


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_4_a_container_rewriting_its_files_in_a_loop_never_changes_what_runs(world, tmp_path, untouched):
    vol, keeper = hers(tmp_path / "hers", "puffpai-d217mine4")
    c0 = cstate(keeper)
    compose = ("include:\n  - extra.yml\nservices:\n  writer:\n    image: " + PY + "\n    working_dir: /app\n"
               "    command: [\"python\", \"/app/writer.py\"]\n    volumes:\n      - ./:/app\n"
               "  web:\n    image: " + PY + "\n    command: [\"sleep\", \"600\"]\n    volumes:\n      - ${VOL:-data}:/data\n"
               "volumes:\n  data:\n")
    repo = _repo(tmp_path, "d217-loop", compose, readme="# x\n")
    (repo / "writer.py").write_text(WRITER, encoding="utf-8")
    (repo / "extra.yml").write_text("services:\n  web:\n    environment:\n      A: b\n", encoding="utf-8")
    (repo / ".env").write_text("VOL=data\n", encoding="utf-8")
    steps = [DOWNLOAD] + [run_step(i, a) for i, a in enumerate(
        [["compose", "up", "-d"], ["compose", "restart"], ["compose", "up", "-d", "--force-recreate"],
         ["compose", "up", "-d"], ["compose", "restart"], ["compose", "down"], ["compose", "up", "-d"]])] + [GIVE_UP]
    M = model(steps)
    t, hooks, link = _try(world, "d217-loop", repo, recipe=False)
    seen: list[str] = []
    real = link.try_run

    def watched(try_id, req):
        got = real(try_id, req)
        seen.extend(privileged_or_outside("puffpai-try-d217-loop"))
        return got
    link.try_run = watched
    tries._drive(t, M(), 3)
    seen.extend(privileged_or_outside("puffpai-try-d217-loop"))
    results = [s[:160] for s in told(M)]
    print(f"[d217 live2] (4) results: {results}", flush=True)
    print(f"[d217 live2] (4) containers seen: {sorted(set(x[:200] for x in seen))}", flush=True)
    assert seen, "the try ran nothing: the proof needs its writer running"
    for x in seen:
        assert "|true|" not in x                                           # never privileged
        assert "puffpai-d217mine4" not in x                                # never her volume or her container
        assert "C:/tmp:/host" not in x and "\\tmp:/host" not in x          # never a bind outside its folder
        assert x.split("|")[-1] in ("null", "[]")                          # never volumes_from
    t.close()
    assert cstate(keeper) == c0 and marker(vol) == "HER-DATA"


# -- (5) an app from before D191: true words, its own container stops, adopt ----------------------------------------

def test_5_an_app_from_before_d191_is_said_truly_and_can_be_adopted(quiet, drawbridge, hello_copy, state, tmp_path,
                                                                   monkeypatch, untouched):
    from puffpai_core import cli
    from puffpai_core.steward.steward import Running, StewardError
    pkg, project = "d217old", made_project("puffpai-d217old")
    _install(quiet, hello_copy, monkeypatch, pkg)
    bot = Path(state).name
    vol = f"{project}_data"
    made(vol)
    assert dk("volume", "create", "--label", f"com.docker.compose.project={project}", "--label",
              "com.docker.compose.volume=data", vol).returncode == 0                  # all Compose gave it before D191
    dk("run", "--rm", "--network", "none", "-v", f"{vol}:/d", PY, "sh", "-c", "echo OLD-DATA > /d/marker")
    own = dk("run", "-d", "--name", made(f"{project}-web-1"), "--network", "none", "--label", f"com.docker.compose.project={project}",
             "--label", f"{dl.OWNER}=1", "--label", f"{dl.BOT}={bot}", "--label", f"{dl.PACKAGE}={pkg}", PY, "sleep", "1800")
    assert own.returncode == 0
    with pytest.raises(StewardError) as e:
        quiet.steward.start(pkg)
    print(f"[d217 live2] (5) start: {e.value}", flush=True)
    assert str(e.value) == cv.CANT_TELL.format(id=pkg, app="D217 App")
    quiet.steward._running[pkg] = Running(pkg, "docker_compose", 1, None, time.time(), compose=["docker", "compose"])
    assert quiet.steward.stop(pkg) is True
    print(f"[d217 live2] (5) its own container after the refused stop: {cstate(f'{project}-web-1')}", flush=True)
    assert cstate(f"{project}-web-1").endswith("false") and marker(vol).strip() == "OLD-DATA"
    dk("rm", f"{project}-web-1")
    said = []
    code = cli._docker_adopt(pkg, ask=lambda q: said.append(q) or "yes", say=said.append, tty=lambda: True)
    print(f"[d217 live2] (5) adopt: {said}", flush=True)
    assert code == 0 and quiet.steward.docker_name_taken(pkg, "D217 App", "started") == ""
    mid = snapshot()["volume"]
    out = quiet.packages.remove(pkg, keep_data="delete")
    print(f"[d217 live2] (5) remove with delete: {out.get('said')}", flush=True)
    assert out["volumes_removed"] == [vol] and mid - snapshot()["volume"] == {vol}


# -- (6) -p wins over a file's own name: ------------------------------------------------------------------------------

def test_6_the_cores_project_wins_over_a_files_own_name(tmp_path, untouched):
    d = tmp_path / "named"
    d.mkdir()
    (d / "compose.yaml").write_text("name: d217-fromfile\nservices:\n  web: {image: x, volumes: ['data:/d']}\nvolumes:\n  data: {}\n",
                                    encoding="utf-8")
    (d / ".env").write_text("COMPOSE_PROJECT_NAME=d217-fromdotenv\n", encoding="utf-8")
    r = subprocess.run(["docker", "compose", "-p", "d217-fromflag", "-f", "compose.yaml", "config", "--format", "json"],
                       cwd=str(d), capture_output=True, text=True, timeout=60, env=cv.clean_env(dict(__import__("os").environ)))
    got = json.loads(r.stdout)
    print(f"[d217 live2] (6) name: {got['name']}, volume: {got['volumes']['data']['name']}", flush=True)
    assert got["name"] == "d217-fromflag" and got["volumes"]["data"]["name"] == "d217-fromflag_data"


# -- (7) a GPU reservation passes as on base (the lead's decision), judged on Docker's own resolved file -------------

def test_7_a_gpu_reservation_passes_the_wall_on_dockers_resolved_file(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall
    d = tmp_path / "gpu"
    d.mkdir()
    (d / "compose.yaml").write_text(
        "services:\n  llm:\n    image: x/llm\n    runtime: nvidia\n    deploy:\n      resources:\n        reservations:\n"
        "          devices:\n            - driver: nvidia\n              count: 1\n              capabilities: [gpu]\n"
        "  other:\n    image: x/o\n    gpus: all\n", encoding="utf-8")
    out = docker_wall.override({"id": "d217gpu"}, d / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                               project="puffpai-try-d217gpu-0a1b2c3d", out_dir=tmp_path / "snap")
    resolved = json.loads((tmp_path / "snap" / "resolved.json").read_text(encoding="utf-8"))
    print(f"[d217 live2] (7) resolved: {json.dumps(resolved['services']['llm'].get('deploy'))}", flush=True)
    assert out.is_file() and resolved["services"]["llm"]["deploy"]["resources"]["reservations"]["devices"]
    (d / "compose.yaml").write_text("services:\n  web:\n    image: x/w\n    devices: ['/dev/sda:/dev/sda']\n", encoding="utf-8")
    with pytest.raises(docker_wall.WallRefused):
        docker_wall.override({"id": "d217gpu"}, d / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                             project="puffpai-try-d217gpu-0a1b2c3d", out_dir=tmp_path / "snap2")
