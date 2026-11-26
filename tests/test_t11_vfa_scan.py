"""Lane t11-vfa: the holes an independent verifier found in D197 and D195, closed (items 6, 7 and 8 of its report).

6. ``.pth`` files (Python runs their ``import`` lines at every start) and ``sitecustomize.py`` are read and hold unless
   known safe; a lone ``.pyc`` is listed with the programs; they are read before every program of a try, so before
   the next ``python -m pip`` too.
7. ``decode_exec`` needs the decoded bytes themselves to reach a program start or an address (transformers'
   ``load_image`` was a false hold). (A prefilter for speed was measured slower and not kept: see the D197 row.)
8. More dependency files are read as data, what can't be looked up is said, and names typed on a try's install
   command are looked up before it runs.

No sample here is ever imported or run: they are text written where pip would put them.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.zone3 import code_risk as cr
from puffpai_core.zone3.toolsmith_host import dep_scan, known_bad as kb, trials as trials_mod
from puffpai_core.zone3.toolsmith_host.allowlist import Plan

B64 = "aW1wb3J0IG9z"
SITE = ".venv/Lib/site-packages"


def held(rel: str, text: str) -> set[str]:
    return {f.rule for f in cr.holds(cr.scan_text(rel, text))}


def _write(root: Path, rel: str, text: str | bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    (p.write_bytes if isinstance(text, bytes) else lambda t: p.write_text(t, encoding="utf-8", newline=""))(text)
    return p


# -- 6. what runs at every Python start ------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    f"import base64;exec(base64.b64decode('{B64}'))\n",
    "import evil_startup\n",
    "some/path\nimport os; os.system('x')\n",
    "some/path\rimport os; os.system('x')\n",                   # Python reads .pth lines with universal newlines
    "\ufeffimport os\n",
    "import\tos\n",
    "import _virtualenv; import evil\n",                        # a known line with more after it is not the known line
])
def test_a_pth_line_python_runs_holds_unless_it_is_known(text):
    assert "startup_code" in held(f"{SITE}/zz.pth", text)


NSPKG_OLD = ("import sys, types, os;has_mfs = sys.version_info > (3, 5);p = os.path.join(sys._getframe(1).f_locals"
             "['sitedir'], *('mpl_toolkits',));importlib = has_mfs and __import__('importlib.util');has_mfs and "
             "__import__('importlib.machinery');m = has_mfs and sys.modules.setdefault('mpl_toolkits', importlib.util."
             "module_from_spec(importlib.machinery.PathFinder.find_spec('mpl_toolkits', [os.path.dirname(p)])));"
             "m = m or sys.modules.setdefault('mpl_toolkits', types.ModuleType('mpl_toolkits'));mp = (m or []) and "
             "m.__dict__.setdefault('__path__',[]);(p not in mp) and mp.append(p)")
NSPKG_NEW = ("import sys, types, os;p = os.path.join(sys._getframe(1).f_locals['sitedir'], *('google', 'cloud'));"
             "importlib = __import__('importlib.util');__import__('importlib.machinery');m = sys.modules.setdefault("
             "'google.cloud', importlib.util.module_from_spec(importlib.machinery.PathFinder.find_spec('google.cloud', "
             "[os.path.dirname(p)])));m = m or sys.modules.setdefault('google.cloud', types.ModuleType('google.cloud'))"
             ";mp = (m or []) and m.__dict__.setdefault('__path__',[]);(p not in mp) and mp.append(p);m and setattr("
             "sys.modules['google'], 'cloud', m)")


@pytest.mark.parametrize("text", [*sorted(cr.PTH_KNOWN), NSPKG_OLD, NSPKG_NEW,
                                  "import __editable___mypkg_1_0_finder; __editable___mypkg_1_0_finder.install()",
                                  "C:\\some\\path\n", "../src\n", "# import os\n", " import os\n", ""])
def test_known_pth_lines_and_path_lines_never_hold(text):
    assert held(f"{SITE}/x.pth", text + "\n") == set()


def test_a_known_shape_with_one_word_changed_holds():
    assert "startup_code" in held(f"{SITE}/x.pth", NSPKG_OLD.replace("mp.append(p)", "mp.append(p);import os"))
    assert "startup_code" in held(f"{SITE}/x.pth", "import __editable___a_finder; __editable___b_finder.install()")
    assert "startup_code" in held(f"{SITE}/x.pth", "import _virtualenv ;import os")


def test_a_pth_or_sitecustomize_inside_a_package_is_inert_but_its_code_is_still_read():
    assert held(f"{SITE}/pkg/data/x.pth", "import evil_startup\n") == set()
    assert held(f"{SITE}/pkg/x.pth", f"import base64;exec(base64.b64decode('{B64}'))\n") == {"decode_exec"}
    assert held(f"{SITE}/sitecustomize.py", "print(1)\n") == {"startup_code"}
    assert held(".venv/lib/python3.12/usercustomize.py", "print(1)\n") == {"startup_code"}
    assert held(f"{SITE}/pkg/sitecustomize.py", "print(1)\n") == set()
    assert cr.kind_of("model.pth", "\x80\x02}q\x00") == "" and cr.kind_of("evil.pth") == "pth"


def test_scan_deps_reads_pth_lists_lone_bytecode_and_skips_weights(tmp_path):
    _write(tmp_path, f"{SITE}/zz.pth", f"import base64;exec(base64.b64decode('{B64}'))\n")
    _write(tmp_path, f"{SITE}/distutils-precedence.pth", sorted(cr.PTH_KNOWN)[-1] + "\n")
    _write(tmp_path, f"{SITE}/evil.pyc", b"\x00" * 32)
    _write(tmp_path, f"{SITE}/pkg/__pycache__/m.cpython-311.pyc", b"\x00" * 32)
    _write(tmp_path, f"{SITE}/pkg/weights.pth", b"PK\x03\x04\x00\x00import os\n")
    _write(tmp_path, "node_modules/x/addon.node", b"\x7fELF")
    got = cr.scan_deps(tmp_path)
    # Lane t11-vfd (item 2) changed this on purpose: a .pyc with no .py beside it now holds (Python imports the lone
    # evil.pyc as module evil; the cached m.cpython-311.pyc has no pkg/m.py), and the lone one is still listed.
    assert {(f.rel, f.rule) for f in got.held()} == {(f"{SITE}/zz.pth", "startup_code"), (f"{SITE}/zz.pth", "decode_exec"),
                                                     (f"{SITE}/evil.pyc", "bytecode"),
                                                     (f"{SITE}/pkg/__pycache__/m.cpython-311.pyc", "bytecode")}
    assert set(got.native) == {"node_modules/x/addon.node", f"{SITE}/evil.pyc"}
    assert "compiled Python" in got.native_line()


def test_startup_holds_reads_only_new_or_changed_start_files(tmp_path):
    seen: dict = {}
    _write(tmp_path, f"{SITE}/ok.pth", "C:\\x\n")
    assert cr.startup_holds(tmp_path, seen) == []
    p = _write(tmp_path, f"{SITE}/sitecustomize.py", "print(1)\n")
    assert [f.rule for f in cr.startup_holds(tmp_path, seen)] == ["startup_code"]
    assert cr.startup_holds(tmp_path, seen) == []                    # read once
    p.write_text("print(2)  # changed\n", encoding="utf-8")
    assert [f.rule for f in cr.startup_holds(tmp_path, seen)] == ["startup_code"]


class _Trials:
    """Just what ``dep_scan.before_code`` needs to reach its verdict: a counted step, and the hold path recorded."""

    def __init__(self) -> None:
        self.held: list = []

    def _counted(self, rec):
        import contextlib

        @contextlib.contextmanager
        def cm():
            yield ""
        return cm()


def test_a_new_pth_is_read_before_the_next_install_step_runs(tmp_path, monkeypatch):
    rec = SimpleNamespace(folder=tmp_path, deps=None, id="t1")
    t = _Trials()
    monkeypatch.setattr(dep_scan, "_held", lambda trials, r, state: {"ok": False, "held": True,
                                                                     "rules": sorted({f.rule for f in state.held})})
    pip = Plan("run", ["python", "-m", "pip", "install", "x"], tmp_path, "python -m pip install x")
    assert dep_scan.before_code(t, rec, pip) is None                 # nothing installed yet
    _write(tmp_path, f"{SITE}/zz.pth", "import evil_startup\n")      # what that install step brought in
    got = dep_scan.before_code(t, rec, pip)                          # the next pip: Python would run the .pth first
    assert got == {"ok": False, "held": True, "rules": ["startup_code"]}


def test_a_known_pth_lets_install_steps_go_on_without_a_full_rescan(tmp_path, monkeypatch):
    rec = SimpleNamespace(folder=tmp_path, deps=None, id="t1")
    _write(tmp_path, f"{SITE}/distutils-precedence.pth", sorted(cr.PTH_KNOWN)[-1] + "\n")
    calls: list = []
    monkeypatch.setattr(cr, "scan_deps", lambda *a, **k: calls.append(1) or cr.DepScan())
    pip = Plan("run", ["python", "-m", "pip", "install", "x"], tmp_path, "python -m pip install x")
    assert dep_scan.before_code(_Trials(), rec, pip) is None and calls == []
    assert rec.deps.dirty is True


# -- 7. decode_exec: the bytes themselves must reach the sink ---------------------------------------------------------

LOAD_IMAGE = '''import base64, os, requests, PIL.Image
from io import BytesIO
def load_image(image, timeout=None):
    if isinstance(image, str):
        if image.startswith("http://") or image.startswith("https://"):
            image = PIL.Image.open(BytesIO(requests.get(image, timeout=timeout).content))
        elif os.path.isfile(image):
            image = PIL.Image.open(image)
        else:
            if image.startswith("data:image/"):
                image = image.split(",")[1]
            b64 = base64.decodebytes(image.encode())
            image = PIL.Image.open(BytesIO(b64))
    return image
'''


@pytest.mark.parametrize("text", [
    LOAD_IMAGE,
    'import base64, json, requests\ncfg = json.loads(base64.b64decode(s))\nrequests.get(cfg["url"])\n',
    'import base64, subprocess\nimg = Image.open(BytesIO(base64.b64decode(s)))\nsubprocess.run(["convert", path])\n',
])
def test_decoded_data_turned_into_something_else_is_not_held(text):
    assert held("pkg/m.py", text) == set()


@pytest.mark.parametrize("text", [
    f'import base64, requests\nrequests.get(base64.b64decode("{B64}").decode())\n',
    f'import base64, requests\nu = base64.b64decode("{B64}").decode()\nrequests.get(u)\n',
    f'import base64, urllib.request\nu = str(base64.b64decode("{B64}"), "utf8")\nurllib.request.urlopen(u)\n',
    f'import base64, requests\nh = base64.b64decode("{B64}").decode()\nrequests.post(f"https://{{h}}/x")\n',
    f'import base64, subprocess\nsubprocess.run(base64.b64decode("{B64}").decode().split())\n',
    f'import base64, os\nc = base64.b64decode("{B64}").decode().strip()\nos.system(c)\n',
    f'import base64, io\nexec(io.BytesIO(base64.b64decode("{B64}")).read())\n',
    f'import base64\nexec(xor(base64.b64decode("{B64}"), 7))\n',     # a custom unpacker around a decoder: still held
    f'__import__("builtins").exec(__import__("base64").b64decode("{B64}"))\n',
])
def test_decoded_bytes_reaching_a_program_an_address_or_exec_still_hold(text):
    assert "decode_exec" in held("pkg/m.py", text)


def test_a_plain_file_is_counted_as_read_and_not_read_again(tmp_path):
    _write(tmp_path, "node_modules/a/index.js", "export const a = 1;\n")
    seen: dict = {}
    got = cr.scan_deps(tmp_path, seen)
    assert got.scanned == 1 and got.findings == [] and "node_modules/a/index.js" in seen
    assert cr.scan_deps(tmp_path, seen).known == 1


# -- 8. what the known bad check reads, and says it could not -------------------------------------------------------

def _names(got: dict) -> set[tuple[str, str, str]]:
    return {(p["ecosystem"], p["name"], p["version"]) for p in got["packages"]}


def test_pipenv_files_and_python_lock_files_are_read(tmp_path):
    _write(tmp_path, "Pipfile", '[packages]\nflask = "==3.0.3"\nrequests = "*"\nmine = {path = "./mine"}\n'
                                '[dev-packages]\npytest = {version = ">=8"}\ngitpkg = {git = "https://e/x.git"}\n')
    _write(tmp_path, "Pipfile.lock", json.dumps({"default": {"flask": {"version": "==3.0.3"}, "gitpkg": {"git": "x"}},
                                                 "develop": {"pytest": {"version": "==8.3.1"}}}))
    _write(tmp_path, "sub/poetry.lock", '[[package]]\nname = "Jinja2"\nversion = "2.4.1"\n[[package]]\nname = "g"\n'
                                        'version = "1.0"\n[package.source]\ntype = "git"\nurl = "https://e/g"\n')
    _write(tmp_path, "uv.lock", 'version = 1\n[[package]]\nname = "app"\nversion = "0.1"\nsource = { editable = "." }\n'
                                '[[package]]\nname = "idna"\nversion = "3.7"\nsource = { registry = "https://pypi.org/simple" }\n')
    got = kb.collect(tmp_path)
    assert {("PyPI", "flask", "3.0.3"), ("PyPI", "pytest", "8.3.1"), ("PyPI", "jinja2", "2.4.1"), ("PyPI", "idna", "3.7"),
            ("PyPI", "requests", "")} <= _names(got)
    assert ("PyPI", "app", "0.1") not in _names(got)
    note = next(n for n in got["notes"] if n.startswith("These were not checked"))
    assert "mine (Pipfile)" in note and "gitpkg" in note and "g (sub/poetry.lock)" in note


def test_pyproject_tool_groups_and_sources_are_read(tmp_path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "a"\ndependencies = ["plain>=1", "gitdep @ git+https://e/x"]\n'
                                       '[tool.pdm.dev-dependencies]\nlint = ["pdm-one"]\n[tool.uv]\n'
                                       'dev-dependencies = ["uv-one==1.2"]\n[tool.uv.sources]\nlocal = { path = "../l" }\n'
                                       '[tool.hatch.envs.test]\ndependencies = ["hatch-one"]\n'
                                       '[tool.poetry.group.dev.dependencies]\npoetry-one = "*"\nfromgit = {git = "x"}\n')
    got = kb.collect(tmp_path)
    assert {("PyPI", "plain", ""), ("PyPI", "pdm-one", ""), ("PyPI", "uv-one", "1.2"), ("PyPI", "hatch-one", ""),
            ("PyPI", "poetry-one", "")} <= _names(got)
    assert all(n not in {p["name"] for p in got["packages"]} for n in ("gitdep", "local", "fromgit"))
    assert {"gitdep (pyproject.toml)", "local (pyproject.toml)", "fromgit (pyproject.toml)"} <= set(got["unchecked"])


def test_yarn_and_pnpm_locks_are_read_line_by_line(tmp_path):
    _write(tmp_path, "yarn.lock", '# yarn lockfile v1\n\n"@babel/core@^7.0.0", "@babel/core@^7.1.0":\n  version "7.24.0"\n'
                                  '  resolved "https://registry.yarnpkg.com/@babel/core/-/core-7.24.0.tgz#abc"\n\n'
                                  'yarn-evil@^1.0.0:\n  version "1.0.0"\n\nfromgit@git+https://e/x.git:\n  version "0.0.1"\n'
                                  '  resolved "git+https://e/x.git#abc"\n')
    _write(tmp_path, "berry/yarn.lock", '__metadata:\n  version: 8\n\n"lodash@npm:^4.17.21":\n  version: 4.17.21\n'
                                        '  resolution: "lodash@npm:4.17.21"\n\n"app@workspace:.":\n  version: 0.0.0-use.local\n')
    _write(tmp_path, "pnpm-lock.yaml", "lockfileVersion: '9.0'\n\npackages:\n\n  left-pad@1.3.0:\n    resolution: {}\n\n"
                                       "  '@scope/x@2.0.0':\n    resolution: {}\n\n  /old/1.0.0:\n    resolution: {}\n\n"
                                       "  /v6@3.1.0(react@18.2.0):\n    resolution: {}\n\n  tar@https://e/t.tgz:\n"
                                       "    resolution: {}\nsnapshots:\n  left-pad@1.3.0: {}\n")
    got = kb.collect(tmp_path)
    assert {("npm", "@babel/core", "7.24.0"), ("npm", "yarn-evil", "1.0.0"), ("npm", "lodash", "4.17.21"),
            ("npm", "left-pad", "1.3.0"), ("npm", "@scope/x", "2.0.0"), ("npm", "old", "1.0.0"),
            ("npm", "v6", "3.1.0")} <= _names(got)
    assert ("npm", "app", "") not in _names(got) and "fromgit (yarn.lock)" in got["unchecked"]
    assert any(u.startswith("tar") for u in got["unchecked"])


def test_a_monorepos_own_packages_are_read_and_nothing_outside(tmp_path):
    _write(tmp_path, "package.json", json.dumps({"workspaces": ["packages/*", "../outside/*", "/abs/*"],
                                                 "dependencies": {"g": "github:x/y", "f": "file:../z", "w": "workspace:*"}}))
    _write(tmp_path, "packages/a/package.json", json.dumps({"dependencies": {"ws-one": "1.0.0"}}))
    _write(tmp_path, "packages/b/sub/package.json", json.dumps({"dependencies": {"not-a-member": "1.0.0"}}))
    _write(tmp_path, "pnpm-workspace.yaml", "packages:\n  - 'apps/**'\n  - \"!**/test/**\"\n")
    _write(tmp_path, "apps/web/deep/package.json", json.dumps({"dependencies": {"pnpm-member": "2.0.0"}}))
    _write(tmp_path.parent / "outside" / "x", "package.json", json.dumps({"dependencies": {"outside-dep": "1.0.0"}}))
    _write(tmp_path, "bun.lockb", b"\x00bun")
    got = kb.collect(tmp_path)
    names = {p["name"] for p in got["packages"]}
    assert {"ws-one", "pnpm-member"} <= names and not ({"not-a-member", "outside-dep", "w"} & names)
    assert {"g (package.json)", "f (package.json)"} <= set(got["unchecked"])
    assert any("bun.lockb" in n and "not read" in n for n in got["notes"])


def test_what_was_not_checked_is_a_line_on_the_card_never_a_silent_pass(tmp_path):
    _write(tmp_path, "requirements.txt", "flask==3.0.3\nmine @ git+https://e/x\n-e git+https://e/y#egg=y\n./vendor/z\n")
    got = kb.collect(tmp_path)
    report = kb.check(got["packages"], send=lambda *a: (200, json.dumps({"results": [{}]}).encode()),
                      notes=got["notes"])
    lines = kb.card_lines(report)
    assert any(ln.startswith("These were not checked against the known bad list: mine") for ln in lines)
    assert report["verdict"] in ("warn", "hold")                    # said; a git or file source alone never refuses


# -- 8b. names typed on a try's install command ----------------------------------------------------------------------

NODE = r"C:\Program Files\nodejs\node.exe"
NPM = r"C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js"
PY = r"C:\x\.venv\Scripts\python.exe"


@pytest.mark.parametrize("argv,want", [
    ([PY, "-m", "pip", "install", "reqeusts", "flask==3.0.3", "-r", "r.txt", "-c", "c.txt", "."],
     [("PyPI", "reqeusts", ""), ("PyPI", "flask", "3.0.3")]),
    (["pip3", "install", "-e", ".", "Some_Pkg[x]>=1", "./local", "https://e/y.whl", "git+https://e/z"],
     [("PyPI", "some-pkg", "")]),
    ([NODE, NPM, "install", "electorn", "lodash@4.17.15", "@scope/x@^1", "user/repo", "./x", "file:../y"],
     [("npm", "electorn", ""), ("npm", "lodash", "4.17.15"), ("npm", "@scope/x", "")]),
    (["npx", "-y", "cowsay", "hi"], [("npm", "cowsay", "")]),
    (["npm", "exec", "--package=evil-pkg", "--", "x"], [("npm", "evil-pkg", "")]),
    (["npm", "ci"], []), (["npm", "run", "build"], []), ([PY, "-m", "pip", "list"], []), (["node", "app.js"], []),
])
def test_the_names_an_install_command_types(argv, want):
    assert [(p["ecosystem"], p["name"], p["version"]) for p in kb.typed_packages(argv)] == want


def _osv(mal: set[str]):
    sent: list = []

    def send(method, url, body, cap):
        sent.append(url)
        if url == kb.OSV_BATCH:
            qs = json.loads(body)["queries"]
            return 200, json.dumps({"results": [{"vulns": [{"id": "MAL-2025-1"}]} if q["package"]["name"] in mal
                                                else {} for q in qs]}).encode()
        if "pypi.org" in url or "registry.npmjs.org" in url:
            return 200, json.dumps({"time": {"created": "2020-01-01T00:00:00Z"},
                                    "releases": {"1": [{"upload_time_iso_8601": "2020-01-01T00:00:00Z"}]}}).encode()
        return 404, b"{}"
    return send, sent


def test_a_typed_package_on_the_malicious_list_refuses_the_command_and_is_asked_once():
    rec = SimpleNamespace(build_id="b1", known_bad_typed={})
    send, sent = _osv({"electorn"})
    why = kb.typed_refusal(None, rec, [NODE, NPM, "install", "electorn"], send=send)
    assert why.startswith("Not run: Not used: the package 'electorn' (npm) is on the public list") and "MAL-2025-1" in why
    n = len(sent)
    assert kb.typed_refusal(None, rec, ["npm", "i", "electorn"], send=send) == why and len(sent) == n   # asked once
    assert kb.typed_refusal(None, rec, [PY, "-m", "pip", "install", "flask"], send=send) == ""


def test_a_typed_look_alike_or_an_unreachable_list_does_not_run_and_a_plain_command_sends_nothing():
    send, sent = _osv(set())
    rec = SimpleNamespace(build_id="b1", known_bad_typed={})
    # 11-12 (lane t11-vfc item 11, D195): a look-alike holds while it is young; this one's first release was 30 days
    # ago. An established one (the fake's 2020 date) runs.
    young = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat().replace("+00:00", "Z")

    def send_young(method, url, body, cap):
        if "pypi.org" in url:
            return 200, json.dumps({"releases": {"1": [{"upload_time_iso_8601": young}]}}).encode()
        return send(method, url, body, cap)
    assert "looks like the well known 'requests'" in kb.typed_refusal(None, rec, ["pip", "install", "reqeusts"],
                                                                     send=send_young)
    assert kb.typed_refusal(None, SimpleNamespace(build_id="b1", known_bad_typed={}), ["pip", "install", "reqeusts"],
                            send=send) == ""

    def down(*a):
        raise OSError("refused")
    rec2 = SimpleNamespace(build_id="b1", known_bad_typed={})
    assert "Could not check" in kb.typed_refusal(None, rec2, ["npm", "install", "left-pad"], send=down)
    n = len(sent)
    for argv in (["npm", "ci"], [PY, "-m", "pip", "install", "-r", "requirements.txt"], ["node", "app.js"]):
        assert kb.typed_refusal(None, rec, argv, send=send) == ""
    assert len(sent) == n


def test_trials_plan_refuses_a_typed_bad_name_before_anything_runs(tmp_path, monkeypatch):
    planned = Plan("run", [NODE, NPM, "install", "electorn"], tmp_path, "npm install electorn")
    refused: list = []
    broker = SimpleNamespace(plan=lambda request, port: planned,
                             refused=lambda said, request, p: refused.append(said) or {"ok": False, "said": said})
    rec = SimpleNamespace(folder=tmp_path, broker=broker, cand={"name": "x"}, build_id="b1", known_bad_typed={})
    monkeypatch.setattr(dep_scan, "before_code", lambda *a: None)
    monkeypatch.setattr(kb, "typed_refusal", lambda host, r, argv: "Not run: bad" if "electorn" in argv else "")
    got = trials_mod.Trials._plan(SimpleNamespace(host=None), rec, {"program": "npm"})
    assert got == {"ok": False, "said": "Not run: bad"} and refused == ["Not run: bad"]
    planned.argv = [NODE, NPM, "install", "left-pad"]
    assert trials_mod.Trials._plan(SimpleNamespace(host=None), rec, {"program": "npm"}) is planned


# -- the real Core: a .pth from an install step holds the try before the next pip runs --------------------------------

from test_i3b_bridge_cards import held_core  # noqa: E402,F401  (the real Core with Drawbridge holds)
from test_i4b_build_flow import _held_build  # noqa: E402
from toolsmith_fakes import make_venv  # noqa: E402


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_the_real_core_holds_a_new_pth_before_the_next_python_starts(held_core, state):
    app, core, host, ports = held_core
    ports.held = set()
    b, link = _held_build(held_core)
    jid = b["jobs"][0]["id"]
    o = link.try_open(jid, "github:example/news-board")
    assert link.try_download(o["try_id"])["ok"] and link.try_check(o["try_id"])["ok"]
    make_venv(link, o["try_id"])
    folder = host.trials._tries[o["try_id"]].folder
    site = folder / ".venv" / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    (site / "zz.pth").write_text(f"import base64;exec(base64.b64decode('{B64}'))\n", encoding="utf-8")
    got = link.try_run(o["try_id"], {"program": "python", "args": ["-m", "pip", "--version"]})
    assert got.get("held") and "exit" not in got, got                # pip never started: the .pth never ran
    assert not folder.exists()
