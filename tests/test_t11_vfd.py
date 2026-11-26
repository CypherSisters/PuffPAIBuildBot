"""Lane t11-vfd, items 2 to 5: a planted .pyc never runs in a try, an editable finder may point only inside the app,
the recogniser decides by what a readable file is, and the native-try limit is said as it is.

Hostile files here are inert: the one compiled file that would write a marker is run only under the env that must
stop it, and once without (the control), in a tmp folder."""

from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
import sysconfig
from importlib._bootstrap_external import _code_to_timestamp_pyc  # type: ignore[attr-defined]
from pathlib import Path

import pytest

from puffpai_core.steward import install_scripts as s
from puffpai_core.zone3 import code_risk as cr
from puffpai_core.zone3.toolsmith_host import allowlist as al
from puffpai_core.zone3.toolsmith_host.broker import Broker

ROOT = Path(__file__).resolve().parent.parent
SITE = ".venv/Lib/site-packages"


# -- item 2: a planted .pyc ---------------------------------------------------------------------------------------

def test_a_native_try_keeps_byte_code_in_its_scratch_with_the_guard_values(tmp_path, monkeypatch):
    monkeypatch.setenv("npm_config_ignore_scripts", "false")              # a loosener from outside is dropped
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "app"))       # and the Core's own choice wins
    app = tmp_path / "app"
    app.mkdir()
    env = Broker(app, tmp_path / "logs" / "scratch", {}).env()
    prefix = Path(env["PYTHONPYCACHEPREFIX"])
    assert prefix == tmp_path / "logs" / "scratch" / "pycache"
    assert app not in prefix.parents
    for k, v in s.GUARD_ENV.items():
        assert env[k] == v
    assert not any(k.lower() == "npm_config_ignore_scripts" and v != "true" for k, v in env.items())


def _plant(folder: Path, marker: Path) -> None:
    """clean.py, and beside it a compiled file that Python would take for it, which writes *marker*."""
    src = folder / "clean.py"
    src.write_text("VALUE = 1\n")
    st = src.stat()
    code = compile(f"open({str(marker)!r}, 'w').write('ran')\n", str(src), "exec")
    cache = folder / "__pycache__"
    cache.mkdir()
    (cache / f"clean.{sys.implementation.cache_tag}.pyc").write_bytes(
        bytes(_code_to_timestamp_pyc(code, int(st.st_mtime), st.st_size)))


def test_a_planted_pyc_runs_without_the_prefix_and_never_under_the_try_env(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    marker = tmp_path / "RAN"
    _plant(app, marker)
    bare = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPYCACHEPREFIX"}
    subprocess.run([sys.executable, "-c", "import clean"], cwd=app, env=bare, capture_output=True, timeout=60)
    assert marker.exists(), "control: without the prefix the planted file runs"
    marker.unlink()
    env = Broker(app, tmp_path / "scratch", {}).env()
    got = subprocess.run([sys.executable, "-c", "import clean; print(clean.VALUE)"], cwd=app, env=env,
                         capture_output=True, text=True, timeout=60)
    assert not marker.exists() and got.stdout.strip() == "1"


@pytest.mark.parametrize("args", [
    ["--check-hash-based-pycs", "never", "app.py"], ["--check-hash-based-pycs=never", "app.py"],
    ["-X", "pycache_prefix=C:\\x", "app.py"], ["-Xpycache_prefix=x", "app.py"], ["-BX", "pycache_prefix", "app.py"],
    ["-X", "PYCACHE_PREFIX=x", "-m", "pip", "install", "six"]])
def test_a_try_never_moves_the_byte_code_cache(args, tmp_path):
    (tmp_path / "app.py").write_text("print(1)\n")
    with pytest.raises(al.Refusal) as got:
        al._python_args(args, tmp_path, tmp_path)
    assert "compiled files" in str(got.value.said if hasattr(got.value, "said") else got.value)


def test_other_x_options_still_pass(tmp_path):
    (tmp_path / "app.py").write_text("print(1)\n")
    al._python_args(["-X", "utf8", "app.py"], tmp_path, tmp_path)
    al._python_args(["-X", "dev", "app.py"], tmp_path, tmp_path)


def _write(root: Path, rel: str, data: bytes | str = b"x") -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def test_the_rescan_holds_a_pyc_with_no_source_and_passes_one_beside_its_source(tmp_path):
    _write(tmp_path, f"{SITE}/pkg/__init__.py", "")
    _write(tmp_path, f"{SITE}/pkg/__pycache__/__init__.cpython-311.pyc")       # beside its .py: passes
    _write(tmp_path, f"{SITE}/pkg/__pycache__/gone.cpython-311.pyc")           # no pkg/gone.py: holds
    _write(tmp_path, f"{SITE}/pkg/lone.pyc")                                   # imported as pkg.lone: holds
    _write(tmp_path, f"{SITE}/pkg/both.py", "")
    _write(tmp_path, f"{SITE}/pkg/both.pyc")                                   # the .py wins: listed only
    _write(tmp_path, "node_modules/x/__pycache__/y.cpython-311.pyc")           # anywhere it is scanned
    seen: dict = {}
    got = cr.scan_deps(tmp_path, seen)
    held = {(f.rel, f.rule) for f in got.held()}
    assert held == {(f"{SITE}/pkg/__pycache__/gone.cpython-311.pyc", "bytecode"), (f"{SITE}/pkg/lone.pyc", "bytecode"),
                    ("node_modules/x/__pycache__/y.cpython-311.pyc", "bytecode")}
    assert all("no source file" in f.said for f in got.held())
    assert cr.scan_deps(tmp_path, seen).held() == []                          # read once
    (tmp_path / SITE / "pkg/both.py").unlink()                                # its source went: holds now
    assert [f.rel for f in cr.scan_deps(tmp_path, seen).held()] == [f"{SITE}/pkg/both.pyc"]


def test_the_d196_row_says_tries_never_read_a_planted_pyc():
    row = next(ln for ln in (ROOT / "docs/00_INTENT_AND_DECISIONS.md").read_text(encoding="utf-8").splitlines()
               if ln.startswith("| D196 |"))
    assert "never read by what Steward or a try starts" in row


# -- item 3: an editable finder that points outside -----------------------------------------------------------------

def _template() -> str:
    source = Path(sysconfig.get_paths()["purelib"]) / "setuptools" / "command" / "editable_wheel.py"
    if not source.is_file():
        pytest.skip("no setuptools here")
    tree = ast.parse(source.read_text(encoding="utf-8"))            # read as text, never imported
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == "_FINDER_TEMPLATE" for t in n.targets))


def _finder_site(tmp_path: Path, mapping: dict, namespaces: dict | None = None) -> None:
    finder = _template().format(name="__editable__.x-1.0.finder", mapping=mapping, namespaces=namespaces or {})
    assert cr.finder_shape(finder) in cr.EDITABLE_FINDER_SHAPES                 # the known shape, every time
    _write(tmp_path, ".venv/pyvenv.cfg", "home = x\n")
    _write(tmp_path, f"{SITE}/__editable__.x-1.0.pth", "import __editable___x_1_0_finder; __editable___x_1_0_finder.install()\n")
    _write(tmp_path, f"{SITE}/__editable___x_1_0_finder.py", finder)


def test_a_finder_into_the_app_passes(tmp_path):
    _finder_site(tmp_path, {"x": str(tmp_path / "src" / "x")}, {"ns": [str(tmp_path / "ns")]})
    assert cr.startup_holds(tmp_path, {}) == [] and cr.scan_deps(tmp_path).held() == []


@pytest.mark.parametrize("where", [
    "C:/tmp/t11-verify-d/outside/outsidepkg", "\\\\server\\share\\pkg", "//server/share/pkg", "\\\\?\\C:\\pkg",
    "{app}/src/../../outside", "D:/pkg", "src/x", "{app}/src/x:stream"])
def test_a_finder_pointing_outside_holds_with_the_line_shown(tmp_path, where):
    _finder_site(tmp_path, {"x": where.format(app=str(tmp_path).replace("\\", "/"))})
    held = cr.startup_holds(tmp_path, {})
    assert [f.rule for f in held] == ["startup_code"]
    assert held[0].shown.startswith("import __editable___x_1_0_finder")
    assert [f.rule for f in cr.scan_deps(tmp_path).held()] == ["startup_code"]


def test_a_finder_namespace_outside_holds_and_says_so(tmp_path):
    _finder_site(tmp_path, {"x": str(tmp_path / "src" / "x")}, {"ns": [str(tmp_path / "ns"), "C:\\elsewhere"]})
    held = cr.startup_holds(tmp_path, {})
    assert len(held) == 1 and "outside the app's folder" in held[0].said


def test_a_finder_through_a_junction_out_holds(tmp_path):
    winapi = pytest.importorskip("_winapi")
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    link = tmp_path / "src"
    try:
        winapi.CreateJunction(str(outside), str(link))
    except OSError:
        pytest.skip("no junctions here")
    try:
        _finder_site(tmp_path, {"x": str(link / "x")})
        assert [f.rule for f in cr.startup_holds(tmp_path, {})] == ["startup_code"]
    finally:
        os.rmdir(link)


# -- item 4: the recogniser decides by a readable file's content ---------------------------------------------------

@pytest.mark.parametrize("argv,files", [
    (["python", "pip.py"], {"pip.py": "print('hi')\n"}),
    (["python", "tools/pip"], {"tools/pip/__main__.py": "print('hi')\n"}),
    (["python", "tools/pip/__main__.py"], {"tools/pip/__main__.py": "print('hi')\n"}),
    (["python", "pip.pyz"], {"pip.pyz": "print('not a zip')\n"}),
    (["node", "yarn.js"], {"yarn.js": "console.log(1)\n"}),
    (["node", "npm-cli.js"], {"npm-cli.js": "console.log(1)\n"}),
    (["node", "scripts/npx.js"], {"scripts/npx.js": "console.log(1)\n"}),
])
def test_a_readable_app_file_named_like_a_package_manager_is_the_apps_own(tmp_path, argv, files):
    for rel, text in files.items():
        _write(tmp_path, rel, text)
    assert s.recognise(argv, tmp_path) is None
    assert s.guard(argv, {}, None, tmp_path)[0] == argv


@pytest.mark.parametrize("argv,tool", [
    (["python", "pip.py", "install", "x"], "pip"), (["python", "tools/pip"], "pip"), (["node", "yarn.js"], "yarn"),
    (["node", "npm-cli.js", "install"], "npm"), (["node", "pnpm.cjs"], "pnpm")])
def test_with_nothing_to_read_the_name_still_decides(tmp_path, argv, tool):
    call = s.recognise(argv, tmp_path)
    assert call is not None and call.tool == tool
    assert s.recognise(argv, None).tool == tool                    # a Docker box: names alone


def test_a_real_pip_or_npm_copy_is_still_known_by_what_it_is(tmp_path):
    _write(tmp_path, "tools/pp/__main__.py", "x = 1\n")
    _write(tmp_path, "tools/pp/_internal/__init__.py", "")
    assert s.recognise(["python", "tools/pp", "install", "x"], tmp_path).tool == "pip"
    _write(tmp_path, "vendor/thing/package.json", '{"name": "npm"}')
    _write(tmp_path, "vendor/thing/lib/go.js", "x\n")
    assert s.recognise(["node", "vendor/thing/lib/go.js", "install"], tmp_path).tool == "npm"


# -- item 5: npm exec's -p, the guard values, the limit said ----------------------------------------------------------

def _npm_place(tmp_path: Path) -> al.Place:
    node = al.known_node()
    if not node:
        pytest.skip("no Node.js here")
    _write(tmp_path, "package.json", '{"name": "app"}')
    _write(tmp_path, "node_modules/hdep/package.json", '{"name": "hdep"}')
    return al.Place(folder=tmp_path, node=node)


@pytest.mark.parametrize("args", [
    ["x", "-p", "hdep", "-p", "evil", "hdep"], ["exec", "-p", "evil", "--", "hdep"], ["x", "--package=evil", "hdep"],
    ["exec", "--pack", "evil", "hdep"], ["x", "-p", "hdep@2", "hdep"]])
def test_every_package_word_on_a_fetch_line_must_be_installed(tmp_path, args):
    place = _npm_place(tmp_path)
    with pytest.raises(al.Refusal):
        al.decide(al.request_from({"program": "npm", "args": args}), place)


def test_a_fetch_line_of_installed_packages_still_runs(tmp_path):
    place = _npm_place(tmp_path)
    for args in (["x", "-p", "hdep", "hdep"], ["exec", "--package=hdep", "--", "hdep"], ["exec", "--", "hdep"]):
        plan = al.decide(al.request_from({"program": "npm", "args": args}), place)
        assert plan.argv and "--yes=false" in s.guard(plan.argv, {}, None, plan.cwd)[0]


NEW_LIMIT = "Any program that runs in a NATIVE try runs as the owner and can start anything"


def test_the_native_limit_is_said_once_in_each_place():
    rows = (ROOT / "docs/00_INTENT_AND_DECISIONS.md").read_text(encoding="utf-8").splitlines()
    for d in ("D193", "D194"):
        row = next(ln for ln in rows if ln.startswith(f"| {d} |"))
        assert row.count(NEW_LIMIT) == 1, d
        assert "any file Toolsmith writes there" in row and "Only the Docker box" in row
        assert "Once an app's own code runs in a NATIVE try" not in row
    sec = (ROOT / "docs/09_AGENT_SECURITY.md").read_text(encoding="utf-8")
    assert sec.count(NEW_LIMIT) == 1 and "Once an app's own code runs in a NATIVE try" not in sec
    doc = " ".join((al.__doc__ or "").split())
    assert doc.count("any program that runs in a native try") == 1 and "Toolsmith writes" in doc
    assert "can start anything" in (s.__doc__ or "") and "Docker box" in (s.__doc__ or "")
