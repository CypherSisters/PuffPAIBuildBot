"""Lane t11-vfa: the holes an independent verifier found in D194's guard, closed (items 1 to 5 of its report).

1. A bare ``npm``/``npx`` program line (the installed boxed app's pinned replay is ``["npm", "ci"]``) was not guarded;
   now every way the Core can name a package tool is known by the program's own name, on Windows and in the box.
2. npm reads any unambiguous start of an option (``--ig``, ``--ignore-scrip``) and any ``no-``: all refused.
3. pip compares ``:all:`` the way it compares names (``:ALL:`` is ``:all:``) and builds a source archive or link
   whatever ``--only-binary`` says: both refused.
4. The guard's variables reach the Docker box, not only the ``docker`` program.
5. ``Broker.ask_mcp`` refused by the guard says so plainly (it raised UnboundLocalError).

The live runs against this PC's real npm 11.9 and a throwaway pip 24.0 venv are in the lane report.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from puffpai_core.steward import install_scripts as S, jobs, noshell
from puffpai_core.zone3 import box_app
from puffpai_core.zone3.toolsmith_host import allowlist as A, broker as broker_mod, try_box

NODE = r"C:\Program Files\nodejs\node.exe"
NPM = r"C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js"
PY = r"C:\x\.venv\Scripts\python.exe"
URL = "http://ts-x:s3cret-cred@127.0.0.1:8421"


def _guard(argv, env=None, allow=None):
    return S.guard(argv, dict(env or {}), allow)


# -- 1. every way the Core names a package tool ------------------------------------------------------------------

@pytest.mark.parametrize("argv,tool", [
    (["npm", "ci"], "npm"), (["npx", "x"], "npx"), (["npm.cmd", "ci"], "npm"), (["NPM.CMD", "ci"], "npm"),
    (["npm.exe", "i"], "npm"), (["npm.ps1", "i"], "npm"), (["/usr/bin/npm", "ci"], "npm"),
    (["/usr/local/lib/node_modules/npm/bin/npm-cli.js", "ci"], "npm"), ([NODE, "--no-warnings", NPM, "ci"], "npm"),
    (["node", "/usr/local/lib/node_modules/npm/bin/npx-cli.js", "x"], "npx"),
    (["pip", "install", "x"], "pip"), (["pip3", "install", "x"], "pip"), (["pip3.12", "install", "x"], "pip"),
    (["pip.exe", "install", "x"], "pip"), (["/app/.venv/bin/pip", "install", "x"], "pip"),
    (["C:\\a\\.venv\\Scripts\\pip3.exe", "install", "x"], "pip"),
    ([PY, "-I", "-m", "pip", "install", "x"], "pip"), ([PY, "-m", "pip", "--isolated", "install", "x"], "pip"),
    ([PY, "-mpip", "install", "x"], "pip"), ([PY, "-m", "pip.__main__", "install", "x"], "pip"),
    (["py", "-3.11", "-m", "pip", "install", "x"], "pip"), (["python3.13t", "-m", "pip", "install", "x"], "pip"),
    (["/usr/local/bin/python", "-X", "utf8", "-m", "pip", "install", "x"], "pip"),
    (["pnpm", "install"], "pnpm"), (["pnpm.exe", "i"], "pnpm"), (["yarn"], "yarn"), (["yarnpkg", "add", "x"], "yarn"),
    (["corepack", "pnpm", "install"], "pnpm"), (["corepack", "yarn@1.22.22", "install"], "yarn"),
    (["node", "/x/node_modules/pnpm/bin/pnpm.cjs", "install"], "pnpm"),
    (["node", ".yarn/releases/yarn-4.1.0.cjs", "install"], "yarn"), (["pnpx", "cowsay"], "pnpx"),
    (["uv", "pip", "install", "x"], "never"), (["uv.exe", "sync"], "never"), (["uvx", "x"], "never"),
    (["bun", "install"], "never"), (["poetry", "install"], "never"), (["pipx", "run", "x"], "never"),
    ([PY, "-m", "uv", "pip", "install", "x"], "never"), ([PY, "-m", "poetry", "install"], "never"),
    (["corepack", "use", "pnpm@9"], "never"),
])
def test_every_name_of_a_package_tool_is_known(argv, tool):
    assert S.parse(argv)[0] == tool


@pytest.mark.parametrize("argv", [["node", "app.js"], [PY, "app.py", "-m", "pip"], ["docker", "run", "npm"],
                                  ["git", "clone", "x"], ["pipeline"], ["npmx", "i"], ["corepack", "enable"]])
def test_other_programs_are_not_package_tools(argv):
    assert S.parse(argv) is None
    assert _guard(argv)[0] == argv


def test_a_bare_npm_or_npx_line_gets_the_guard_like_node_npm_cli():
    assert _guard(["npm", "ci"])[0] == ["npm", "--ignore-scripts", "ci"]
    assert _guard(["npm.cmd", "install"])[0] == ["npm.cmd", "--ignore-scripts", "install"]
    assert _guard(["npx", "some-bin"])[0] == ["npx", "--ignore-scripts", "--yes=false", "some-bin"]
    argv, env = _guard(["npm", "rebuild", "bcrypt"], {}, {"npm": ["bcrypt"]})      # her Yes, bare too
    assert argv == ["npm", "--ignore-scripts=false", "rebuild", "bcrypt"] and env[S.NPM_ENV] == "false"
    with pytest.raises(S.Refused, match="bcrypt"):
        _guard(["npm", "rebuild", "bcrypt"])


def test_bare_pip_pnpm_and_yarn_get_their_guard_and_the_rest_never_run():
    assert _guard(["/app/.venv/bin/pip", "install", "x"])[0] == ["/app/.venv/bin/pip", "install",
                                                                  "--only-binary=:all:", "x"]
    assert _guard(["pnpm", "--dir", "a", "install", "--frozen-lockfile"])[0] == [
        "pnpm", "--dir", "a", "install", "--ignore-scripts", "--frozen-lockfile"]
    assert _guard(["pnpm", "run", "dev"])[0] == ["pnpm", "run", "dev"]            # takes no flag there; the env holds
    argv, env = _guard(["corepack", "yarn", "install"])
    assert argv == ["corepack", "yarn", "--ignore-scripts", "install"]
    assert env[S.YARN_ENV] == "true" and env[S.YARN_BERRY_ENV] == "false" and env[S.NPM_ENV] == "true"
    for argv in (["pnpm", "dlx", "x"], ["yarn", "create", "vite"], ["pnpx", "x"]):
        with pytest.raises(S.Refused, match="downloads a package and runs it at once"):
            _guard(argv)
    for argv in (["uv", "pip", "install", "x"], ["bun", "install"], [PY, "-m", "poetry", "install"],
                 ["corepack", "use", "pnpm@9"]):
        with pytest.raises(S.Refused, match="can't keep the setup programs of packages off"):
            _guard(argv)


# -- 2. npm's own abbreviations and negations --------------------------------------------------------------------

UNDO = [["--ignore-script=false"], ["--no-ignore-script"], ["--ignore-scrip", "false"], ["--ig=false"], ["--no-ig"],
        ["-ignore-scripts", "false"], ["---ignore-scripts=false"], ["--NO-ignore-scripts"], ["--ig="], ["--ig", "null"],
        ["--no-no-no-ignore-scripts"], ["--ignore=false"], ["--Ignore-Scripts", "0"], ["--ignore_script=false"]]


@pytest.mark.parametrize("words", UNDO)
@pytest.mark.parametrize("head", [[NODE, NPM], ["npm"], ["npm.cmd"], ["/usr/bin/npm"], ["pnpm"], ["corepack", "pnpm"]])
def test_any_word_npm_reads_as_scripts_on_is_refused(head, words):
    with pytest.raises(S.Refused, match="setup programs of packages off"):
        _guard([*head, "install", *words])


def test_the_same_words_are_refused_by_a_trys_allowlist():
    for words in UNDO:
        with pytest.raises(A.Refusal) as e:
            A._npm_args("npm", ["install", *words], Path("."), Path("."))
        assert e.value.reply()["not_run"]["kind"] == A.DENIED


def test_a_nested_npm_line_and_words_after_dashes_count_too():
    for words in (["exec", "-c", "npm i --no-ig"], ["exec", "--call=npm i --ig false"],
                  ["run", "x", "--", "--no-ignore-scripts"], ["run", "x", "--", "--ignore-scripts", "false"]):
        with pytest.raises(S.Refused):
            _guard(["npm", *words])


def test_scripts_on_words_that_are_not_npms_own_still_run():
    assert _guard(["npm", "install", "--ig"])[0] == ["npm", "--ignore-scripts", "install", "--ig"]
    assert _guard(["npm", "ci", "--ignore-scripts", "true"])[0][-2:] == ["--ignore-scripts", "true"]
    assert _guard(["npm", "ci", "--ig=true", "--foreground-scripts"])[0][-1] == "--foreground-scripts"
    # another program's own words after npx's package or after "--" (eslint's --no-ignore) are not npm's
    assert _guard(["npx", "eslint", "--no-ignore", "."])[0][-3:] == ["eslint", "--no-ignore", "."]
    assert _guard(["npm", "run", "lint", "--", "--no-ignore"])[0][-1] == "--no-ignore"


@pytest.mark.parametrize("word", [["--scr=bash"], ["--script-shell", "x.exe"], ["--no-script-shell"],
                                  ["--node-o=--require=/x.js"], ["--userc=../.npmrc"], ["--globalconfig", "x"],
                                  ["--node-gyp", "x"], ["--shell=sh"], ["--USERCONFIG=x"]])
def test_npm_options_that_change_how_scripts_run_are_refused(word):
    with pytest.raises(S.Refused, match="option"):
        _guard(["npm", "run", "build", *word])
    with pytest.raises(A.Refusal):
        A._npm_args("npm", ["run", "build", *word], Path("."), Path("."))


def test_the_allowlist_reads_npms_abbreviations_for_the_whole_computer(tmp_path):
    for words in (["install", "--locat", "global"], ["install", "-gy"], ["install", "--prefi", str(tmp_path.parent)],
                  ["install", "-C", str(tmp_path.parent)], ["install", "--GLOBAL"]):
        with pytest.raises(A.Refusal):
            A._npm_args("npm", words, tmp_path, tmp_path)
    A._npm_args("npm", ["install", "--prefi", "sub"], tmp_path, tmp_path)      # inside the folder: fine
    A._npm_args("npm", ["install", "--glob"], tmp_path, tmp_path)              # not an option npm knows


# -- 3. pip: :all: in any case, short forms, and source downloads ------------------------------------------------

PIP_UNDO = [["--no-binary", ":ALL:", "x"], ["--no-binary=:All:", "x"], ["--no-bi=:aLL:", "x"], ["--o", ":none:", "x"],
            ["--only", ":NONE:", "x"], ["--only-binary=x,:None:", "x"], ["--no-binary", "a", "--no-binary", "b,:ALL:"],
            ["--no-binary", "srt,:all:", "x"]]


@pytest.mark.parametrize("words", PIP_UNDO)
@pytest.mark.parametrize("head", [[PY, "-m", "pip"], ["pip3"], ["/app/.venv/bin/pip"], [PY, "-I", "-m", "pip"]])
def test_pip_all_and_none_in_any_spelling_never_run(head, words):
    with pytest.raises(S.Refused, match="only ready-built packages"):
        _guard([*head, "install", *words], allow={"pip": ["srt", "a", "b"]})


def test_the_same_pip_words_are_refused_by_a_trys_allowlist():
    for words in PIP_UNDO:
        with pytest.raises(A.Refusal):
            A._pip_args(["install", *words], Path("."), Path("."))


#: D222: a file: link as this computer writes one (off Windows, file:///C:/... names a folder "C:", which the Windows
#: name rule refuses first, in other words)
SOURCES = ["vendor/evil-1.0.tar.gz", "C:\\x\\evil-1.0.zip",
           "evil @ file:///C:/x/evil-1.0.tar.gz" if os.name == "nt" else "evil @ file:///x/evil-1.0.tar.gz", "../e.tgz",
           "git+https://github.com/x/y", "Evil @ git+https://github.com/x/y@main", "https://e.example/evil-1.0.tar.gz",
           "https://e.example/simple/evil/", "hg+https://e/x", "./e.TAR.BZ2"]


@pytest.mark.parametrize("ref", SOURCES)
def test_a_source_download_named_on_the_line_never_builds(ref):
    for words in (["install", ref], ["install", "-e", ref], [f"--editable={ref}"], ["download", "-d", "out", ref],
                  ["wheel", "--no-deps", ref]):
        if words[0].startswith("--editable"):
            words = ["install", *words]
        with pytest.raises(S.Refused, match="from its source code"):
            _guard([PY, "-m", "pip", *words])


def test_a_windows_file_link_never_builds_on_any_computer():
    """D222: on Windows it is a source download; elsewhere the Windows name rule refuses it first (a part "C:")."""
    for words in (["install", "evil @ file:///C:/x/evil-1.0.tar.gz"], ["download", "file:///C:/x/evil-1.0.tar.gz"]):
        with pytest.raises(S.Refused):
            _guard([PY, "-m", "pip", *words])


@pytest.mark.parametrize("words", [["install", "."], ["install", "-e", "."], ["install", "./sub"],
                                   ["install", "wheels/x-1.0-py3-none-any.whl"],
                                   ["install", "https://e.example/x-1.0-py3-none-any.whl"],
                                   ["install", "x==1.0", "-f", "wheels.zip"], ["install", "-r", "req.zip"],
                                   ["install", "--report", "r.tar"], ["list"]])
def test_wheels_names_and_the_apps_own_folder_still_install(words):
    _guard([PY, "-m", "pip", *words])


def test_a_trys_requirement_naming_a_source_archive_is_refused(tmp_path):
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "evil-1.0.tar.gz").write_bytes(b"x")
    why = A._requirement_ok("vendor/evil-1.0.tar.gz", [tmp_path], tmp_path)
    assert "built from its source code" in why
    assert A._requirement_ok("vendor", [tmp_path], tmp_path) == ""            # a folder inside: its own code builds
    (tmp_path / "requirements.txt").write_text("flask==3.0\n./vendor/evil-1.0.tar.gz\n", encoding="utf-8")
    with pytest.raises(A.Refusal, match="source code"):
        A._pip_args(["install", "-r", "requirements.txt"], tmp_path, tmp_path)


def test_her_yes_for_names_still_builds_exactly_them():
    argv, _ = _guard([PY, "-m", "pip", "install", "--no-binary", "SRT", "x"], allow={"pip": ["srt"]})
    assert argv[3:] == ["install", "--only-binary=:all:", "--no-binary", "SRT", "x"]
    assert S.wants([PY, "-m", "pip", "install", "--no-binary=:ALL:,a"]) == {"pip": ["a"]}


# -- 4. the guard's variables inside the box -----------------------------------------------------------------------

class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args, **kw):
        self.calls.append(list(args))
        if list(args[1:3]) == ["network", "inspect"] and args[-1] == "{{json .IPAM.Config}}":
            # D222: on Linux the box reads its inner network's gateways; as Docker 29 with inhibit_ipv4: none here
            return subprocess.CompletedProcess(args, 0, '[{"Subnet":"10.231.0.0/24"}]', "")
        return subprocess.CompletedProcess(args, 0, "", "")


def _box(tmp_path, **kw):
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True, exist_ok=True)
    return try_box.Box(folder, "boxy", kw.pop("port", None), URL, bot="b", docker="docker", runner=FakeDocker(), **kw)


def _e(argv: list[str]) -> dict[str, str]:
    """The ``-e NAME=value`` pairs of a docker run line."""
    out = {}
    for i, a in enumerate(argv[:-1]):
        if a == "-e" and "=" in argv[i + 1]:
            k, v = argv[i + 1].split("=", 1)
            out[k] = v
    return out


def test_every_boxed_program_gets_the_guards_variables_inside_its_box(tmp_path):
    box = _box(tmp_path)
    box.venv_ready = True
    _argv, env = _guard(["npm", "install"], {"npm_config_ignore_scripts": "false"})
    run, client, _name = box.run_argv(try_box.NODE_IMAGE, ["npm"], ["--ignore-scripts", "install"], "/app", env)
    inside = _e(run)
    assert inside[S.NPM_ENV] == "true" and inside[S.YARN_ENV] == "true" and inside[S.PIP_ENV] == ":all:"
    assert inside[S.YARN_BERRY_ENV] == "false"
    # her Yes for an npm rebuild of names: the same narrowed value as on this computer, no more
    _argv, env = _guard(["npm", "rebuild", "bcrypt"], {}, {"npm": ["bcrypt"]})
    run, _c, _n = box.run_argv(try_box.NODE_IMAGE, ["npm"], ["--ignore-scripts=false", "rebuild", "bcrypt"], "/app", env)
    assert _e(run)[S.NPM_ENV] == "false" and _e(run)[S.PIP_ENV] == ":all:"
    # a program given no guarded env still gets the rule's own values
    run, _c, _n = box.run_argv(try_box.PYTHON_IMAGE, ["python"], ["app.py"], "/app", {})
    assert _e(run)[S.NPM_ENV] == "true" and _e(run)[S.PIP_ENV] == ":all:"


def test_an_apps_own_env_never_turns_the_rule_off_in_its_box(tmp_path):
    box = _box(tmp_path)
    extra = {"npm_config_ignore_scripts": "false", "PIP_NO_BINARY": ":all:", "YARN_ENABLE_SCRIPTS": "true",
             "npm_config_script_shell": "/app/x", "PIP_ONLY_BINARY": ":none:", "KEEP": "1"}
    run, client, _n = box.run_argv(try_box.NODE_IMAGE, ["npm"], ["start"], "/app", {}, extra=extra)
    inside = _e(run)
    assert inside[S.NPM_ENV] == "true" and inside[S.PIP_ENV] == ":all:" and inside[S.YARN_BERRY_ENV] == "false"
    by_name = [run[i + 1] for i, a in enumerate(run[:-1]) if a == "-e" and "=" not in run[i + 1]]
    assert "KEEP" in by_name
    for k in ("PIP_NO_BINARY", "npm_config_script_shell"):
        assert k not in by_name and k not in client


def test_a_trys_boxed_npm_gets_its_variables_in_the_box_through_the_broker(tmp_path, monkeypatch):
    folder = tmp_path / "try"
    folder.mkdir()
    b = broker_mod.Broker(folder, tmp_path / "scratch", {"command_wait_s": 1, "long_command_s": 1,
                                                          "build_command_s": 1, "build_quiet_s": 1})
    b.node = NODE
    box = try_box.Box(folder, "boxy", None, URL, bot="b", docker="docker", node=NODE, runner=FakeDocker())
    box.npm = Path(NPM)
    b.box = box
    monkeypatch.setattr(try_box, "_norm", lambda p: str(p).lower())
    run, client, _name = b._boxed([NODE, NPM, "install"], folder, b.env())
    assert run[-3:] == ["npm", "--ignore-scripts", "install"]
    assert _e(run)[S.NPM_ENV] == "true" and _e(run)[S.PIP_ENV] == ":all:"


def test_the_box_python_is_made_with_the_rules_variables(tmp_path, monkeypatch):
    box = _box(tmp_path)
    monkeypatch.setenv("npm_config_ignore_scripts", "false")
    box.venv({"ok": True, "said": ""})
    made = next(c for c in box.runner.calls if "venv" in c)
    assert _e(made)[S.NPM_ENV] == "true"


# -- the installed app's box: every line gets the guard exactly once ---------------------------------------------

@pytest.fixture
def app_box(tmp_path, monkeypatch):
    folder = tmp_path / "packages" / "boxy"
    folder.mkdir(parents=True)
    d = FakeDocker()
    monkeypatch.setattr(try_box, "engine", lambda **k: "")
    monkeypatch.setattr(try_box, "_run", d)
    said: list = []
    steward = SimpleNamespace(
        docker_wall_kw=lambda id: {"host_proxy_port": 8421}, state=tmp_path / "bot",
        data_dir=lambda id: tmp_path / "data", say=lambda id, words: said.append(words),
        registry=SimpleNamespace(get=lambda id: {"origin": "adopted:https://github.com/x/boxy"}),
        log_path=lambda id: tmp_path / "log.txt", core_api="")
    ran: list = []
    monkeypatch.setattr(jobs, "run", lambda argv, *a, **k: ran.append(list(argv)) or 0)
    spawned: list = []
    monkeypatch.setattr(jobs.Job, "spawn", classmethod(lambda cls, argv, *a, **k: spawned.append(list(argv)) or
                                                       SimpleNamespace(contained=True, pid=1, terminate=lambda: True,
                                                                       close=lambda: None)))

    class Replay:
        def steps(self, parts, cwd):
            return [parts]

        def mismatch(self, log, since):
            return False

        def close(self):
            pass
    from puffpai_core.packages import pins
    monkeypatch.setattr(pins.Replay, "of", classmethod(lambda cls, *a, **k: Replay()))
    return SimpleNamespace(folder=folder, steward=steward, ran=ran, spawned=spawned, docker=d)


def _once(argv: list[str], word: str) -> bool:
    return argv.count(word) == 1


def test_a_boxed_apps_setup_lines_get_the_guard_once_each(app_box):
    w = app_box
    block = {"type": "command", "python": True,
             "setup": [["npm", "ci", "--omit", "dev"], ["{python}", "-m", "pip", "install", "-r", "requirements.txt"],
                       ["npx", "some-bin"]]}
    box_app.setup(w.steward, "boxy", w.folder, {}, block, {"HTTPS_PROXY": URL}, w.folder / "log.txt")
    assert len(w.ran) == 3
    npm, pip, npx = w.ran
    assert npm[-5:] == ["npm", "--ignore-scripts", "ci", "--omit", "dev"] and _once(npm, "--ignore-scripts")
    assert pip[-6:] == ["-m", "pip", "install", "--only-binary=:all:", "-r", "requirements.txt"]
    assert _once(pip, "--only-binary=:all:")
    assert npx[-4:] == ["npx", "--ignore-scripts", "--yes=false", "some-bin"] and _once(npx, "--yes=false")
    for argv in w.ran:
        assert _e(argv)[S.NPM_ENV] == "true" and _e(argv)[S.PIP_ENV] == ":all:"


def test_a_boxed_apps_setup_line_that_turns_scripts_on_is_not_run(app_box):
    w = app_box
    from puffpai_core.steward.steward import StewardError
    for line in (["npm", "ci", "--no-ig"], ["{python}", "-m", "pip", "install", "--no-binary", ":ALL:", "x"],
                 ["npm", "rebuild", "bcrypt"]):
        with pytest.raises(StewardError, match="was not run"):
            box_app.setup(w.steward, "boxy", w.folder, {}, {"type": "command", "setup": [line]}, {"HTTPS_PROXY": URL},
                          w.folder / "log.txt")
    assert w.ran == []
    block = {"type": "command", "setup": [["npm", "rebuild", "bcrypt"]], "setup_programs": {"npm": ["bcrypt"]}}
    box_app.setup(w.steward, "boxy", w.folder, {}, block, {"HTTPS_PROXY": URL}, w.folder / "log.txt")
    assert w.ran[-1][-3:] == ["--ignore-scripts=false", "rebuild", "bcrypt"] and _e(w.ran[-1])[S.NPM_ENV] == "false"


def test_a_boxed_apps_start_health_and_stdio_lines_get_the_guard_once_each(app_box):
    w = app_box
    block = {"type": "command", "start": ["npm", "start"]}
    running = box_app.start(w.steward, "boxy", {"name": "Boxy"}, w.folder, {}, block, {"HTTPS_PROXY": URL}, 18556,
                            "tok", {})
    try:
        start = w.spawned[-1]
        assert start[-3:] == ["npm", "--ignore-scripts", "start"] and _once(start, "--ignore-scripts")
        assert _e(start)[S.NPM_ENV] == "true"
        assert box_app.run_once(w.steward, "boxy", w.folder, block, ["npx", "check"], 10) == 0
        health = w.ran[-1]
        assert health[-4:] == ["npx", "--ignore-scripts", "--yes=false", "check"] and _once(health, "--ignore-scripts")
        assert box_app.run_once(w.steward, "boxy", w.folder, block, ["npm", "test", "--no-ig"], 10) == 1   # refused
        man = {"name": "Boxy", "run": {"default": block}}
        got = box_app.stdio(w.folder, man, "adopted:x", ["npm", "exec", "--", "srv"])
        assert got is not None
        argv, _env = got
        assert argv[-6:] == ["npm", "--ignore-scripts", "exec", "--yes=false", "--", "srv"]
        assert _once(argv, "--ignore-scripts") and _e(argv)[S.NPM_ENV] == "true"
    finally:
        box_app.stop(running)


# -- 5. ask_mcp refused by the guard -------------------------------------------------------------------------------

def test_ask_mcp_refused_by_the_guard_is_a_plain_refusal(tmp_path):
    folder = tmp_path / "try"
    folder.mkdir()
    b = broker_mod.Broker(folder, tmp_path / "scratch", {"command_wait_s": 1})
    planned = A.Plan("run", [NODE, NPM, "exec", "--no-ig", "--", "srv"], folder, "npm exec srv")
    got = b.ask_mcp(planned)
    assert got["ok"] is False and "setup programs of packages off" in got["said"]

    class Box:                                    # boxed: the guard refuses in _boxed, before any container
        removed: list = []

        def wrap(self, *a, **k):
            raise AssertionError("never reached")

        def remove(self, name):
            self.removed.append(name)
    b.box = Box()
    got = b.ask_mcp(planned)
    assert got["ok"] is False and "setup programs of packages off" in got["said"] and got["refused"] is True
    assert Box.removed == []                      # nothing was made, so nothing to remove (and no UnboundLocalError)


def test_a_refusal_is_still_a_noshell_for_every_caller():
    assert issubclass(S.Refused, noshell.NoShell)
    assert json.dumps(S.allowed({"npm": ["x"]}))
