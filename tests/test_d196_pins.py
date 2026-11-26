"""D196: what a try ran is what gets installed, and what starts is what was installed.

1. The commit a try cloned is recorded and shown on the card; the install never clones again (a HEAD moved after the
   try is not what gets installed).
2. The dependency lock is taken from what the try's pip really installed (its own ``--report``), and setup replays
   only from it: ``--require-hashes``. A swapped archive (same name and version, other bytes) stops the install and
   nothing stays.
3. A code file changed, added or removed after setup is caught before the next start; an update refreshes the record.

Real pip runs here offline: a tiny wheel made in the test, served from a folder (no network).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conftest import HELLO, yes
from puffpai_core.consent.shown import view
from puffpai_core.packages import pins
from puffpai_core.steward import StewardError

URL = "https://github.com/example/hello-page"
WIN = os.name == "nt"


def wheel(where: Path, name: str = "tinypkg", version: str = "1.0", body: str = "X = 1\n") -> Path:
    """A pure-Python wheel written by hand (what an index would serve)."""
    where.mkdir(parents=True, exist_ok=True)
    path = where / f"{name}-{version}-py3-none-any.whl"
    di = f"{name}-{version}.dist-info"
    files = {f"{name}.py": body.encode(), f"{di}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode(),
             f"{di}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    lines = [f"{k},sha256={base64.urlsafe_b64encode(hashlib.sha256(v).digest()).rstrip(b'=').decode()},{len(v)}"
             for k, v in files.items()] + [f"{di}/RECORD,,"]
    files[f"{di}/RECORD"] = ("\n".join(lines) + "\n").encode()
    with zipfile.ZipFile(path, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- 1. the commit -----------------------------------------------------------------------------------------------

def test_head_commit_reads_git_files_only(tmp_path):
    a, b = "a" * 40, "b" * 40
    git = tmp_path / "c" / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "refs" / "heads" / "main").write_text(a + "\n", encoding="utf-8")
    assert pins.head_commit(tmp_path / "c") == a
    (git / "refs" / "heads" / "main").unlink()
    (git / "packed-refs").write_text(f"# pack-refs\n{b} refs/heads/main\n", encoding="utf-8")
    assert pins.head_commit(tmp_path / "c") == b
    (git / "HEAD").write_text(a.upper() + "\n", encoding="utf-8")            # detached
    assert pins.head_commit(tmp_path / "c") == a
    for bad in ("ref: ../../etc\n", "not a commit\n", "ref: refs/heads/../../x\n"):
        (git / "HEAD").write_text(bad, encoding="utf-8")
        assert pins.head_commit(tmp_path / "c") == ""
    assert pins.head_commit(tmp_path / "nothing") == ""


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=str(cwd), env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_a_head_moved_after_the_try_is_not_what_gets_installed(tmp_path, state):
    from test_i2a_part_c import RealPackages, _adopted_manifest, _plan_yes, _try_that_served
    from toolsmith_fakes import World
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "README.md").write_text("# Hello Page\n\nA tiny page of today's notes.\n", encoding="utf-8")
    (origin / "index.html").write_text("<!doctype html><title>Hello</title><p>tried</p>\n", encoding="utf-8")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "tried")
    tried = _git(origin, "rev-parse", "HEAD")

    ports = RealPackages(tmp_path)
    w = World(tmp_path, state, ports=ports)
    ports.attach(w.core, w.registry, state)
    w.core.packages.start_after_install = False

    def clone(url, dest):                                   # the broker's own clone, from a local origin
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--single-branch", "--no-tags",
                        origin.as_uri(), str(dest)], check=True, capture_output=True)
        return ""
    ports.fetch_repo = clone
    try:
        b, link, try_id, rec = _try_that_served(w)
        assert rec.commit == tried and not (rec.folder / ".git" / "HEAD").read_text().startswith(tried)
        # The project moves on while the try waits for its add: a new HEAD with other code.
        (origin / "index.html").write_text("<!doctype html><p>LATER, never tried</p>\n", encoding="utf-8")
        _git(origin, "commit", "-q", "-am", "later")
        assert _git(origin, "rev-parse", "HEAD") != tried
        _plan_yes(w, b)
        got = link.try_add(try_id, "local", _adopted_manifest(rec.pkg_id))
        assert got.get("ok"), got
        card = w.core.consent.get(got["consent_id"])["card"]
        assert card["pins"]["commit"] == tried and card["pins"]["url"] == URL
        assert f"at commit {tried[:12]}, the one Toolsmith tried" in " ".join(view(card)["lines"])
        assert w.core.packages.wait(got["consent_id"], 300)["status"] == "installed"
        final = state / "packages" / rec.pkg_id
        assert "tried" in (final / "index.html").read_text(encoding="utf-8")
        assert json.loads((final / ".buildbot" / "pins.json").read_text(encoding="utf-8"))["origin"]["commit"] == tried
    finally:
        w.host.stop(timeout=10)
        w.core.steward.stop_all(remember=False)


# -- 2. the lock: taken from the try ------------------------------------------------------------------------------

def test_the_report_flag_goes_only_on_the_trys_own_pip_install(tmp_path):
    own = tmp_path / ".venv" / "Scripts" / "python.exe"
    got = pins.with_report([str(own), "-m", "pip", "install", "x"], own, tmp_path / "s")
    assert got[:5] == [str(own), "-m", "pip", "install", "x"] and got[5] == "--report"
    assert Path(got[6]).parent == tmp_path / "s" and Path(got[6]).name.startswith("pip-report-")
    for other in ([str(own), "-m", "pip", "list"], [str(own), "app.py"], ["node", "x.js"],
                  [str(tmp_path / "other" / "python.exe"), "-m", "pip", "install", "x"]):
        assert pins.with_report(other, own, tmp_path / "s") == other


def _fake_venv(folder: Path, dists: dict) -> None:
    site = folder / ".venv" / "Lib" / "site-packages"
    for name, version in dists.items():
        d = site / f"{name}-{version}.dist-info"
        d.mkdir(parents=True)
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="utf-8")


def _report(scratch: Path, items: list, n: int = 1) -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    env = pins.here()
    (scratch / f"pip-report-{n}.json").write_text(json.dumps({"install": items, "environment": env}), encoding="utf-8")


def _item(name, version, sha256=None, url="https://files.example/x.whl", dir_info=None, direct=False):
    info = {"url": url}
    if dir_info is not None:
        info["dir_info"] = dir_info
    elif sha256:
        info["archive_info"] = {"hashes": {"sha256": sha256}}
    else:
        info["archive_info"] = {}
    return {"metadata": {"name": name, "version": version}, "download_info": info, "is_direct": direct}


def test_every_part_in_the_venv_needs_the_archive_hash_the_try_used(tmp_path):
    app, scratch = tmp_path / "app", tmp_path / "scratch"
    bundled = pins._bundled()
    _fake_venv(app, {"Flask": "3.0.0", "my_tool": "0.1", **({"pip": bundled["pip"]} if "pip" in bundled else {})})
    _report(scratch, [_item("flask", "3.0.0", "a" * 64),
                      _item("my-tool", "0.1", url=app.resolve().as_uri(), dir_info={"editable": True})])
    lock = pins.pip_lock(app, scratch)
    assert {"name": "flask", "version": "3.0.0", "sha256": "a" * 64} in lock["packages"]
    assert {"name": "my-tool", "version": "0.1", "local": ".", "editable": True} in lock["packages"]
    assert lock["platform"]["sys_platform"] == sys.platform
    # A part with no hash pip vouched for, a version the report never installed, or a folder outside the app: no.
    for items in ([_item("flask", "3.0.0")], [_item("flask", "2.0.0", "a" * 64)],
                  [_item("flask", "3.0.0", "a" * 64),
                   _item("my-tool", "0.1", url=tmp_path.resolve().as_uri(), dir_info={})]):
        shutil.rmtree(scratch)
        _report(scratch, items)
        with pytest.raises(pins.PinsError) as e:
            pins.pip_lock(app, scratch)
        assert "no record of the exact files" in str(e.value)


def _npm_tree(app: Path, lock_entries: dict, made_entries: dict | None = None) -> None:
    (app / "node_modules").mkdir(parents=True, exist_ok=True)
    (app / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": {"": {}, **lock_entries}}),
                                           encoding="utf-8")
    (app / "node_modules" / ".package-lock.json").write_text(
        json.dumps({"lockfileVersion": 3, "packages": made_entries if made_entries is not None else lock_entries}),
        encoding="utf-8")


def test_the_npm_lock_must_be_whole_and_say_what_npm_installed(tmp_path):
    app = tmp_path / "app"
    good = {"node_modules/a": {"version": "1.0.0", "integrity": "sha512-AAAA"},
            "node_modules/local": {"link": True}}
    _npm_tree(app, good)
    got = pins.npm_lock(app, "")
    assert got["lock"] == "package-lock.json" and got["packages"] == 2 and got["sha256"] == sha(app / "package-lock.json")
    _npm_tree(app, {"node_modules/a": {"version": "1.0.0"}})
    with pytest.raises(pins.PinsError, match="no fingerprint"):
        pins.npm_lock(app, "")
    _npm_tree(app, good, {"node_modules/a": {"version": "1.0.1", "integrity": "sha512-BBBB"}})
    with pytest.raises(pins.PinsError, match="does not say what npm put"):
        pins.npm_lock(app, "")
    (app / "node_modules" / ".package-lock.json").unlink()
    with pytest.raises(pins.PinsError, match="no lock file"):
        pins.npm_lock(app, "")


# -- 2. the lock: replayed at setup ----------------------------------------------------------------------------------

def _replay(tmp_path, pip=None, npm=None, origin=f"adopted:{URL}"):
    app = tmp_path / "app"
    (app / ".buildbot").mkdir(parents=True, exist_ok=True)
    data = {"schema": pins.SCHEMA, "origin": {"url": URL, "commit": "c" * 40}}
    if pip is not None:
        data["pip"] = {"platform": pins.here(), "packages": pip}
    if npm is not None:
        data["npm"] = npm
    (app / ".buildbot" / "pins.json").write_text(json.dumps(data), encoding="utf-8")
    return pins.Replay.of(app, origin, tmp_path / "tmp"), app


def test_pip_steps_replay_from_the_lock_with_their_own_flags_kept(tmp_path):
    r, app = _replay(tmp_path, pip=[{"name": "flask", "version": "3.0.0", "sha256": "a" * 64}])
    (app / "src").mkdir()
    first = r.steps(["{python}", "-m", "pip", "install", "--only-binary", ":all:", "-r", "requirements.txt", "flask"])
    assert len(first) == 1 and r.pinned_step
    step = first[0]
    assert step[:6] == ["{python}", "-m", "pip", "install", "--only-binary", ":all:"]
    assert step[6:9] == ["--require-hashes", "--no-deps", "-r"] and "requirements.txt" not in step and "flask" not in step
    assert Path(step[9]).read_text(encoding="utf-8") == f"flask==3.0.0 --hash=sha256:{'a' * 64}\n"
    # A later pip step: the lock covered it; only the app's own folder is installed, with no deps fetched.
    assert r.steps(["{python}", "-m", "pip", "install", "--upgrade", "pip"]) == []
    assert r.steps(["{python}", "-m", "pip", "install", "-e", "src"]) == [
        ["{python}", "-m", "pip", "install", "--no-deps", "-e", "src"]]
    lockfile = Path(step[9])
    r.close()
    assert not lockfile.exists()
    # Not an install step: as it is.
    assert r.steps(["{python}", "manage.py", "migrate"]) == [["{python}", "manage.py", "migrate"]]


@pytest.mark.parametrize("target", ["git+https://github.com/x/y", "x @ https://evil.example/x.whl", "../outside",
                                    "C:/elsewhere", "file:///C:/x.whl"])
def test_a_pinned_pip_step_never_installs_from_outside_the_app(tmp_path, target):
    r, _app = _replay(tmp_path, pip=[])
    with pytest.raises(pins.PinsError):
        r.steps(["{python}", "-m", "pip", "install", "-e", target])


def test_no_record_and_another_computer_refuse(tmp_path):
    r, _app = _replay(tmp_path)                                         # adopted, pins with no pip lock
    with pytest.raises(pins.PinsError, match="no record"):
        r.steps(["{python}", "-m", "pip", "install", "flask"])
    with pytest.raises(pins.PinsError, match="no record"):
        r.steps(["npm", "install"])
    r, app = _replay(tmp_path, pip=[])
    data = json.loads((app / ".buildbot" / "pins.json").read_text(encoding="utf-8"))
    data["pip"]["platform"] = {"sys_platform": "linux", "platform_machine": "x86_64", "python_version": "3.11"}
    if sys.platform == "linux":
        data["pip"]["platform"]["sys_platform"] = "darwin"
    (app / ".buildbot" / "pins.json").write_text(json.dumps(data), encoding="utf-8")
    r = pins.Replay.of(app, f"adopted:{URL}", tmp_path / "tmp")
    with pytest.raises(pins.PinsError, match="another kind of computer"):
        r.steps(["{python}", "-m", "pip", "install", "flask"])
    # Any other origin: a pins.json it ships is never read, and its steps run as they are.
    r = pins.Replay.of(app, "local:C:/x", tmp_path / "tmp")
    assert r.steps(["{python}", "-m", "pip", "install", "flask"]) == [["{python}", "-m", "pip", "install", "flask"]]


def test_npm_install_replays_as_npm_ci_from_the_tried_lock(tmp_path):
    lock = tmp_path / "app" / "package-lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text('{"lockfileVersion": 3, "packages": {}}', encoding="utf-8")
    r, app = _replay(tmp_path, npm=[{"cwd": "", "lock": "package-lock.json", "sha256": sha(lock), "packages": 0}])
    assert r.steps(["npm", "--ignore-scripts", "install", "left-pad", "--omit", "dev"]) == [
        ["npm", "ci", "--ignore-scripts", "--omit", "dev"]]
    assert r.steps(["npm", "i"]) == []                                  # once per folder
    lock.write_text('{"lockfileVersion": 3, "packages": {"x": {}}}', encoding="utf-8")
    r, _app = _replay(tmp_path, npm=[{"cwd": "", "lock": "package-lock.json", "sha256": "0" * 64, "packages": 0}])
    with pytest.raises(pins.PinsError, match="not the one the try used"):
        r.steps(["npm", "install"])
    assert pins.Replay.of(app, f"adopted:{URL}", tmp_path).steps(["npm", "run", "build"]) == [["npm", "run", "build"]]


# -- 2. real pip, through the real Package Manager and Steward (offline) -----------------------------------------

def _adopted_app(tmp_path: Path, index: Path, locked: Path) -> Path:
    """An adopted app as Toolsmith's add leaves it: its manifest and pins in .buildbot (the Core's), a setup step that
    installs tinypkg from *index* (the stand-in for the internet), the lock naming *locked*'s hash."""
    app = tmp_path / "src" / "pinned-app"
    (app / ".buildbot").mkdir(parents=True)
    (app / "serve.py").write_text("import tinypkg\nprint(tinypkg.X)\n", encoding="utf-8")
    block = {"type": "command", "python": True, "start": ["{python}", "serve.py"],
             "setup": [["{python}", "-m", "pip", "install", "--no-index", "--find-links", str(index), "tinypkg"]]}
    manifest = {"schema": "puffpai-package/1", "id": "pinned-app", "kind": "app", "name": "Pinned App",
                "version": "0.1.0", "description": "A test app.", "author": "example", "license": "MIT",
                "origin": f"adopted:{URL}", "run": {"windows": block, "default": block},
                "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
                "ui": {"pages": [{"id": "main", "title": "Pinned App", "url": "http://127.0.0.1:{port}/",
                                  "show": "new_tab"}]},
                "consent": "Pinned App is an outside app. It runs as you."}
    (app / ".buildbot" / "puffpai.json").write_text(json.dumps(manifest), encoding="utf-8")
    data = {"schema": pins.SCHEMA, "origin": {"url": URL, "commit": "d" * 40},
            "pip": {"platform": pins.here(), "packages": [{"name": "tinypkg", "version": "1.0", "sha256": sha(locked)}]}}
    (app / ".buildbot" / "pins.json").write_text(json.dumps(data), encoding="utf-8")
    return app


def test_the_tried_archive_installs_and_a_swapped_one_installs_nothing(core, drawbridge, tmp_path, state, monkeypatch):
    core.packages.start_after_install = False
    tried = wheel(tmp_path / "tried")
    index = tmp_path / "index"
    shutil.copytree(tried.parent, index)
    # 11-12 (lane t11-vfb): the replay drops the step's own --no-index and --find-links (nothing from the step says
    # where files come from), so the stand-in for the internet is this computer's own pip settings now.
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(index))
    app = _adopted_app(tmp_path, index, tried)
    staged = core.packages.add(str(app), adopted=URL)
    assert staged["card"]["pins"] == {"url": URL, "commit": "d" * 40, "pip": 1, "npm": None}
    lines = " ".join(view(staged["card"])["lines"])
    assert "pinned to the exact files its try installed (1 Python)" in lines and "dddddddddddd" in lines
    assert yes(core, staged)["status"] == "installed"
    final = state / "packages" / "pinned-app"
    assert list((final / ".venv" / "Lib" / "site-packages").glob("tinypkg-1.0.dist-info")) or \
        list((final / ".venv").glob("lib/python*/site-packages/tinypkg-1.0.dist-info"))
    assert core.packages.remove("pinned-app", keep_data="delete")["removed"]

    # Same name, same version, other bytes on "the internet": refused, and nothing of it stays.
    shutil.rmtree(index)
    wheel(index, body="X = 2  # not what was tried\n")
    assert sha(next(index.glob("*.whl"))) != sha(tried)
    staged = core.packages.add(str(app), adopted=URL)
    result = yes(core, staged)
    assert result["status"] == "failed" and result["problems"] == [pins.PIN_MISMATCH], result
    assert core.registry.get("pinned-app") is None and not final.exists()
    assert core.installs.get("pinned-app") is None


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_try_records_the_hash_pip_really_used(tmp_path, state):
    """A real try: its own .venv with pip, a wheel inside the download installed with the try's pip; the add writes
    pins.json from pip's own report."""
    from test_d61_allowlist import _checked
    from test_i2a_part_c import _adopted_manifest
    from toolsmith_fakes import World
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Hello Page\n\nA page.\n", encoding="utf-8")
    shipped = wheel(repo / "wheels")
    w = World(tmp_path, state)
    try:
        _b, link, try_id, rec = _checked(w, repo)
        assert link.try_run(try_id, {"program": "python", "args": ["-m", "venv", ".venv"]})["ok"]
        rel = f"wheels/{shipped.name}"
        got = link.try_run(try_id, {"program": ".venv/Scripts/python" if WIN else ".venv/bin/python",
                                    "args": ["-m", "pip", "install", rel]})
        assert got["ok"], got
        assert list(rec.scratch.glob("pip-report-*.json"))
        manifest = _adopted_manifest(rec.pkg_id, setup=[["{python}", "-m", "pip", "install", rel]])
        assert link.try_add(try_id, "local", manifest).get("ok")
        staged = w.ports.pm[next(iter(w.ports.pm))]["staged"]
        data = json.loads((staged / ".buildbot" / "pins.json").read_text(encoding="utf-8"))
        assert {"name": "tinypkg", "version": "1.0", "sha256": sha(shipped), "path": rel} in data["pip"]["packages"]
    finally:
        w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_whose_venv_holds_a_part_pip_did_not_report_is_not_added(tmp_path, state):
    from test_d61_allowlist import _checked
    from test_i2a_part_c import _adopted_manifest
    from toolsmith_fakes import World, make_venv
    w = World(tmp_path, state)
    try:
        _b, link, try_id, rec = _checked(w, HELLO)
        make_venv(link, try_id)
        _fake_venv(rec.folder, {"sneaky": "9.9"})              # written there with no pip install of the try
        manifest = _adopted_manifest(rec.pkg_id, setup=[["{python}", "-m", "pip", "install", "sneaky"]])
        got = link.try_add(try_id, "local", manifest)
        assert not got.get("ok") and "sneaky 9.9" in got["said"], got
        assert not w.ports.pm
    finally:
        w.host.stop(timeout=10)


# -- 3. the start check -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rel,code", [
    ("app.py", True), ("web/main.js", True), ("bin/run", True), ("x.pyc", True), ("site/index.HTML", True),
    ("package.json", True), ("requirements-dev.txt", True), ("Dockerfile", True), ("docker-compose.override.yml", True),
    (".buildbot/pins.json", True), (".buildbot/puffpai.json", True), (".buildbot/compose.puffpai.yml", False),
    ("data/app.db", False), ("logs/app.log", False), ("notes.md", False),
    # 11-12 (lane t11-vfb, the closed rule): settings a program reads (.env can set NODE_OPTIONS or PYTHONPATH; YAML can
    # name code to load) are watched now.
    ("config.yaml", True), (".env", True),
    ("pic.png", False), ("settings.json", False)])
def test_what_counts_as_code(rel, code):
    assert pins.is_code(rel) is code


def test_the_start_check_names_the_file_and_ignores_data(tmp_path, state):
    app = tmp_path / "app"
    for rel in ("app.py", "lib/util.py", "data/app.db", ".venv/Lib/site-packages/x.py", "node_modules/a/i.js",
                "lib/__pycache__/util.cpython-311.pyc"):
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        (app / rel).write_text("1\n", encoding="utf-8")
    assert pins.start_check(state, "x", app) == ("", True)          # installed before D196: recorded now
    assert pins.start_check(state, "x", app) == ("", False)
    # Data, and the folders the lock or Python's cache own: not checked (the honest limit, D196).
    for rel in ("data/app.db", ".venv/Lib/site-packages/x.py", "node_modules/a/i.js", "lib/__pycache__/util.cpython-311.pyc"):
        (app / rel).write_text("2\n", encoding="utf-8")
    (app / "data" / "new.db").write_text("3\n", encoding="utf-8")
    assert pins.start_check(state, "x", app) == ("", False)
    for change, words in ((lambda: (app / "lib" / "util.py").write_text("evil\n"), "lib/util.py changed"),
                          (lambda: (app / "plugin.py").write_text("evil\n"), "plugin.py was added"),
                          (lambda: (app / "app.py").unlink(), "app.py was removed")):
        pins.record(state, "x", app)
        change()
        why, _ = pins.start_check(state, "x", app)
        assert words in why and "not started" in why


def test_a_changed_code_file_after_install_is_caught_at_start(core, drawbridge, hello_copy, state):
    core.packages.start_after_install = False
    assert yes(core, core.packages.add(str(hello_copy)))["status"] == "installed"
    folder = state / "packages" / "hello-tool"
    (folder / "server.py").write_text((folder / "server.py").read_text(encoding="utf-8") + "\n# changed\n",
                                      encoding="utf-8")
    with pytest.raises(StewardError) as e:
        core.steward.start("hello-tool")
    assert "server.py changed" in str(e.value)
    row = core.registry.get("hello-tool")
    assert row["status"] == "broken" and "server.py changed" in row["health"]["reason"]
    assert not core.steward.alive("hello-tool")


def test_an_update_refreshes_the_record_and_still_starts(core, drawbridge, hello_copy, state):
    core.packages.start_after_install = False
    assert yes(core, core.packages.add(str(hello_copy)))["status"] == "installed"
    (hello_copy / "server.py").write_text((hello_copy / "server.py").read_text(encoding="utf-8") + "\n# v2\n",
                                          encoding="utf-8")
    data = json.loads((hello_copy / "puffpai.json").read_text(encoding="utf-8"))
    data["version"] = "1.1.0"
    (hello_copy / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    assert yes(core, core.packages.update("hello-tool"))["status"] == "installed"
    try:
        assert core.steward.start("hello-tool")["status"] == "running"
    finally:
        core.steward.stop("hello-tool")


def test_a_rolled_back_update_puts_the_old_record_back(core, drawbridge, hello_copy, state):
    """The new version sets up (its files recorded) and then dies at start: the old version comes back with its own
    record, so it starts again and is not taken for a changed one."""
    core.packages.start_after_install = False
    assert yes(core, core.packages.add(str(hello_copy)))["status"] == "installed"
    before = pins.saved(state, "hello-tool")
    try:
        assert core.steward.start("hello-tool")["status"] == "running"
        (hello_copy / "server.py").write_text("raise SystemExit(4)\n", encoding="utf-8")
        data = json.loads((hello_copy / "puffpai.json").read_text(encoding="utf-8"))
        data["version"] = "1.1.0"
        (hello_copy / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
        result = yes(core, core.packages.update("hello-tool"))
        assert result["status"] == "failed" and "old version is back" in result["problems"][0], result
        assert pins.saved(state, "hello-tool") == before
        assert core.registry.get("hello-tool")["status"] == "running", core.registry.get("hello-tool")
    finally:
        core.steward.stop("hello-tool")


def test_pythons_byte_code_cache_is_outside_the_package(core, state):
    env = core.steward.env("x", {"kind": "app"}, None, None, {})
    assert Path(env["PYTHONPYCACHEPREFIX"]) == state / "cache" / "pycache" / "x"
    from puffpai_core.steward.steward import block_env
    assert "PYTHONPYCACHEPREFIX" not in block_env({"env": {"PYTHONPYCACHEPREFIX": "C:/here"}}, {})
