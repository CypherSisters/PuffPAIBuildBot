"""Lane t11-noscripts (D194): packages' setup programs stay off unless the owner says Yes.

npm runs no install scripts and pip installs only wheels, in a try and in an install alike (``steward.install_scripts``,
applied in ``jobs.Job.spawn``). A try that needs one asks with ``npm rebuild <names>`` or ``--no-binary <names>``; the
Core raises ONE card for the try naming exactly those packages (``toolsmith_host.setup_programs``), and the install
replays only what that Yes allowed (the run block's ``setup_programs``, read back from the consent store).

The real proofs at the end run the computer's own npm and a throwaway Python venv on local packages whose setup
program writes a marker file: no network."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import REPO, yes
from puffpai_core.consent import card_view
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.packages import plan_cover
from puffpai_core.steward import install_scripts as S
from puffpai_core.steward import jobs, noshell
from puffpai_core.zone3.toolsmith_host import allowlist as A
from puffpai_core.zone3.toolsmith import tries
from puffpai_core.zone3.toolsmith_host import setup_programs as SP

NODE, NPM, NPX = "C:/n/node.exe", "C:/n/node_modules/npm/bin/npm-cli.js", "C:/n/node_modules/npm/bin/npx-cli.js"
PY = "C:/app/.venv/Scripts/python.exe"


def _guard(argv, env=None, allow=None):
    return S.guard(argv, dict(env or {}), allow)


# -- npm: setup programs off, and nothing typed turns them back on ---------------------------------------------------

def test_npm_gets_ignore_scripts_first_and_the_env_says_so_whatever_it_said_before():
    argv, env = _guard([NODE, NPM, "install", "--no-audit"],
                       {"npm_config_ignore_scripts": "false", "NPM_CONFIG_IGNORE_SCRIPTS": "false", "PATH": "x"})
    assert argv == [NODE, NPM, "--ignore-scripts", "install", "--no-audit"]
    assert [k for k in env if k.lower() == "npm_config_ignore_scripts"] == [S.NPM_ENV]
    assert env[S.NPM_ENV] == "true" and env[S.YARN_ENV] == "true" and env["PATH"] == "x"


def test_a_copy_of_npm_cli_inside_the_app_is_guarded_too():
    argv, _env = _guard([NODE, "--no-warnings", "node_modules/npm/bin/npm-cli.js", "ci"])
    assert argv[3:] == ["--ignore-scripts", "ci"]


@pytest.mark.parametrize("words", [
    ["install", "--ignore-scripts=false"], ["--no-ignore-scripts", "i"], ["i", "--ignore-scripts", "false"],
    ["i", "--ignore_scripts=false"], ["ci", "--IGNORE-SCRIPTS=FALSE"], ["run", "x", "--", "--ignore-scripts=0"],
])
def test_a_typed_word_that_turns_scripts_back_on_is_refused_not_dropped(words):
    with pytest.raises(S.Refused, match="setup programs of packages off"):
        _guard([NODE, NPM, *words])
    with pytest.raises(A.Refusal) as e:
        A._npm_args("npm", words, Path("."), Path("."))
    assert e.value.reply()["not_run"]["kind"] == A.DENIED
    assert isinstance(S.Refused("x"), noshell.NoShell)          # every caller already says a NoShell plainly


def test_npm_rebuild_with_names_runs_their_scripts_only_after_her_yes_for_exactly_them():
    with pytest.raises(S.Refused, match="bcrypt: the owner did not say Yes"):
        _guard([NODE, NPM, "rebuild", "bcrypt"])
    with pytest.raises(S.Refused, match="sharp"):
        _guard([NODE, NPM, "rebuild", "bcrypt", "sharp"], allow={"npm": ["bcrypt"]})
    argv, env = _guard([NODE, NPM, "rebuild", "bcrypt"], {"npm_config_ignore_scripts": "true"}, {"npm": ["bcrypt"]})
    assert argv == [NODE, NPM, "--ignore-scripts=false", "rebuild", "bcrypt"] and env[S.NPM_ENV] == "false"
    argv, env = _guard([NODE, NPM, "install"], allow={"npm": ["bcrypt"]})          # her Yes is for that rebuild only
    assert argv[2] == "--ignore-scripts" and env[S.NPM_ENV] == "true"
    argv, _env = _guard([NODE, NPM, "rebuild"])                                    # no names: relinks, runs nothing
    assert argv[2] == "--ignore-scripts"
    with pytest.raises(S.Refused, match="not a package name"):
        _guard([NODE, NPM, "rebuild", "../x"])


def test_npx_and_npm_exec_never_fetch_a_new_package_even_after_a_typed_yes():
    argv, _ = _guard([NODE, NPX, "-y", "serve", "-l", "3000"])
    assert argv[2:] == ["--ignore-scripts", "-y", "--yes=false", "serve", "-l", "3000"]   # the last word npm reads wins
    argv, _ = _guard([NODE, NPM, "exec", "--yes", "--", "vite", "build"])
    assert argv[2:] == ["--ignore-scripts", "exec", "--yes", "--yes=false", "--", "vite", "build"]
    argv, _ = _guard([NODE, NPM, "x", "-p", "cowsay", "cowsay", "hi"])
    assert argv[2:] == ["--ignore-scripts", "x", "-p", "cowsay", "--yes=false", "cowsay", "hi"]


def test_pnpm_and_yarn_through_npx_keep_their_own_setup_programs_off():
    argv, _ = _guard([NODE, NPX, "-y", "pnpm@9.1.0", "install", "--frozen-lockfile"])
    assert argv[2:] == ["--ignore-scripts", "-y", "pnpm@9.1.0", "install", "--ignore-scripts", "--frozen-lockfile"]
    argv, _ = _guard([NODE, NPX, "-y", "pnpm", "run", "dev"])        # pnpm refuses the flag on run; the env holds
    assert argv[2:] == ["--ignore-scripts", "-y", "pnpm", "run", "dev"]
    argv, env = _guard([NODE, NPX, "-y", "yarn", "dev"])
    assert argv[2:] == ["--ignore-scripts", "-y", "yarn", "--ignore-scripts", "dev"] and env[S.YARN_ENV] == "true"
    for words in (["-y", "pnpm", "dlx", "cowsay"], ["-y", "yarn", "create", "vite"], ["-y", "pnpm", "--dir", "a", "dlx", "x"],
                  ["-y", "pnpm", "install", "--config.ignore-scripts=false"]):
        with pytest.raises(S.Refused):
            _guard([NODE, NPX, *words])
    # the exception is for pnpm or yarn alone, with pnpm's command word found; anything else fetches nothing
    argv, _ = _guard([NODE, NPX, "-y", "-p", "pnpm", "-p", "other", "cmd"])
    assert "--yes=false" in argv and argv.index("--yes=false") < argv.index("cmd")
    argv, _ = _guard([NODE, NPM, "exec", "--package=pnpm", "--", "pnpm", "install"])
    assert argv.index("--yes=false") < argv.index("--")


# -- pip: wheels only --------------------------------------------------------------------------------------------------

def test_pip_installs_get_only_binary_right_after_the_subcommand_and_in_the_env():
    argv, env = _guard([PY, "-m", "pip", "install", "-r", "requirements.txt"],
                       {"PIP_NO_BINARY": ":all:", "pip_only_binary": ":none:", "PIP_INDEX_URL": "kept"})
    assert argv == [PY, "-m", "pip", "install", "--only-binary=:all:", "-r", "requirements.txt"]
    assert env[S.PIP_ENV] == ":all:" and "PIP_NO_BINARY" not in env and "pip_only_binary" not in env
    assert env["PIP_INDEX_URL"] == "kept"
    assert _guard([PY, "-X", "utf8", "-mpip", "download", "x"])[0][4:] == ["download", "--only-binary=:all:", "x"]
    assert _guard([PY, "-m", "pip", "install", "."])[0][3:] == ["install", "--only-binary=:all:", "."]   # its own code builds
    assert _guard([PY, "-m", "pip", "list"])[0] == [PY, "-m", "pip", "list"]
    assert _guard([PY, "app.py", "-m", "pip"])[0] == [PY, "app.py", "-m", "pip"]                    # not pip at all


@pytest.mark.parametrize("words", [
    ["install", "--no-binary", ":all:", "x"], ["install", "--no-binary=:all:", "x"], ["install", "--no-bin=:all:", "x"],
    ["install", "--no-binary", "x,:all:", "x"], ["install", "--only-binary=:none:", "x"],
    ["install", "--only-bin", ":none:", "x"],
])
def test_no_binary_all_and_only_binary_none_never_run(words):
    with pytest.raises(S.Refused, match="only ready-built packages"):
        _guard([PY, "-m", "pip", *words])
    with pytest.raises(A.Refusal) as e:
        A._pip_args(words, Path("."), Path("."))
    assert e.value.reply()["not_run"]["kind"] == A.DENIED


def test_pip_no_binary_names_build_from_source_only_with_her_yes_for_exactly_them():
    with pytest.raises(S.Refused, match="srt: the owner did not say Yes"):
        _guard([PY, "-m", "pip", "install", "--no-binary", "srt", "x"])
    argv, _ = _guard([PY, "-m", "pip", "install", "--no-binary=SRT", "x"], allow={"pip": ["srt"]})
    assert argv[3:] == ["install", "--only-binary=:all:", "--no-binary=SRT", "x"]
    A._pip_args(["install", "--no-binary", "srt", "x"], Path("."), Path("."))      # a try asks for it: her card
    assert S.wants([PY, "-m", "pip", "install", "--no-binary=A_b,c.d", "x"]) == {"pip": ["a-b", "c-d"]}


def test_setup_py_and_package_managers_from_node_modules_are_not_run_in_a_try(tmp_path):
    for script in ("setup.py", "sub/setup.py", "SETUP.PY"):
        with pytest.raises(A.Refusal, match="python -m pip install ."):
            A._python_args([script, "install"], tmp_path, tmp_path)
    for script in ("node_modules/pnpm/bin/pnpm.cjs", "node_modules\\yarn\\bin\\yarn.js",
                   "node_modules/@yarnpkg/cli/x.js", "a/node_modules/corepack/dist/corepack.js"):
        with pytest.raises(A.Refusal, match="node_modules"):
            A._node_args([script, "install"], tmp_path, tmp_path)
    A._python_args(["app.py"], tmp_path, tmp_path)
    A._node_args(["node_modules/vite/bin/vite.js", "build"], tmp_path, tmp_path)


# -- the try's one card ----------------------------------------------------------------------------------------------

class _Cards:
    def __init__(self):
        self.cards, self.status, self.expired = {}, {}, []

    def consent_card(self, scope, card, floor):
        cid = f"sp_{len(self.cards) + 1}"
        self.cards[cid] = {"scope": scope, "card": json.loads(json.dumps(card))}
        self.status[cid] = "pending"
        return {"consent_id": cid, "card_sha": f"sha-{cid}"}

    def consent_state(self, cid):
        return {"status": self.status.get(cid, "gone"), "card_sha": f"sha-{cid}"}

    def consent_expire(self, cid, note=""):
        self.expired.append(cid)
        self.status[cid] = "expired"


def _try():
    ports = _Cards()
    broker = SimpleNamespace(allowed={})
    rec = SimpleNamespace(id="t1", build_id="b-20261112-abc123", pkg_id="garden", cand={"name": "Garden"},
                          broker=broker, approvals={}, scripts_card=None, scripts_yes=None)
    trials = SimpleNamespace(ports=ports, of_build=lambda b: [rec] if b == rec.build_id else [],
                             host=SimpleNamespace(_consent_status=lambda cid: ports.consent_state(cid)["status"]))
    return trials, rec, ports


def _planned(*words):
    return SimpleNamespace(kind="run", argv=[NODE, NPM, *words], cwd=".")


def test_npm_rebuild_names_raise_one_card_naming_them_and_waits_in_place():
    trials, rec, ports = _try()
    assert SP.ask(trials, rec, _planned("install")) is None               # nothing asked: it just runs
    got = SP.ask(trials, rec, _planned("rebuild", "bcrypt", "sharp"))
    cid = got["ask"]["step_id"]
    assert got["ok"] is False and rec.approvals["setup_programs"] == cid
    card = ports.cards[cid]
    assert card["scope"] == {"kind": "package", "target": "toolsmith-build-abc123.scripts-t1"}
    lines = card["card"]["lines"]
    assert ("These packages want to run their own setup program on this computer: bcrypt, sharp. A setup program "
            "can do anything you can do.") in lines
    assert card["card"]["setup_programs"] == {"npm": ["bcrypt", "sharp"]}
    shown = card_view({**card["card"], "puffpai_yes": {"scope": card["scope"]}})
    assert shown["lines"] == lines and "bcrypt" in shown["title"]
    assert SP.step_state(trials, rec.build_id, cid) == "open"
    assert SP.ask(trials, rec, _planned("rebuild", "bcrypt", "sharp"))["ask"]["step_id"] == cid   # the same card
    assert rec.broker.allowed == {}                                       # nothing runs before her answer


def test_her_yes_lets_exactly_those_run_and_one_card_is_all_a_try_gets():
    trials, rec, ports = _try()
    cid = SP.ask(trials, rec, _planned("rebuild", "bcrypt"))["ask"]["step_id"]
    ports.status[cid] = "granted"
    assert SP.step_state(trials, rec.build_id, cid) == "done"
    assert SP.ask(trials, rec, _planned("rebuild", "bcrypt")) is None
    assert rec.broker.allowed == {"npm": ["bcrypt"]}
    assert rec.scripts_yes == {"consent_id": cid, "npm": ["bcrypt"]}
    got = SP.ask(trials, rec, _planned("rebuild", "sharp"))
    assert "one card for setup programs" in got["said"] and "ask" not in got and len(ports.cards) == 1
    ports.status[cid] = "revoked"                                         # she takes it back
    SP.still_live(trials, rec)
    assert rec.broker.allowed == {} and rec.scripts_yes is None


@pytest.mark.parametrize("answer", ["declined", "expired"])
def test_her_no_ends_this_try_and_nothing_runs(answer):
    trials, rec, ports = _try()
    cid = SP.ask(trials, rec, SimpleNamespace(kind="run", argv=[PY, "-m", "pip", "install", "--no-binary", "srt", "x"],
                                              cwd="."))["ask"]["step_id"]
    assert ports.cards[cid]["card"]["setup_programs"] == {"pip": ["srt"]}
    assert any("building it from its source code" in ln for ln in ports.cards[cid]["card"]["lines"])
    ports.status[cid] = answer
    assert SP.step_state(trials, rec.build_id, cid) == "skipped"       # Toolsmith ends the try: "Skipped by you"
    got = SP.ask(trials, rec, SimpleNamespace(kind="run", argv=[PY, "-m", "pip", "install", "--no-binary", "srt", "x"],
                                              cwd="."))
    assert got["skipped"] is True and rec.broker.allowed == {}


def test_a_card_still_waiting_closes_when_the_try_ends():
    trials, rec, ports = _try()
    cid = SP.ask(trials, rec, _planned("rebuild", "bcrypt"))["ask"]["step_id"]
    SP.close(trials, rec)
    assert ports.expired == [cid]


def test_toolsmith_is_told_which_setup_programs_did_not_run(tmp_path):
    lock = {"lockfileVersion": 3, "packages": {"": {"hasInstallScript": True},
                                               "node_modules/bcrypt": {"hasInstallScript": True},
                                               "node_modules/a/node_modules/@s/b": {"hasInstallScript": True},
                                               "node_modules/plain": {}}}
    (tmp_path / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    assert S.skipped_npm(tmp_path) == ["@s/b", "bcrypt"]
    got = SP.told(SimpleNamespace(kind="run", argv=[NODE, NPM, "install"], cwd=tmp_path), {"said": "Done.", "exit": 0})
    assert "@s/b, bcrypt" in got["said"] and "npm rebuild" in got["said"]
    got = SP.told(SimpleNamespace(kind="run", argv=[PY, "-m", "pip", "install", "x"], cwd=tmp_path),
                  {"said": "It ended with exit code 1.", "exit": 1, "output": "ERROR: No matching distribution found for srt"})
    assert "--no-binary srt" in got["said"]


# -- the install replays the same answer -----------------------------------------------------------------------------

def _manifest(programs=None):
    block = {"type": "command", "setup": ["npm install", "npm rebuild bcrypt"], "start": ["{node}", "server.js"]}
    if programs is not None:
        block["setup_programs"] = programs
    return {"schema": "puffpai-package/1", "id": "garden", "kind": "app", "name": "Garden", "version": "1.0.0",
            "run": {"default": block}}


def test_the_core_writes_her_yes_into_the_manifest_never_toolsmiths():
    sent = _manifest({"npm": ["bcrypt", "evil"]})                      # Toolsmith wrote more than she allowed
    out = S.with_programs(sent, {"consent_id": "c_1", "npm": ["bcrypt"]})
    assert out["run"]["default"]["setup_programs"] == {"npm": ["bcrypt"]}
    assert "setup_programs" not in S.with_programs(sent, None)["run"]["default"]
    assert sent["run"]["default"]["setup_programs"] == {"npm": ["bcrypt", "evil"]}       # a copy; the sent one is kept


class _Consent:
    def __init__(self, records):
        self.records = records

    def granted(self, cid):
        return self.records.get(cid)


def _yes_card(names, target="toolsmith-build-abc123.scripts-t1"):
    return {"scope": {"kind": "package", "target": target},
            "card": {"try_setup_programs": True, "setup_programs": names}}


def test_plan_cover_reads_her_yes_from_the_store_and_says_what_she_did_not_allow():
    plan = {"setup_programs": {"consent_id": "c_1", "npm": ["bcrypt"]}}
    consent = _Consent({"c_1": _yes_card({"npm": ["bcrypt"]})})
    yes_rec = S.yes_record(consent, plan, "toolsmith-build-abc123")
    assert yes_rec == {"npm": ["bcrypt"]}
    assert S.not_allowed({"npm": ["bcrypt"]}, yes_rec) == []
    for bad in (_Consent({}), _Consent({"c_1": _yes_card({"npm": ["bcrypt"]}, "toolsmith-build-other.scripts-t1")}),
                _Consent({"c_1": _yes_card({"npm": ["bcrypt", "x"]})})):
        assert S.yes_record(bad, plan, "toolsmith-build-abc123") == {}
    env = {"jobs": [], "install_hosts": [], "setup": []}
    lines = plan_cover.difference(_manifest({"npm": ["bcrypt"]}), env, "github:a/b", programs=yes_rec)
    assert not any("setup programs" in ln for ln in lines)
    lines = plan_cover.difference(_manifest({"npm": ["bcrypt", "sharp"]}), env, "github:a/b", programs=yes_rec)
    assert ("It runs the setup programs of packages you did not allow in its try: sharp. A setup program can do "
            "anything you can do.") in lines


def test_the_install_card_names_the_setup_programs_it_runs():
    plain = card_view({"puffpai_yes": {"scope": {"kind": "package", "target": "x"}}, "name": "X",
                       "setup_programs": {"pip": ["srt"]}})["lines"]
    assert any(ln.startswith("Setup programs: these packages run their own setup program") and "srt" in ln
               for ln in plain)
    allowed = card_view({"puffpai_yes": {"scope": {"kind": "package", "target": "x"}}, "name": "X",
                         "setup_programs": {"npm": ["bcrypt"]}, "setup_programs_allowed": True})["lines"]
    assert "You allowed these setup programs in its try: bcrypt. Its install runs the same ones." in allowed


def test_the_manifest_contract_takes_setup_programs_and_local_voice_names_srt():
    bad = _manifest({"npm": ["../x"]})
    assert any("setup_programs" in p for p in manifest_mod.validate(bad))
    voice = json.loads((REPO / "packages" / "local-voice" / "puffpai.json").read_text(encoding="utf-8"))
    assert manifest_mod.validate(voice) == []
    assert S.of_manifest(voice) == {"pip": ["srt"]}


def _package(folder: Path, setup: list, programs=None) -> Path:
    folder.mkdir(parents=True)
    (folder / "server.py").write_text("print('hi')\n", encoding="utf-8")
    block = {"type": "command", "setup": setup, "start": ["{python}", "server.py"],
             "env": {"PORT": "{port}", "HOST": "127.0.0.1"}}
    if programs:
        block["setup_programs"] = programs
    manifest = {
        "schema": "puffpai-package/1", "id": "scripts-app", "kind": "app", "name": "Scripts App", "version": "1.0.0",
        "description": "A test app whose setup builds one package.", "author": "Cypher Sisters", "license": "MIT",
        "run": {"default": block}, "health": {"url": "http://127.0.0.1:{port}/", "expect": 200, "every_s": 60},
        "ui": {"pages": [{"id": "main", "title": "S", "url": "http://127.0.0.1:{port}/", "show": "new_tab"}]},
        "needs": {"hosts": []}, "consent": "A test app. It does not use the internet.",
    }
    (folder / "puffpai.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def test_steward_setup_runs_only_the_setup_programs_its_card_named(core, drawbridge, tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(jobs, "run", lambda argv, cwd, env, log, timeout_s, **kw: ran.append((list(argv), kw)) or 0)
    core.packages.start_after_install = False
    folder = _package(tmp_path / "src" / "scripts-app", ["{python} -m pip install --no-binary=srt srt"], {"pip": ["srt"]})
    staged = core.packages.add(str(folder))
    assert staged["card"]["setup_programs"] == {"pip": ["srt"]}
    assert any("srt" in ln and "setup program" in ln for ln in card_view(staged["card"])["lines"])
    assert yes(core, staged)["status"] == "installed"
    assert ran and ran[0][1] == {"allow": {"pip": ["srt"]}}


def test_steward_refuses_a_setup_step_whose_setup_program_no_card_named(core, drawbridge, tmp_path):
    core.packages.start_after_install = False
    folder = _package(tmp_path / "src" / "scripts-app", ["{python} -m pip install --no-binary=srt srt"])
    got = yes(core, core.packages.add(str(folder)))
    assert got["status"] == "failed", got
    said = " ".join(got["problems"])
    assert "Setup step 1" in said and "was not run" in said and "srt" in said, said


# -- real proofs: the computer's own npm, and a throwaway venv's pip -------------------------------------------------

_NODE = noshell.node_exe()
_NPM = noshell.npm_cli(_NODE, "npm") if _NODE else None
needs_npm = pytest.mark.skipif(not (_NODE and _NPM), reason="Node.js with npm is not on this computer")
_WRITE = ("const fs=require('fs');const p=require('path');"
          "fs.writeFileSync(p.join(process.argv[2], process.argv[3] + '.txt'), 'ran');\n")


def _npm_app(tmp_path: Path) -> tuple[Path, Path, dict]:
    marks, fx = tmp_path / "marks", tmp_path / "fx"
    tmp_path.mkdir(parents=True, exist_ok=True)
    marks.mkdir()
    fx.mkdir()
    env = {**os.environ, "npm_config_cache": str(tmp_path / "npm-cache"), "npm_config_audit": "false",
           "npm_config_fund": "false", "npm_config_update_notifier": "false"}
    mark = str(marks).replace("\\", "/")
    for name, hook in (("dep-a", "postinstall"), ("dep-b", "preinstall")):
        d = fx / name
        d.mkdir()
        (d / "write.js").write_text(_WRITE)
        (d / "index.js").write_text("module.exports = 1;\n")
        (d / "package.json").write_text(json.dumps({"name": name, "version": "1.0.0",
                                                    "scripts": {hook: f"node write.js {mark} {name}"}}))
        subprocess.run([_NODE, str(_NPM), "pack", "--pack-destination", str(fx)], cwd=d, env=env, check=True,
                       capture_output=True, timeout=120)
    app = fx / "app"
    app.mkdir()
    (app / "write.js").write_text(_WRITE)
    (app / "package.json").write_text(json.dumps({
        "name": "app", "version": "1.0.0", "private": True, "scripts": {"postinstall": f"node write.js {mark} root"},
        "dependencies": {n: f"file:../{n}-1.0.0.tgz" for n in ("dep-a", "dep-b")}}))
    (app / ".npmrc").write_text("ignore-scripts=false\n")                     # hostile: tries to turn them back on
    env["npm_config_ignore_scripts"] = "false"                                 # hostile, from outside
    return app, marks, env


def _marks(marks: Path) -> list[str]:
    return sorted(p.stem for p in marks.iterdir())


@needs_npm
def test_real_npm_runs_no_setup_program_then_only_the_one_she_allowed(tmp_path):
    app, marks, env = _npm_app(tmp_path)
    log = tmp_path / "npm.log"
    code = jobs.run([_NODE, str(_NPM), "install", "--offline"], app, env, log, 300)
    assert code == 0, log.read_text(errors="replace")[-2000:]
    assert (app / "node_modules" / "dep-a").is_dir() and _marks(marks) == []          # installed, nothing ran
    assert S.skipped_npm(app) == ["dep-a", "dep-b"]
    with pytest.raises(S.Refused):                                                     # no Yes: never started
        jobs.run([_NODE, str(_NPM), "rebuild", "dep-a"], app, env, log, 300)
    with pytest.raises(S.Refused):
        jobs.run([_NODE, str(_NPM), "install", "--offline", "--ignore-scripts=false"], app, env, log, 300)
    assert _marks(marks) == []
    code = jobs.run([_NODE, str(_NPM), "rebuild", "dep-a"], app, env, log, 300, allow={"npm": ["dep-a"]})
    assert code == 0 and _marks(marks) == ["dep-a"]                                    # only hers, not dep-b, not root
    code = jobs.run([_NODE, str(_NPM), "run", "postinstall"], app, env, log, 300)     # the app's own, by its name
    assert code == 0 and _marks(marks) == ["dep-a", "root"]


class _TryHooks(tries.Hooks):
    """Toolsmith's hooks in a real try; her answer on the card is given when Toolsmith waits for it."""

    def __init__(self, cards, answer):
        self.cards, self.answer, self.asked, self.said, self.states = cards, answer, [], [], []
        self.link, self.read = None, []

    def say(self, line):
        self.said.append(line)

    def status(self, state, line=""):
        self.states.append((state, line))

    def wait_step(self, step_id):
        self.asked.append(step_id)
        self.cards.status[step_id] = "granted" if self.answer == "done" else "declined"
        self.read.append(self.link.step_state(step_id))           # what Toolsmith's own wait reads
        return self.answer


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@needs_npm
@pytest.mark.parametrize("answer", ["done", "skipped"])
def test_real_try_runs_no_setup_program_and_her_card_decides_the_one_asked_for(tmp_path, state, monkeypatch, answer):
    """The whole path in one try: Toolsmith's process, the Core's routes, Trials, the broker and the real npm."""
    from toolsmith_fakes import World

    app, marks, env = _npm_app(tmp_path / "npm")
    monkeypatch.setenv("npm_config_cache", env["npm_config_cache"])
    monkeypatch.setenv("npm_config_ignore_scripts", "false")                   # hostile, from outside the Core
    files = {"README.md": "# Garden\n\nA page for the garden.\n", "write.js": _WRITE, ".npmrc": "ignore-scripts=false\n",
             "package.json": json.dumps({"name": "garden", "version": "1.0.0", "private": True,
                                         "dependencies": {n: f"file:./vendor/{n}-1.0.0.tgz" for n in ("dep-a", "dep-b")}})}
    w = World(tmp_path / "w", state)
    try:
        repo = tmp_path / "repos" / "garden"
        for rel, text in files.items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(text, encoding="utf-8")
        w.ports.fixture_repo = repo
        cards = _Cards()
        w.ports.consent_card = cards.consent_card
        plain_state = w.ports.consent_state
        w.ports.consent_state = lambda cid: cards.consent_state(cid) if cid in cards.cards else plain_state(cid)
        cand = {"name": "garden", "full_name": "example/garden", "stars": 5, "description": "An app",
                "readme_steps": [], "runtime": "node", "tries_in": "native", "programs": [], "source": "github"}
        b = w.build_with_yes([cand], {"name": "Job for garden", "does": "Helps", "sample_ask": "What now?"})
        link = w.link(b["id"])
        hooks = _TryHooks(cards, answer)
        hooks.link = link
        job = b["jobs"][0]
        t = tries.Try(job, job["plan"]["candidates"][0], link=link, settings=link.build()["settings"], hooks=hooks)
        assert t.call("download", {})["ok"]
        (t.folder / "vendor").mkdir()
        for n in ("dep-a", "dep-b"):
            shutil.copy(app.parent / f"{n}-1.0.0.tgz", t.folder / "vendor")
        got = t.call("run", {"program": "npm", "args": ["install", "--offline", "--no-audit", "--no-fund"]})
        assert got["ok"], got
        assert "setup program that BuildBot did not run" in got["said"] and "dep-a, dep-b" in got["said"]
        assert _marks(marks) == [] and (t.folder / "node_modules" / "dep-a").is_dir()
        got = t.call("run", {"program": "npm", "args": ["rebuild", "dep-a"]})
        cid = hooks.asked[0]
        shown = cards.cards[cid]["card"]
        assert shown["setup_programs"] == {"npm": ["dep-a"]} and "dep-a" in shown["title"]
        assert hooks.read == ["done" if answer == "done" else "skipped"]         # her card, read as a step
        if answer == "done":
            assert got["ok"], got
            assert _marks(marks) == ["dep-a"]                                    # hers only: not dep-b
            rec = w.host.trials.get(b["id"], t.try_id)
            assert rec.scripts_yes == {"consent_id": cid, "npm": ["dep-a"]}
        else:
            assert t.skipped and t.finished and _marks(marks) == []
        t.close()
    finally:
        w.host.stop(timeout=10)


_BASE_PY = Path(sys.base_prefix) / ("python.exe" if os.name == "nt" else "bin/python3")


#: D222: the sdist's own setup program when the venv has no setuptools (Python 3.12's venv ships none, so a build with
#: --no-build-isolation could not even start setup.py): a build backend inside the sdist, which marks as setup.py does.
_BACKEND = '''import base64, hashlib, zipfile
from pathlib import Path
Path(r"{mark}").write_text("ran")
_FILES = {{"evildep.py": b"X = 1\\n",
          "evildep-1.0.dist-info/METADATA": b"Metadata-Version: 2.1\\nName: evildep\\nVersion: 1.0\\n",
          "evildep-1.0.dist-info/WHEEL": b"Wheel-Version: 1.0\\nGenerator: t\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n"}}


def get_requires_for_build_wheel(config_settings=None):
    return []


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    name, record = "evildep-1.0-py3-none-any.whl", []
    with zipfile.ZipFile(Path(wheel_directory) / name, "w") as z:
        for path, data in _FILES.items():
            z.writestr(path, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            record.append(f"{{path}},sha256={{digest}},{{len(data)}}")
        z.writestr("evildep-1.0.dist-info/RECORD", "\\n".join(record + ["evildep-1.0.dist-info/RECORD,,"]) + "\\n")
    return name
'''


def _sdist(index: Path, marks: Path, backend: bool = False) -> None:
    src = index.parent / "evildep-1.0"
    src.mkdir(parents=True)
    (src / "setup.py").write_text(f"from pathlib import Path\nPath(r'{marks / 'evildep.txt'}').write_text('ran')\n"
                                  "from setuptools import setup\nsetup(name='evildep', version='1.0', py_modules=['evildep'])\n")
    if backend:
        (src / "pp_backend.py").write_text(_BACKEND.format(mark=marks / "evildep.txt"))
        (src / "pyproject.toml").write_text('[build-system]\nrequires = []\nbuild-backend = "pp_backend"\n'
                                            'backend-path = ["."]\n')
    (src / "evildep.py").write_text("X = 1\n")
    (src / "PKG-INFO").write_text("Metadata-Version: 2.1\nName: evildep\nVersion: 1.0\n")
    index.mkdir()
    with tarfile.open(index / "evildep-1.0.tar.gz", "w:gz") as tf:
        tf.add(src, arcname="evildep-1.0")


@pytest.mark.skipif(not _BASE_PY.is_file(), reason="no base Python to make a venv with")
def test_real_pip_builds_no_source_package_then_only_the_one_she_allowed(tmp_path):
    venv = tmp_path / "venv"
    subprocess.run([str(_BASE_PY), "-I", "-m", "venv", str(venv)], check=True, capture_output=True, timeout=300)
    py = str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    marks, index = tmp_path / "marks", tmp_path / "idx" / "index"
    marks.mkdir()
    has_setuptools = subprocess.run([py, "-I", "-c", "import setuptools"], capture_output=True, timeout=120).returncode == 0
    _sdist(index, marks, backend=not has_setuptools)
    hostile = tmp_path / "pip.ini"
    hostile.write_text("[global]\nno-binary = :all:\n")
    env = {**os.environ, "PIP_NO_BINARY": ":all:", "PIP_CONFIG_FILE": str(hostile), "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    base = [py, "-m", "pip", "install", "--no-cache-dir", "--no-index", "--find-links", str(index)]
    log = tmp_path / "pip.log"
    code = jobs.run([*base, "evildep"], tmp_path, env, log, 600)
    assert code != 0 and "No matching distribution found for evildep" in log.read_text(errors="replace")
    assert list(marks.iterdir()) == []                                   # its setup.py never ran
    with pytest.raises(S.Refused):
        jobs.run([*base, "--no-binary", "evildep", "--no-build-isolation", "evildep"], tmp_path, env, log, 600)
    assert list(marks.iterdir()) == []
    jobs.run([*base, "--no-binary", "evildep", "--no-build-isolation", "evildep"], tmp_path, env, log, 600,
             allow={"pip": ["evildep"]})
    assert (marks / "evildep.txt").is_file()                            # her Yes: its setup program ran
