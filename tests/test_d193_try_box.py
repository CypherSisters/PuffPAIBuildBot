"""D193 (lane t11-trywall): a native try runs in a Docker box when its card said so, and the cards say which is true.

No real Docker here: the box's own docker calls go to a recording fake (``ports.box_runner``), and the program a try
runs is caught at ``spawn``. The live run on Docker Desktop is in the lane report."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.consent import shown
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3.toolsmith import find
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith_host import allowlist, broker as broker_mod, store, try_box
from toolsmith_fakes import World

URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"
#: D222: on Linux the box reads its inner network's gateways (try_box.Box._up). The fakes answer as Docker 29 does for
#: an inner network made with inhibit_ipv4 (or Docker Desktop, whose gateway is in its own machine): none here.
IPAM_FORMAT = "{{json .IPAM.Config}}"
IPAM_NONE = '[{"Subnet":"10.231.0.0/24"}]'


class FakeDocker:
    """Records every docker call the box makes; answers 0, or what a test sets for a call's first words."""

    def __init__(self, answers: dict | None = None, owned: tuple = ("mybot", "boxy"), ipam=(0, IPAM_NONE)) -> None:
        self.calls: list[list[str]] = []
        self.envs: list[dict | None] = []
        self.answers = answers or {}
        self.objects: dict[str, dict] = {}       # D217: what the box made, with the labels it gave each
        self.owned = owned                       # D217: labels a container the box ran (never seen here) carries
        self.ipam = ipam                         # D222: the inner network's gateways, read on Linux only

    def __call__(self, args, **kw):
        a = list(args[1:])
        self.calls.append(a)
        self.envs.append(kw.get("env"))
        if a[:2] == ["network", "inspect"] and a[-1] == IPAM_FORMAT:
            if isinstance(self.ipam, BaseException):
                raise self.ipam
            return subprocess.CompletedProcess(args, self.ipam[0], self.ipam[1], "")
        for key, (code, out) in self.answers.items():
            if " ".join(a).startswith(key):
                return subprocess.CompletedProcess(args, code, out, "boom" if code else "")
        labels = dict(x.split("=", 1) for i, x in enumerate(a) if i and a[i - 1] == "--label" and "=" in x)
        if a[:1] in (["run"], ["create"]) and "--name" in a:
            self.objects[a[a.index("--name") + 1]] = labels
        elif a[1:2] == ["create"] and a[0] in ("network", "volume"):
            self.objects[a[-1]] = labels
        elif a[1:2] == ["inspect"] and a[0] in ("container", "network", "volume"):
            name = a[-1]
            lab = self.objects.get(name)
            if lab is None and self.owned:
                lab = {"com.puffpai.buildbot": "1", "com.puffpai.bot": self.owned[0], "com.puffpai.package": self.owned[1]}
            if lab is None:
                return subprocess.CompletedProcess(args, 1, "", "No such object")
            head = name if a[0] == "volume" else f"id-{name}"
            keys = ("com.puffpai.buildbot", "com.puffpai.bot", "com.puffpai.package", "com.puffpai.install")
            return subprocess.CompletedProcess(args, 0, "\t".join([head] + [lab.get(k, "") for k in keys]) + "\n", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    def joined(self) -> list[str]:
        return [" ".join(c) for c in self.calls]


def _cand(name: str, runtime: str = "python", **kw) -> dict:
    return store._candidate({"name": name, "full_name": f"example/{name}", "runtime": runtime, "source": "github", **kw})


def _box(tmp_path: Path, runner: FakeDocker | None = None, port: int | None = 18555) -> try_box.Box:
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True, exist_ok=True)
    return try_box.Box(folder, "boxy", port, URL, bot="mybot", host_proxy_port=8421, docker="docker",
                       runner=runner or FakeDocker())


# -- which tries go in a box, and what the cards say -----------------------------------------------------------------

def test_only_found_python_node_or_docker_apps_are_marked_and_only_with_an_engine():
    assert try_box.mark(_cand("a"), True)["box"] is True
    assert try_box.mark(_cand("b", "node"), True)["box"] is True
    assert try_box.mark(_cand("c", "docker"), True)["box"] is True
    assert "box" not in try_box.mark(_cand("d"), False)                       # no engine while planning: no box
    assert "box" not in try_box.mark(_cand("e", ""), True)                    # unknown runtime: as a program here
    assert "box" not in try_box.mark(_cand("f", programs=["go"]), True)       # needs a program the box lacks
    assert "box" not in try_box.mark({"name": "m", "source": "made", "runtime": "python"}, True)   # D177: not boxed
    assert "box" not in try_box.mark({**_cand("g", ""), "box": True}, True)   # a box key from outside never counts


def test_a_planned_app_is_held_to_its_card_and_one_found_later_to_the_builds():
    b = {"box": True, "jobs": [{"id": "j1", "plan": {"candidates": [{"ref": "github:x/a", "box": True},
                                                                      {"ref": "github:x/b"}]}}]}
    assert try_box.wants_box(b, {"ref": "github:x/a"}, "j1") is True
    assert try_box.wants_box(b, {"ref": "github:x/b", "box": True}, "j1") is False   # the plan's copy decides
    assert try_box.wants_box(b, {"ref": "github:x/later", "runtime": ""}, "j1") is True   # found later: the build's
    assert try_box.wants_box({**b, "box": False}, {"ref": "github:x/later"}, "j1") is False
    assert try_box.wants_box(b, {"ref": "made:x", "source": "made"}, "j1") is False


def test_the_plan_line_says_which_is_true_for_each_app():
    assert find.tries_line({"box": True}) == find.TRY_BOX
    assert find.tries_line({"tries_in": "docker"}) == find.TRY_HERE
    # D199: an app kept after a boxed try runs in a box too, so the line no longer says it runs as her.
    assert "outside the Bridge" not in find.TRY_BOX and "as you" not in find.TRY_BOX
    assert "Once installed, it runs in a Docker box too." in find.TRY_BOX


def _jobs(*cands) -> list[dict]:
    return [{"n": 0, "name": "Notes", "pasted": [], "plan": {"reuse": None, "candidates": list(cands)}}]


def test_the_tries_card_never_says_try_wall_and_says_the_truth_with_no_engine():
    card = store.part_cards(_jobs(_cand("a")), {"where": "local"})["tries"]
    assert card["sentence"] == try_box.TRIES_HERE
    assert "could read your files" in card["sentence"]
    text = json.dumps(card)
    assert "try wall" not in text and "Docker box" not in text and "outside the Bridge" not in text


def test_the_tries_card_for_boxed_apps_says_the_box_and_d183s_download_words():
    card = store.part_cards(_jobs(try_box.mark(_cand("a"), True)), {"where": "local", "box": True})["tries"]
    assert card["sentence"] == try_box.TRIES_BOXED
    lines = card["lines"]
    assert try_box.BOX_DOES in lines and try_box.KEPT_RUNS_HERE in lines
    dl = next(ln for ln in lines if ln.startswith("To try apps in a box"))
    assert shown.DOCKER_OUTSIDE in dl and "registry-1.docker.io" in dl                # D183's own words
    assert shown.DOCKER_OUTSIDE in shown.DOCKER_PARTS                                  # one sentence, both cards
    assert sum(ln.startswith("If you say Yes") for ln in lines) == 1


def test_a_mixed_tries_card_says_which_app_is_which():
    card = store.part_cards(_jobs(try_box.mark(_cand("a"), True), _cand("b", "")), {"where": "local", "box": True})
    assert card["tries"]["sentence"] == try_box.TRIES_MIXED
    line = card["tries"]["lines"][0]
    assert "a (https://github.com/example/a) in a Docker box" in line
    assert "b (https://github.com/example/b) as a program running as you" in line


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_plan_keeps_the_cores_mark(tmp_path, state):
    w = World(tmp_path, state)
    try:
        st = w.host.settings()
        job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What did I note?"}
        b = w.host.store.create("notes", [job], st)
        raw = {"name": "a", "full_name": "example/a", "runtime": "python", "source": "github", "box": False}
        got = w.host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": [raw, {**raw, "name": "z",
                                    "full_name": "example/z", "runtime": "", "box": True}]}}]}, {**st, "box": True}, "")
        cands = got["jobs"][0]["plan"]["candidates"]
        assert cands[0]["box"] is True and "box" not in cands[1]                     # Toolsmith's own "box" never counts
        assert got["box"] is True
        assert "Docker box" in got["part_cards"]["tries"]["sentence"]
    finally:
        w.host.stop(timeout=10)


# -- the hold card and the install card --------------------------------------------------------------------------------

def test_the_hold_card_says_box_only_for_a_boxed_try_and_keeps_its_old_line_otherwise():
    item = {"candidate": "c", "name": "aa", "url": "https://github.com/x/aa", "drawbridge": {}}
    plain = shown._try_holds_lines({"name": "J", "try_holds": [item]})
    assert "(tries as a program on this computer, as you)." in plain[1]
    boxed = shown._try_holds_lines({"name": "J", "try_holds": [{**item, "where": find.TRY_BOX}]})
    assert find.TRY_BOX in boxed[1] and "(tries as a program" not in boxed[1]
    b = {"box": True, "jobs": [{"id": "j", "plan": {"candidates": [{"ref": "github:x/aa", "box": True}]}}]}
    assert try_box.hold_where(b, {"ref": "github:x/aa"}, "j") == {"where": find.TRY_BOX}
    assert try_box.hold_where({}, {"ref": "github:x/aa"}, "j") == {}


def test_the_install_card_of_a_found_app_says_it_runs_as_her_once_installed():
    base = {"name": "aa", "kind": "app", "origin": "adopted:https://github.com/x/aa", "drawbridge": {"line": "ok"}}
    assert shown.RUNS_HERE in shown._package_lines(base)
    docker = {**base, "docker_downloads": {"hosts": ["registry-1.docker.io"]}}
    assert shown.RUNS_HERE not in shown._package_lines(docker)                    # a Docker app runs behind the wall
    assert shown.RUNS_HERE not in shown._package_lines({**base, "origin": "store:verified"})


# -- the box itself ----------------------------------------------------------------------------------------------------

def test_the_box_is_made_with_labels_an_internal_network_and_a_gate_to_the_bridge_only(tmp_path):
    d = FakeDocker()
    box = _box(tmp_path, d)
    box.up()
    calls = d.joined()
    inner = next(c for c in calls if c.startswith("network create") and c.endswith(box.inner))
    assert "--internal" in inner
    outer = next(c for c in calls if c.startswith("network create") and c.endswith(box.outer))
    assert "--internal" not in outer
    for c in [c for c in calls if c.startswith(("network create", "volume create", "run "))]:
        assert "com.puffpai.buildbot=1" in c and "com.puffpai.try=1" in c and "com.puffpai.bot=mybot" in c \
            and "com.puffpai.package=boxy" in c                                       # D191 on everything made
    gate = next(c for c in calls if f"--name {box.gate}" in c)
    assert gate.endswith(f"tcp-connect:host.docker.internal:8421") and dw.GATE_IMAGE in gate
    assert f"--network {box.outer}" in gate and "--cap-drop ALL" in gate and "--read-only" in gate
    assert f"network connect --alias pp-gate {box.inner} {box.gate}" in calls
    page = next(c for c in calls if f"--name {box.page}" in c)
    assert "-p 127.0.0.1:18555:18555" in page and "tcp-connect:pp-app:18555" in page
    assert not any("docker.sock" in c or "docker_engine" in c for c in calls)
    assert URL not in " ".join(calls) and "s3cret" not in " ".join(calls)        # the credential is never an argument


def test_a_box_that_cant_be_made_removes_what_it_made_and_says_so(tmp_path):
    d = FakeDocker({f"run -d --pull never --name ppbox-boxy-gate": (1, "")})
    box = _box(tmp_path, d)
    with pytest.raises(try_box.BoxError, match="could not be made"):
        box.up()
    later = d.joined()[[i for i, c in enumerate(d.joined()) if "ppbox-boxy-gate" in c][0]:]
    # D217: what it made goes by its ID after its own labels were read, never a same-named object of someone else
    assert f"network rm id-{box.inner}" in later and f"volume rm -f {box.venv_vol}" in later
    assert not any(c == f"rm -f {box.gate}" for c in later)


@pytest.mark.parametrize("ipam", [(0, '[{"Subnet":"172.30.0.0/16","Gateway":"127.0.0.1"}]'),   # an address here
                                  (1, ""), (0, "not json"), (0, '["odd"]'),                        # unreadable
                                  subprocess.TimeoutExpired("docker", 20), FileNotFoundError("docker")])
def test_on_linux_an_inner_network_with_an_address_here_or_unread_refuses_the_box_and_removes_it(tmp_path, monkeypatch,
                                                                                                ipam):
    """D222: on plain Linux Docker an internal network can give this computer an address the box could reach it by.
    That, or a read that does not answer, refuses the box: nothing runs in it and what it made goes."""
    monkeypatch.setattr(try_box, "_LINUX", True)
    d = FakeDocker(ipam=ipam)
    box = _box(tmp_path, d)
    with pytest.raises(try_box.BoxError, match="would not hold"):
        box.up()
    calls = d.joined()
    assert f"network rm id-{box.inner}" in calls and f"network rm id-{box.outer}" in calls
    assert not any(c.startswith("run ") for c in calls) and box.is_up is False


def test_on_linux_plain_docker_gets_an_inner_network_with_no_address_here_and_a_gate_to_the_host(tmp_path, monkeypatch):
    """D222: what the try's ``attach`` makes when ``docker_wall.wall_kw`` found plain Linux Docker (host_gateway)."""
    monkeypatch.setattr(try_box, "_LINUX", True)
    d = FakeDocker()
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    box = try_box.Box(folder, "boxy", 18555, URL, bot="mybot", host_proxy_port=9321, host_gateway=True,
                      docker="docker", runner=d)
    box.up()
    calls = d.joined()
    made = next(i for i, c in enumerate(calls) if c.startswith("network create") and c.endswith(box.inner))
    assert "--internal" in calls[made] and f"--opt {dw.NO_HOST_ADDRESS}=true" in calls[made]
    read = calls.index(f"network inspect {box.inner} --format {IPAM_FORMAT}")
    assert made < read < min(i for i, c in enumerate(calls) if c.startswith("run "))      # read before anything runs
    gate = next(c for c in calls if f"--name {box.gate}" in c)
    assert "--add-host host.docker.internal:host-gateway" in gate
    assert gate.endswith(f"tcp-connect:host.docker.internal:9321,connect-timeout={dw.GATE_CONNECT_S}")
    page = next(c for c in calls if f"--name {box.page}" in c)
    assert "--add-host" not in page and "-p 127.0.0.1:18555:18555" in page
    assert box.is_up is True


def test_a_leftover_is_swept_only_by_its_own_names_and_this_bots_labels(tmp_path):
    d = FakeDocker({"ps -a": (0, "c1\tppbox-boxy-gate\t\nc2\tppbox-boxy-c1234abcd\t\nc3\tn8n\t\nc4\tppbox-other-gate\t\n")})
    _box(tmp_path, d).sweep()
    removed = [c for c in d.joined() if c.startswith("rm -f")]
    assert removed == ["rm -f c1", "rm -f c2"]                      # D217: by the ID from the label-filtered row
    ps = next(c for c in d.joined() if c.startswith("ps -a"))
    assert "label=com.puffpai.bot=mybot" in ps and "label=com.puffpai.try=1" in ps


def test_a_program_runs_held_by_docker_with_one_folder_and_no_credential_on_its_line(tmp_path):
    box = _box(tmp_path)
    box.venv_ready = True
    folder = box.folder
    (folder / "src").mkdir()
    (folder / "src" / "app.py").write_text("print(1)\n")
    py = str(allowlist.venv_python(folder))
    argv, env, name = box.wrap([py, str(folder / "src" / "app.py"), "--x"], folder / "src",
                               {"PATH": "host", "HTTPS_PROXY": URL}, port=18555, server=True)
    line = " ".join(argv)
    for must in ("--cap-drop ALL", "--security-opt no-new-privileges:true", "--pids-limit 512", "--memory 2g",
                 f"--network {box.inner}", "--pull never", "-w /app/src", "--network-alias pp-app",
                 "-e HOST=0.0.0.0", "-e PORT=18555", "-e HTTPS_PROXY"):
        assert must in line, must
    assert "--user" in argv and argv[argv.index("--user") + 1] != "0:0" and not argv[argv.index("--user") + 1].startswith("0:")
    binds = [a for a in argv if a.startswith("type=bind")]
    assert binds == [f"type=bind,source={folder},target=/app"]                       # the try folder, nothing else
    assert argv[-3:] == ["/app/.venv/bin/python", "/app/src/app.py", "--x"] and try_box.PYTHON_IMAGE in argv
    assert "s3cret" not in line and "--privileged" not in line and "docker.sock" not in line
    assert env["HTTPS_PROXY"] == "http://ts-x:s3cret-cred@pp-gate:3128" and env["PATH"] == "host"
    assert name.startswith("ppbox-boxy-c") and name in box.started


def test_node_npm_and_npx_run_as_the_images_own(tmp_path, monkeypatch):
    node = tmp_path / "nodejs" / "node.exe"
    cli = tmp_path / "nodejs" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    cli.parent.mkdir(parents=True)
    node.write_text("")
    cli.write_text("")
    monkeypatch.setattr(allowlist, "npm_cli", lambda n, tool: cli if tool == "npm" else None)
    box = try_box.Box(tmp_path / "f", "boxy", None, URL, docker="docker", node=str(node), runner=FakeDocker())
    (tmp_path / "f").mkdir()
    argv, _env, _ = box.wrap([str(node), str(cli), "install"], tmp_path / "f", {})
    assert argv[-2:] == ["npm", "install"] and try_box.NODE_IMAGE in argv
    argv, _env, _ = box.wrap([str(node), "index.js"], tmp_path / "f", {})
    assert argv[-2:] == ["node", "index.js"]


def test_what_the_box_cant_run_is_refused_never_run_here(tmp_path):
    box = _box(tmp_path)
    exe = box.folder / "tool.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(try_box.BoxError, match="not run"):
        box.wrap([str(exe), "--go"], box.folder, {})
    with pytest.raises(try_box.BoxError, match="not run"):
        box.wrap([sys.executable, "x.py"], box.folder, {})                           # the owner's own Python
    with pytest.raises(try_box.BoxError, match="venv"):
        box.wrap([str(allowlist.venv_python(box.folder)), "a.py"], box.folder, {})   # its Python in the box first


def test_stop_removes_every_container_and_close_removes_everything_it_made(tmp_path):
    d = FakeDocker()
    box = _box(tmp_path, d)
    box.up()
    box.venv_ready = True
    _a, _e, name = box.wrap([str(allowlist.venv_python(box.folder)), "a.py"], box.folder, {})
    box.stop()
    assert {f"rm -f id-{name}", f"rm -f id-{box.gate}", f"rm -f id-{box.page}"} <= set(d.joined())   # D217: by ID
    box.close()
    # D199: node_modules is the folder's own now (the Core scans it), so there is no node volume to remove.
    for item in (f"network rm id-{box.inner}", f"network rm id-{box.outer}", f"volume rm -f {box.venv_vol}"):
        assert item in d.joined()
    assert box.made == {"networks": [], "volumes": []} and not box.venv_ready


def test_a_server_listening_inside_the_box_is_its_page_and_never_exposed(tmp_path):
    rec = SimpleNamespace(port=18555, cand={"name": "Notes"},
                          broker=SimpleNamespace(alive=lambda: [SimpleNamespace(box="c1")], box=None))
    rec.broker.box = SimpleNamespace(listening=lambda name: [("0.0.0.0", 18555)])
    got = try_box.listens(rec)
    assert got["own"] == [["127.0.0.1", 18555]] and got["exposed"] == [] and not got["said"]
    rec.broker.box = SimpleNamespace(listening=lambda name: [("127.0.0.1", 18555), ("0.0.0.0", 5000)])
    got = try_box.listens(rec)
    assert got["own"] == [] and "only inside its Docker box" in got["said"] and "5000" in got["said"]
    rec.broker.box = SimpleNamespace(listening=lambda name: None)
    assert try_box.listens(rec)["own"] is None                                         # unknown, never "nowhere"


def test_the_listen_table_inside_the_box_is_read_right(tmp_path):
    table = ("  sl  local_address rem_address   st\n"
             "   0: 00000000:4859 00000000:0000 0A 0\n"
             "   1: 0100007F:1F90 00000000:0000 0A 0\n"
             "   2: 0100007F:1F91 0100007F:9C40 01 0\n"
             "   3: 0B00007F:9067 00000000:0000 0A 0\n")                     # Docker's own name server: never counted
    box = _box(tmp_path, FakeDocker({"exec": (0, table)}))
    assert box.listening("c1") == [("0.0.0.0", 0x4859), ("127.0.0.1", 0x1F90)]


# -- the broker: every check first, then the box ------------------------------------------------------------------------

def _broker(tmp_path: Path) -> tuple[broker_mod.Broker, list]:
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    timing = {"command_wait_s": 5, "long_command_s": 5, "build_command_s": 5, "build_quiet_s": 5}
    b = broker_mod.Broker(folder, tmp_path / "scratch", timing, proxy_env={"HTTPS_PROXY": URL}, temp=tmp_path / "t")
    wrapped: list = []
    removed: list = []

    class Spy:
        venv_ready = True

        def wrap(self, argv, cwd, env, **kw):
            wrapped.append(list(argv))
            return ["docker", "run", "x"], env, "ppbox-boxy-c1"

        def remove(self, name):
            removed.append(name)

        def stop(self):
            removed.append("all")
    b.box = Spy()
    return b, [wrapped, removed]


def test_the_brokers_deny_rules_and_allowlist_run_before_the_box(tmp_path):
    b, (wrapped, _removed) = _broker(tmp_path)
    for req in ({"program": "taskkill", "args": ["/f", "/im", "explorer.exe"]},
                {"program": "bash", "args": ["-c", "id"]},
                {"program": "python", "args": ["-c", "print(1)"]}):
        got = b.run(req)
        assert not got.get("ok") and "exit" not in got, req
    assert wrapped == []                                                               # never reached the box


def test_a_try_program_is_boxed_and_its_container_removed_and_the_cores_own_docker_never(tmp_path, monkeypatch):
    b, (wrapped, removed) = _broker(tmp_path)
    seen: list = []
    monkeypatch.setattr(broker_mod, "spawn", lambda argv, cwd, env, log, **kw: seen.append(argv))   # None: not held
    plan = allowlist.Plan("run", [str(allowlist.venv_python(b.folder)), "a.py"], b.folder, "python a.py")
    got = b.run(planned=plan)
    assert got["said"] == broker_mod.NOT_HELD and seen == [["docker", "run", "x"]]
    assert wrapped == [plan.argv] and removed == ["ppbox-boxy-c1"]
    b.core_run(["docker", "compose", "ps"], b.folder, "docker compose ps")             # the Core's own: as it is
    assert seen[-1] == ["docker", "compose", "ps"] and len(wrapped) == 1
    b.stop_all()
    assert removed[-1] == "all"


def test_docker_compose_in_a_boxed_try_stays_behind_the_wall_and_is_never_boxed(tmp_path, monkeypatch):
    b, (wrapped, _removed) = _broker(tmp_path)
    seen: list = []
    monkeypatch.setattr(broker_mod, "spawn", lambda argv, cwd, env, log, **kw: seen.append(argv))
    compose = allowlist.Plan("compose", ["docker", "compose", "-p", "puffpai-boxy", "-f", "compose.yaml", "up", "-d"],
                             b.folder, "docker compose up -d", rest=["up", "-d"])
    b.run(planned=compose)
    assert seen == [compose.argv] and wrapped == []


# -- the try: held to its card, fail closed ---------------------------------------------------------------------------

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
    t = w.host.trials.open(b["id"], b["jobs"][0]["id"], "github:example/noter")
    rec = w.host.trials.get(b["id"], t["try_id"])
    assert w.host.trials.download(rec)["ok"]
    return b, rec


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_whose_card_said_box_does_not_run_at_all_without_docker(world):
    world.ports.box_engine = lambda: try_box.NOT_ANSWERING
    b, rec = _open(world, box=True)
    with pytest.raises(Refused, match="tried in a Docker box. Docker is not answering"):
        world.host.trials.check(rec)
    assert rec.ended and rec.folder is not None and not rec.folder.exists()          # ended, its folder gone


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_whose_card_said_box_runs_in_one_and_its_box_goes_with_it(world, monkeypatch):
    d = FakeDocker()
    world.ports.box_engine = lambda: ""
    world.ports.box_runner = d
    b, rec = _open(world, box=True)
    world.host.trials.check(rec)
    assert rec.box is not None and rec.broker.box is rec.box and rec.box.is_up
    assert any(c.startswith("network create --internal") for c in d.joined())
    # Every check still runs on the host line first: the zone's deny comes before the box is reached.
    reached: list = []
    monkeypatch.setattr(rec.box, "wrap", lambda *a, **k: reached.append(a) or (_ for _ in ()).throw(AssertionError))
    world.ports.zone_refuse = ["app.py"]
    got = world.host.trials.run(rec, {"program": "python", "args": ["-m", "venv", "--without-pip", ".venv"]})
    assert got.get("ok") and got.get("box") is True and rec.box.venv_ready                # host .venv, then the box's
    assert any("-I -m venv --clear --without-pip /app/.venv" in c for c in d.joined())
    got = world.host.trials.run(rec, {"program": r".venv\Scripts\python" if sys.platform == "win32" else ".venv/bin/python",
                                      "args": ["app.py"]})
    assert not got.get("ok") and reached == []
    assert any(k == "command" and "app.py" in str(t) for k, t in world.ports.zone_calls)   # the zone said no, first
    world.host.trials.end(rec)
    assert f"network rm id-{rec.box.inner}" in d.joined() and f"volume rm -f {rec.box.venv_vol}" in d.joined()


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_planned_with_no_engine_runs_as_before_and_asks_docker_nothing(world):
    asked: list = []
    world.ports.box_engine = lambda: asked.append(1) or ""
    b, rec = _open(world, box=False)
    world.host.trials.check(rec)
    assert rec.box is None and rec.broker.box is None and asked == []


# -- installed Docker apps (D193 part 4) -----------------------------------------------------------------------------

def test_a_bind_outside_the_apps_folder_holds_and_names_the_path(tmp_path):
    app = tmp_path / "packages" / "web"
    (app / "data").mkdir(parents=True)
    outside = str(tmp_path / "elsewhere")
    model = {"services": {"web": {"image": "x", "volumes": [
        "./data:/data", f"{app / 'data'}:/d2", "named:/v", {"type": "bind", "source": outside, "target": "/o"},
        "../../escape:/e", {"type": "volume", "source": "vol2", "target": "/v2"}]}},
             "volumes": {"named": {}, "vol2": {}}}              # D217: declared, as Compose itself requires
    problems, floor = dw.check(model, app)
    assert problems == []
    assert floor == [f"web: {dw.BIND_WORDS} {outside}", f"web: {dw.BIND_WORDS} ../../escape"]
    assert dw.check(model) == ([], [])                                                  # no folder given: as before
    with pytest.raises(dw.WallRefused) as got:
        dw.override({"id": "web"}, app / "compose.yaml", proxy_url=URL, model=model, package_dir=app)
    assert outside in str(got.value) and "BuildBot does not give an app this yet" in str(got.value)   # round eight
    assert not (app / ".buildbot" / "compose.puffpai.yml").exists()


def test_app_services_get_no_new_privileges_and_nothing_that_breaks_apps():
    import yaml

    class Tags(yaml.SafeLoader):
        pass
    Tags.add_multi_constructor("!", lambda loader, tag, node: (tag[1:], loader.construct_sequence(node)
                                                               if isinstance(node, yaml.SequenceNode) else
                                                               loader.construct_mapping(node)
                                                               if isinstance(node, yaml.MappingNode) else
                                                               loader.construct_scalar(node)))
    doc = yaml.load(dw.render("web", {"services": {"web": {"image": "x", "ports": ["8080:80"]}}}, URL), Loader=Tags)
    web = doc["services"]["web"]
    assert web["security_opt"] == ["no-new-privileges:true"]
    # D217 round seven (the lead's decision): only NET_RAW and MKNOD are dropped (nothing ordinary needs them behind
    # the proxy); still no read_only
    assert web["cap_drop"][1] == ["MKNOD", "NET_RAW"] and "read_only" not in web            # tagged !override
