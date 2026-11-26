"""D199 (lane t11-boxrun): an app tried in a Docker box gives its lock out of the box and is installed to run in one.

No real Docker here: every docker call goes to a recording fake, and a program Steward would start is caught at
``jobs``. The live run on Docker Desktop is in the lane report and the D199 row."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.consent import shown
from puffpai_core.packages import pins
from puffpai_core.steward import jobs, steward as steward_mod
from puffpai_core.steward.steward import Running, StewardError
from puffpai_core.zone3 import box_app
from puffpai_core.zone3.toolsmith import find
from puffpai_core.zone3.toolsmith_host import allowlist, broker as broker_mod, try_box

URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"
ORIGIN = "adopted:https://github.com/example/boxy"


class FakeDocker:
    def __init__(self, answers: dict | None = None) -> None:
        self.calls: list[list[str]] = []
        self.answers = answers or {}

    def __call__(self, args, **kw):
        a = list(args[1:])
        self.calls.append(a)
        if a[:2] == ["network", "inspect"] and a[-1] == "{{json .IPAM.Config}}":
            # D222: on Linux the box reads its inner network's gateways; as Docker 29 with inhibit_ipv4: none here
            return subprocess.CompletedProcess(args, 0, '[{"Subnet":"10.231.0.0/24"}]', "")
        for key, (code, out) in self.answers.items():
            if " ".join(a).startswith(key):
                return subprocess.CompletedProcess(args, code, out, "boom" if code else "")
        # D217: what the box made keeps the labels it was given; inspect answers with an ID (id-<name>) and them
        objects = self.__dict__.setdefault("objects", {})
        labels = dict(x.split("=", 1) for i, x in enumerate(a) if i and a[i - 1] == "--label" and "=" in x)
        if a[:1] in (["run"], ["create"]) and "--name" in a:
            objects[a[a.index("--name") + 1]] = labels
        elif a[1:2] == ["create"] and a[0] in ("network", "volume"):
            objects[a[-1]] = labels
        elif a[1:2] == ["inspect"] and a[0] in ("container", "network", "volume") and a[-1] in objects:
            lab = objects[a[-1]]
            keys = ("com.puffpai.buildbot", "com.puffpai.bot", "com.puffpai.package", "com.puffpai.install")
            head = a[-1] if a[0] == "volume" else f"id-{a[-1]}"
            return subprocess.CompletedProcess(args, 0, "\t".join([head] + [lab.get(k, "") for k in keys]), "")
        return subprocess.CompletedProcess(args, 0, "", "")

    def joined(self) -> list[str]:
        return [" ".join(c) for c in self.calls]


def _pins(folder: Path, **extra) -> None:
    (folder / ".buildbot").mkdir(parents=True, exist_ok=True)
    (folder / ".buildbot" / "pins.json").write_text(json.dumps({"schema": pins.SCHEMA, "origin": {"url": "", "commit": ""},
                                                                **extra}), encoding="utf-8")


# -- 1. a boxed try gives its lock ---------------------------------------------------------------------------------

def _venv(folder: Path, dists: dict) -> None:
    site = folder / ".venv" / "Lib" / "site-packages"
    for name, version in dists.items():
        d = site / f"{name}-{version}.dist-info"
        d.mkdir(parents=True)
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8")


def _report(scratch: Path, items: list) -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    env = {"sys_platform": "linux", "platform_machine": "x86_64", "python_version": "3.12", "implementation_name": "cpython"}
    (scratch / "pip-report-1.json").write_text(json.dumps({"install": items, "environment": env}), encoding="utf-8")


def _item(name, version, sha=None, url="https://files.example/x.whl", dir_info=None, direct=False):
    info: dict = {"url": url}
    if dir_info is not None:
        info["dir_info"] = dir_info
    else:
        info["archive_info"] = {"hashes": {"sha256": sha}} if sha else {}
    return {"metadata": {"name": name, "version": version}, "download_info": info, "is_direct": direct}


def test_a_report_from_the_box_names_paths_in_the_box_and_only_inside_the_app(tmp_path):
    app, scratch = tmp_path / "app", tmp_path / "s"
    (app / "wheels").mkdir(parents=True)
    _venv(app, {"flask": "3.0.3", "mine": "0.1", "local-whl": "1.0"})
    _report(scratch, [_item("flask", "3.0.3", "a" * 64),
                      _item("mine", "0.1", url="file:///app", dir_info={"editable": True}),
                      _item("local-whl", "1.0", "b" * 64, url="file:///app/wheels/l-1.0-py3-none-any.whl", direct=True)])
    lock = pins.pip_lock(app, scratch, box=True)
    assert lock["platform"]["sys_platform"] == "linux"                       # taken in the box, said so
    assert {"name": "mine", "version": "0.1", "local": ".", "editable": True} in lock["packages"]
    assert {"name": "local-whl", "version": "1.0", "sha256": "b" * 64, "path": "wheels/l-1.0-py3-none-any.whl"} \
        in lock["packages"]
    # A path outside /app, one that climbs out, or odd words in it: no entry, so the add stops.
    for url in ("file:///etc/passwd.whl", "file:///app/../etc/x.whl", "file:///app/x%20--index-url%20http://e/x.whl",
                "file:///C:/Users/x.whl"):
        _report(scratch, [_item("flask", "3.0.3", "a" * 64), _item("mine", "0.1", url="file:///app", dir_info={}),
                          _item("local-whl", "1.0", "b" * 64, url=url, direct=True)])
        with pytest.raises(pins.PinsError, match="no record of the exact files"):
            pins.pip_lock(app, scratch, box=True)
    # A name or version that is not plain words: no entry either.
    d = tmp_path / "app2" / ".venv" / "Lib" / "site-packages" / "evil-1.0.dist-info"
    d.mkdir(parents=True)
    (d / "METADATA").write_text("Metadata-Version: 2.1\nName: evil\nVersion: 1.0 --index-url=http://e\n", encoding="utf-8")
    _report(scratch, [_item("evil", "1.0 --index-url=http://e", "a" * 64)])
    with pytest.raises(pins.PinsError):
        pins.pip_lock(tmp_path / "app2", scratch, box=True)


def test_the_record_of_a_boxed_try_says_box_and_its_card_says_so(tmp_path):
    app, scratch = tmp_path / "app", tmp_path / "s"
    _venv(app, {"flask": "3.0.3"})
    _report(scratch, [_item("flask", "3.0.3", "a" * 64)])
    block = {"type": "command", "python": True, "setup": [["{python}", "-m", "pip", "install", "flask"]]}
    got = pins.take(app, scratch, block, url="https://github.com/x/y", box=True)
    assert got["box"] is True and got["pip"]["platform"]["sys_platform"] == "linux"
    assert pins.card(got)["box"] is True
    native = pins.take(app, scratch, {"type": "command"}, box=False)
    assert "box" not in native and "box" not in pins.card(native)          # a native try's card is as it was


def test_a_box_lock_replays_only_in_a_box_and_names_its_files_in_the_box(tmp_path):
    app = tmp_path / "app"
    plat = {"sys_platform": "linux", "platform_machine": "x86_64", "python_version": "3.12"}
    _pins(app, box=True, pip={"platform": plat, "packages": [
        {"name": "flask", "version": "3.0.3", "sha256": "a" * 64},
        {"name": "w", "version": "1.0", "sha256": "b" * 64, "path": "wheels/w-1.0-py3-none-any.whl"}]})
    r = pins.Replay.of(app, ORIGIN, app / ".buildbot", box={"platform": {**plat, "implementation_name": "cpython"}})
    step = r.steps(["{python}", "-m", "pip", "install", "-r", "requirements.txt"])[0]
    text = Path(step[-1]).read_text(encoding="utf-8")
    assert "flask==3.0.3 --hash=sha256:" in text and "/app/wheels/w-1.0-py3-none-any.whl --hash=sha256:" in text
    assert str(app) not in text                                              # never this computer's path in the box
    r.close()
    native = pins.Replay.of(app, ORIGIN, tmp_path / "t")                     # on this computer itself: refused
    if os.name == "nt":
        with pytest.raises(pins.PinsError, match="another kind of computer"):
            native.steps(["{python}", "-m", "pip", "install", "flask"])
    arm = pins.Replay.of(app, ORIGIN, tmp_path / "t", box={"platform": {**plat, "platform_machine": "aarch64"}})
    with pytest.raises(pins.PinsError, match="another kind of computer"):
        arm.steps(["{python}", "-m", "pip", "install", "flask"])


def test_a_lock_path_with_odd_words_is_refused_at_the_replay(tmp_path):
    app = tmp_path / "app"
    _pins(app, pip={"platform": pins.here(), "packages": [
        {"name": "w", "version": "1.0", "sha256": "b" * 64, "path": "w.whl --config-settings=x"}]})
    with pytest.raises(pins.PinsError, match="outside the app"):
        pins.Replay.of(app, ORIGIN, tmp_path / "t").steps(["{python}", "-m", "pip", "install", "w"])


def test_the_broker_gives_a_boxed_trys_pip_install_its_report_too(tmp_path, monkeypatch):
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    b = broker_mod.Broker(folder, tmp_path / "scratch", {"command_wait_s": 5, "long_command_s": 5,
                                                         "build_command_s": 5, "build_quiet_s": 5},
                          proxy_env={"HTTPS_PROXY": URL}, temp=tmp_path / "t")
    b.venv = {"x": 1}
    seen: list = []

    class Spy:
        def wrap(self, argv, cwd, env, **kw):
            seen.append(list(argv))
            return ["docker", "run", "x"], env, "c1"

        def remove(self, name):
            pass
    b.box = Spy()
    monkeypatch.setattr(broker_mod, "spawn", lambda *a, **k: None)
    py = str(allowlist.venv_python(folder))
    b.run(planned=allowlist.Plan("run", [py, "-m", "pip", "install", "flask"], folder, "python -m pip install flask"))
    assert seen and seen[0][-2] == "--report" and Path(seen[0][-1]).parent == tmp_path / "scratch"


def _box(tmp_path: Path, d: FakeDocker, **kw) -> try_box.Box:
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True, exist_ok=True)
    return try_box.Box(folder, "boxy", kw.pop("port", 18555), URL, bot="mybot", docker="docker", runner=d,
                       scratch=tmp_path / "scratch", **kw)


def test_pips_report_comes_out_of_the_box_through_its_own_empty_folder_only(tmp_path):
    d = FakeDocker()
    box = _box(tmp_path, d)
    box.venv_ready = True
    (tmp_path / "scratch").mkdir()
    target = tmp_path / "scratch" / "pip-report-7.json"
    argv, env, name = box.wrap([str(allowlist.venv_python(box.folder)), "-m", "pip", "install", "x", "--report",
                                str(target)], box.folder, {})
    assert argv[-2:] == ["--report", "/pp-report/report.json"]
    binds = [a for a in argv if a.startswith("type=bind")]
    rep = [a for a in binds if a.endswith("target=/pp-report")]
    assert len(rep) == 1 and "box-report-" in rep[0]
    folder = Path(rep[0].split("source=", 1)[1].split(",target=")[0])
    (folder / "report.json").write_text('{"install": []}', encoding="utf-8")
    box.remove(name)
    assert target.read_text(encoding="utf-8") == '{"install": []}' and not folder.exists()
    # The report flag is the Core's only when it is last and names the scratch: the try's own stays as it is.
    argv, _e, _n = box.wrap([str(allowlist.venv_python(box.folder)), "-m", "pip", "install", "--report",
                             "/app/mine.json", "x"], box.folder, {})
    assert "/pp-report/report.json" not in argv and not any(a.endswith("target=/pp-report") for a in argv)


def test_a_report_that_is_not_a_plain_small_file_is_not_kept(tmp_path, monkeypatch):
    out = tmp_path / "scratch"
    out.mkdir()
    folder = out / "box-report-1"
    (folder / "report.json").mkdir(parents=True)                             # a folder in its place
    assert try_box.Box.take_report(folder, out / "pip-report-1.json") is False and not folder.exists()
    folder.mkdir()
    (folder / "report.json").write_bytes(b"x" * 10)
    monkeypatch.setattr(try_box, "REPORT_MAX", 5)
    assert try_box.Box.take_report(folder, out / "pip-report-2.json") is False
    assert not (out / "pip-report-2.json").exists()


def test_what_the_box_installs_lands_where_the_core_reads_it(tmp_path):
    d = FakeDocker()
    box = _box(tmp_path, d)
    site = box.folder / ".venv" / "Lib" / "site-packages" if os.name == "nt" else \
        box.folder / ".venv" / "lib" / "python3.11" / "site-packages"
    site.mkdir(parents=True)
    assert box.venv({"ok": True, "said": ""}).get("ok") and box.venv_ready
    argv, _env, _ = box.wrap([str(allowlist.venv_python(box.folder)), "a.py"], box.folder, {})
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
    assert f"type=bind,source={site},target={try_box.SITE}" in mounts           # the host .venv's site-packages
    assert f"type=volume,source={box.venv_vol},target=/app/.venv" in mounts
    assert not any("node_modules" in m for m in mounts)                         # node_modules: the folder's own
    venv = next(c for c in d.joined() if "-m venv" in c)
    assert venv.endswith("-I -m venv --clear --without-pip /app/.venv") and "site-packages" not in venv


# -- 2. the installed app's box -------------------------------------------------------------------------------------

def test_an_installed_apps_box_has_the_trys_limits_its_own_names_and_its_folders_only(tmp_path):
    d = FakeDocker()
    data = tmp_path / "data" / "boxy"
    data.mkdir(parents=True)
    box = _box(tmp_path, d, kind="app", data=data, pull=False)
    (box.folder / ".buildbot").mkdir()
    box.up()
    calls = d.joined()
    assert all("ppbox-" not in c for c in calls) and any(c.endswith("ppapp-boxy-in") for c in calls)
    for c in [c for c in calls if c.startswith(("network create", "volume create", "run "))]:
        assert "com.puffpai.try=1" not in c and "com.puffpai.package=boxy" in c and "com.puffpai.bot=mybot" in c
    assert any("network create --internal" in c for c in calls)
    box.venv_ready = True
    argv, env, name = box.run_argv(try_box.PYTHON_IMAGE, ["/app/.venv/bin/python"], ["app.py"], "/app", {"PATH": "h"},
                                   port=18555, server=True, extra={"PUFFPAI_TOKEN": "tok-secret", "MY_SET": "1"})
    line = " ".join(argv)
    for must in ("--cap-drop ALL", "--security-opt no-new-privileges:true", "--pids-limit 512", "--memory 2g",
                 "--pull never", f"--network {box.inner}", "com.puffpai.role=app", "-e PUFFPAI_TOKEN", "-e MY_SET"):
        assert must in line, must
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
    assert f"type=bind,source={box.folder},target=/app" in mounts
    assert f"type=bind,source={box.folder / '.buildbot'},target=/app/.buildbot,readonly" in mounts
    assert f"type=bind,source={data},target=/data" in mounts
    assert len([m for m in mounts if m.startswith("type=bind")]) == 3          # nothing else of this computer
    assert "tok-secret" not in line and "s3cret" not in line and env["PUFFPAI_TOKEN"] == "tok-secret"
    assert name.startswith("ppapp-boxy-c")


def test_an_installed_apps_start_never_downloads(tmp_path):
    d = FakeDocker({"image inspect": (1, "")})
    box = _box(tmp_path, d, kind="app", pull=False)
    with pytest.raises(try_box.BoxError, match="nothing is downloaded when an app starts"):
        box.up()
    assert not any(c.startswith("pull") for c in d.joined())


def test_only_its_own_python_node_npm_and_npx_run_in_its_box():
    vals = {"port": "1", "python": "/app/.venv/bin/python", "node": "node", "data": "/data", "pkg": "/app"}
    assert box_app.command(["{python}", "app.py", "--data", "{data}"], vals, True) == (
        try_box.PYTHON_IMAGE, ["/app/.venv/bin/python"], ["app.py", "--data", "/data"])
    assert box_app.command(["npm", "ci"], vals, False)[1:] == (["npm"], ["ci"])
    assert box_app.command(["{node}", "index.js"], vals, False)[:2] == (try_box.NODE_IMAGE, ["node"])
    for bad in (["bash", "-c", "id"], [r"C:\Users\x\evil.exe"], ["cmd.exe", "/c", "dir"], ["{pkg}/run.sh"]):
        with pytest.raises(try_box.BoxError):
            box_app.command(bad, vals, True)


def test_which_apps_run_in_a_box(tmp_path):
    folder = tmp_path / "p"
    folder.mkdir()
    reg = SimpleNamespace(get=lambda id: {"origin": ORIGIN})
    s = SimpleNamespace(registry=reg)
    assert box_app.wanted(s, "p", folder) is False                         # no record: as before
    _pins(folder, box=True)
    assert box_app.wanted(s, "p", folder) is True
    (folder / ".buildbot" / "pins.json").write_text("{not json", encoding="utf-8")
    assert box_app.wanted(s, "p", folder) is True                          # unreadable: never as her
    assert box_app.wanted(SimpleNamespace(registry=SimpleNamespace(get=lambda id: {"origin": "store:verified"})),
                          "p", folder) is False                            # another origin's file is never read
    (folder / ".buildbot" / "pins.json").unlink()
    assert box_app.wanted(s, "p", folder) is False
    box_app._LIVE[box_app._key(folder)] = object()                         # its box is up: boxed, record or not
    try:
        assert box_app.wanted(s, "p", folder) is True
    finally:
        box_app._LIVE.pop(box_app._key(folder), None)


# -- Steward: never as her ---------------------------------------------------------------------------------------------

@pytest.fixture
def boxed_steward(tmp_path, monkeypatch):
    from puffpai_core.api.auth import TokenStore
    from puffpai_core.packages.installs import Installs
    from puffpai_core.registry import Registry
    state = tmp_path / "bot"
    state.mkdir()
    reg = Registry(state / "registry.db")
    installs = Installs(state)
    s = steward_mod.Steward(state, reg, TokenStore(state / "tokens.db"), installs)
    s.proxy_env = lambda id, phase: {"HTTPS_PROXY": URL, "HTTP_PROXY": URL}
    s.docker_wall_kw = lambda id: {"host_proxy_port": 8421}
    folder = state / "packages" / "boxy"
    folder.mkdir(parents=True)
    (folder / "app.py").write_text("print(1)\n", encoding="utf-8")
    man = {"schema": "puffpai-package/1", "id": "boxy", "kind": "app", "name": "Boxy", "version": "1.0.0",
           "origin": ORIGIN, "run": {"default": {"type": "command", "start": ["{python}", "app.py"],
                                                 "env": {"PORT": "{port}", "HOST": "127.0.0.1", "WHERE": "{data}"}}}}
    _pins(folder, box=True)
    (folder / ".buildbot" / "puffpai.json").write_text(json.dumps(man), encoding="utf-8")
    installs.set("boxy", folder, False, "test")
    from puffpai_core.registry.store import row_from_manifest
    reg.add(row_from_manifest(man, ORIGIN, status="stopped", data_dir=str(state / "data" / "boxy"),
                              yes_record="c", manifest_sha="0" * 64))
    monkeypatch.setattr(s, "manifest", lambda id: man)
    native: list = []
    monkeypatch.setattr(jobs.Job, "spawn", classmethod(lambda cls, argv, *a, **k: native.append(argv) or
                                                       SimpleNamespace(contained=True, alive=lambda: True, pid=1,
                                                                       terminate=lambda: True, close=lambda: None,
                                                                       pids=lambda: [1], proc=SimpleNamespace(poll=lambda: None))))
    return SimpleNamespace(s=s, folder=folder, man=man, native=native, state=state)


def test_a_boxed_app_does_not_start_without_docker_and_never_as_her(boxed_steward, monkeypatch):
    w = boxed_steward
    monkeypatch.setattr(try_box, "engine", lambda **k: try_box.NOT_ANSWERING)
    with pytest.raises(StewardError, match="Start Docker to run this app"):
        w.s.start("boxy")
    assert w.native == []                                                   # nothing ran on this computer


def test_a_boxed_app_starts_in_its_box_and_stop_takes_the_box_away(boxed_steward, monkeypatch):
    w = boxed_steward
    d = FakeDocker()
    monkeypatch.setattr(try_box, "engine", lambda **k: "")
    monkeypatch.setattr(try_box, "_run", d)
    monkeypatch.setattr(steward_mod.time, "sleep", lambda s: None)
    w.s.start("boxy")
    assert len(w.native) == 1
    argv = w.native[0]
    line = " ".join(argv)
    assert argv[1:3] == ["run", "--rm"] and "--cap-drop ALL" in line and "-e HOST=0.0.0.0" in line
    assert "HOST=127.0.0.1" not in line and "-e WHERE" in line and "s3cret" not in line
    assert argv[-2:] == [box_app.SYS_PYTHON, "app.py"] or argv[-2:] == ["/app/.venv/bin/python", "app.py"]
    r = w.s.info("boxy")
    assert isinstance(r, Running) and r.box is not None and box_app.live(w.folder) is r.box
    w.s.stop("boxy")
    joined = d.joined()
    assert f"network rm id-{r.box.inner}" in joined and f"rm -f id-{r.box.gate}" in joined   # D217: by ID
    assert box_app.live(w.folder) is None


def test_a_boxed_apps_health_command_runs_in_its_box_or_not_at_all(boxed_steward, monkeypatch):
    w = boxed_steward
    ran: list = []
    monkeypatch.setattr(jobs, "run", lambda argv, *a, **k: ran.append(argv) or 0)
    assert w.s.run_check_command("boxy", ["{python}", "check.py"]) == 1        # not running: not run at all
    assert ran == []


def test_a_boxed_tools_app_answers_only_from_its_box(tmp_path, monkeypatch):
    from puffpai_core.zone2 import mcp
    folder = tmp_path / "p"
    folder.mkdir()
    _pins(folder, box=True)
    man = {"name": "Tools", "abilities": {"mcp": {"transport": "stdio", "command": ["{python}", "server.py"]}},
           "run": {"default": {"type": "command", "python": True}}}
    row = {"id": "p", "name": "Tools", "origin": ORIGIN}
    with pytest.raises(mcp.McpError, match="not running now"):
        mcp.target_for(row, man, "tok", folder)
    d = FakeDocker()
    box = try_box.Box(folder, "pp", None, URL, bot="b", docker="docker", runner=d, kind="app")
    box.venv_ready = True
    monkeypatch.setitem(box_app._LIVE, box_app._key(folder), box)
    t = mcp.target_for(row, man, "tok", folder)
    assert t.command == "docker" and t.args[:2] == ["run", "--rm"] and "-i" in t.args
    assert t.args[-2:] == ["/app/.venv/bin/python", "server.py"] and "-e" in t.args and "PUFFPAI_TOKEN" in t.args
    env = t.start_env()
    assert env["HTTPS_PROXY"].endswith("@pp-gate:3128") and "s3cret" not in " ".join(t.args)
    native = {"name": "N", "abilities": {"mcp": {"transport": "stdio", "command": ["{python}", "server.py"]}}}
    other = tmp_path / "n"
    other.mkdir()
    assert mcp.target_for({"id": "n", "name": "N", "origin": ORIGIN}, native, "tok", other).command != "docker"


# -- the cards ----------------------------------------------------------------------------------------------------------

def test_the_install_card_says_the_box_for_a_boxed_app_and_as_her_otherwise():
    base = {"name": "aa", "kind": "app", "origin": "adopted:https://github.com/x/aa", "drawbridge": {"line": "ok"}}
    boxed = shown._package_lines({**base, "pins": {"url": "", "commit": "", "pip": 3, "npm": None, "box": True}})
    assert box_app.CARD_LINE in boxed and shown.RUNS_HERE not in boxed
    dl = next(ln for ln in boxed if ln.startswith("To set this app up, Docker downloads its box's parts"))
    assert shown.DOCKER_OUTSIDE in dl
    assert shown.RUNS_HERE in shown._package_lines({**base, "pins": {"url": "", "commit": "", "pip": 3, "npm": None}})
    assert "as you" not in find.TRY_BOX and "Docker box too" in find.TRY_BOX
    assert "as you" not in try_box.KEPT_RUNS_HERE
