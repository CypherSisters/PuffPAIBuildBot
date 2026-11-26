"""D214 LIVE: BuildBot's usual install on real Docker, with NO model (a stub fails the test if it is ever asked).

Toolsmith's own ``Try`` and ``drive`` talk to the Core's real ``Trials`` (allowlist, deny passes, zone check, setup-program
guard, the try box, the Docker wall, the record of what ran). The Bridge proxy is stood in by a small CONNECT proxy in
this test that lets through only the package registries (pypi.org, files.pythonhosted.org, registry.npmjs.org) and
refuses everything else; the box reaches it only through its own gate, as it reaches the Bridge. Docker's own image
downloads are outside it, as they are outside the Bridge (D183).

(a) a small Flask app with requirements.txt and .env.example, boxed; (b) a small Express app with package-lock.json,
boxed; (c) a compose app with a web service and a database; (d) (a) natively, with Docker treated as absent. Each must
reach ``done``'s own page proof with no model. Skipped when Docker or the pinned images are not here. Everything Docker
made is named for this test and removed."""

from __future__ import annotations

import json
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from puffpai_core.zone3.toolsmith import programs, tries
from puffpai_core.zone3.toolsmith_host import settings as settings_mod, try_box
from toolsmith_fakes import World

ALLOWED = {"pypi.org", "files.pythonhosted.org", "registry.npmjs.org"}
PREFIXES = ("ppbox-d214", "puffpai-d214", "puffpai-try-d214", "pp-d214", "d214-buildhosts")   # D217: a try's own project


def _ready() -> bool:
    if sys.platform != "win32" or not shutil.which("docker") or try_box.engine():
        return False
    return all(subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", i], capture_output=True,
                              timeout=30).returncode == 0
               for i in (try_box.PYTHON_IMAGE, try_box.NODE_IMAGE, try_box.GATE_IMAGE))


pytestmark = [pytest.mark.docker, pytest.mark.skipif(not _ready(), reason="Docker with the try box's images is not here")]


class StandInProxy:
    """A CONNECT-only proxy on 127.0.0.1 that tunnels to the package registries and nothing else (the Bridge's stand-in)."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(64)
        self.port = self.sock.getsockname()[1]
        self.asked: list[str] = []
        self.refused: list[str] = []
        self.stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self.stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        try:
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                head += chunk
            line = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = line.split()
            host, _, port = (parts[1].rpartition(":") if len(parts) > 1 else ("", "", ""))
            if len(parts) < 2 or parts[0] != "CONNECT" or host not in ALLOWED or port != "443":
                self.refused.append(line)
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            self.asked.append(host)
            up = socket.create_connection((host, 443), timeout=30)
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                up.sendall(rest)
            pair = [conn, up]
            while True:
                ready, _, _ = select.select(pair, [], [], 120)
                if not ready:
                    return
                for s in ready:
                    data = s.recv(65536)
                    if not data:
                        return
                    (up if s is conn else conn).sendall(data)
        except OSError:
            return
        finally:
            conn.close()

    def close(self) -> None:
        self.stop = True
        self.sock.close()


class NoModel:
    company, model = "c", "m"

    def used(self, local): return "local"

    def turn(self, *a, **k):
        raise AssertionError("the model was asked: the recipe should have finished this try. It was sent: "
                             + json.dumps(a[1][-1])[-2500:])


class CoreLink:
    """Toolsmith's link, answered by the real Core ``Trials`` in this process (what the Core API routes do)."""

    def __init__(self, w: World, build_id: str) -> None:
        self.w, self.build_id, self.rec = w, build_id, None

    @property
    def trials(self):
        return self.w.host.trials

    def try_open(self, job_id, ref):
        got = self.trials.open(self.build_id, job_id, ref)
        self.rec = self.trials.get(self.build_id, got["try_id"])
        return got

    def try_download(self, try_id): return self.trials.download(self.rec)
    def try_check(self, try_id): return self.trials.check(self.rec)
    def try_run(self, try_id, req): return self.trials.run(self.rec, req)
    def try_start(self, try_id, req): return self.trials.start(self.rec, req)
    def try_stop(self, try_id, pid=None): return self.trials.stop(self.rec, pid)
    def try_fs(self, try_id, op, **fields): return self.trials.fs(self.rec, {"op": op, **fields})
    def try_write(self, try_id, rel, text): return self.trials.write(self.rec, rel, text)
    def try_log(self, try_id): return self.trials.log(self.rec)
    def try_end(self, try_id, remove=True): return self.trials.end(self.rec, remove=remove)

    def read_page(self, url):
        import re
        import urllib.error
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(url, timeout=5) as r:
                body = r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError):
            return {"ok": False, "said": "It does not answer yet."}
        title = re.search(r"<title>(.*?)</title>", body, re.S)
        return {"ok": True, "title": title.group(1) if title else "", "text": re.sub(r"<[^>]+>", " ", body)}


class Lines(tries.Hooks):
    def __init__(self): self.now_lines, self.said = [], []
    def now(self, line): self.now_lines.append(line)
    def say(self, line): self.said.append(line)


FLASK_APP = """import os
from flask import Flask
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or open(".env").read()


@app.get("/")
def home():
    return "<title>Seed notes</title><h1>Seed notes</h1><p>Sow carrots in March. Water the beans daily.</p>"
"""
EXPRESS_APP = """const express = require("express");
const app = express();
app.get("/", (req, res) => res.send("<title>Bird log</title><h1>Bird log</h1><p>Robins and wrens seen this week.</p>"));
app.listen(Number(process.env.PORT || 3000), process.env.HOST || "127.0.0.1");
"""
COMPOSE = """services:
  web:
    image: {python}
    command: ["python", "-m", "http.server", "8000", "--directory", "/site"]
    volumes:
      - ./site:/site:ro
    ports:
      - "${{WEB_PORT:-18733}}:8000"
    depends_on: [db]
  db:
    image: postgres:16.14
    environment:
      POSTGRES_PASSWORD: ${{DB_PASSWORD}}
"""


def _flask_repo(root: Path) -> Path:
    repo = root / "repo-flask"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text(FLASK_APP, encoding="utf-8")
    (repo / "requirements.txt").write_text("flask==3.1.3\n", encoding="utf-8")
    (repo / ".env.example").write_text("SECRET_KEY=\nGREETING=hello\n", encoding="utf-8")
    (repo / "README.md").write_text("# Seed notes\n\n## Run\n\n    pip install -r requirements.txt\n    flask --app app run\n",
                                    encoding="utf-8")
    return repo


def _express_repo(root: Path) -> Path:
    repo = root / "repo-express"
    repo.mkdir(parents=True)
    (repo / "server.js").write_text(EXPRESS_APP, encoding="utf-8")
    (repo / "index.html").write_text("<h1>Bird log</h1>", encoding="utf-8")
    (repo / "package.json").write_text(json.dumps({"name": "bird-log", "version": "1.0.0", "private": True,
                                                   "scripts": {"start": "node server.js"},
                                                   "dependencies": {"express": "4.21.2"}}, indent=2), encoding="utf-8")
    lock = Path(__file__).parent / "fixtures" / "d214" / "express-package-lock.json"
    shutil.copyfile(lock, repo / "package-lock.json")
    (repo / "README.md").write_text("# Bird log\n\n    npm ci\n    npm start\n", encoding="utf-8")
    return repo


def _compose_repo(root: Path) -> Path:
    repo = root / "repo-compose"
    (repo / "site").mkdir(parents=True)
    (repo / "site" / "index.html").write_text("<title>Garden board</title><h1>Garden board</h1><p>Beds, seeds and "
                                              "harvest dates for this spring.</p>", encoding="utf-8")
    (repo / "compose.yaml").write_text(COMPOSE.format(python=try_box.PYTHON_IMAGE), encoding="utf-8")
    (repo / ".env.example").write_text("WEB_PORT=18733\nDB_PASSWORD=changeme\n", encoding="utf-8")
    (repo / "README.md").write_text("# Garden board\n\n    cp .env.example .env\n    docker compose up -d\n",
                                    encoding="utf-8")
    return repo


def _sweep() -> list[str]:
    left = []
    for kind, ls, rm in (("container", ["ps", "-a", "--format", "{{.Names}}"], ["rm", "-f"]),
                         ("network", ["network", "ls", "--format", "{{.Name}}"], ["network", "rm"]),
                         ("volume", ["volume", "ls", "--format", "{{.Name}}"], ["volume", "rm", "-f"])):
        names = subprocess.run(["docker", *ls], capture_output=True, text=True, timeout=60).stdout.split()
        for n in [n for n in names if n.startswith(PREFIXES)]:
            left.append(f"{kind}:{n}")
            subprocess.run(["docker", *rm, n], capture_output=True, timeout=120)
    return left


@pytest.fixture
def proxy():
    p = StandInProxy()
    yield p
    p.close()


@pytest.fixture
def world(tmp_path, state, proxy):
    _sweep()
    w = World(tmp_path, state)
    url = f"http://ts-x:s3cret-cred@127.0.0.1:{proxy.port}"
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": url, "HTTP_PROXY": url}
    w.ports.box_engine = try_box.engine
    w.ports.box_runner = try_box._run
    from puffpai_core.zone3 import compose_volumes
    w.ports.docker_runner = compose_volumes.run              # D217: the real docker calls for a try's volumes
    w.ports.docker_override = _wall(w, url, proxy.port)
    w.ports.zone_check = _real_zone
    yield w
    for rec in list(w.host.trials._tries.values()):
        if not rec.ended:
            w.host.trials.end(rec)
    w.host.stop(timeout=10)
    assert _sweep() == []


def _wall(w: World, url: str, port: int):
    """The real Docker wall's override file for a try (D30), its gate pointed at the stand-in proxy; a refusal is the
    real port's ``Refused`` in the real port's words (``Ports.docker_override``)."""
    from puffpai_core.zone3 import docker_wall
    from puffpai_core.zone3.toolsmith.errors import Refused

    def override(manifest, compose_path, project=None, out_dir=None, profiles=()):
        try:
            return docker_wall.override(manifest, compose_path, proxy_url=url, host_proxy_port=port,
                                        bot=Path(str(w.host.state)).name, trying=True, project=project, out_dir=out_dir,
                                        profiles=profiles)
        except ValueError as exc:                       # WallRefused is a ValueError
            problems = getattr(exc, "problems", None) or [str(exc)]
            raise Refused("The Docker wall refused this app: " + " ".join(str(p) for p in problems)) from None
    return override


def _real_zone(target, **kw):
    """The real zone check (``toolsmith_zone.check`` through the real port, compose files included), never a stand-in
    that allows everything."""
    from puffpai_core.zone3.toolsmith_host.ports import Ports
    return Ports.zone_check(None, target, **kw)


def _drive(w: World, tmp_path: Path, name: str, repo: Path, *, box: bool, runtime: str) -> tuple[tries.Try, Lines, CoreLink]:
    w.ports.fixture_repo = repo
    st = w.host.settings()
    job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What is on it?"}
    b = w.host.store.create("notes", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": name, "full_name": f"example/{name}", "runtime": runtime, "source": "github"}]}}]},
        {**st, **({"box": True} if box else {})}, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    link, hooks = CoreLink(w, b["id"]), Lines()
    settings = {"budgets": {**settings_mod.DEFAULTS["budgets"]},
                "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 120, "poll_s": 2}, "where": "local"}
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Notes"},
                  {"ref": f"github:example/{name}", "name": name, "full_name": f"example/{name}",
                   "url": f"https://github.com/example/{name}", **({"box": True} if box else {})},
                  link=link, settings=settings, hooks=hooks)
    started = time.monotonic()
    tries._drive(t, NoModel(), 3)
    print(f"[d214 live] {name}: {time.monotonic() - started:.0f} s; result={t.result}; ended={t.ended!r}", flush=True)
    for line in hooks.now_lines:
        print(f"[d214 live]   job line: {line}", flush=True)
    return t, hooks, link


def _ran(link: CoreLink) -> list[dict]:
    return link.rec.broker.record()["commands"] if link.rec and link.rec.broker else []


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_flask_app_boxed_passes_with_no_model(world, tmp_path, proxy):
    t, hooks, link = _drive(world, tmp_path, "d214-flask", _flask_repo(tmp_path), box=True, runtime="python")
    assert t.result and t.result["url"] == f"http://127.0.0.1:{t.port}/", t.ended
    assert link.rec.box is not None and t.steps == 0
    env = (link.rec.folder / ".env").read_text(encoding="utf-8")
    assert "GREETING=hello" in env and "SECRET_KEY=\n" not in env
    print("[d214 live] recorded:", json.dumps(_ran(link)), "proxy asked:", sorted(set(proxy.asked)), flush=True)
    assert set(proxy.asked) <= ALLOWED and "files.pythonhosted.org" in proxy.asked
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_an_express_app_boxed_passes_with_no_model(world, tmp_path, proxy):
    t, hooks, link = _drive(world, tmp_path, "d214-express", _express_repo(tmp_path), box=True, runtime="node")
    assert t.result and link.rec.box is not None and t.steps == 0, t.ended
    print("[d214 live] recorded:", json.dumps(_ran(link)), "proxy asked:", sorted(set(proxy.asked)), flush=True)
    assert "registry.npmjs.org" in proxy.asked
    t.close()


def _project_volumes(project: str) -> list[str]:
    """The volumes the project's containers mount (an anonymous one has no project label, so it is read from them)."""
    ids = subprocess.run(["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}"],
                         capture_output=True, text=True, timeout=60).stdout.split()
    if not ids:
        return []
    got = subprocess.run(["docker", "inspect", "--format",
                          "{{range .Mounts}}{{if eq .Type \"volume\"}}{{.Name}} {{end}}{{end}}", *ids],
                         capture_output=True, text=True, timeout=60).stdout.split()
    return sorted(set(got))


def _volume_exists(name: str) -> bool:
    return subprocess.run(["docker", "volume", "inspect", name], capture_output=True, timeout=60).returncode == 0


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_compose_app_with_a_database_passes_with_no_model(world, tmp_path):
    t, hooks, link = _drive(world, tmp_path, "d214-compose", _compose_repo(tmp_path), box=False, runtime="docker")
    assert t.result and t.result["via"] == "docker" and t.compose_project, t.ended
    env = (link.rec.folder / ".env").read_text(encoding="utf-8")
    assert "DB_PASSWORD=changeme" not in env and "WEB_PORT=18733" in env
    project = t.compose_project
    before = _project_volumes(project)
    print("[d214 live] compose volumes while it ran:", before, flush=True)
    assert before                                                   # Postgres made its anonymous data volume
    t.close()
    left = [v for v in before if _volume_exists(v)]
    print("[d214 live] of those, still there after the try ended:", left, flush=True)
    assert left == []                                               # D217: its containers took their anonymous volumes


BUILD_PROBE = ("import socket,sys; ip=socket.gethostbyname('host.docker.internal'); print('HOSTIP', ip); "
               "sys.exit(0 if ip == '127.0.0.1' else 3)")


def test_a_build_behind_the_wall_sees_the_host_names_as_its_own_loopback(tmp_path):
    """Item 1's reduction, live: with the wall's override a build's host.docker.internal is 127.0.0.1 (its own loopback);
    the same build without the override resolves it to this computer. Its gateway address is still reachable: open."""
    from puffpai_core.zone3 import docker_wall
    project = "d214-buildhosts"
    folder = tmp_path / "b"
    folder.mkdir()
    (folder / "Dockerfile").write_text(f"FROM {try_box.PYTHON_IMAGE}\nRUN python -c \"{BUILD_PROBE}\"\n", encoding="utf-8")
    (folder / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    model = {"services": {"web": {"build": "."}}}
    (folder / "wall.yml").write_text(docker_wall.render("d214-buildhosts", model, "http://u:p@127.0.0.1:9", bot="d214test",
                                                        trying=True), encoding="utf-8")

    def build(*files):
        args = ["docker", "compose", "-p", project, *[w for f in files for w in ("-f", f)], "build", "--no-cache",
                "--progress", "plain"]
        return subprocess.run(args, cwd=str(folder), capture_output=True, text=True, timeout=600)
    try:
        walled = build("compose.yaml", "wall.yml")
        open_ = build("compose.yaml")
        ip_walled = [ln for ln in (walled.stdout + walled.stderr).splitlines() if "HOSTIP" in ln and "print" not in ln]
        ip_open = [ln for ln in (open_.stdout + open_.stderr).splitlines() if "HOSTIP" in ln and "print" not in ln]
        print("[d214 live] build behind the wall:", walled.returncode, ip_walled[-1:], flush=True)
        print("[d214 live] the same build with no wall file:", open_.returncode, ip_open[-1:], flush=True)
        assert walled.returncode == 0 and any("127.0.0.1" in ln for ln in ip_walled)
        assert open_.returncode != 0 and not any(ln.endswith(" 127.0.0.1") for ln in ip_open)
    finally:
        subprocess.run(["docker", "compose", "-p", project, "-f", "compose.yaml", "down", "-v", "--rmi", "all"],
                       cwd=str(folder), capture_output=True, timeout=120)
        imgs = subprocess.run(["docker", "images", "--filter", f"reference={project}*", "--format", "{{.ID}}"],
                              capture_output=True, text=True, timeout=60).stdout.split()
        for i in imgs:
            subprocess.run(["docker", "image", "rm", "-f", i], capture_output=True, timeout=120)


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_flask_app_natively_with_no_docker_passes_with_no_model(world, tmp_path, proxy, monkeypatch):
    monkeypatch.setattr(programs, "missing", lambda names: [n for n in names if n == "docker"] or [])
    t, hooks, link = _drive(world, tmp_path, "d214-native", _flask_repo(tmp_path), box=False, runtime="python")
    assert t.result and link.rec.box is None and t.steps == 0, t.ended
    assert t.result["url"] == f"http://127.0.0.1:{t.port}/"
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_the_native_recipe_try_installs_through_the_pinned_replay_and_starts_again(world, core, drawbridge, tmp_path,
                                                                                    proxy, monkeypatch):
    """(d), then the install: the real Trials.add hands the try to the real Package Manager, her Yes is given, Steward
    replays its setup from the try's own lock (D196, --require-hashes) and starts it from its puffpai.json. As in D196's
    own tests, the internet for the replay is a folder of the same wheels (fetched through the stand-in proxy first)."""
    from conftest import yes
    from puffpai_core.packages import pins
    from puffpai_core.steward.steward import base_python
    from puffpai_core.zone3.toolsmith import adopt
    monkeypatch.setattr(programs, "missing", lambda names: [n for n in names if n == "docker"] or [])
    wheels = tmp_path / "wheels"
    url = f"http://127.0.0.1:{proxy.port}"
    got = subprocess.run([base_python(), "-I", "-m", "pip", "download", "flask==3.1.3", "--only-binary", ":all:", "-d",
                          str(wheels), "--disable-pip-version-check", "--proxy", url], capture_output=True, text=True,
                         timeout=600)
    assert got.returncode == 0, got.stderr[-800:]
    staged: dict = {}

    def packages_add(folder, plan=None, adopted=None, **kw):       # D212: the build id rides along
        staged.update(core.packages.add(str(folder), adopted=adopted))
        return staged
    world.ports.packages_add = packages_add
    world.ports.packages_wait = lambda cid, timeout_s=0.0: core.packages.wait(cid, timeout_s=timeout_s)
    t, hooks, link = _drive(world, tmp_path, "d214-install", _flask_repo(tmp_path), box=False, runtime="python")
    assert t.result, t.ended
    manifest = adopt.manifest_for(t)
    print("[d214 live] manifest run block:", json.dumps(manifest["run"]), flush=True)
    rec = link.rec
    added = world.host.trials.add(rec, "local", manifest)
    print("[d214 live] add:", {k: added.get(k) for k in ("ok", "waiting", "said")}, flush=True)
    assert staged.get("consent_id"), added
    print("[d214 live] card pins:", staged["card"].get("pins"), flush=True)
    assert staged["card"]["pins"]["pip"] and staged["card"]["pins"]["commit"] is not None
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))
    result = yes(core, staged, timeout_s=600)
    print("[d214 live] install:", result, flush=True)
    assert result["status"] == "installed", result
    final = Path(str(world.host.state)) / "packages" / "d214-install"
    record = pins.read(final, "adopted:https://github.com/example/d214-install")
    assert record and record["pip"]["packages"], record
    row = core.registry.get("d214-install") or {}
    port = row.get("port")
    print("[d214 live] after install: status", row.get("status"), "port", port, flush=True)
    page = {}
    end = time.monotonic() + 120
    while time.monotonic() < end and port:
        page = CoreLink.read_page(None, f"http://127.0.0.1:{port}/")
        if page.get("ok"):
            break
        time.sleep(2)
    print("[d214 live] its page after the start again:", page.get("title"), page.get("text", "")[:60], flush=True)
    assert page.get("ok") and "Sow carrots" in page.get("text", "")
    assert core.packages.remove("d214-install", keep_data="delete")["removed"]


PUBLIC = [("heroku/node-js-getting-started", "node", "d214-pub-node"),
          ("heroku/python-getting-started", "python", "d214-pub-python")]


@pytest.mark.skipif(not __import__("os").environ.get("PUFFPAI_D214_PUBLIC"), reason="set PUFFPAI_D214_PUBLIC=1 to clone "
                    "real public projects from GitHub")
@pytest.mark.tries_on                          # D231: this test opens a try of a found app
@pytest.mark.parametrize("full,runtime,name", PUBLIC)
def test_a_real_public_project_through_the_recipe(world, tmp_path, proxy, full, runtime, name):
    """Opt-in: a real public project, downloaded by the Core's own clone (``broker.fetch_repo``, github.com only),
    boxed, with no model. Reported as it comes out, pass or fail."""
    from puffpai_core.zone3.toolsmith_host import broker as broker_mod
    world.ports.fetch_repo = lambda url, dest: broker_mod.fetch_repo(f"https://github.com/{full}", Path(dest))
    w = world
    st = w.host.settings()
    job = {"name": "Try", "does": "a page", "sample_ask": "What is on it?"}
    b = w.host.store.create("pub", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": name, "full_name": full, "runtime": runtime, "source": "github"}]}}]}, {**st, "box": True}, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    link, hooks = CoreLink(w, b["id"]), Lines()
    settings = {"budgets": {**settings_mod.DEFAULTS["budgets"]},
                "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 180, "poll_s": 2}, "where": "local"}

    class Report:
        company, model = "c", "m"
        sent: list = []
        def used(self, local): return "local"

        def turn(self, system, messages, local_only, job=""):
            Report.sent.append(messages)
            return {"content": [{"type": "tool_use", "id": "g", "name": "give_up", "input": {"reason": "stub"}}],
                    "stop": "tool_use"}
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Try"},
                  {"ref": f"github:{full}", "name": name, "full_name": full, "url": f"https://github.com/{full}",
                   "box": True}, link=link, settings=settings, hooks=hooks)
    tries._drive(t, Report(), 3)
    for line in hooks.now_lines:
        print(f"[d214 public] {name}: {line}", flush=True)
    if Report.sent:
        text = str(Report.sent[0][-1]["content"][-1].get("text", ""))[-2500:]
        print(f"[d214 public] {name}: handed to the model:\n" + text.encode("ascii", "replace").decode("ascii"),
              flush=True)
    print(f"[d214 public] {name}: result={t.result} ended={t.ended!r}", flush=True)
    t.close()


# -- round two (11-13): what Docker would pull in from another file is never run by the recipe --------------------------------

import threading as _threading


def _listener():
    """A listener on this computer that records whatever reaches it (a build's or a container's probe)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    got: list = []

    def accept():
        srv.settimeout(300)
        try:
            while True:
                c, _a = srv.accept()
                got.append(c.recv(200))
                c.close()
        except OSError:
            return
    _threading.Thread(target=accept, daemon=True).start()
    return srv, srv.getsockname()[1], got


def _probe_build(folder: Path, lport: int, tag: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    probe = ("import socket\nfor h in ('host.docker.internal', 'gateway.docker.internal', 'vfi.internal', "
             "'192.168.65.254'):\n    try:\n        s = socket.create_connection((h, " + str(lport) + "), 4)\n"
             "        s.sendall(('" + tag + " via ' + h).encode()); s.close(); print('REACHED', h)\n"
             "    except Exception as e:\n        print('NOT', h, type(e).__name__)\n")
    (folder / "probe.py").write_text(probe, encoding="utf-8")
    (folder / "Dockerfile").write_text(f"FROM {try_box.PYTHON_IMAGE}\nCOPY probe.py /probe.py\nRUN python /probe.py\n",
                                       encoding="utf-8")


_WEB = ("  web:\n    image: {py}\n    command: [\"python\", \"-m\", \"http.server\", \"8000\", \"--directory\", \"/site\"]\n"
        "    volumes:\n      - ./site:/site:ro\n    ports:\n      - \"{p}:8000\"\n")


class _Asked(NoModel):
    asked = 0

    def turn(self, system, messages, local_only, job=""):
        _Asked.asked += 1
        return {"content": [{"type": "tool_use", "id": "g", "name": "give_up", "input": {"reason": "stub"}}],
                "stop": "tool_use"}


R2 = ["include-build", "extends-build", "include-unlisted-image"]


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
@pytest.mark.parametrize("case", R2)
def test_a_build_or_image_from_another_file_goes_to_the_model_and_nothing_runs(world, tmp_path, case):
    srv, lport, got = _listener()
    name = f"d214-r2-{R2.index(case)}"
    repo = tmp_path / name
    (repo / "site").mkdir(parents=True)
    (repo / "site" / "index.html").write_text("<title>x</title><h1>Words for a page proof here</h1>", encoding="utf-8")
    web = _WEB.format(py=try_box.PYTHON_IMAGE, p=18950 + R2.index(case))
    if case == "include-build":
        (repo / "compose.yaml").write_text("include:\n  - other.yml\nservices:\n" + web, encoding="utf-8")
        (repo / "other.yml").write_text("services:\n  hidden:\n    build: ./b\n", encoding="utf-8")
        _probe_build(repo / "b", lport, name)
    elif case == "extends-build":
        (repo / "compose.yaml").write_text("services:\n" + web + f"  side:\n    image: {try_box.PYTHON_IMAGE}\n"
                                           "    extends:\n      file: other.yml\n      service: hidden\n", encoding="utf-8")
        (repo / "other.yml").write_text("services:\n  hidden:\n    build: ./b\n", encoding="utf-8")
        _probe_build(repo / "b", lport, name)
    else:
        (repo / "compose.yaml").write_text("include:\n  - other.yml\nservices:\n" + web, encoding="utf-8")
        (repo / "other.yml").write_text("services:\n  hidden:\n    image: quay.invalid.example/d214/x:1\n", encoding="utf-8")
    world.ports.fixture_repo = repo
    _Asked.asked = 0
    st = world.host.settings()
    job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What?"}
    b = world.host.store.create("notes", [job], st)
    world.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": name, "full_name": f"example/{name}", "runtime": "docker", "source": "github"}]}}]}, st, "")
    world.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = world.host.store.read(b["id"])
    link, hooks = CoreLink(world, b["id"]), Lines()
    settings = {"budgets": {**settings_mod.DEFAULTS["budgets"]},
                "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 20, "poll_s": 2}, "where": "local"}
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Notes"},
                  {"ref": f"github:example/{name}", "name": name, "full_name": f"example/{name}",
                   "url": f"https://github.com/example/{name}"}, link=link, settings=settings, hooks=hooks)
    tries._drive(t, _Asked(), 3)
    time.sleep(3)
    ran = _ran(link)
    shown = [x for x in hooks.now_lines if "usual install" in x and "downloading" not in x]
    print(f"[d214 r2] {case}: model asked {_Asked.asked}; recorded {json.dumps(ran)}; listener {got}; "
          f"recipe job lines {shown}", flush=True)
    assert _Asked.asked >= 1                                                    # the model's path, as on base
    assert shown == []                                                          # the recipe ran no step of its own
    assert not any("docker" in str(c.get("program")) or "compose" in c.get("args", []) for c in ran)
    assert got == []                                                            # nothing reached this computer
    t.close()
    srv.close()


def test_a_build_behind_the_wall_cannot_name_this_computer_for_itself(tmp_path):
    """Round two: a project's own build extra_hosts (host.docker.internal and another name on host-gateway) through the
    real wall's file: the build still works, and neither name reaches this computer. The gateway's own address is still
    reachable from a build: said, an open item (builds are the model's only, never the recipe's)."""
    from puffpai_core.zone3 import docker_wall
    srv, lport, got = _listener()
    project = "d214-buildhosts"
    folder = tmp_path / "own"
    _probe_build(folder, lport, "own-hosts")
    (folder / "compose.yaml").write_text("services:\n  web:\n    build:\n      context: .\n      extra_hosts:\n"
                                         "        - host.docker.internal:host-gateway\n"
                                         "        - vfi.internal:host-gateway\n", encoding="utf-8")
    model = docker_wall.load_model(folder / "compose.yaml")
    (folder / "wall.yml").write_text(docker_wall.render(project, model, "http://u:p@127.0.0.1:9", bot="d214test",
                                                        trying=True), encoding="utf-8")
    try:
        r = subprocess.run(["docker", "compose", "-p", project, "-f", "compose.yaml", "-f", "wall.yml", "build",
                            "--no-cache", "--progress", "plain"], cwd=str(folder), capture_output=True, text=True,
                           timeout=600)
        time.sleep(2)
        lines = [ln for ln in (r.stdout + r.stderr).splitlines() if ("REACHED" in ln or "NOT " in ln) and "print" not in ln]
        print("[d214 r2] build with its own extra_hosts:", r.returncode, lines, "listener:", got, flush=True)
        assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
        names = [g for g in got if b"via host.docker.internal" in g or b"via gateway.docker.internal" in g
                 or b"via vfi.internal" in g]
        assert names == []
    finally:
        srv.close()
        subprocess.run(["docker", "compose", "-p", project, "-f", "compose.yaml", "down", "-v", "--rmi", "all"],
                       cwd=str(folder), capture_output=True, timeout=120)
        for i in subprocess.run(["docker", "images", "--filter", f"reference={project}*", "--format", "{{.ID}}"],
                                capture_output=True, text=True, timeout=60).stdout.split():
            subprocess.run(["docker", "image", "rm", "-f", i], capture_output=True, timeout=120)
