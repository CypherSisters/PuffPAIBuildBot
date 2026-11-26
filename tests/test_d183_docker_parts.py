"""D183: a try proves what will be installed; a Docker app is built while it installs and nothing is fetched at first
start; the install card names every place Docker downloads from, as outside the Bridge; "reaches the internet" says
what is true; done means installed, started and answered. Fakes only: no real Docker, no network."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from conftest import yes
from puffpai_core.consent import shown
from puffpai_core.packages import plan_cover
from puffpai_core.packages.manager import AddError, PackageManager
from puffpai_core.steward import steward as steward_mod
from puffpai_core.steward.steward import StewardError
from puffpai_core.zone3.toolsmith import adopt, agent, docker_parts, tries
from puffpai_core.zone3.toolsmith_host.trials import Trials

DOCKERFILE = """# a multi-registry build, like nasa/apod-api's
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /bin/uv
FROM base AS final
COPY --from=base /app /app
RUN uv sync --frozen --no-dev
"""
COMPOSE = "services:\n  web:\n    build: .\n    ports: ['5000:5000']\n  cache:\n    image: quay.io/acme/cache:1\n"
# D217 round ten: the hosts confirmed live on 11-14 (zone3/toolsmith/data/registries.json)
HUB = ["registry-1.docker.io", "auth.docker.io", "production.cloudfront.docker.com", "production.cloudflare.docker.com"]
GHCR = ["ghcr.io", "pkg-containers.githubusercontent.com"]
QUAY = ["quay.io", "cdn01.quay.io", "cdn.quay.io", "cdn02.quay.io", "cdn03.quay.io"]


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


@pytest.fixture
def app_folder(tmp_path):
    folder = tmp_path / "apod"
    folder.mkdir()
    (folder / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    (folder / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    return folder


def _try(folder, *, via, compose=True, port=18604, started=None, ran=None):
    cand = {"name": "apod-api", "url": "https://github.com/nasa/apod-api", "full_name": "nasa/apod-api",
            "description": "Astronomy Picture of the Day", "license": "Apache-2.0", "runtime": "docker"}
    return SimpleNamespace(cand=cand, pkg_id="apod-api", folder=folder, port=port,
                           compose_project="puffpai-apod-api" if compose else "",
                           compose_files=["docker-compose.yml", ".buildbot/compose.puffpai.yml"] if compose else [],
                           result={"url": f"http://127.0.0.1:{5000 if via == 'docker' else port}/", "via": via,
                                   "port": 5000 if via == "docker" else port, "path": "/", "title": "APOD", "text": "x"},
                           started_lines=started or [], ran=ran or [], notes=[], human_steps=[], unsaved=[])


# -- the registries, as data ---------------------------------------------------------------------------------------
def test_every_registry_in_a_multi_registry_build_is_named_and_nothing_else(app_folder):
    got = docker_parts.parts(app_folder, "docker-compose.yml")
    assert got["registries"] == ["docker.io", "ghcr.io", "quay.io"]          # FROM, COPY --from, the compose image
    assert got["hosts"] == HUB + GHCR + QUAY                                  # stage names ("base") are no image
    assert got["token_hosts"] == ["auth.docker.io", "ghcr.io", "quay.io"]
    assert got["build_steps"] is True and got["unread"] == []


def test_an_unknown_registry_is_listed_by_its_own_name_and_a_setting_is_not_guessed(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM registry.example.org:5000/team/app:1\nFROM ${BASE}\n", encoding="utf-8")
    (tmp_path / "compose.yaml").write_text("services:\n  a: {build: .}\n", encoding="utf-8")
    got = docker_parts.parts(tmp_path, "compose.yaml")
    # D217 round ten (the lead's decision): a registry not in the data file is named on the card, granted nothing
    assert "registry.example.org" in got["hosts"] and "registry.example.org" not in got["token_hosts"]
    assert got["unread"] == ["${BASE}"] and got["build_steps"] is False
    assert set(HUB) <= set(got["hosts"])                                      # the Bridge's own gate image


# -- A: the try proves what will be installed ------------------------------------------------------------------------
@pytest.mark.parametrize("rest, code, marked", [(["up", "-d"], 0, True), (["up", "-d"], 1, False),
                                                (["build"], 0, False), (["config"], 0, False)])
def test_only_a_compose_up_that_worked_marks_the_try_as_docker(rest, code, marked):
    planned = SimpleNamespace(kind="compose", rest=rest, line="docker compose", cwd="")
    me = SimpleNamespace(_plan=lambda rec, req: planned, _gate=lambda *a, **k: None, _guarded=lambda rec, go: go(),
                         _gate_note=lambda *a: None, _bridge_note=lambda rec, got, key: got)
    rec = SimpleNamespace(compose={"project": "puffpai-x", "files": ["compose.yaml"]},
                          broker=SimpleNamespace(run=lambda planned: {"ok": code == 0, "exit": code}))
    got = Trials.run(me, rec, {})
    assert ("compose" in got) is marked
    assert rec.compose                                                         # its end still takes it down


def test_an_app_proven_on_this_computer_is_installed_that_way_with_pypi_not_docker_hub(app_folder):
    t = _try(app_folder, via="host", started=["python run.py"],
             ran=[{"command": "python -m venv .venv", "ok": True}, {"command": ".venv/Scripts/pip install flask", "ok": True}])
    m = adopt.manifest_for(t)
    block = m["run"][adopt.run_key()]
    assert block["type"] == "command" and block["start"] == ["{python}", "run.py"] and block["env"]["PORT"] == "{port}"
    assert m["needs"]["install_hosts"] == ["github.com", "pypi.org", "files.pythonhosted.org"]
    assert "docker_downloads" not in m["needs"] and "hardware" not in m["needs"]
    assert "as a program on this computer" in m["consent"]


def test_an_app_proven_in_docker_is_docker_with_its_real_page_and_only_token_grants(app_folder):
    m = adopt.manifest_for(_try(app_folder, via="docker"))
    assert m["run"][adopt.run_key()] == {"type": "docker_compose", "file": "docker-compose.yml"}
    assert m["health"]["url"] == "http://127.0.0.1:5000/"                    # the port the wall publishes
    assert m["needs"]["install_hosts"] == ["github.com", "auth.docker.io", "ghcr.io", "quay.io"]
    assert m["needs"]["docker_downloads"] == {"hosts": HUB + GHCR + QUAY, "build_steps": True}


def test_a_port_written_into_a_file_toolsmith_wrote_is_refused_at_done():
    t = tries.Try.__new__(tries.Try)
    t.port, t.compose_project = 18604, ""
    t.written = {"run.py": "app.run(host='127.0.0.1', port=18604)"}
    t.listens = lambda: {"own": [[1, 18604]], "published": None}
    assert t.served_by(18604) == "host"
    said = t.baked_port(18604)
    assert "run.py has the port 18604 written in it" in said and "PORT environment variable" in said
    t.written = {"run.py": "import os\napp.run(port=int(os.environ['PORT']))"}
    assert t.baked_port(18604) == ""
    t.compose_project = "puffpai-x"
    t.listens = lambda: {"own": [], "published": [5000]}
    assert t.served_by(5000) == "docker"


# -- C and D: the card says what is true ----------------------------------------------------------------------------
def _card_lines(manifest, verdict=None):
    card = PackageManager._card(manifest, manifest["origin"], None, "sha", None)
    card["drawbridge"] = verdict or {"verdict": "allow"}
    return shown.view(card)["lines"]


def test_floor_the_docker_card_names_every_registry_host_as_outside_the_bridge(app_folder):
    lines = _card_lines(adopt.manifest_for(_try(app_folder, via="docker")))
    parts = [x for x in lines if x.startswith("To set this app up, Docker downloads its parts from: ")]
    assert len(parts) == 1
    for host in HUB + GHCR + QUAY:
        assert host in parts[0]
    assert "outside the Bridge, so the Bridge cannot stop or list those downloads. Your Yes here allows it." in parts[0]
    assert "Once it is running, the app is behind the Bridge like everything else." in parts[0]
    assert shown.DOCKER_STEPS in lines
    grants = next(x for x in lines if x.startswith("Reaches these places only while it installs"))
    assert "registry-1.docker.io" not in grants and "pkg-containers.githubusercontent.com" not in grants
    for word in ("compose", "image", "registry,", "exit 1", chr(0x2014)):
        assert word not in parts[0]


def test_reaches_the_internet_says_what_its_code_names_and_how_to_allow_it(app_folder):
    m = adopt.manifest_for(_try(app_folder, via="docker"))
    verdict = {"verdict": "warn", "code_hosts": ["api.nasa.gov", "apod.nasa.gov"]}
    lines = _card_lines(m, verdict)
    assert ("It asked for no internet, so it gets none. Its code mentions these places: api.nasa.gov, apod.nasa.gov. "
            "If it needs them to work, you can allow each one, with its own Yes, on the Bridge page.") in lines
    assert "Reaches the internet: no" not in lines
    assert "Reaches the internet: no" in _card_lines(m)


def test_a_docker_download_place_the_plan_did_not_name_puts_it_on_its_own_card(app_folder):
    m = adopt.manifest_for(_try(app_folder, via="docker"))
    env = {"jobs": [{"name": "j", "candidates": ["github:nasa/apod-api"]}], "install_hosts": ["github.com"] + HUB}
    out = plan_cover.difference(m, env, "github:nasa/apod-api", job="j")
    assert any("Docker downloads its parts from places your plan did not list" in x and "ghcr.io" in x
               and "registry-1.docker.io" not in x for x in out)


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


# -- B: built while it installs, nothing fetched at start -------------------------------------------------------
class _Docker:
    """Steward's ``jobs.run`` and ``subprocess.run`` for ``docker``: records each call and the proxy phase it ran with."""

    def __init__(self, have=()):
        self.calls, self.have = [], set(have)

    def run(self, argv, cwd, env, log, timeout):
        self.calls.append((argv, env.get("HTTPS_PROXY", "")))
        if "build" in argv:
            self.have.add("puffpai-dock-web")
        return 0

    def sub(self, argv, **kw):
        got = _compose_config(argv, kw)
        if got is not None:
            return got
        self.calls.append((argv, (kw.get("env") or {}).get("HTTPS_PROXY", "")))
        if argv[-2:] == ["config", "--images"]:
            return subprocess.CompletedProcess(argv, 0, "puffpai-dock-web\nalpine/socat\n", "")
        return subprocess.CompletedProcess(argv, 0 if argv[-1] in self.have else 1, "", "")


@pytest.fixture
def dock(quiet, tmp_path, monkeypatch):
    src = tmp_path / "dock"
    src.mkdir()
    (src / "compose.yaml").write_text("services:\n  web: {build: .}\n", encoding="utf-8")
    (src / "Dockerfile").write_text("FROM python:3.12-slim\nCMD [\"python\"]\n", encoding="utf-8")
    (src / "puffpai.json").write_text(json.dumps({
        "schema": "puffpai-package/1", "id": "dock", "kind": "app", "name": "Dock", "version": "0.1.0",
        "description": "A tiny Docker app.", "author": "test", "license": "MIT",
        "run": {"windows": {"type": "docker_compose", "file": "compose.yaml"},
                "linux": {"type": "docker_compose", "file": "compose.yaml"},
                "mac": {"type": "docker_compose", "file": "compose.yaml"}},
        "needs": {"install_hosts": ["auth.docker.io"], "hardware": {"docker": True},
                  "docker_downloads": {"hosts": HUB, "build_steps": False}},
        "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
        "ui": {"pages": [{"id": "main", "title": "Dock", "url": "http://127.0.0.1:{port}/", "show": "new_tab"}]},
        "consent": "A tiny Docker app."}), encoding="utf-8")
    fake = _Docker(have=["alpine/socat"])
    # D217: the read-only check that puffpai-dock is this app's alone, answered here: nothing else uses it
    # D217 round seven: and no image of BuildBot's name is here yet
    quiet.steward.docker_runner = lambda argv, **kw: subprocess.CompletedProcess(
        argv, *((1, "", "Error: No such image") if argv[1:3] == ["image", "inspect"] else (0, "", "")))
    monkeypatch.setattr(steward_mod.shutil, "which", lambda name, **kw: "/usr/bin/docker")
    monkeypatch.setattr(steward_mod.jobs, "run", fake.run)
    monkeypatch.setattr(steward_mod.subprocess, "run", fake.sub)
    from puffpai_core.zone3 import docker_wall
    monkeypatch.setattr(docker_wall, "GATE_IMAGE", "alpine/socat")
    quiet.steward.proxy_env = lambda id, phase: {"HTTPS_PROXY": f"http://{id}:{phase}@127.0.0.1:9"}
    return quiet, src, fake


def test_a_docker_app_is_built_while_it_installs_in_the_install_phase(dock):
    core, src, fake = dock
    assert yes(core, core.packages.add(str(src)))["status"] == "installed"
    built = [(a, phase) for a, phase in fake.calls if "build" in a]
    assert built and all(":install@" in phase for _a, phase in built)
    assert ["pull", "--ignore-buildable"] == [w for w in next(a for a, _p in fake.calls if "pull" in a)[-2:]]
    assert not any("up" in a for a, _p in fake.calls)


def test_first_start_makes_no_build_and_no_download(dock, monkeypatch):
    core, src, fake = dock
    yes(core, core.packages.add(str(src)))
    fake.calls.clear()
    monkeypatch.setattr(steward_mod.seams, "find", lambda name: (lambda manifest, path, **kw: path.parent / ".buildbot"
                                                                 / "compose.puffpai.yml"))
    folder = core.steward.folder("dock")
    core.steward._compose_up("dock", folder, {"id": "dock"}, {"file": "compose.yaml"}, {"HTTPS_PROXY": "x"}, 18555, None)
    ups = [a for a, _p in fake.calls if "up" in a]
    assert ups == [ups[0]] and ups[0][-5:] == ["up", "-d", "--no-build", "--pull", "never"]
    for argv, _p in fake.calls:                     # only the parts check and the one start: no build, no download
        assert argv[-2:] == ["config", "--images"] or argv[1:3] == ["image", "inspect"] or argv == ups[0]


def test_a_missing_part_at_start_says_so_plainly_and_does_not_fetch(dock, monkeypatch):
    core, src, fake = dock
    yes(core, core.packages.add(str(src)))
    fake.have.discard("puffpai-dock-web")
    fake.calls.clear()
    monkeypatch.setattr(steward_mod.seams, "find", lambda name: (lambda manifest, path, **kw: path.parent / ".buildbot"
                                                                 / "compose.puffpai.yml"))
    with pytest.raises(StewardError) as e:
        core.steward._compose_up("dock", core.steward.folder("dock"), {"id": "dock"}, {"file": "compose.yaml"},
                                 {"HTTPS_PROXY": "x"}, 18555, None)
    assert str(e.value) == "This app's files are not all here. Open the Bridge and press Repair."
    assert not any("up" in a or "build" in a or a[1:2] == ["pull"] for a, _p in fake.calls)


def test_repair_needs_a_new_yes_before_anything_is_fetched(dock):
    core, src, fake = dock
    yes(core, core.packages.add(str(src)))
    fake.calls.clear()
    staged = core.packages.repair("dock")
    assert staged["card"]["title"] == "Repair Dock?" and staged["consent_id"]
    assert fake.calls == []                                                    # nothing before her answer
    core.consent.answer(staged["consent_id"], "no", by="test")
    assert core.packages.wait(staged["consent_id"], 30)["status"] == "declined" and fake.calls == []
    staged = core.packages.repair("dock")
    assert yes(core, staged)["status"] == "installed"
    assert any("build" in a and ":install@" in p for a, p in fake.calls)


def test_repair_is_only_for_a_docker_app(quiet, hello_copy):
    yes(quiet, quiet.packages.add(str(hello_copy)))
    with pytest.raises(AddError):
        quiet.packages.repair("hello-tool")


def test_a_refused_token_place_is_named_plainly(dock, monkeypatch):
    core, src, fake = dock
    log = core.steward.log_path("dock")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('failed to solve: failed to fetch anonymous token: Get "https://ghcr.io/token?scope=x": Forbidden\n',
                   encoding="utf-8")
    assert core.steward._refused_host("dock") == "ghcr.io"


# -- E: done means installed, started and answered -----------------------------------------------------------------
@pytest.mark.parametrize("answered, want", [(False, "failed"), (True, "done")])
def test_a_found_app_that_installs_but_does_not_answer_is_not_done(monkeypatch, answered, want):
    said = []
    b = agent.Builder.__new__(agent.Builder)
    b.link = SimpleNamespace(job_status=lambda jid, **kw: said.append(kw))
    b._status = lambda *a, **k: None
    b.settings, b.shell, b.os_name, b.models = {}, None, "nt", SimpleNamespace(cloud=None)
    monkeypatch.setattr(agent.tries, "Try", lambda *a, **k: SimpleNamespace(held=False, result={"port": 1}, notes=[],
                                                                           close=lambda: None))
    monkeypatch.setattr(agent.tries, "drive", lambda t, m: None)
    monkeypatch.setattr(agent.adopt, "install", lambda t, link: {"ok": True, "id": "apod-api", "manifest": {}})
    b._prove = lambda job, pkg, man, notes=None: {"answered": answered, "why": "apod-api did not pass its health check: "
                                                  "This app's files are not all here. Open the Bridge and press Repair."}
    tried: list = []
    got = b._try_one({"id": "j1"}, {"name": "apod-api", "ref": "github:nasa/apod-api"}, "apod-api",
                     SimpleNamespace(label="", models=None), {}, tried)
    assert got == want
    if not answered:
        assert tried[-1]["why"].startswith("it was installed, but it did not start and answer: ")
        assert "files are not all here" in said[-1]["tried"]["why"] and "exit" not in said[-1]["tried"]["why"]


# -- 6a: a stopped app's Bridge credential stops working ---------------------------------------------------------
def test_a_stopped_docker_app_s_bridge_credential_stops_working(dock):
    import base64
    import time as _time
    from puffpai_core.zone3.proxy import Credentials
    core, src, fake = dock
    yes(core, core.packages.add(str(src)))
    creds = Credentials()
    core.steward.proxy_env = lambda id, phase="run": {"HTTPS_PROXY": creds.issue(id, phase=phase)}
    core.steward.proxy_revoke = creds.revoke
    url = creds.issue("dock")                                   # what its start wrote into its wall file
    user, secret = url.split("//", 1)[1].split("@", 1)[0].split(":", 1)
    header = "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()
    assert creds.check(header) == ("pkg:dock", "run")
    core.steward._running["dock"] = steward_mod.Running("dock", "docker_compose", 18555, None, _time.time(),
                                                        compose=["/usr/bin/docker", "compose", "-p", "puffpai-dock"])
    core.steward.stop("dock")
    assert any(a[-1] == "down" for a, _p in fake.calls)
    assert creds.check(header) is None and "dock" not in creds._by_user  # the one issued for its down is gone too
