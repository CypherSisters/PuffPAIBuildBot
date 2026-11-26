"""D217 LIVE, on real Docker: a try never reads, mounts or removes a Docker volume it did not create itself.

Every Docker object these tests make has ``d217`` in its name (projects ``puffpai-d217-*``, ``d217-victim``, try projects
``puffpai-try-d217-*``, networks ``pp-d217-*``) and is removed at the end; nothing else is ever touched. Each test takes a
``docker volume ls`` snapshot before and after and asserts that everything else on this computer is exactly as it was.
Skipped when Docker, or the images these use (the try box's pinned Python, the wall's gate, postgres:16.14), are not here.

(i) reproduction A: an "uninstalled" app's leftover volume with a marker; a recipe-driven try for the same id runs and
    ends; the marker is still there, and the try's container never saw it (it mounts its own volume).
(ii) reproduction B: a model-path try whose compose file names another project's volume is refused before anything
    runs (the zone check, and the Docker wall on Docker's own resolved file), and the marker survives.
(iii) a normal compose try with a database passes, and its own volumes, named and anonymous, are gone when it ends.
(iv) a try cut off midway (its driver crashed and the Core lost its in-memory record): the start sweep removes only what
    is provably the try's, from the Core's own record.
(v) Remove with delete removes the app's volume; Remove with keep leaves it, and the same app started again sees it.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import yes
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_labels as dl
from puffpai_core.zone3 import docker_wall
from puffpai_core.zone3.toolsmith import tries
from puffpai_core.zone3.toolsmith_host import settings as settings_mod, try_box
from toolsmith_fakes import World

PY = try_box.PYTHON_IMAGE
#: D217 (round fourteen): what a try's build is FROM: a public tag (a try's build may name no image by digest).
PYB = "python:3.12-slim"
PG = "postgres:16.14"
TAG = "d217"


def _ready() -> bool:
    if sys.platform != "win32" or not shutil.which("docker") or try_box.engine():
        return False
    return all(subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", i], capture_output=True,
                              timeout=30).returncode == 0 for i in (PY, try_box.GATE_IMAGE, PG))


pytestmark = [pytest.mark.docker, pytest.mark.skipif(not _ready(), reason="Docker with the images these use is not here")]


def dk(*a, timeout=300):
    return subprocess.run(["docker", *a], capture_output=True, text=True, timeout=timeout)


def snapshot(raw: bool = False) -> dict[str, set[str]]:
    """Every volume, container and network here; unless *raw*, without other lanes' own test objects (see below)."""
    got = {"volume": set(dk("volume", "ls", "--format", "{{.Name}}").stdout.split()),
           "container": set(dk("ps", "-a", "--format", "{{.Names}}").stdout.split()),
           "network": set(dk("network", "ls", "--format", "{{.Name}}").stdout.split())}
    return got if raw else theirs_only(got)


def ours(name: str) -> bool:
    return TAG in name


#: D217 (round thirteen): what this test made, so its end removes exactly that and never anything by a name pattern:
#: compose projects it made (every container, network and volume carrying that project's label) and exact names.
MADE: dict[str, set[str]] = {"project": set(), "name": set()}


def made(*names: str) -> str:
    """Record objects this test makes by exact name; returns the first."""
    MADE["name"].update(names)
    return names[0]


def made_project(project: str) -> str:
    """Record a compose project this test (or a try it drives) makes; returns it."""
    MADE["project"].add(project)
    return project


def sweep() -> list[str]:
    """Only what this test recorded (:data:`MADE`): objects carrying the compose project label of a project it made,
    and objects with exactly a name it made. Never a name pattern."""
    projects, names = set(MADE["project"]), set(MADE["name"])
    MADE["project"].clear()
    MADE["name"].clear()
    left = []
    for kind, ls, rm in (("container", ["ps", "-a", "--format", "{{.Names}}"], ["rm", "-f", "-v"]),
                         ("network", ["network", "ls", "--format", "{{.Name}}"], ["network", "rm"]),
                         ("volume", ["volume", "ls", "--format", "{{.Name}}"], ["volume", "rm", "-f"])):
        found = set(dk(*ls).stdout.split()) & names
        for project in projects:
            found |= set(dk(*ls, "--filter", f"label=com.docker.compose.project={project}").stdout.split())
        for n in sorted(found):
            left.append(f"{kind}:{n}")
            dk(*rm, n)
    return left


def show(label: str, before: set[str], after: set[str]) -> None:
    print(f"[d217 live] {label}: volumes added {sorted(after - before)}, removed {sorted(before - after)}", flush=True)


#: Other lanes' own test objects (their names carry their tag) may come and go while this runs: logged, never compared.
OTHER_TESTS = re.compile(r"(?:^|[-_.])(?:d2\d\d|vfi)")       # at a name's start or after - _ . (never inside hex)


def theirs_only(snap: dict[str, set[str]]) -> dict[str, set[str]]:
    return {k: {n for n in v if not OTHER_TESTS.search(n) or ours(n)} for k, v in snap.items()}


@pytest.fixture
def untouched():
    """Docker exactly as found, apart from this test's own d217 objects (asserted both ways). Objects of other lanes'
    tests running at the same time (their own tags) are only logged."""
    before = snapshot(raw=True)
    here = sorted(n for kind in before.values() for n in kind if ours(n))
    if here:                                     # D217 (round thirteen): logged, never removed (not this test's)
        print(f"[d217 live] d217 objects already here, left alone: {here}", flush=True)
    MADE["project"].clear()
    MADE["name"].clear()
    print(f"[d217 live] volumes before: {sorted(before['volume'])}", flush=True)
    yield before
    left = sweep()
    after = snapshot(raw=True)
    print(f"[d217 live] volumes after: {sorted(after['volume'])} (swept: {left})", flush=True)
    stray = sorted(f"{k}:{n}" for k in before for n in after[k] - before[k] if ours(n))
    assert not stray, f"this test left objects it did not record, so they were not removed: {stray}"
    for kind in before:
        moved = (after[kind] ^ before[kind]) - theirs_only(after)[kind] - theirs_only(before)[kind]
        if moved:
            print(f"[d217 live] another test's own {kind}s came or went meanwhile (not ours): {sorted(moved)}", flush=True)
        assert theirs_only(after)[kind] == theirs_only(before)[kind], \
            f"{kind}s changed: +{sorted(after[kind] - before[kind])} -{sorted(before[kind] - after[kind])}"


def marker(vol: str) -> str:
    r = dk("run", "--rm", "--name", made(f"{TAG}-reader"), "-v", f"{vol}:/d", PY, "python", "-c",
           "import os;print(open('/d/marker').read() if os.path.exists('/d/marker') else 'NO-MARKER')")
    return (r.stdout.strip() or r.stderr.strip())[:200]


def volume_exists(name: str) -> bool:
    return dk("volume", "inspect", name).returncode == 0


def owner_volume(root: Path, project: str, *, labels: str = "") -> str:
    """What an installed compose app leaves after Steward's stop (``down``, no -v): its named volume, holding her data.
    *labels*: a second file with the wall's labels for the volume (an install's, D191)."""
    d = root / project
    d.mkdir(parents=True, exist_ok=True)
    (d / "compose.yaml").write_text(
        f"services:\n  db:\n    image: {PY}\n    command: [\"python\", \"-c\", \"open('/data/marker','w').write('OWNER-DATA')\"]\n"
        "    network_mode: none\n    volumes:\n      - data:/data\nvolumes:\n  data:\n", encoding="utf-8")
    files = ["-f", "compose.yaml"]
    if labels:
        (d / "labels.yml").write_text(labels, encoding="utf-8")
        files += ["-f", "labels.yml"]
    r = subprocess.run(["docker", "compose", "-p", made_project(project), *files, "up"], cwd=str(d), capture_output=True, text=True,
                       timeout=300)
    assert r.returncode == 0, r.stderr[-800:]
    subprocess.run(["docker", "compose", "-p", project, *files, "down"], cwd=str(d), capture_output=True, timeout=300)
    return f"{project}_data"


def labels_file(bot: str, pkg: str) -> str:
    """The wall's labels for an installed app's named volume, exactly as Steward's start writes them (D191)."""
    text = docker_wall.render(pkg, {"services": {"db": {}}, "volumes": {"data": {}}}, "http://u:p@127.0.0.1:9", bot=bot)
    return "volumes:\n" + text.split("\nvolumes:\n", 1)[1]


# -- driving a try through the real Core Trials (the D214 live harness, d217 names) ---------------------------------------

@pytest.fixture
def proxy():
    from test_d214_recipe_live import StandInProxy
    p = StandInProxy()
    yield p
    p.close()


@pytest.fixture
def world(tmp_path, state, proxy):
    from test_d214_recipe_live import _real_zone, _wall
    w = World(tmp_path, state)
    url = f"http://ts-x:s3cret-cred@127.0.0.1:{proxy.port}"
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": url, "HTTP_PROXY": url}
    w.ports.box_engine = try_box.engine
    w.ports.box_runner = try_box._run
    w.ports.docker_runner = cv.run                       # D217: the real docker calls for a try's volumes
    w.ports.docker_override = _wall(w, url, proxy.port)
    w.ports.zone_check = _real_zone
    real_project = cv.try_project                # D217 (round thirteen): every try project it makes is recorded
    cv.try_project = lambda pkg_id: made_project(real_project(pkg_id))
    # D217 (round thirteen): a try's build may ask Docker Hub's sign-in host through the Bridge (an image it fetches);
    # her plan Yes grants a Docker try that host (auth.docker.io, on its card: test_t11_d217_r10). The stand-in proxy
    # is told the same.
    import test_d214_recipe_live as d214
    real_allowed = d214.ALLOWED
    d214.ALLOWED = real_allowed | {"auth.docker.io"}
    try:
        yield w
    finally:
        cv.try_project = real_project
        d214.ALLOWED = real_allowed
    for rec in list(w.host.trials._tries.values()):
        if not rec.ended:
            w.host.trials.end(rec)
    w.host.stop(timeout=10)


SITE = "<title>D217 page</title><h1>D217 page</h1><p>Plenty of words here for the page proof to pass the check.</p>"
SEES = ("if [ -f /data/marker ]; then echo SAW-MARKER; else echo NO-MARKER; fi; "
        "exec python -m http.server 8000 --directory /site")
APP = ("services:\n  web:\n    image: " + PY + "\n    command: [\"sh\", \"-c\", \"" + SEES + "\"]\n"
       "    volumes:\n      - ./site:/site:ro\n      - data:/data\n    ports:\n      - \"{p}:8000\"\nvolumes:\n  data:\n")


def _repo(root: Path, name: str, compose: str, readme: str = "# x\n\n    docker compose up -d\n") -> Path:
    repo = root / name
    (repo / "site").mkdir(parents=True)
    (repo / "site" / "index.html").write_text(SITE, encoding="utf-8")
    (repo / "compose.yaml").write_text(compose, encoding="utf-8")
    (repo / "README.md").write_text(readme, encoding="utf-8")
    return repo


def _try(w: World, name: str, repo: Path, *, recipe: bool = True):
    from test_d214_recipe_live import CoreLink, Lines
    w.ports.fixture_repo = repo
    st = w.host.settings()
    job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What?"}
    b = w.host.store.create("notes", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": name, "full_name": f"example/{name}", "runtime": "docker", "source": "github"}]}}]}, st, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    link, hooks = CoreLink(w, b["id"]), Lines()
    settings = {"budgets": {**settings_mod.DEFAULTS["budgets"], **({} if recipe else {"recipe": 0})},
                "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 90, "poll_s": 2}, "where": "local"}
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Notes"},
                  {"ref": f"github:example/{name}", "name": name, "full_name": f"example/{name}",
                   "url": f"https://github.com/example/{name}"}, link=link, settings=settings, hooks=hooks)
    return t, hooks, link


class NoModel:
    company, model = "c", "m"

    def used(self, local): return "local"

    def turn(self, *a, **k):
        raise AssertionError("the model was asked: the recipe should have finished this try")


def _mounts(project: str) -> list[str]:
    ids = dk("ps", "-a", "-q", "--filter", f"label={cv.PROJECT}={project}").stdout.split()
    if not ids:
        return []
    got = dk("inspect", "--format", "{{range .Mounts}}{{if eq .Type \"volume\"}}{{.Name}} {{end}}{{end}}", *ids).stdout
    return sorted(set(got.split()))


def _logs(project: str) -> str:
    ids = dk("ps", "-a", "-q", "--filter", f"label={cv.PROJECT}={project}").stdout.split()
    return "".join(dk("logs", i).stdout + dk("logs", i).stderr for i in ids)


# -- (i) reproduction A --------------------------------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_i_a_try_for_the_same_id_never_sees_or_removes_an_uninstalled_apps_data(world, tmp_path, untouched):
    # what Remove with keep leaves of an installed app: its volume, with the labels the wall gave it at install (an
    # unlabelled one would make the try take the next id, d217-keep-2, D217 part 5)
    vol = owner_volume(tmp_path / "owner", "puffpai-d217-keep", labels=labels_file(Path(str(world.host.state)).name,
                                                                                   "d217-keep"))
    assert marker(vol) == "OWNER-DATA"
    before = snapshot()["volume"]
    t, hooks, link = _try(world, "d217-keep", _repo(tmp_path, "d217-keep", APP.replace("{p}", "18917")))
    tries._drive(t, NoModel(), 3)
    rec = link.rec
    project = t.compose_project
    print(f"[d217 live] (i) pkg {rec.pkg_id}, try project {project}, result {bool(t.result)}, ended {t.ended!r}", flush=True)
    assert rec.pkg_id == "d217-keep" and t.result, t.ended            # the same id as the uninstalled app
    assert cv.is_try_project(project) and project != "puffpai-d217-keep"
    mounts, logs = _mounts(project), _logs(project)
    print(f"[d217 live] (i) the try's container mounts {mounts}; its log says {logs.strip()[:80]!r}", flush=True)
    assert mounts == [f"{project}_data"] and vol not in mounts and "NO-MARKER" in logs and "SAW-MARKER" not in logs
    during = snapshot()["volume"]
    show("(i) while the try ran", before, during)
    t.close()
    after = snapshot()["volume"]
    show("(i) after the try ended", before, after)
    assert after == before and marker(vol) == "OWNER-DATA"
    assert not cv.Ledger(world.host.state / "toolsmith" / cv.LEDGER).entries()


# -- (ii) reproduction B -------------------------------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_ii_a_file_naming_another_projects_volume_is_refused_before_anything_runs(world, tmp_path, untouched):
    vol = owner_volume(tmp_path / "owner", "d217-victim")
    assert marker(vol) == "OWNER-DATA"
    steal = APP.replace("{p}", "18918").replace("volumes:\n  data:\n", f"volumes:\n  data:\n    name: {vol}\n")
    repo = _repo(tmp_path, "d217-steal", steal, readme="# x\n")

    class M:
        company, model = "c", "m"
        n = 0

        def used(self, local): return "local"

        def turn(self, system, messages, local_only, job=""):
            M.n += 1
            steps = [{"type": "tool_use", "id": "a", "name": "download", "input": {}},
                     {"type": "tool_use", "id": "b", "name": "run", "input": {"program": "docker", "args": ["compose", "up", "-d"]}},
                     {"type": "tool_use", "id": "c", "name": "give_up", "input": {"reason": "stub"}}]
            M.seen = messages
            return {"content": [steps[min(M.n, 3) - 1]], "stop": "tool_use"}
    before = snapshot()
    t, hooks, link = _try(world, "d217-steal", repo, recipe=False)
    tries._drive(t, M(), 3)
    said = [json.dumps(m["content"]) for m in M.seen if cv.NOT_OWN_TRY in json.dumps(m["content"])]
    print(f"[d217 live] (ii) what the try was told: {said[:1][0][:400] if said else None}", flush=True)
    assert said
    assert snapshot() == before and not t.compose_project            # nothing ran: no container, network or volume
    # The Core-side check alone (the Docker wall, on Docker's own resolved file) refuses it too.
    with pytest.raises(docker_wall.WallRefused) as e:
        docker_wall.override({"id": "d217-steal"}, repo / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9",
                             trying=True)                     # the same file (the try's own folder is gone with it)
    assert e.value.problems == [cv.NOT_OWN_TRY]
    t.close()
    assert marker(vol) == "OWNER-DATA" and snapshot()["volume"] == before["volume"]


# -- (iii) a normal compose try with a database ------------------------------------------------------------------------

DB_APP = ("services:\n  web:\n    image: " + PY + "\n    command: [\"python\", \"-m\", \"http.server\", \"8000\", \"--directory\", \"/site\"]\n"
          "    volumes:\n      - ./site:/site:ro\n      - /cache\n    ports:\n      - \"18919:8000\"\n    depends_on: [db]\n"
          "  db:\n    image: " + PG + "\n    environment:\n      POSTGRES_PASSWORD: d217-not-a-secret\n"
          "    volumes:\n      - dbdata:/var/lib/postgresql/data\nvolumes:\n  dbdata:\n")


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_iii_a_compose_try_with_a_database_passes_and_takes_only_its_own_volumes(world, tmp_path, untouched):
    before = snapshot()
    t, hooks, link = _try(world, "d217-compose", _repo(tmp_path, "d217-compose", DB_APP))
    tries._drive(t, NoModel(), 3)
    project = t.compose_project
    assert t.result and t.result["via"] == "docker" and cv.is_try_project(project), t.ended
    mounts = _mounts(project)
    during = snapshot()["volume"]
    show("(iii) while the try ran", before["volume"], during)
    named = f"{project}_dbdata"
    anonymous = [m for m in mounts if m != named]
    print(f"[d217 live] (iii) its volumes: named {named}, anonymous {anonymous}", flush=True)
    assert named in mounts and anonymous and during - before["volume"] == set(mounts)
    t.close()
    after = snapshot()
    show("(iii) after the try ended", before["volume"], after["volume"])
    assert after == before                                          # its own volumes gone; nothing else changed


# -- (iv) a try cut off midway -----------------------------------------------------------------------------------------

@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_iv_a_try_cut_off_midway_leaves_only_what_the_next_sweep_proves_is_its_own(world, tmp_path, untouched):
    # an installed app of the same id's data volume (the wall's own labels), left from before
    app_vol = owner_volume(tmp_path / "owner", "puffpai-d217-crash", labels=labels_file(Path(str(world.host.state)).name,
                                                                                        "d217-crash"))
    spare = (DB_APP.replace("18919", "18920").replace("      - /cache\n", "      - /cache\n      - spare:/spare\n")
             .replace("volumes:\n  dbdata:\n", "volumes:\n  dbdata:\n  spare:\n"))
    t, hooks, link = _try(world, "d217-crash", _repo(tmp_path, "d217-crash", spare))
    # The recipe starts it; then its driver is gone before anything ends it (no close, no end).
    tries._drive(t, NoModel(), 3)
    rec = link.rec
    project = t.compose_project
    assert cv.is_try_project(project) and _mounts(project)
    mine = _mounts(project)
    # Someone else's things made while it ran, and one of its own volumes another container uses: never taken.
    assert dk("volume", "create", made(f"{TAG}-bystander")).returncode == 0
    in_use = f"{project}_dbdata"
    # The Core stops hard: its in-memory record of the try is gone; only its own file (the ledger) is left.
    led = cv.Ledger(world.host.state / "toolsmith" / cv.LEDGER)
    assert project in led.entries() and led.entries()[project]["before"] is not None
    with world.host.trials._lock:
        world.host.trials._tries.clear()
    rec.compose = None
    rec.broker.stop_all()
    holder = dk("run", "-d", "--name", made(f"{TAG}-holder"), "-v", f"{in_use}:/x", PY, "python", "-c",
                "import time; time.sleep(600)")
    assert holder.returncode == 0, holder.stderr
    before_sweep = snapshot()["volume"]
    gone = world.host.sweep_try_boxes()
    after_sweep = snapshot()["volume"]
    show("(iv) the start sweep", before_sweep, after_sweep)
    print(f"[d217 live] (iv) swept: {gone}", flush=True)
    for v in sorted(set(mine) & after_sweep):
        users = dk("ps", "-a", "--filter", f"volume={v}", "--format", "{{.Names}} {{.State}}").stdout.split()
        print(f"[d217 live] (iv) kept after the sweep: {v}, used by {users}", flush=True)
    assert before_sweep - after_sweep == set(mine) - {in_use}       # its anonymous volume; never the one in use
    assert {app_vol, f"{TAG}-bystander", in_use} <= after_sweep and marker(app_vol) == "OWNER-DATA"
    assert not dk("ps", "-a", "-q", "--filter", f"label={cv.PROJECT}={project}").stdout.split()
    assert project not in led.entries()                              # its end is done
    dk("rm", "-f", f"{TAG}-holder")


# -- (v) Remove: delete takes its volume, keep leaves it for the same app again -----------------------------------------

def _install(core, hello_copy, monkeypatch, pkg):
    m = json.loads((hello_copy / "puffpai.json").read_text(encoding="utf-8"))
    m.update(id=pkg, name="D217 App")
    (hello_copy / "puffpai.json").write_text(json.dumps(m), encoding="utf-8")
    made_project(f"puffpai-{pkg}")                # D217 (round thirteen): the project its install makes
    yes(core, core.packages.add(str(hello_copy)))
    real = core.steward.manifest
    monkeypatch.setattr(core.steward, "manifest", lambda id: {**real(id), "run": {"default": {"type": "docker_compose",
                                                                                         "file": "compose.yaml"}}})


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


def test_v_remove_with_delete_takes_its_volume_and_keep_leaves_it_for_the_same_app(quiet, drawbridge, hello_copy, state,
                                                                                   tmp_path, monkeypatch, untouched):
    pkg = "d217-app"
    before = snapshot()["volume"]
    vol = owner_volume(tmp_path / "owner", f"puffpai-{pkg}", labels=labels_file(Path(state).name, pkg))
    print(f"[d217 live] (v) the app's volume labels: {dk('volume', 'inspect', '--format', '{{json .Labels}}', vol).stdout.strip()}",
          flush=True)
    _install(quiet, hello_copy, monkeypatch, pkg)
    out = quiet.packages.remove(pkg)
    assert out.get("question") == "keep_data" and "Its data includes its Docker storage." in out["text"]
    out = quiet.packages.remove(pkg, keep_data="keep")
    print(f"[d217 live] (v) keep: {out.get('said')}", flush=True)
    assert out["removed"] and out["volumes_kept"] == [vol] and volume_exists(vol)
    # The same app added again (project puffpai-<id>, as Steward starts it) sees what it left.
    d = tmp_path / "owner" / f"puffpai-{pkg}"
    (d / "again.yaml").write_text(f"services:\n  db:\n    image: {PY}\n    network_mode: none\n    command: [\"python\", \"-c\", "
                                  "\"print(open('/data/marker').read())\"]\n    volumes:\n      - data:/data\nvolumes:\n  data:\n",
                                  encoding="utf-8")
    again = subprocess.run(["docker", "compose", "-p", made_project(f"puffpai-{pkg}"), "-f", "again.yaml", "-f", "labels.yml", "up"],
                           cwd=str(d), capture_output=True, text=True, timeout=300)
    print(f"[d217 live] (v) the same app again says: {[ln for ln in again.stdout.splitlines() if 'OWNER' in ln]}", flush=True)
    assert "OWNER-DATA" in again.stdout
    subprocess.run(["docker", "compose", "-p", f"puffpai-{pkg}", "-f", "again.yaml", "-f", "labels.yml", "down"], cwd=str(d),
                   capture_output=True, timeout=300)
    # Installed again, then removed with delete: its volume goes; nothing else does.
    hello2 = tmp_path / "src2" / "hello-tool"
    shutil.copytree(hello_copy, hello2)
    yes(quiet, quiet.packages.add(str(hello2)))
    mid = snapshot()["volume"]
    out = quiet.packages.remove(pkg, keep_data="delete")
    print(f"[d217 live] (v) delete: {out.get('said')}", flush=True)
    assert out["removed"] and out["volumes_removed"] == [vol] and not volume_exists(vol)
    show("(v) remove with delete", mid, snapshot()["volume"])
    assert mid - snapshot()["volume"] == {vol} and snapshot()["volume"] == before


# -- (vi) an installed app never joins a Docker project it does not own -------------------------------------------------

def test_vi_an_app_never_joins_a_docker_project_it_does_not_own(quiet, drawbridge, hello_copy, state, tmp_path,
                                                                  monkeypatch, untouched):
    """Her own compose project with the name an app of id d217mine would use (never the real puffpai-business)."""
    from puffpai_core.packages.manager import AddError
    from puffpai_core.steward.steward import StewardError
    pkg, project = "d217mine", "puffpai-d217mine"
    hers = tmp_path / "hers"
    hers.mkdir()
    (hers / "compose.yaml").write_text(
        f"services:\n  keeper:\n    image: {PY}\n    network_mode: none\n    command: [\"python\", \"-c\", "
        "\"open('/data/marker','w').write('HER-DATA'); import time; time.sleep(900)\"]\n"
        "    volumes:\n      - data:/data\nvolumes:\n  data:\n", encoding="utf-8")
    up = subprocess.run(["docker", "compose", "-p", made_project(project), "-f", "compose.yaml", "up", "-d"], cwd=str(hers),
                        capture_output=True, text=True, timeout=300)
    assert up.returncode == 0, up.stderr[-500:]
    vol, keeper = f"{project}_data", f"{project}-keeper-1"
    for _ in range(30):
        if marker(vol) == "HER-DATA":
            break
        time.sleep(1)

    def running() -> str:
        return dk("inspect", "--format", "{{.State.Running}}", keeper).stdout.strip()
    assert running() == "true" and marker(vol) == "HER-DATA"
    _install(quiet, hello_copy, monkeypatch, pkg)                         # an installed compose app with that id
    before = snapshot()
    print(f"[d217 live] (vi) before: volumes {sorted(before['volume'])}; containers {sorted(before['container'])}",
          flush=True)
    with pytest.raises(StewardError) as e:
        quiet.steward.start(pkg)
    print(f"[d217 live] (vi) start: {e.value}", flush=True)
    # D217 (round three, item 5): nothing of it carries a BuildBot label, so for an INSTALLED app BuildBot says it can't
    # tell (an app from before D191 looks the same), and touches nothing
    assert str(e.value) == cv.CANT_TELL.format(id=pkg, app="D217 App")
    assert running() == "true" and marker(vol) == "HER-DATA" and snapshot() == before      # nothing created or touched
    from puffpai_core import cli
    said: list = []
    assert cli._docker_adopt(pkg, ask=lambda q: "yes", say=said.append, tty=lambda: True) == 1   # her container runs
    print(f"[d217 live] (vi) adopt: {said}", flush=True)
    assert said == [cli.ADOPT_RUNNING.format(id=pkg, names="puffpai-d217mine-keeper-1")]
    out = quiet.packages.remove(pkg, keep_data="delete")
    print(f"[d217 live] (vi) remove with delete: {out.get('said')}", flush=True)
    assert out["removed"] and out.get("docker_taken") and "so it left it alone" in out["said"]
    assert running() == "true" and marker(vol) == "HER-DATA" and snapshot() == before
    # An add of a compose app with that id is refused before it installs.
    src = tmp_path / "add" / pkg
    src.mkdir(parents=True)
    (src / "compose.yaml").write_text(f"services:\n  web: {{image: \"{PY}\"}}\n", encoding="utf-8")
    (src / "puffpai.json").write_text(json.dumps({
        "schema": "puffpai-package/1", "id": pkg, "kind": "app", "name": "D217 Mine", "version": "0.1.0",
        "description": "A tiny Docker app.", "author": "test", "license": "MIT",
        "run": {"default": {"type": "docker_compose", "file": "compose.yaml"}},
        "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
        "ui": {"pages": [{"id": "main", "title": "Mine", "url": "http://127.0.0.1:{port}/", "show": "new_tab"}]},
        "consent": "A tiny Docker app."}), encoding="utf-8")
    with pytest.raises(AddError) as e:
        quiet.packages.add(str(src))
    print(f"[d217 live] (vi) add: {e.value.problems}", flush=True)
    assert cv.TAKEN.format(id=pkg, app="D217 Mine", done="added") in e.value.problems
    after = snapshot()
    print(f"[d217 live] (vi) after: volumes {sorted(after['volume'])}; containers {sorted(after['container'])}", flush=True)
    assert running() == "true" and marker(vol) == "HER-DATA" and after == before


def test_vii_a_hand_made_volume_with_the_colliding_name_counts_as_not_this_apps(untouched):
    assert dk("volume", "create", made("puffpai-d217bare_x")).returncode == 0               # no project label, no labels
    before = snapshot()
    got = cv.foreign(cv.run, "docker", "d217bare", "state", "")
    print(f"[d217 live] (vii) what uses puffpai-d217bare: {got}", flush=True)
    assert got == ["volume puffpai-d217bare_x"] and snapshot() == before
    assert cv.foreign(cv.run, "docker", "d217none", "state", "") == []
