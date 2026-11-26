"""D214 (lane t11-d206): BuildBot's usual install runs before any model is asked, through the try's own tool calls.

With fakes: the Core's answers come from a recording link (or the real Trials with a recording Docker), and a model stub
fails the test if a passing recipe ever calls it. The real runs are in ``test_d214_recipe_live.py`` (skipped without
Docker)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.packages import pins
from puffpai_core.zone3.toolsmith import adopt, find, programs, recipe, runbook, tries
from puffpai_core.zone3.toolsmith_host import broker as broker_mod, settings as settings_mod
from toolsmith_fakes import World

PORT = 18999
PAGE = {"ok": True, "title": "Seed notes", "text": "Seed notes: sow carrots in March and water the beans daily."}


class Link:
    """The Core, for one try: each tool call is recorded as the Core gets it; answers are set per program word."""

    def __init__(self, folder: Path, box: bool = False, fail: dict | None = None, refuse: dict | None = None,
                 page: dict | None = None) -> None:
        self.folder, self.box = folder, box
        self.fail, self.refuse = fail or {}, refuse or {}
        self.page = page or PAGE
        self.calls: list[tuple] = []
        self.started = 0

    def try_open(self, job, ref): return {"try_id": "t1", "port": PORT, "box": self.box}
    def try_download(self, try_id): return {"ok": True}
    def try_check(self, try_id): return {"ok": True, "folder": str(self.folder), "pkg_id": "notes", "port": PORT,
                                         "box": self.box}

    def _key(self, req):
        return " ".join([req.get("program", ""), *req.get("args", [])])

    def try_run(self, try_id, req):
        line = self._key(req)
        self.calls.append(("run", line))
        for word, said in self.refuse.items():
            if word in line:
                return {"ok": False, "said": said, "refused": True,
                        "not_run": {"program": req["program"], "args": req["args"], "kind": "denied", "why": said}}
        for word, out in self.fail.items():
            if word in line:
                return {"ok": False, "exit": 1, "said": "It ended with exit code 1.", "output": out}
        got = {"ok": True, "exit": 0, "said": "Done.", "output": ""}
        if req["args"][:2] == ["-m", "venv"]:
            got["venv"] = True
        if req["program"] == "docker":
            got["compose"] = {"project": "puffpai-notes", "files": ["compose.yaml", ".buildbot/compose.puffpai.yml"]}
        return got

    def try_start(self, try_id, req):
        self.calls.append(("start", self._key(req)))
        self.started += 1
        return {"ok": True, "pid": 7, "said": "Started (process 7)."}

    def try_fs(self, try_id, op, **fields):
        self.calls.append((op, json.dumps(fields, sort_keys=True)))
        if op == "copy":
            shutil.copyfile(self.folder / fields["from"], self.folder / fields["to"])
        return {"ok": True, "said": "Done."}

    def try_write(self, try_id, rel, text):
        self.calls.append(("write", rel))
        (self.folder / rel).write_text(text, encoding="utf-8")
        return {"ok": True, "said": "Written."}

    def try_log(self, try_id):
        return {"alive": self.started, "log": "", "listens": {"own": [["127.0.0.1", PORT]], "published": [PORT]}}

    def read_page(self, url): return dict(self.page)
    def try_end(self, try_id, remove=True):
        self.calls.append(("end", ""))
        return {"ok": True}


class NoModel:
    """A model that must never be asked."""
    company, model = "c", "m"

    def used(self, local): return "c:m"

    def turn(self, *a, **k):
        raise AssertionError("the model was asked while the recipe should have finished the try")


class Model:
    """Records what it is sent, then gives up."""
    company, model = "c", "m"

    def __init__(self): self.sent = []
    def used(self, local): return "local"

    def turn(self, system, messages, local_only, job=""):
        self.sent.append(messages)
        return {"content": [{"type": "tool_use", "id": "g", "name": "give_up", "input": {"reason": "no"}}],
                "stop": "tool_use"}


class Lines(tries.Hooks):
    def __init__(self): self.now_lines, self.said = [], []
    def now(self, line): self.now_lines.append(line)
    def say(self, line): self.said.append(line)


def _settings(recipe_on: int = 1, where: str = "local") -> dict:
    return {"budgets": {**settings_mod.DEFAULTS["budgets"], "recipe": recipe_on},
            "timing": {**settings_mod.DEFAULTS["timing"], "page_wait_s": 1, "poll_s": 0.01}, "where": where}


def _try(link: Link, settings: dict | None = None, hooks=None) -> tries.Try:
    return tries.Try({"id": "j", "name": "Seeds"}, {"ref": "github:e/notes", "name": "notes", "full_name": "e/notes",
                                                    "url": "https://github.com/e/notes", "box": link.box},
                     link=link, settings=settings or _settings(), hooks=hooks or Lines())


def _flask(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "requirements.txt").write_text("flask\n", encoding="utf-8")
    (folder / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")
    (folder / "README.md").write_text("# Notes\n\n    flask --app app run\n", encoding="utf-8")
    (folder / ".env.example").write_text("SECRET_KEY=\nDEBUG=0\n", encoding="utf-8")
    return folder


def _express(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps({"name": "x", "scripts": {"start": "node server.js"},
                                                     "dependencies": {"express": "^4"}}), encoding="utf-8")
    (folder / "package-lock.json").write_text("{}", encoding="utf-8")
    (folder / "server.js").write_text("// server\n", encoding="utf-8")
    (folder / "index.html").write_text("<h1>x</h1>", encoding="utf-8")
    return folder


@pytest.fixture
def docker_here(monkeypatch):
    monkeypatch.setattr(programs, "missing", lambda names: [])


@pytest.fixture
def no_docker(monkeypatch):
    monkeypatch.setattr(programs, "missing", lambda names: list(names))


# -- a passing recipe: no model call, the same proof, the job line -------------------------------------------------------

def test_a_python_app_passes_with_no_model_and_every_step_went_through_the_try(tmp_path, no_docker):
    link, hooks = Link(_flask(tmp_path / "a")), Lines()
    t = _try(link, hooks=hooks)
    tries._drive(t, NoModel(), 3)
    assert t.result and t.result["url"] == f"http://127.0.0.1:{PORT}/"
    assert [c for c in link.calls if c[0] in ("run", "start")] == [
        ("run", "python -m venv .venv"), ("run", "python -m pip install -r requirements.txt"),
        ("start", f"python -m flask --app app run --host 127.0.0.1 --port {PORT}")]
    assert ("copy", json.dumps({"from": ".env.example", "to": ".env"}, sort_keys=True)) in link.calls
    assert t.steps == 0                                                        # none of the model's 20 steps
    assert t.built_with == "local"                                             # no company model was asked
    assert any(x.endswith("BuildBot is running its usual install: installing what it needs") for x in hooks.now_lines)
    assert not any("asking the model" in x for x in hooks.now_lines)
    env = (link.folder / ".env").read_text(encoding="utf-8")
    key = runbook.env_values(env)["SECRET_KEY"]
    assert len(key) == 40 and key.isalpha() and "DEBUG=0" in env               # its own secret, made here; nothing else


def test_a_boxed_python_try_starts_on_0000_through_the_same_call(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"), box=True)
    t = _try(link)
    tries._drive(t, NoModel(), 3)
    assert ("start", f"python -m flask --app app run --host 0.0.0.0 --port {PORT}") in link.calls and t.result


def test_a_node_app_with_its_lock_is_npm_ci_then_its_start_script(tmp_path, no_docker):
    link = Link(_express(tmp_path / "n"))
    t = _try(link)
    tries._drive(t, NoModel(), 3)
    assert [c for c in link.calls if c[0] in ("run", "start")] == [("run", "npm ci"), ("start", "npm run start")]
    assert t.result


def test_the_recipe_passes_only_with_dones_own_proof(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"), page={"ok": True, "title": "", "text": '{"status": "running fine today"}'})
    model = Model()
    t = _try(link)
    tries._drive(t, model, 3)
    assert t.result is None and model.sent                                     # not passed: the model was asked
    report = model.sent[0][-1]["content"][-1]["text"]
    assert "This step did not work: done" in report


def test_a_cloud_build_whose_recipe_passes_makes_no_model_call(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"))
    t = _try(link, _settings(where="cloud"))
    tries._drive(t, NoModel(), 3)
    assert t.result and t.built_with == "local"


# -- a failing recipe: one compact message, never a new download ----------------------------------------------------------

def test_a_failing_step_hands_the_model_one_message_and_it_goes_on_from_there(tmp_path, no_docker):
    out = "x" * 5000 + "ERROR: No matching distribution found for flask==9.9"
    link = Link(_flask(tmp_path / "a"), fail={"pip install": out})
    model = Model()
    t = _try(link)
    tries._drive(t, model, 3)
    first = model.sent[0]
    assert first[0]["content"][0]["text"] == t.task()
    assert first[1]["content"][0]["name"] == "download"                       # already downloaded: never again
    assert first[2]["content"][0]["type"] == "tool_result" and first[2]["content"][0]["content"].startswith("Facts")
    # The failed step is sent as the call it was, and its output is its tool result: where a model's own step's output
    # goes, never inside BuildBot's own words.
    assert first[3]["content"][0] == {"type": "tool_use", "id": "recipe-failed", "name": "run",
                                      "input": {"program": "python", "args": ["-m", "pip", "install", "-r",
                                                                              "requirements.txt"]}}
    result, words = first[4]["content"]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "recipe-failed" and result["is_error"]
    assert len(result["content"]) <= 2000 and result["content"].endswith("No matching distribution found for flask==9.9")
    report = words["text"]
    assert "a Python web app" in report and "- python -m venv .venv" in report
    assert "This step did not work: python -m pip install -r requirements.txt" in report
    assert "No matching distribution" not in report and "is in that step's result above" in report
    assert "Go on from here" in report and "Do not download it again" in report
    assert sum(1 for c in link.calls if c[0] == "run" and "pip install" in c[1]) == 1
    assert t.steps == 0                                                        # recipe steps spend none (give_up neither)
    assert t.ended


def test_a_refused_recipe_step_is_refused_the_same_way_as_a_models(tmp_path, no_docker):
    said = "BuildBot never runs a shell (bash). Send one program and its arguments."
    link = Link(_flask(tmp_path / "a"), refuse={"pip install": said})
    model = Model()
    t = _try(link)
    tries._drive(t, model, 3)
    report = model.sent[0][-1]["content"][-1]["text"]
    assert said in model.sent[0][-1]["content"][0]["content"] and t.result is None   # the Core's own refusal words


def test_an_outside_key_stops_the_recipe_for_the_owner(tmp_path, no_docker):
    f = _flask(tmp_path / "a")
    (f / ".env.example").write_text("SECRET_KEY=\nOPENAI_API_KEY=your-api-key-here\n", encoding="utf-8")
    model = Model()
    t = _try(Link(f))
    tries._drive(t, model, 3)
    report = model.sent[0][-1]["content"][-1]["text"]
    assert "OPENAI_API_KEY" in report and "ask_owner" in report
    assert "your-api-key-here" in (f / ".env").read_text(encoding="utf-8")   # never a made-up outside key


def test_an_unknown_shape_goes_to_the_model_with_its_download_done(tmp_path, no_docker):
    f = tmp_path / "u"
    f.mkdir()
    (f / "main.go").write_text("package main\n", encoding="utf-8")
    model = Model()
    t = _try(Link(f))
    tries._drive(t, model, 3)
    first = model.sent[0]
    assert len(first) == 3 and first[2]["content"][-1]["type"] == "tool_result"   # no recipe report


def test_the_setting_turns_it_off(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"))
    model = Model()
    t = _try(link, _settings(recipe_on=0))
    tries._drive(t, model, 3)
    assert model.sent[0] == [{"role": "user", "content": [{"type": "text", "text": t.task()}]}]
    assert link.calls == [("end", "")]                                          # the model's give_up: nothing ran


def test_the_shipped_setting_is_on_and_a_number():
    assert settings_mod.DEFAULTS["budgets"]["recipe"] == 1
    assert recipe.enabled({"budgets": {"recipe": 0}}) is False and recipe.enabled({}) is True
    assert settings_mod._merge(settings_mod.DEFAULTS, {"budgets": {"recipe": 0}})["budgets"]["recipe"] == 0


def test_its_time_counts_and_its_steps_do_not(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"))
    clock = SimpleNamespace(t=0.0)
    t = tries.Try({"id": "j", "name": "Seeds"}, {"ref": "github:e/notes", "name": "notes", "url": "u"}, link=link,
                  settings=_settings(), hooks=Lines(), clock=lambda: clock.t)
    real = link.try_run

    def slow(try_id, req):
        clock.t += 13 * 60                                                     # past the try's 12 minutes
        return real(try_id, req)
    link.try_run = slow
    tries._drive(t, NoModel(), 3)
    assert t.ended == "it did not reach a working page within 12 minutes" and t.steps == 0


# -- the recorded steps install through the pinned replay ------------------------------------------------------------------

def test_what_a_recipe_ran_is_the_manifest_and_it_replays_from_the_lock(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"))
    t = _try(link)
    tries._drive(t, NoModel(), 3)
    block = adopt.manifest_for(t)["run"][adopt.run_key()]
    assert block["setup"][:2] == [{"venv": True}, ["{python}", "-m", "pip", "install", "-r", "requirements.txt"]]
    assert block["start"][:3] == ["{python}", "-m", "flask"] and "{port}" in block["start"]
    record = {"schema": pins.SCHEMA, "origin": {"url": "u", "commit": "c" * 40},
              "pip": {"platform": pins.here(), "packages": [{"name": "flask", "version": "3.1.3", "sha256": "a" * 64}]}}
    assert pins.check_steps(block, record, link.folder) == ""
    assert pins.check_steps(block, None, link.folder) != ""                    # no lock: refused, as for any try


# -- Docker shapes ----------------------------------------------------------------------------------------------------------

COMPOSE = """services:
  web:
    image: example/notes:1.0
    ports:
      - "${WEB_PORT:-8080}:80"
  db:
    image: postgres:16
    ports:
      - "5432:5432"
"""


def test_a_compose_app_copies_settings_and_starts_behind_the_wall(tmp_path, docker_here, monkeypatch):
    f = tmp_path / "c"
    f.mkdir()
    (f / "compose.yaml").write_text(COMPOSE, encoding="utf-8")
    (f / ".env.example").write_text("APP_SECRET=changeme\nWEB_PORT=8080\n", encoding="utf-8")
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    link = Link(f)
    link.try_log = lambda try_id: {"alive": 0, "log": "", "listens": {"own": [], "published": [8080]}}
    t = _try(link)
    tries._drive(t, NoModel(), 3)
    assert ("run", "docker compose up -d") in link.calls and t.result["url"] == "http://127.0.0.1:8080/"
    assert t.compose_project == "puffpai-notes" and t.result["via"] == "docker"
    assert runbook.env_values((f / ".env").read_text())["APP_SECRET"] != "changeme"


def test_a_busy_host_port_moves_to_the_cores_port(tmp_path, docker_here, monkeypatch):
    f = tmp_path / "c"
    f.mkdir()
    (f / "compose.yaml").write_text(COMPOSE.replace("${WEB_PORT:-8080}", "8080"), encoding="utf-8")
    monkeypatch.setattr(recipe, "_busy", lambda port: port == 8080)
    t = _try(Link(f))
    plan = recipe.shape_of(SimpleNamespace(folder=f, port=PORT, host="127.0.0.1", readme="", pkg_id="notes"))
    write = next(a for tool, a, _w in plan["steps"] if tool == "write_file")
    assert f'"${{PUFFPAI_PORT:-{PORT}}}:80"' in write["text"] and '"5432:5432"' in write["text"]
    assert plan["page"] == f"http://127.0.0.1:{PORT}/"
    assert t                                                                    # (the try itself is not driven here)


def test_one_image_the_readme_runs_becomes_a_compose_file_and_a_guess_never_does(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    assert recipe.readme_image("Run it:\n\n    docker run -d --name n -p 8080:80 -e X=1 example/notes:1.2\n") == \
        ("example/notes:1.2", 80)
    assert recipe.readme_image("docker run -p 1:2 a/b\ndocker run -p 3:4 c/d\n") is None          # two: not one
    assert recipe.readme_image("pull example/notes and start it") is None                          # no run line
    assert recipe.readme_image("docker run -p 8080:80 $(IMAGE)") is None                           # not a name
    f = tmp_path / "i"
    f.mkdir()
    (f / "README.md").write_text("# Notes\n\n    docker run -p 8080:80 example/notes:1.2\n", encoding="utf-8")
    plan = recipe.shape_of(SimpleNamespace(folder=f, port=PORT, host="127.0.0.1", pkg_id="notes",
                                           readme=(f / "README.md").read_text(),
                                           settings={"budgets": {"recipe_readme_image": 1}}))
    assert plan["kind"] == "image"
    assert "image: example/notes:1.2" in plan["steps"][0][1]["text"]
    assert f"${{PUFFPAI_PORT:-{PORT}}}:80" in plan["steps"][0][1]["text"]


def test_a_dockerfile_project_is_built_by_a_compose_file_and_planned_the_same_way(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    f = tmp_path / "d"
    f.mkdir()
    (f / "Dockerfile").write_text("FROM python:3.12-slim\nEXPOSE 5000\n", encoding="utf-8")
    plan = recipe.shape_of(SimpleNamespace(folder=f, port=PORT, host="127.0.0.1", pkg_id="notes", readme="# x",
                                           settings={"budgets": {"recipe_dockerfile": 1}}))
    assert plan["kind"] == "dockerfile" and "build: ." in plan["steps"][0][1]["text"]
    assert ("run", {"program": "docker", "args": ["compose", "up", "-d", "--build"]}, "starting it in Docker") in plan["steps"]
    finder = find.Finder.__new__(find.Finder)
    finder.readme = lambda where, branch="": "# A tool\n\nBuild the image."
    finder.run_file = lambda where, branch="": "Dockerfile"
    got, _why = finder.look({"full_name": "e/notes", "name": "notes"})
    assert got["steps"] == ["docker compose up -d --build"] and got["runtime"] == "docker"
    assert not any(s.startswith("docker run") or s.startswith("docker build") for s in got["steps"])


def test_without_docker_no_docker_shape_is_chosen(tmp_path, no_docker):
    f = tmp_path / "c"
    f.mkdir()
    (f / "compose.yaml").write_text(COMPOSE, encoding="utf-8")
    assert recipe.shape_of(SimpleNamespace(folder=f, port=PORT, host="127.0.0.1", readme="", pkg_id="n")) == {}


# -- the real Core: a recipe step meets the same checks, and in a boxed try runs in the box ---------------------------------

URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"


class FakeDocker:
    def __init__(self): self.calls = []

    def __call__(self, args, **kw):
        self.calls.append(list(args[1:]))
        if list(args[1:3]) == ["network", "inspect"] and args[-1] == "{{json .IPAM.Config}}":
            # D222: on Linux the box reads its inner network's gateways; as Docker 29 with inhibit_ipv4: none here
            return subprocess.CompletedProcess(args, 0, '[{"Subnet":"10.231.0.0/24"}]', "")
        return subprocess.CompletedProcess(args, 0, "", "")


class CoreLink(Link):
    def __init__(self, w, build_id):
        self.w, self.build_id, self.rec = w, build_id, None

    def try_open(self, job, ref):
        got = self.w.host.trials.open(self.build_id, job, ref)
        self.rec = self.w.host.trials.get(self.build_id, got["try_id"])
        return got

    def try_download(self, try_id): return self.w.host.trials.download(self.rec)
    def try_check(self, try_id): return self.w.host.trials.check(self.rec)
    def try_run(self, try_id, req): return self.w.host.trials.run(self.rec, req)
    def try_start(self, try_id, req): return self.w.host.trials.start(self.rec, req)
    def try_fs(self, try_id, op, **fields): return self.w.host.trials.fs(self.rec, {"op": op, **fields})
    def try_write(self, try_id, rel, text): return self.w.host.trials.write(self.rec, rel, text)
    def try_log(self, try_id): return self.w.host.trials.log(self.rec)
    def try_end(self, try_id, remove=True): return self.w.host.trials.end(self.rec, remove=remove)


@pytest.fixture
def world(tmp_path, state):
    w = World(tmp_path, state)
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": URL}
    yield w
    w.host.stop(timeout=10)


def _core_try(w, tmp_path, box: bool):
    w.ports.fixture_repo = _flask(tmp_path / "repo")
    st = w.host.settings()
    job = {"name": "Seeds", "does": "keeps seed notes", "sample_ask": "When?"}
    b = w.host.store.create("seeds", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": "notes", "full_name": "example/notes", "runtime": "python", "source": "github"}]}}]},
        {**st, **({"box": True} if box else {})}, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    link = CoreLink(w, b["id"])
    t = tries.Try({"id": b["jobs"][0]["id"], "name": "Seeds"}, {"ref": "github:example/notes", "name": "notes",
                                                                "url": "https://github.com/example/notes"},
                  link=link, settings=_settings(), hooks=Lines())
    return t, link


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_recipe_step_meets_the_cores_zone_check_like_a_models(world, tmp_path, no_docker):
    world.ports.zone_refuse = ["requirements.txt"]
    t, link = _core_try(world, tmp_path, box=False)
    model = Model()
    tries._drive(t, model, 3)
    report = model.sent[0][-1]["content"][-1]["text"]
    assert "This step did not work: python -m pip install -r requirements.txt" in report
    assert any(k == "command" and "requirements.txt" in str(x) for k, x in world.ports.zone_calls)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_recipe_in_a_boxed_try_runs_its_programs_in_the_box(world, tmp_path, no_docker, monkeypatch):
    d = FakeDocker()
    world.ports.box_engine = lambda: ""
    world.ports.box_runner = d
    spawned: list = []
    real = broker_mod.spawn

    def spawn(argv, cwd, env, log, **kw):                  # the Core's own venv step really runs; the box's are caught
        if Path(argv[0]).name.lower().startswith("docker"):
            spawned.append(list(argv))
            return None
        return real(argv, cwd, env, log, **kw)
    monkeypatch.setattr(broker_mod, "spawn", spawn)
    t, link = _core_try(world, tmp_path, box=True)
    model = Model()
    tries._drive(t, model, 3)
    assert link.rec.box is not None
    assert spawned and spawned[0][1:3] == ["run", "--rm"] and "requirements.txt" in spawned[0]   # pip, in the box
    assert any("-I -m venv --clear --without-pip /app/.venv" in " ".join(c) for c in d.calls)
    assert "This step did not work: python -m pip install -r requirements.txt" in model.sent[0][-1]["content"][-1]["text"]


def test_a_busy_port_is_seen_with_a_plain_connect_and_no_core_import():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]
    try:
        assert recipe._busy(port) is True
    finally:
        s.close()
    assert recipe._busy(port) is False
    src = Path(recipe.__file__).read_text(encoding="utf-8")
    assert "steward" not in src and "toolsmith_host" not in src                # D192: nothing of the Core's side


def test_a_node_server_with_templates_and_no_index_html_is_still_the_node_shape(tmp_path, no_docker):
    f = tmp_path / "n"
    f.mkdir()
    (f / "package.json").write_text(json.dumps({"name": "x", "scripts": {"start": "node index.js"},
                                                "dependencies": {"express": "^4", "ejs": "^3"}}), encoding="utf-8")
    (f / "package-lock.json").write_text("{}", encoding="utf-8")
    (f / "views").mkdir()
    link = Link(f)
    tries._drive(_try(link), NoModel(), 3)
    assert [c for c in link.calls if c[0] in ("run", "start")] == [("run", "npm ci"), ("start", "npm run start")]


def test_a_page_that_never_comes_hands_the_model_its_server_log(tmp_path, no_docker):
    link = Link(_flask(tmp_path / "a"), page={"ok": False, "said": "It does not answer yet."})
    link.try_log = lambda try_id: {"alive": 1, "log": "KeyError: DATABASE_URL is not set",
                                   "listens": {"own": [["127.0.0.1", PORT]]}}
    model = Model()
    tries._drive(_try(link), model, 3)
    report = model.sent[0][-1]["content"][-1]["text"]
    assert "This step did not work: wait_for_page" in report
    assert "DATABASE_URL is not set" in model.sent[0][-1]["content"][0]["content"]


# -- the lead's decision (11-13): which shapes the recipe may run --------------------------------------------------------

def _shape(folder: Path, readme: str = "", boxed: bool = False, **on) -> dict:
    budgets = {**settings_mod.DEFAULTS["budgets"], **on}
    return recipe.shape_of(SimpleNamespace(folder=folder, port=PORT, host=runbook.listen_host(boxed), readme=readme,
                                           pkg_id="notes", boxed=boxed, settings={"budgets": budgets}))


def _files(folder: Path, files: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for k, v in files.items():
        (folder / k).write_text(v, encoding="utf-8")
    return folder


IMAGES_ONLY = 'services:\n  web:\n    image: nginx:1.27\n    ports:\n      - "18740:80"\n  db:\n    image: postgres:16.14\n'
WITH_BUILD = 'services:\n  web:\n    build: .\n    ports:\n      - "18740:80"\n'
ODD_REGISTRY = 'services:\n  web:\n    image: evil.example.com:5000/x/y\n    ports:\n      - "18740:80"\n'
NO_IMAGE = 'services:\n  web:\n    ports:\n      - "18740:80"\n'


def test_the_docker_shapes_that_run_code_or_pull_a_readme_image_are_off_by_default(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    assert settings_mod.DEFAULTS["budgets"]["recipe_dockerfile"] == 0
    assert settings_mod.DEFAULTS["budgets"]["recipe_compose_build"] == 0
    assert settings_mod.DEFAULTS["budgets"]["recipe_readme_image"] == 0
    df = _files(tmp_path / "df", {"Dockerfile": "FROM python:3.12-slim\nEXPOSE 5000\n"})
    assert _shape(df) == {} and _shape(df, recipe_dockerfile=1)["kind"] == "dockerfile"
    cb = _files(tmp_path / "cb", {"compose.yaml": WITH_BUILD})
    assert _shape(cb) == {} and _shape(cb, recipe_compose_build=1)["kind"] == "compose"
    readme = "    docker run -p 8080:80 example/notes:1.2\n"
    img = _files(tmp_path / "img", {"README.md": readme})
    assert _shape(img, readme) == {} and _shape(img, readme, recipe_readme_image=1)["kind"] == "image"


def test_a_compose_file_runs_only_when_every_service_is_a_known_registrys_image(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    assert _shape(_files(tmp_path / "a", {"compose.yaml": IMAGES_ONLY}))["kind"] == "compose"
    assert _shape(_files(tmp_path / "b", {"compose.yaml": ODD_REGISTRY})) == {}
    assert _shape(_files(tmp_path / "c", {"compose.yaml": NO_IMAGE})) == {}
    assert _shape(_files(tmp_path / "d", {"compose.yaml": IMAGES_ONLY + "  tool:\n    build: ./tool\n"})) == {}
    assert _shape(_files(tmp_path / "e", {"compose.yaml": "services: [\n"})) == {}                # not readable


def test_a_boxed_try_never_gets_a_docker_shape_even_with_every_setting_on(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: False)
    on = {"recipe_dockerfile": 1, "recipe_compose_build": 1, "recipe_readme_image": 1}
    for name, files, readme in (("a", {"compose.yaml": IMAGES_ONLY}, ""), ("b", {"compose.yaml": WITH_BUILD}, ""),
                                ("c", {"Dockerfile": "FROM x\nEXPOSE 80\n"}, ""),
                                ("d", {"README.md": "x"}, "    docker run -p 8080:80 example/notes:1.2\n")):
        assert _shape(_files(tmp_path / name, files), readme, boxed=True, **on) == {}, name
    py = _flask(tmp_path / "py")
    assert _shape(py, (py / "README.md").read_text(), boxed=True)["kind"] == "python"           # Python and Node only


# -- item 4: a busy port is moved only in services.<name>.ports, through the YAML parser ------------------------------------

def test_a_ports_line_inside_a_command_block_is_never_taken_for_a_port(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: port == 18741)
    text = ('services:\n  web:\n    image: nginx:1.27\n    command: |\n      ports:\n      - 18741:80\n      echo hi\n'
            '    ports:\n      - "127.0.0.1:18742:80"\n')
    plan = _shape(_files(tmp_path / "c2", {"compose.yaml": text}))
    assert plan["page"] == "http://127.0.0.1:18742/"
    assert not [s for s in plan["steps"] if s[0] == "write_file"]                # nothing to move: 18742 is free


def test_only_the_ports_entry_is_rewritten_never_an_environment_value(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: port == 18741)
    text = ('services:\n  web:\n    image: nginx:1.27\n    environment:\n      A: "      - 18741:80"\n'
            '    ports:\n      - 18741:80\n')
    plan = _shape(_files(tmp_path / "c3", {"compose.yaml": text}))
    new = next(a for tool, a, _w in plan["steps"] if tool == "write_file")["text"]
    assert 'A: "      - 18741:80"' in new                                        # the value is as it was
    assert f'- "${{PUFFPAI_PORT:-{PORT}}}:80"' in new and plan["page"] == f"http://127.0.0.1:{PORT}/"
    import yaml
    assert yaml.safe_load(new)["services"]["web"]["ports"] == [f"${{PUFFPAI_PORT:-{PORT}}}:80"]


def test_a_long_form_port_is_moved_by_its_published_value(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: port == 18741)
    text = "services:\n  web:\n    image: nginx:1.27\n    ports:\n      - target: 80\n        published: 18741\n"
    plan = _shape(_files(tmp_path / "c4", {"compose.yaml": text}))
    import yaml
    new = next(a for tool, a, _w in plan["steps"] if tool == "write_file")["text"]
    assert yaml.safe_load(new)["services"]["web"]["ports"] == [{"target": 80, "published": f"${{PUFFPAI_PORT:-{PORT}}}"}]


# -- item 1: the tries card says what building an app with Docker really does ------------------------------------------------

def _finder(readme: str, run_name: str, body: str):
    f = find.Finder.__new__(find.Finder)
    f.readme = lambda where, branch="": readme

    def run_file(where, branch=""):
        f.run_body = body.encode()
        return run_name
    f.run_file = run_file
    return f


@pytest.mark.parametrize("run_name,body,built", [
    ("Dockerfile", "FROM python:3.12-slim\n", True),
    ("compose.yaml", "services:\n  web:\n    build: .\n", True),
    ("compose.yaml", "services:\n  web:\n    image: nginx:1.27\n", False),
    ("compose.yaml", "services: [\n", True)])                                   # can't be read: said, never hidden
def test_the_plan_marks_an_app_built_with_docker(run_name, body, built):
    got, _why = _finder("# A tool\n\nNo steps here.", run_name, body).look({"full_name": "e/notes", "name": "notes"})
    assert bool(got["docker_built"]) is built
    cand = find.candidate({"full_name": "e/notes"}, got, "github")
    from puffpai_core.zone3.toolsmith_host import store
    assert bool(store._candidate(cand)["docker_built"]) is built


def test_the_tries_card_says_building_runs_with_the_internet_open_only_for_such_an_app():
    from puffpai_core.zone3.toolsmith_host import store
    base = {"name": "Notes", "plan": {"candidates": []}}

    def card(*cands):
        jobs = [{**base, "plan": {"candidates": [store._candidate({"name": n, "full_name": f"e/{n}", "source": "github",
                                                                  "runtime": "docker",
                                                                  "docker_built": "built" if b else ""})
                                                 for n, b in cands]}}]
        return store.part_cards(jobs, {"where": "local"})["tries"]["lines"]
    line = "Building builder runs its own build steps in Docker with the internet open, outside the Bridge."
    assert line in card(("builder", True), ("plain", False))
    assert not any("build steps in Docker" in x for x in card(("plain", False)))


def test_a_build_gets_the_host_names_pointed_away_from_this_computer():
    """Item 1: a cheap reduction, not a fix: in a build, host.docker.internal and gateway.docker.internal name the build's
    own loopback, never this computer (its gateway address is still reachable: an open item in D214)."""
    import yaml
    from puffpai_core.zone3 import docker_wall
    model = {"services": {"web": {"build": ".", "ports": ["8080:80"]}, "db": {"image": "postgres:16.14"}}}
    text = docker_wall.render("notes", model, "http://u:p@127.0.0.1:8421", bot="b", trying=True)

    class Loader(yaml.SafeLoader):                                             # compose's own !override and !reset
        pass
    Loader.add_multi_constructor("!", lambda loader, suffix, node: (
        loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else
        loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)))
    over = yaml.load(text, Loader=Loader)["services"]
    assert over["web"]["build"]["extra_hosts"] == ["host.docker.internal:127.0.0.1", "gateway.docker.internal:127.0.0.1"]
    assert "build" not in over["db"]
    install = yaml.load(docker_wall.build_labels("notes", model, bot="b"), Loader=Loader)["services"]
    assert install["web"]["build"]["extra_hosts"] == over["web"]["build"]["extra_hosts"]


# -- item 6: a TRY's compose project goes with what it made itself (D217 replaces D214's ``down -v``) ------------------------

def test_a_compose_try_comes_down_with_only_what_it_made(tmp_path):
    """D217: never ``down -v`` (it removed another project's volume by name, and an uninstalled app's data). Its containers
    go with their anonymous volumes, then plain ``down``, then only named volumes it made (test_t11_d217 has the rule)."""
    from puffpai_core.zone3.toolsmith_host import trials as trials_mod
    ran: list = []
    broker = SimpleNamespace(docker="docker", core_run=lambda argv, cwd, line, **kw: ran.append(list(argv)) or {"ok": True},
                             stop_all=lambda: None)
    project = "puffpai-try-notes-0a1b2c3d"
    head = ["-p", project, "--project-directory", str(tmp_path), "-f", "snap/resolved.json", "-f", "snap/w.yml"]
    rec = SimpleNamespace(broker=broker, compose={"project": project, "files": ["compose.yaml"], "before": [],
                                                  "argv": head},
                          folder=tmp_path, base=None, ended=False)
    docker: list = []
    fake = SimpleNamespace(ports=SimpleNamespace(docker_runner=lambda argv, **kw: docker.append(argv) or
                                                 subprocess.CompletedProcess(argv, 0, "", "")))
    trials_mod.Trials.stop_started(fake, rec)
    assert ran == [["docker", "compose", *head, "down"]]          # D217: from the Core's checked copy only
    assert docker[0] == ["docker", "ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={project}"]
    assert not any("-v" in a and a[1] != "rm" for a in docker) and rec.compose is None


# -- item 8 ---------------------------------------------------------------------------------------------------------------

def test_the_secrets_step_reads_only_the_apps_own_plain_env_file(tmp_path, no_docker, monkeypatch):
    f = _flask(tmp_path / "a")
    (f / ".env").write_text("SECRET_KEY=\n", encoding="utf-8")
    asked: list = []
    monkeypatch.setattr(tries, "_own_file", lambda path, root: asked.append(Path(path).name) or False)   # "a link"
    t = _try(Link(f))
    t.folder = f
    got, stop = recipe._secrets(t, {"path": ".env"}, "making its own random secrets")
    assert asked == [".env"] and got["said"] == "No secret of its own needed a value." and not stop
    assert (f / ".env").read_text(encoding="utf-8") == "SECRET_KEY=\n"         # nothing read, nothing written


def test_the_walls_include_line_says_the_true_condition(tmp_path):
    from puffpai_core.zone3 import docker_wall
    path = tmp_path / "compose.yaml"
    path.write_text("include:\n  - other.yaml\nservices:\n  web:\n    image: nginx:1.27\n", encoding="utf-8")
    failed = lambda args, **kw: subprocess.CompletedProcess(args, 1, "", "no such file")    # noqa: E731
    with pytest.raises(docker_wall.WallRefused) as exc:
        docker_wall.load_model(path, runner=failed)
    # D217 round eight: no reader of the wall's own, so Docker's own words, whatever the file holds
    assert exc.value.problems == ["Docker could not read this app's Docker file, so it was not started: no such file"]


# -- round two (11-13): the recipe judges only a compose file it can fully see ------------------------------------------------

_H = "a" * 64
COMPOSE_CASES = [
    # (name, text, extra files, accepted)
    ("plain listed image", "services:\n  a:\n    image: nginx:1.27\n", {}, True),
    ("ghcr upper case host", "services:\n  a:\n    image: GHCR.IO/x/y\n", {}, True),
    ("ghcr with port 443", "services:\n  a:\n    image: ghcr.io:443/x/y\n", {}, True),
    ("listed image plus build elsewhere", "services:\n  a:\n    image: nginx\n  b:\n    build: .\n", {}, False),
    ("image and build on one service", "services:\n  a:\n    image: nginx\n    build: .\n", {}, False),
    ("anchor and merge key", "x-b: &b\n  build: .\nservices:\n  a:\n    image: nginx\n    <<: *b\n", {}, False),
    ("whole service an alias", "x-b: &b\n  image: nginx\nservices:\n  a: *b\n", {}, False),
    ("a second document", "services:\n  a:\n    image: nginx\n---\nservices:\n  b:\n    build: .\n", {}, False),
    ("a compose tag", "services:\n  a:\n    image: nginx\n    build: !reset null\n", {}, False),
    ("docker.io.evil.com", "services:\n  a:\n    image: docker.io.evil.com/x\n", {}, False),
    ("ghcr.io@evil.com", "services:\n  a:\n    image: ghcr.io@evil.com/x\n", {}, False),
    ("localhost registry", "services:\n  a:\n    image: localhost:5000/x\n", {}, False),
    ("an image id only", f"services:\n  a:\n    image: sha256:{_H}\n", {}, False),
    ("interpolated image", "services:\n  a:\n    image: ${IMG:-nginx}\n", {}, False),
    ("interpolated image, no braces", "services:\n  a:\n    image: $IMG\n", {}, False),
    ("a provider service", "services:\n  a:\n    provider:\n      type: model\n", {}, False),
    ("a build behind a profile", "services:\n  a:\n    image: nginx\n  b:\n    profiles: [x]\n    build: .\n", {}, False),
    ("pull_policy build", "services:\n  a:\n    image: nginx\n    pull_policy: build\n", {}, False),
    ("develop watch", "services:\n  a:\n    image: nginx\n    develop:\n      watch:\n        - action: rebuild\n          path: .\n", {}, False),
    ("build null", "services:\n  a:\n    image: nginx\n    build: null\n", {}, False),
    ("build tilde", "services:\n  a:\n    image: nginx\n    build: ~\n", {}, False),
    ("Build in capitals", "services:\n  a:\n    image: nginx\n    Build: .\n", {}, False),
    ("a duplicate service key", "services:\n  a:\n    build: .\n    image: nginx\n  a:\n    image: nginx\n", {}, False),
    ("an x- key with a build", "services:\n  a:\n    image: nginx\n    x-build:\n      dockerfile_inline: FROM x\n", {}, False),
    ("top-level include", "include:\n  - other.yml\nservices:\n  a:\n    image: nginx\n", {"other.yml": "services: {}\n"}, False),
    ("extends from a file", "services:\n  a:\n    image: nginx\n    extends:\n      file: other.yml\n      service: b\n", {}, False),
    ("extends in the same file", "services:\n  a:\n    image: nginx\n    extends: b\n  b:\n    image: nginx\n", {}, False),
    ("an env_file", "services:\n  a:\n    image: nginx\n    env_file: .env\n", {}, False),
    ("compose.override.yaml beside it", "services:\n  a:\n    image: nginx\n", {"compose.override.yaml": "services: {}\n"}, False),
    ("docker-compose.override.yml beside it", "services:\n  a:\n    image: nginx\n", {"docker-compose.override.yml": "x: 1\n"}, False),
    ("COMPOSE_FILE in .env", "services:\n  a:\n    image: nginx\n", {".env": "COMPOSE_FILE=a.yml:b.yml\n"}, False),
    ("an unknown top-level key", "secrets:\n  s:\n    file: ./s.txt\nservices:\n  a:\n    image: nginx\n", {}, False),
    ("a top-level volume with driver options", "volumes:\n  v:\n    driver_opts:\n      device: /\nservices:\n  a:\n    image: nginx\n", {}, False),
    ("a plain named volume", "volumes:\n  v: {}\nservices:\n  a:\n    image: nginx\n    volumes:\n      - v:/data\n", {}, True),
]


@pytest.mark.parametrize("name,text,extra,accepted", COMPOSE_CASES, ids=[c[0] for c in COMPOSE_CASES])
def test_the_recipe_runs_only_a_compose_file_it_can_fully_see(tmp_path, name, text, extra, accepted):
    folder = _files(tmp_path / "c", {"compose.yaml": text, **extra})
    ok, _builds = recipe.compose_ok(text, folder=folder)
    assert ok is accepted, name


@pytest.mark.parametrize("text,extra,said", [
    ("services:\n  a:\n    image: nginx\n", {}, ""),
    ("services:\n  a:\n    build: .\n", {}, "built"),
    ("include:\n  - other.yml\nservices:\n  a:\n    image: nginx\n", {}, "maybe"),
    ("services:\n  a:\n    image: nginx\n    extends:\n      file: other.yml\n      service: b\n", {}, "maybe"),
    ("x-b: &b\n  image: nginx\nservices:\n  a: *b\n", {}, "maybe"),
    ("services:\n  a:\n    image: nginx\n    develop: {}\n", {}, "maybe"),
    ("services: [\n", {}, "maybe")])
def test_the_card_errs_toward_telling_her_when_it_cant_see_the_whole_file(text, extra, said):
    assert find.docker_built("compose.yaml", text) == said
    assert find.docker_built("Dockerfile", "") == "built" and find.docker_built("", "") == ""


def test_the_card_says_may_when_it_cant_tell():
    from puffpai_core.zone3.toolsmith_host import store
    jobs = [{"name": "Notes", "plan": {"candidates": [store._candidate({"name": "hidden", "full_name": "e/hidden",
                                                                         "source": "github", "runtime": "docker",
                                                                         "docker_built": "maybe"})]}}]
    lines = store.part_cards(jobs, {"where": "local"})["tries"]["lines"]
    assert "Building hidden may run its own build steps in Docker with the internet open, outside the Bridge." in lines


def test_a_ports_anchor_shared_by_two_services_is_never_edited(tmp_path, docker_here, monkeypatch):
    monkeypatch.setattr(recipe, "_busy", lambda port: port == 18741)
    text = ('services:\n  a:\n    image: nginx\n    ports: &p\n      - "18741:80"\n'
            '  b:\n    image: nginx\n    ports: *p\n')
    assert _shape(_files(tmp_path / "anch", {"compose.yaml": text})) == {}       # not fully seen: the model's, as on base


@pytest.mark.parametrize("theirs", [
    ["host.docker.internal:host-gateway", "vfi.internal:host-gateway", "ok.example:1.1.1.1", "lan.internal:192.168.1.9"],
    ["host.docker.internal=host-gateway", "vfi.internal=172.17.0.1", "ok.example=1.1.1.1"],
    {"host.docker.internal": "host-gateway", "vfi.internal": "host-gateway", "ok.example": "1.1.1.1"}])
def test_a_build_cannot_add_a_name_for_this_computer(theirs):
    """Round two: a project's own build extra_hosts that names this computer (host-gateway, or a private address such as
    the gateway's) is dropped, the two host names are set to the build's own loopback once (no duplicate key, so a normal
    build still works), and the list replaces theirs (!override) instead of merging with it."""
    from puffpai_core.zone3 import docker_wall
    model = {"services": {"web": {"build": {"context": ".", "extra_hosts": theirs}}}}
    text = docker_wall.render("notes", model, "http://u:p@127.0.0.1:8421", bot="b", trying=True)
    line = next(ln for ln in text.splitlines() if "extra_hosts: !override" in ln)
    assert "!override" in line and "host-gateway" not in line and "vfi.internal" not in line and "192.168." not in line
    assert line.count("host.docker.internal") == 1 and line.count("gateway.docker.internal") == 1
    assert "ok.example:1.1.1.1" in line and "host.docker.internal:127.0.0.1" in line
    install = docker_wall.build_labels("notes", model, bot="b")
    assert next(ln for ln in install.splitlines() if "extra_hosts: !override" in ln).strip() == line.strip()
