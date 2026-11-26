"""D206 LIVE: the address a try's app listens on, on real Docker (skipped when Docker is not running).

Toolsmith's own ``Try`` (its download reply, its Facts, its tools) talks straight to the Core's real ``Trials``; the try
box (D193) runs on real Docker with its pinned images (already on this computer: nothing is downloaded, the test skips
if they are not). No model: each step is the one a model following the Facts would send.

(a) a tiny Flask app in a boxed try, started with the start line its Facts give (``--host 0.0.0.0``): its page answers
    on 127.0.0.1:<port> through the page gate, ``done`` passes, and the port is NOT reachable on this computer's LAN
    address;
(b) a static folder in a boxed try, served with ``python -m http.server <port> --bind 0.0.0.0``: the same; and
    ``--bind 127.0.0.1`` there is refused with the line that names 0.0.0.0;
(c) the same Flask app in a native try: on 127.0.0.1 it works and is not on the LAN; started on 0.0.0.0 the Core stops
    it; ``http.server --bind 0.0.0.0`` is refused.

Flask comes from this test's own Python (copied into the try's .venv: the box has no way to the internet in a test).
Everything Docker made is named ``ppbox-d206-*`` and labelled with this test bot's name; all of it is removed."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from puffpai_core.zone3.toolsmith import runbook, tries
from puffpai_core.zone3.toolsmith_host import allowlist, settings as settings_mod, try_box
from toolsmith_fakes import World

URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"
PREFIX = "ppbox-d206"
FLASK_PARTS = ("flask", "werkzeug", "jinja2", "markupsafe", "itsdangerous", "click", "blinker")


def _docker_ready() -> bool:
    if try_box.engine():
        return False
    for image in (try_box.PYTHON_IMAGE, try_box.GATE_IMAGE):
        r = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", image], capture_output=True, timeout=30)
        if r.returncode != 0:
            return False
    return True


pytestmark = [pytest.mark.docker,
              pytest.mark.skipif(sys.platform != "win32" or not shutil.which("docker") or not _docker_ready(),
                                 reason="Docker (Linux containers) with the try box's pinned images is not here")]

APP = """import os
from flask import Flask
app = Flask(__name__)


@app.get("/")
def home():
    return "<title>Seed notes</title><h1>Seed notes</h1><p>Sow carrots in March. Water the beans daily.</p>"
"""
README = "# Seed notes\n\nA small notes page.\n\n## Run\n\n    pip install -r requirements.txt\n    flask --app app run\n"


def _repo(root: Path, kind: str) -> Path:
    repo = root / f"repo-{kind}"
    repo.mkdir(parents=True)
    if kind == "static":
        (repo / "site").mkdir()
        (repo / "site" / "index.html").write_text("<title>Seed list</title><h1>Seed list</h1><p>Carrots, beans and "
                                                  "peas for the spring beds.</p>", encoding="utf-8")
        (repo / "README.md").write_text("# Seed list\n\nOpen site/index.html.\n", encoding="utf-8")
    else:
        (repo / "app.py").write_text(APP, encoding="utf-8")
        (repo / "requirements.txt").write_text("flask\n", encoding="utf-8")
        (repo / "README.md").write_text(README, encoding="utf-8")
    return repo


def _get(url: str, timeout: float = 5) -> tuple[int, str]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, OSError):
        return 0, ""


def _lan_address() -> str:
    """This computer's LAN address (a UDP connect sends nothing); "" when it has none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        except OSError:
            return ""
    return "" if ip.startswith("127.") or ip == "0.0.0.0" else ip


def _reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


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
    def try_log(self, try_id): return self.trials.log(self.rec)

    def try_end(self, try_id, remove=True):
        return self.trials.end(self.rec, remove=remove)

    def read_page(self, url):
        code, body = _get(url)
        if code != 200:
            return {"ok": False, "said": f"It answered {code or 'nothing'}."}
        import re
        title = re.search(r"<title>(.*?)</title>", body, re.S)
        return {"ok": True, "title": title.group(1) if title else "", "text": re.sub(r"<[^>]+>", " ", body)}


def _sweep() -> list[str]:
    """Everything of this test in Docker (by its name prefix), removed; returns what was left before removal."""
    left = []
    for kind, ls, rm in (("container", ["ps", "-a", "--format", "{{.Names}}"], ["rm", "-f"]),
                         ("network", ["network", "ls", "--format", "{{.Name}}"], ["network", "rm"]),
                         ("volume", ["volume", "ls", "--format", "{{.Name}}"], ["volume", "rm", "-f"])):
        names = subprocess.run(["docker", *ls], capture_output=True, text=True, timeout=60).stdout.split()
        for n in [n for n in names if n.startswith(PREFIX)]:
            left.append(f"{kind}:{n}")
            subprocess.run(["docker", *rm, n], capture_output=True, timeout=120)
    return left


@pytest.fixture
def world(tmp_path, state):
    _sweep()
    w = World(tmp_path, state)
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": URL}
    w.ports.box_engine = try_box.engine
    w.ports.box_runner = try_box._run
    yield w
    for rec in list(w.host.trials._tries.values()):
        if not rec.ended:
            w.host.trials.end(rec)
    w.host.stop(timeout=10)
    assert _sweep() == []                                    # the try's own close removed everything


def _try(w: World, name: str, repo: Path, box: bool) -> tuple[tries.Try, CoreLink]:
    w.ports.fixture_repo = repo
    st = w.host.settings()
    job = {"name": "Seeds", "does": "keeps seed notes", "sample_ask": "When do I sow carrots?"}
    b = w.host.store.create("seeds", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": name, "full_name": f"example/{name}", "runtime": "python", "source": "github"}]}}]},
        {**st, **({"box": True} if box else {})}, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    link = CoreLink(w, b["id"])
    cand = {"ref": f"github:example/{name}", "name": name, "url": f"https://github.com/example/{name}"}
    settings = {"budgets": settings_mod.DEFAULTS["budgets"],
                "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 60, "poll_s": 1}, "where": "local"}
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Seeds"}, cand, link=link, settings=settings, hooks=tries.Hooks())
    return t, link


def _with_flask(folder: Path) -> None:
    """Flask from this test's own Python into the try's .venv (pure Python files: they run in the box's Linux Python)."""
    src = Path(next(p for p in sys.path if p.endswith("site-packages") and Path(p, "flask").is_dir()))
    site = allowlist.site_packages(folder)[0]
    for entry in src.iterdir():
        if entry.name.split("-")[0].lower() in FLASK_PARTS and entry.is_dir():
            shutil.copytree(entry, site / entry.name, dirs_exist_ok=True)


def _start_line(facts: str) -> list[str]:
    line = next(x for x in facts.splitlines() if x.startswith("- Start (start_server): "))
    return line.split(": ", 1)[1].split()


def _wait(url: str, s: float = 60) -> tuple[int, str]:
    end = time.monotonic() + s
    while True:
        got = _get(url)
        if got[0] == 200 or time.monotonic() > end:
            return got
        time.sleep(1)


def _print(*words) -> None:
    print("[d206 live]", *words, flush=True)


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_flask_app_in_a_boxed_try_listens_on_0000_and_reaches_only_this_computer(world, tmp_path):
    t, link = _try(world, "d206-flask", _repo(tmp_path, "flask"), box=True)
    assert t.boxed is True                                                    # the Core said so at open
    said = t.call("download", {})["said"]
    rec = link.rec
    assert rec.box is not None and rec.box.prefix.startswith(PREFIX)
    start = _start_line(said)
    _print("Facts start line:", " ".join(start))
    assert start == ["python", "-m", "flask", "--app", "app", "run", "--host", "0.0.0.0", "--port", str(t.port)]
    assert t.call("run", {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]})["ok"]
    _with_flask(rec.folder)
    got = t.call("start_server", {"program": start[0], "args": start[1:]})
    _print("start_server:", got)
    assert got["ok"], got
    url = f"http://127.0.0.1:{t.port}/"
    code, body = _wait(url)
    _print("GET", url, "->", code, body[:60])
    assert code == 200 and "Sow carrots" in body
    listens = link.trials.listens(rec)
    _print("listens:", listens)
    assert listens["own"] == [["127.0.0.1", t.port]] and listens["exposed"] == []
    done = t.call("done", {"url": url})
    _print("done:", done)
    assert done["ok"] and t.result and t.result["url"] == url
    lan = _lan_address()
    _print("LAN address:", lan or "(none)", "reachable:", bool(lan) and _reachable(lan, t.port))
    assert lan, "this computer has no LAN address to check"
    assert not _reachable(lan, t.port)                                        # SAFETY: not from the home network
    ps = subprocess.run(["docker", "ps", "--filter", f"name={rec.box.page}", "--format", "{{.Ports}}"],
                        capture_output=True, text=True, timeout=30).stdout.strip()
    _print("page gate publishes:", ps)
    assert ps.startswith(f"127.0.0.1:{t.port}->") and "0.0.0.0" not in ps
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_static_folder_in_a_boxed_try_is_served_on_0000_and_127_is_refused_there(world, tmp_path):
    t, link = _try(world, "d206-static", _repo(tmp_path, "static"), box=True)
    t.call("download", {})
    assert t.call("run", {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]})["ok"]
    wrong = t.call("start_server", {"program": "python", "args": ["-I", "-m", "http.server", str(t.port), "--bind",
                                                                  "127.0.0.1", "--directory", "site"]})
    _print("bind 127.0.0.1 in the box:", wrong)
    assert not wrong["ok"] and f"--bind 0.0.0.0" in wrong["said"]
    got = t.call("start_server", {"program": "python", "args": ["-I", "-m", "http.server", str(t.port), "--bind",
                                                                "0.0.0.0", "--directory", "site"]})
    _print("bind 0.0.0.0 in the box:", got)
    assert got["ok"], got
    url = f"http://127.0.0.1:{t.port}/"
    code, body = _wait(url)
    _print("GET", url, "->", code, body[:60])
    assert code == 200 and "Carrots, beans" in body
    assert t.call("done", {"url": url})["ok"]
    lan = _lan_address()
    assert lan and not _reachable(lan, t.port)
    _print("LAN", lan, "port", t.port, "reachable:", _reachable(lan, t.port))
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_the_same_flask_app_in_a_native_try_stays_on_127_and_0000_is_stopped(world, tmp_path):
    t, link = _try(world, "d206-native", _repo(tmp_path, "native"), box=False)
    assert t.boxed is False
    said = t.call("download", {})["said"]
    rec = link.rec
    assert rec.box is None
    start = _start_line(said)
    _print("Facts start line:", " ".join(start))
    assert start[-4:] == ["--host", "127.0.0.1", "--port", str(t.port)] and "0.0.0.0" not in said
    assert t.call("run", {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]})["ok"]
    _with_flask(rec.folder)
    refused = t.call("start_server", {"program": "python", "args": ["-I", "-m", "http.server", str(t.port), "--bind",
                                                                    "0.0.0.0"]})
    _print("http.server bind 0.0.0.0 natively:", refused)
    assert not refused["ok"] and "--bind 127.0.0.1" in refused["said"]
    assert t.call("start_server", {"program": start[0], "args": start[1:]})["ok"]
    url = f"http://127.0.0.1:{t.port}/"
    code, body = _wait(url)
    _print("GET", url, "->", code, body[:60])
    assert code == 200 and "Sow carrots" in body
    lan = _lan_address()
    assert lan and not _reachable(lan, t.port)
    assert t.call("done", {"url": url})["ok"]
    t.result = None
    assert t.call("stop_server", {})["ok"]
    wide = [*start[:-4], "--host", "0.0.0.0", "--port", str(t.port)]
    assert t.call("start_server", {"program": wide[0], "args": wide[1:]})["ok"]       # it starts; the Core then sees it
    end = time.monotonic() + 30
    listens = {}
    while time.monotonic() < end:
        listens = link.trials.listens(rec)
        if listens.get("exposed"):
            break
        time.sleep(1)
    _print("native 0.0.0.0 listens:", listens)
    assert listens["exposed"] == [["0.0.0.0", t.port]] and "stopped that server" in listens["said"]
    assert rec.broker.alive() == []
    time.sleep(1)
    assert _get(url)[0] == 0 and not _reachable(lan, t.port)
    t.close()
