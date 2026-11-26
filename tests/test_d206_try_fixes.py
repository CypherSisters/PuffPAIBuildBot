"""D206 (lane t11-d206): four faults that made a found app's try fail whatever the model did.

1. A try in a Docker box (D193) tells its app the address its page gate really reaches (0.0.0.0 inside the box), from one
   rule (``runbook.listen_host``); a try on this computer stays on 127.0.0.1, and a server there on 0.0.0.0 is still
   stopped. The page still reaches this computer on 127.0.0.1 only, through the box's page gate.
2. The download reply (its Facts and README) and the task are never cut from what a turn sends; a full try fits.
3. An app that only installs with a tool BuildBot does not run is not tried: its try ends at download with one plain line.
4. After install, its page gets as long as its try could wait for it (``timing.page_wait_s``), and the job line says so.

No real Docker here (the live run is ``test_d206_box_live.py``, skipped without Docker)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.zone3 import box_app
from puffpai_core.zone3.toolsmith import adopt, agent, prove, runbook, tries
from puffpai_core.zone3.toolsmith_host import allowlist, broker as broker_mod, settings as settings_mod, store
from puffpai_core.zone3.toolsmith_host import trials as trials_mod, try_box
from toolsmith_fakes import World

URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"
PORT = 18999


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args, **kw):
        self.calls.append(list(args[1:]))
        if list(args[1:3]) == ["network", "inspect"] and args[-1] == "{{json .IPAM.Config}}":
            # D222: on Linux the box reads its inner network's gateways; as Docker 29 with inhibit_ipv4: none here
            return subprocess.CompletedProcess(args, 0, '[{"Subnet":"10.231.0.0/24"}]', "")
        return subprocess.CompletedProcess(args, 0, "", "")


def _flask(folder: Path, readme: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "requirements.txt").write_text("flask\n", encoding="utf-8")
    (folder / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")
    (folder / "README.md").write_text(readme or "# Notes\n\nRun it:\n\n    flask --app app run\n", encoding="utf-8")
    return folder


class _Link:
    """Toolsmith's link, for one try: what the Core would answer."""

    def __init__(self, folder: Path, box: bool | None, checked_box: bool | None = None) -> None:
        self.folder, self.box, self.checked_box = folder, box, checked_box
        self.ended: list = []

    def try_open(self, job, ref):
        return {"try_id": "t1", "port": PORT, **({"box": self.box} if self.box is not None else {})}

    def try_download(self, try_id): return {"ok": True}

    def try_check(self, try_id):
        out = {"ok": True, "folder": str(self.folder), "pkg_id": "notes", "port": PORT}
        if self.checked_box is not None:
            out["box"] = self.checked_box
        return out

    def try_end(self, try_id, remove=True):
        self.ended.append(try_id)
        return {"ok": True}

    def try_log(self, try_id): return {"alive": 0, "log": ""}


def _settings(where: str = "local") -> dict:
    return {"budgets": {**settings_mod.DEFAULTS["budgets"], "recipe": 0}, "timing": settings_mod.DEFAULTS["timing"],
            "where": where}                                                  # the model's own path (D214 off)


class _Said(tries.Hooks):
    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, line: str) -> None:
        self.lines.append(line)


def _try(folder: Path, box: bool | None, checked_box: bool | None = None, hooks=None) -> tries.Try:
    return tries.Try({"id": "j", "name": "Notes"}, {"ref": "github:e/notes", "name": "notes",
                                                    "url": "https://github.com/e/notes"},
                     link=_Link(folder, box, checked_box), settings=_settings(), hooks=hooks or _Said())


# -- 1. one address rule ------------------------------------------------------------------------------------------------

def test_one_rule_says_where_the_app_listens():
    assert runbook.listen_host(True) == "0.0.0.0" and runbook.listen_host(False) == "127.0.0.1"
    assert allowlist.listen_host is runbook.listen_host and broker_mod.listen_host is runbook.listen_host
    assert try_box.listen_host is runbook.listen_host


def test_the_run_table_and_the_facts_follow_the_rule(tmp_path):
    f = _flask(tmp_path / "a")
    here = runbook.detect(str(f), PORT, (f / "README.md").read_text(), "notes")
    boxed = runbook.detect(str(f), PORT, (f / "README.md").read_text(), "notes", host=runbook.listen_host(True))
    assert here["start"] == f"python -m flask --app app run --host 127.0.0.1 --port {PORT}"
    assert boxed["start"] == f"python -m flask --app app run --host 0.0.0.0 --port {PORT}"
    plain = tmp_path / "p"
    plain.mkdir()
    (plain / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    assert runbook.detect(str(plain), PORT)["start"] == f"python -I -m http.server {PORT} --bind 127.0.0.1"
    assert runbook.detect(str(plain), PORT, host="0.0.0.0")["start"] == f"python -I -m http.server {PORT} --bind 0.0.0.0"
    # The Facts: a native try's port line is as it was; a boxed try's says both addresses, each for what it is.
    native = runbook.facts_text(run=here, port=PORT)
    assert f"- Assigned port: {PORT} on 127.0.0.1." in native and "0.0.0.0" not in native
    box = runbook.facts_text(run=boxed, port=PORT, boxed=True)
    assert "start its server on 0.0.0.0 inside the box" in box and f"only on 127.0.0.1:{PORT}" in box
    assert f"read_page and done use http://127.0.0.1:{PORT}/" in box


def test_a_compose_publish_from_the_run_table_stays_on_this_computers_loopback():
    row = next(r for r in runbook.RUN_TABLE if r["when"] == "dockerfile")
    assert "127.0.0.1:{P}:{expose}" in row["build"] and "{H}" not in row["build"]


def test_a_boxed_try_is_told_0000_from_its_first_turn_and_a_native_try_byte_for_byte_as_before(tmp_path):
    f = _flask(tmp_path / "a")

    class Turns:
        def __init__(self): self.system = ""
        def used(self, local): return "local"

        def turn(self, system, messages, local_only, job=""):
            self.system = system
            return {"content": [{"type": "tool_use", "id": "1", "name": "give_up", "input": {"reason": "x"}}],
                    "stop": "tool_use"}
    for box in (True, False):
        t = _try(f, box)
        m = Turns()
        tries._drive(t, m, 0)
        if box:
            assert "HOST=0.0.0.0" in m.system and "HOST=127.0.0.1" not in m.system
            assert tries.BOX_TASK.format(port=PORT).strip() in t.task()
        else:
            assert m.system == tries.SYSTEM.format(os_name="Windows", port=PORT)
            assert "0.0.0.0" not in m.system and "Docker box" not in t.task()


def test_the_download_reply_carries_the_boxed_fact_and_the_facts_say_the_boxed_start(tmp_path):
    f = _flask(tmp_path / "a")
    t = _try(f, None, checked_box=True)                       # the open said nothing: the download reply is the word
    assert t.boxed is False
    said = t.call("download", {})["said"]
    assert t.boxed is True and f"--host 0.0.0.0 --port {PORT}" in said and "inside the box" in said
    t2 = _try(_flask(tmp_path / "b"), None, checked_box=False)
    said2 = t2.call("download", {})["said"]
    assert t2.boxed is False and f"--host 127.0.0.1 --port {PORT}" in said2 and "0.0.0.0" not in said2


def _place(tmp_path: Path, boxed: bool) -> tuple[allowlist.Place, Path]:
    root = tmp_path / ("box" if boxed else "here")
    (root / "site").mkdir(parents=True, exist_ok=True)
    return allowlist.Place(folder=root, port=PORT, boxed=boxed), root


@pytest.mark.parametrize("boxed,bind,ok", [
    (True, "0.0.0.0", True), (True, "127.0.0.1", False), (False, "127.0.0.1", True),
    (False, "0.0.0.0", False),                                         # SAFETY: never 0.0.0.0 on this computer
    (True, "::", False), (False, "::", False), (True, "192.168.1.5", False), (False, "192.168.1.5", False)])
def test_http_server_binds_0000_only_in_a_boxed_try(tmp_path, boxed, bind, ok):
    place, root = _place(tmp_path, boxed)
    args = ["-I", "-m", "http.server", str(PORT), "--bind", bind, "--directory", "site"]
    if ok:
        allowlist._python_args(args, root, root, place)
    else:
        with pytest.raises(allowlist.Refusal) as exc:
            allowlist._python_args(args, root, root, place)
        assert f"--bind {runbook.listen_host(boxed)}" in exc.value.said      # it names the one address it takes


def test_the_broker_says_boxed_only_when_the_try_has_its_box_and_native_host_stays_loopback(tmp_path):
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    b = broker_mod.Broker(folder, tmp_path / "scratch", {}, proxy_env={"HTTPS_PROXY": URL}, temp=tmp_path / "t")
    assert b.place(PORT).boxed is False and b.env(PORT)["HOST"] == "127.0.0.1"
    b.box = object()
    assert b.place(PORT).boxed is True


def test_safety_a_boxed_server_gets_0000_inside_and_the_page_gate_publishes_loopback_only(tmp_path):
    d = FakeDocker()
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    box = try_box.Box(folder, "boxy", PORT, URL, bot="mybot", host_proxy_port=8421, docker="docker", runner=d)
    box.venv_ready = True
    argv, _env, _name = box.wrap([str(allowlist.venv_python(folder)), "-m", "flask", "run", "--host", "0.0.0.0"],
                                 folder, {}, port=PORT, server=True)
    assert "HOST=0.0.0.0" in argv and f"PORT={PORT}" in argv
    assert "-p" not in argv and "--publish" not in argv                       # the server itself publishes nothing
    assert argv[argv.index("--network") + 1] == box.inner                     # only its internal network
    published = [c[c.index("-p") + 1] for c in d.calls if "-p" in c]
    assert published == [f"127.0.0.1:{PORT}:{PORT}"]                           # one publish, this computer only
    inner = next(c for c in d.calls if c[:2] == ["network", "create"] and box.inner in c)
    assert "--internal" in inner


def test_safety_a_native_server_on_0000_is_still_stopped(monkeypatch):
    from puffpai_core.steward import ports as sp
    stopped: list = []
    srv = SimpleNamespace(pid=41, job=SimpleNamespace(contained=True, pids=lambda: [41]))
    rec = SimpleNamespace(port=PORT, cand={"name": "Notes"}, exposed=[], compose=None, broker=SimpleNamespace(
        box=None, log_tail=lambda: "", alive=lambda: [srv], stop=lambda pid: stopped.append(pid)))
    monkeypatch.setattr(sp, "job_listeners", lambda pids: [("0.0.0.0", PORT)])
    got = trials_mod.Trials.listens(None, rec)
    assert stopped == [41] and got["exposed"] == [["0.0.0.0", PORT]]
    assert "Start it bound to 127.0.0.1" in got["said"]


@pytest.fixture
def world(tmp_path, state):
    w = World(tmp_path, state)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("print('hi')\n")
    w.ports.fixture_repo = repo
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": URL}
    yield w
    w.host.stop(timeout=10)


def _open(w, box: bool) -> tuple:
    st = w.host.settings()
    job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What did I note?"}
    b = w.host.store.create("notes", [job], st)
    w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": "noter", "full_name": "example/noter", "runtime": "python", "source": "github"}]}}]},
        {**st, **({"box": True} if box else {})}, "")
    w.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = w.host.store.read(b["id"])
    opened = w.host.trials.open(b["id"], b["jobs"][0]["id"], "github:example/noter")
    rec = w.host.trials.get(b["id"], opened["try_id"])
    assert w.host.trials.download(rec)["ok"]
    return opened, rec


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.parametrize("box", [True, False])
def test_the_core_says_boxed_at_open_and_at_download_from_the_box_itself(world, box):
    world.ports.box_engine = lambda: ""
    world.ports.box_runner = FakeDocker()
    opened, rec = _open(world, box)
    assert opened["box"] is box
    got = world.host.trials.check(rec)
    assert got["box"] is box and (rec.box is not None) is box
    assert world.host.trials.check(rec)["box"] is box                         # asked again: the same word
    world.host.trials.end(rec)


def test_a_kept_boxed_app_starts_on_0000_inside_its_box_and_its_page_gate_stays_loopback(tmp_path):
    """D199: the start line recorded from a boxed try carries 0.0.0.0 and the try's port as {port}; the installed app's
    box gives HOST=0.0.0.0 (its run block's HOST=127.0.0.1 is the native one and is never passed into the box)."""
    block, _notes, _unsaved = adopt.run_block(f"python -m flask --app app run --host 0.0.0.0 --port {PORT}", [], PORT)
    assert block["start"][-4:] == ["--host", "0.0.0.0", "--port", "{port}"] and block["env"]["HOST"] == "127.0.0.1"
    vals = {"port": "18001", "python": "/app/.venv/bin/python", "node": "node", "data": "/data", "pkg": "/app"}
    assert "HOST" not in box_app._extra(None, "", block, vals)
    d = FakeDocker()
    folder = tmp_path / "packages" / "notes"
    folder.mkdir(parents=True)
    box = try_box.Box(folder, "notes", 18001, URL, bot="mybot", host_proxy_port=8421, docker="docker", runner=d,
                      kind="app")
    argv, _client, _name = box.run_argv(try_box.PYTHON_IMAGE, ["/app/.venv/bin/python"], ["-m", "flask"], "/app", {},
                                        port=18001, server=True, extra=box_app._extra(None, "", block, vals))
    assert "HOST=0.0.0.0" in argv and "-p" not in argv
    assert [c[c.index("-p") + 1] for c in d.calls if "-p" in c] == ["127.0.0.1:18001:18001"]


# -- 2. the download reply and the task are never cut --------------------------------------------------------------------

def _conversation(n: int, size: int, download: str) -> list[dict]:
    msgs = [{"role": "user", "content": [{"type": "text", "text": "the task"}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "d", "name": "download", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "d", "name": "download",
                                          "content": download, "is_error": False}]}]
    for i in range(n):
        msgs.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"c{i}", "name": "run",
                                                       "input": {"program": "npm", "args": ["install"]}}]})
        msgs.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"c{i}", "name": "run",
                                                  "content": f"{i}" + "o" * size, "is_error": True}]})
    return msgs


def test_the_facts_and_readme_stay_whole_after_many_more_results():
    download = "Facts (read from its files before you start):\n- Start (start_server): x\n\nIts README:\n" + "r" * 6000
    sent = tries.shorten(_conversation(8, 1000, download))
    assert sent[0]["content"][0]["text"] == "the task"
    got = [b for m in sent for b in m["content"] if b.get("type") == "tool_result"]
    assert got[0]["content"] == download                                     # never cut
    assert all(r["content"].endswith(tries.SHORT_MARK) for r in got[1:-3])   # older output still is
    assert all(not r["content"].endswith(tries.SHORT_MARK) for r in got[-3:])


def test_a_full_try_fits_the_budget_and_the_newest_result_keeps_what_fits():
    download = "Facts:\n" + "f" * 900 + "\n\nIts README:\n" + "r" * 6000
    msgs = _conversation(20, 20_000, download)                                # 20 steps, each a whole read_file
    sent = tries.shorten(msgs)
    total = sum(tries._size(m) for m in sent)
    assert total <= tries.SEND_CHARS
    got = [b for m in sent for b in m["content"] if b.get("type") == "tool_result"]
    assert got[0]["content"] == download
    assert len(got[-1]["content"]) > tries.SHORT_HEAD * 10                    # the newest keeps most of what fits
    assert json.dumps(msgs) != json.dumps(sent) and len(sent) == len(msgs)   # a copy; every block still there


def test_the_measured_numbers_leave_room_for_a_full_local_try():
    """qwen3.5:9b (11-13): 802 + 1,894 tokens fixed, 2,048 kept for the reply; output at 2.35 characters a token."""
    left = 16_384 - 802 - 1_894 - 2_048
    assert tries.SEND_CHARS / 2.35 <= left


# -- 3. an app that can never install is not tried ------------------------------------------------------------------------

def _node(folder: Path, *locks: str, manager: str = "") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pkg = {"name": "x", "scripts": {"start": "node server.js"}, "dependencies": {"express": "^4"}}
    if manager:
        pkg["packageManager"] = manager
    (folder / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    for lock in locks:
        (folder / lock).write_text("{}", encoding="utf-8")
    return folder


@pytest.mark.parametrize("locks,manager,tool", [(["pnpm-lock.yaml"], "", "pnpm"), (["yarn.lock"], "", "yarn"),
                                                ([], "yarn@4.1.0", "yarn"), (["bun.lockb"], "", "bun"),
                                                (["bun.lock"], "", "bun")])
def test_a_node_app_with_only_another_managers_lock_is_skipped(tmp_path, locks, manager, tool):
    got = runbook.install_way(str(_node(tmp_path / "n", *locks, manager=manager)))
    assert got == {"skip": f"This app installs with {tool}, which BuildBot does not run yet, so it was skipped."}


def test_a_node_app_that_also_has_an_npm_lock_is_tried_with_npm(tmp_path):
    f = _node(tmp_path / "n", "pnpm-lock.yaml", "package-lock.json", manager="pnpm@9.1.0")
    got = runbook.install_way(str(f))
    assert "skip" not in got and "npm" in got["use"] and "pnpm" in got["use"]
    assert runbook.package_runner(str(f)) == "npm"
    assert "npx -y pnpm" not in runbook.facts_text(run=runbook.detect(str(f), PORT), port=PORT, install=got["use"])
    assert runbook.install_way(str(_node(tmp_path / "plain", "package-lock.json"))) == {}
    assert runbook.install_way(str(_node(tmp_path / "nolock"))) == {}         # npm resolves it itself, as before


def _py(folder: Path, files: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


POETRY = '[tool.poetry]\nname = "x"\n\n[build-system]\nrequires = ["poetry-core"]\nbuild-backend = "poetry.core.masonry.api"\n'


@pytest.mark.parametrize("files,want", [
    ({"environment.yml": "name: x\n"}, "skip:conda"),
    ({"pyproject.toml": '[tool.poetry]\nname = "x"\npackage-mode = false\n', "poetry.lock": ""}, "skip:poetry"),
    ({"Pipfile": "[packages]\n"}, "skip:pipenv"),
    ({"pyproject.toml": POETRY, "poetry.lock": ""}, "use:python -m pip install ."),
    ({"pyproject.toml": '[project]\nname = "x"\n', "uv.lock": ""}, "use:python -m pip install ."),
    ({"pyproject.toml": '[tool.pdm]\n[project]\nname = "x"\n'}, "use:python -m pip install ."),
    ({"environment.yml": "name: x\n", "requirements.txt": "flask\n"}, "use:-r requirements.txt"),
    ({"pyproject.toml": '[tool.poetry]\npackage-mode = false\n', "requirements.txt": "x\n"}, "use:-r requirements.txt"),
    ({"requirements.txt": "flask\n"}, "none"),
])
def test_python_apps_are_skipped_only_when_pip_has_nothing_to_install_from(tmp_path, files, want):
    got = runbook.install_way(str(_py(tmp_path / "p", files)))
    kind, _, text = want.partition(":")
    if kind == "skip":
        assert got == {"skip": runbook.SKIP_LINE.format(tool=text)}
    elif kind == "use":
        assert "skip" not in got and text in got["use"]
    else:
        assert got == {}


def test_an_app_with_its_own_compose_file_is_never_skipped_here(tmp_path):
    f = _node(tmp_path / "n", "pnpm-lock.yaml")
    (f / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    assert runbook.install_way(str(f)) == {}


def test_a_skipped_app_ends_its_try_at_download_with_the_plain_line_and_runs_nothing(tmp_path):
    class SkipLink(_Link):
        def try_check(self, try_id):
            return {"ok": False, "skip": True, "desktop": "Electron",
                    "said": "This app installs with pnpm, which BuildBot does not run yet, so it was skipped."}
    hooks = _Said()
    link = SkipLink(tmp_path, False)
    t = tries.Try({"id": "j", "name": "Notes"}, {"ref": "github:e/notes", "name": "notes", "url": "u"}, link=link,
                  settings=_settings(), hooks=hooks)
    assert t.call("download", {})["said"] == "This try has ended. Stop now."
    assert t.ended == tries.DESKTOP_LINE.format(what="Electron")             # a desktop app keeps its own line
    assert t.closed and link.ended == ["t1"] and not t.ran and not t.started_lines
    assert any("This app installs with pnpm" in line for line in hooks.lines)  # the skip reason is said too


# -- 4. after install, its page gets the try's own wait ----------------------------------------------------------------

class _ProveLink:
    def __init__(self, pages: list[dict], status: str = "running") -> None:
        self.pages, self.status, self.reads = pages, status, 0

    def read_page(self, url):
        self.reads += 1
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]

    def registry(self): return {"rows": [{"id": "notes", "status": self.status}]}
    def read_app(self, pkg_id): return {"ok": True, "text": "Your notes: buy seeds"}
    def brain_answer(self, ask, seen): return "Your notes say buy seeds."


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


EMPTY, GOOD = {"ok": False, "text": ""}, {"ok": True, "title": "Notes", "text": "Your notes: buy seeds today"}


def test_a_slow_first_start_gets_the_whole_wait_and_ends_as_soon_as_the_page_is_good():
    link, clock, lines = _ProveLink([EMPTY] * 30 + [GOOD]), _Clock(), []
    got = prove.prove(link, None, "notes", "Notes", {}, "http://127.0.0.1:18001/", wait_s=240, poll_s=5,
                      now=lines.append, sleep=clock.sleep, clock=clock)
    assert got["result"] == "working" and got["answered"] is True
    assert link.reads == 31 and clock.t == 150                                 # 2.5 minutes in: the old 20 s gave up
    assert lines == ["waiting for Notes's page after it started again (up to 4 minutes)"]


def test_the_wait_is_bounded():
    link, clock = _ProveLink([EMPTY]), _Clock()
    got = prove.prove(link, None, "notes", "Notes", {}, "http://127.0.0.1:18001/", wait_s=240, poll_s=5,
                      sleep=clock.sleep, clock=clock)
    assert got["result"] == "not_yet" and got["answered"] is False and 240 <= clock.t <= 245
    assert "shows no real content after it started again" in got["why"]


def test_an_app_that_stopped_running_ends_the_wait_at_once():
    link, clock = _ProveLink([EMPTY], status="broken"), _Clock()
    got = prove.prove(link, None, "notes", "Notes", {}, "http://127.0.0.1:18001/", wait_s=240, poll_s=5,
                      sleep=clock.sleep, clock=clock)
    assert clock.t == 0 and got["why"] == ("Notes is broken after it started again from its puffpai.json, so its page "
                                           "never answered.")


def test_a_stop_from_the_owner_ends_the_wait():
    link, clock = _ProveLink([EMPTY]), _Clock()
    prove.prove(link, None, "notes", "Notes", {}, "http://127.0.0.1:18001/", wait_s=240, poll_s=5,
                sleep=clock.sleep, clock=clock, stopped=lambda: True)
    assert clock.t == 0


def test_the_builder_proves_with_the_tries_own_wait_and_this_jobs_line(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(prove, "prove", lambda *a: seen.update(a[6]) or {"result": "not_yet", "why": "x"})
    timing = {**settings_mod.DEFAULTS["timing"], "page_wait_s": 300, "poll_s": 3}
    link = SimpleNamespace(build=lambda: {"build": {}, "settings": {"timing": timing, "budgets": {}}},
                           registry=lambda: {"rows": [{"id": "notes", "port": 18001}]},
                           job_status=lambda *a, **k: {})
    b = agent.Builder(link)
    b._prove({"id": "j"}, "notes", {"ui": {"pages": [{"url": "http://127.0.0.1:{port}/"}]}})
    assert seen["wait_s"] == 300 and seen["poll_s"] == 3 and seen["now"] is None
    hooks = SimpleNamespace(now=lambda line: None, stopped=lambda: False)
    b.__dict__.setdefault("_here", __import__("threading").local()).hooks = hooks
    b._prove({"id": "j"}, "notes", {"ui": {"pages": [{"url": "http://127.0.0.1:{port}/"}]}})
    assert seen["now"] is hooks.now and seen["stopped"] is hooks.stopped


def test_the_shipped_settings_give_the_after_install_proof_four_minutes():
    assert settings_mod.DEFAULTS["timing"]["page_wait_s"] == 240 and prove.PAGE_WAIT_S == 240


# -- the verifier's three cases (11-13): the cap holds whatever the try did --------------------------------------------

def _start() -> list[dict]:
    return [{"role": "user", "content": [{"type": "text", "text": "T" * 500}]},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "d", "name": "download", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "d", "name": "download", "content": "R" * 7000}]}]


def _pair(i: int, name: str, args: dict, said: str) -> list[dict]:
    return [{"role": "assistant", "content": [{"type": "tool_use", "id": f"x{i}", "name": name, "input": args}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"x{i}", "name": name, "content": said}]}]


def _total(msgs: list[dict]) -> int:
    return sum(tries._size(m) for m in msgs)


def test_120_steps_stay_under_the_cap():
    msgs = _start()
    for i in range(120):
        msgs += _pair(i, "run", {"program": "npm", "args": ["run", "x"]}, "O" * 4000)
    sent = tries.shorten(msgs)
    assert _total(sent) <= tries.SEND_CHARS and sent[0] == msgs[0] and len(sent) == len(msgs)
    assert sent[2]["content"][0]["content"] == "R" * 7000                      # the only download: whole


def test_big_write_file_inputs_become_a_stub_naming_the_file():
    msgs = _start()
    for i in range(5):
        msgs += _pair(i, "write_file", {"path": "a.py", "text": "X" * 15000}, "Wrote a.py.")
    sent = tries.shorten(msgs)
    assert _total(sent) <= tries.SEND_CHARS
    older = sent[3]["content"][0]["input"]
    assert older["path"] == "a.py" and "15000 characters" in older["text"] and len(older["text"]) < 200
    assert msgs[3]["content"][0]["input"]["text"] == "X" * 15000              # the try's own record is not changed


def test_repeated_downloads_keep_only_the_latest_whole():
    msgs = _start()
    for i in range(30):
        msgs += _pair(i, "download", {}, "F" * 3000)
    sent = tries.shorten(msgs)
    assert _total(sent) <= tries.SEND_CHARS
    downloads = [b["content"] for m in sent for b in m["content"] if b.get("type") == "tool_result"]
    assert downloads[-1] == "F" * 3000 and all(d.endswith(tries.SHORT_MARK) for d in downloads[:-1])
    assert sent[0]["content"][0]["text"] == "T" * 500                         # the task always stays


def test_one_newest_item_bigger_than_the_cap_is_trimmed_and_says_so():
    msgs = _start() + _pair(0, "read_file", {"path": "big.txt"}, "B" * 60_000)
    sent = tries.shorten(msgs)
    assert _total(sent) <= tries.SEND_CHARS
    last = sent[-1]["content"][0]["content"]
    assert last.startswith("B") and last.endswith(tries.SHORT_MARK)


def test_a_try_of_thousands_of_steps_still_fits_and_stays_well_formed():
    msgs = _start()
    for i in range(3000):
        msgs += _pair(i, "run", {"program": "npm", "args": ["run", f"x{i}"]}, "O" * 500)
    sent = tries.shorten(msgs)
    assert _total(sent) <= tries.SEND_CHARS
    assert [m["role"] for m in sent] == ["user", "assistant"] * (len(sent) // 2) + ["user"] * (len(sent) % 2)
    calls = [b["id"] for m in sent for b in m["content"] if b.get("type") == "tool_use"]
    results = [b["tool_use_id"] for m in sent for b in m["content"] if b.get("type") == "tool_result"]
    assert calls == results and calls[0] == "d" and calls[-1] == "x2999"       # each call sent keeps its result
    assert "earlier steps are left out here to fit" in sent[0]["content"][-1]["text"]


# -- item 5 of the verifier's report: the skip comes before any hold, and its words are exact -------------------------------

@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_skip_is_decided_by_the_core_before_drawbridge_or_any_hold(world, tmp_path):
    repo = tmp_path / "pnpm-repo"
    _node(repo, "pnpm-lock.yaml")
    world.ports.fixture_repo = repo
    st = world.host.settings()
    job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What?"}
    b = world.host.store.create("notes", [job], st)
    world.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [
        {"name": "noter", "full_name": "example/noter", "runtime": "node", "source": "github"}]}}]}, st, "")
    world.host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
    b = world.host.store.read(b["id"])
    opened = world.host.trials.open(b["id"], b["jobs"][0]["id"], "github:example/noter")
    rec = world.host.trials.get(b["id"], opened["try_id"])
    assert world.host.trials.download(rec)["ok"]
    calls = len(world.ports.drawbridge_calls)
    got = world.host.trials.check(rec)
    assert got == {"ok": False, "skip": True,
                   "said": "This app installs with pnpm, which BuildBot does not run yet, so it was skipped."}
    assert len(world.ports.drawbridge_calls) == calls                          # never checked, so never held
    assert rec.staging is None and rec.folder is None and not world.host.trials._hold_cards


def test_toolsmith_ends_the_try_with_the_cores_skip_line():
    class SkipLink(_Link):
        def try_check(self, try_id):
            return {"ok": False, "skip": True, "said": runbook.SKIP_LINE.format(tool="yarn")}
    hooks = _Said()
    t = tries.Try({"id": "j", "name": "Notes"}, {"ref": "github:e/n", "name": "notes", "url": "u"},
                  link=SkipLink(Path("."), False), settings=_settings(), hooks=hooks)
    assert t.call("download", {})["said"] == "This try has ended. Stop now."
    assert t.ended == "This app installs with yarn, which BuildBot does not run yet, so it was skipped."


def test_the_use_line_names_requirements_txt_first_and_the_shrinkwrap_by_its_own_name(tmp_path):
    f = _py(tmp_path / "p", {"uv.lock": "", "requirements-dev.txt": "x\n", "requirements.txt": "flask\n"})
    assert "python -m pip install -r requirements.txt" in runbook.install_way(str(f))["use"]
    g = _node(tmp_path / "n", "yarn.lock", "npm-shrinkwrap.json")
    assert "from its npm-shrinkwrap.json" in runbook.install_way(str(g))["use"]


def test_a_lock_file_that_is_a_link_is_not_read_as_the_apps(tmp_path):
    import os
    outside = tmp_path / "outside.yaml"
    outside.write_text("x", encoding="utf-8")
    f = _node(tmp_path / "n")
    try:
        os.symlink(outside, f / "pnpm-lock.yaml")
    except OSError:
        pytest.skip("this computer does not let a test make a link")
    assert runbook.install_way(str(f)) == {}


def test_the_reuse_paths_page_wait_honours_the_jobs_stop(monkeypatch):
    """Item 7: an app already on her bot (``plan.reuse``) is proven with the same wait, and her stop ends it."""
    seen: dict = {}
    monkeypatch.setattr(prove, "prove", lambda *a: seen.update(a[6]) or {"result": "working", "answer": "x"})
    link = SimpleNamespace(build=lambda: {"build": {}, "settings": {"timing": settings_mod.DEFAULTS["timing"],
                                                                    "budgets": {}}},
                           registry=lambda: {"rows": [{"id": "notes", "port": 18001, "kind": "app",
                                                       "ui": {"pages": [{"url": "http://127.0.0.1:{port}/"}]}}]},
                           job_status=lambda *a, **k: {"stop": True})
    b = agent.Builder(link)
    b._job({"id": "j", "name": "Notes", "plan": {"reuse": "notes", "candidates": []}}, {"try": None})
    assert callable(seen["stopped"]) and seen["stopped"]() is True and callable(seen["now"])
    assert getattr(b.__dict__["_here"], "hooks", "x") is None                  # nothing left behind on the thread
