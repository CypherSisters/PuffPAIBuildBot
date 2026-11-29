"""D247: updating a BuildBot in place (scripts/update_bot.py, update.ps1, update.sh) and the build marker
(core/puffpai_core/buildmark.py). The updater runs here on small fake trees in a temp folder: its calls into the old
code ("puffpai shutdown", "puffpai where", "puffpai update") are stood in for, everything else is real (files,
renames, the bot's lock, the folder's lock, zip files, git, and a real process ended in the middle for the crash
loop)."""

from __future__ import annotations

import builtins
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest

from puffpai_core import buildmark, cli

REPO = Path(__file__).resolve().parents[1]
UPDATER = REPO / "scripts" / "update_bot.py"
spec = importlib.util.spec_from_file_location("update_bot", UPDATER)
ub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ub)
REAL_PROCESSES = ub.processes

PYPROJECT = '[build-system]\nrequires = ["setuptools>=77"]\n\n[project]\nname = "puffpai-core"\nversion = "2.0.0"\n'
FREE_PORT = 8523          # nothing listens there: a stopped bot's port (8520-8529; never 8420-8422 or 8490-8519)


# -- the build marker ---------------------------------------------------------------------------------------------
def test_a_tree_with_no_marker_is_test16_or_older(tmp_path):
    assert buildmark.this_build(tmp_path) == {"name": "test16 or older", "number": 16}
    assert ub.tree_marker(tmp_path)["number"] == 16


def test_the_marker_is_read_and_a_bad_one_is_not_used(tmp_path):
    (tmp_path / "BUILD.json").write_text(json.dumps({"name": "test17", "number": 17, "top": ["core"]}))
    assert buildmark.this_build(tmp_path) == {"name": "test17", "number": 17}
    assert ub.tree_marker(tmp_path)["top"] == ["core"]
    for bad in ('{"name": "../x", "number": 17}', '{"name": "t", "number": "17"}', '{"name": "t", "number": 0}',
                '{"name": "t", "number": 17, "top": ["../x"]}', "not json", "[17]", "[" * 200000):
        (tmp_path / "BUILD.json").write_text(bad)
        assert ub.tree_marker(tmp_path) is None, bad[:40]
        if '"top"' not in bad:                           # the Core reads only the name and number
            assert buildmark.this_build(tmp_path) is None, "a marker that is there but can't be read is an unknown build"
    (tmp_path / "BUILD.json").unlink()
    (tmp_path / "BUILD.json").mkdir()
    assert ub.tree_marker(tmp_path) is None and buildmark.this_build(tmp_path) is None


def test_this_repo_names_its_build_and_no_commit():
    got = json.loads((REPO / "BUILD.json").read_text())
    assert isinstance(got["name"], str) and got["name"] and isinstance(got["number"], int) and got["number"] >= 20
    assert (REPO / "scripts" / "build-files" / f"{got['name']}.json").is_file()
    assert "commit" not in got, "a file in the tree can't name the commit that holds it"


def test_the_updater_never_goes_to_an_older_or_the_same_or_an_unmarked_build():
    t16, t17 = dict(ub.UNMARKED), {"name": "test17", "number": 17, "top": None}
    assert ub.compare(t16, t17) is None
    assert "older" in ub.compare(t17, t16 | {"name": "test15", "number": 15})
    assert "You already have the latest BuildBot, test17 (build 17)" in ub.compare(t17, dict(t17))
    assert "does not say which build" in ub.compare(t16, dict(ub.UNMARKED))


# -- the Core refuses a bot a newer build last ran, and nothing it can't read stops a start --------------------------
def _record(state: Path, text: str) -> Path:
    (state / "settings").mkdir(parents=True, exist_ok=True)
    path = state / "settings" / "build.json"
    path.write_text(text)
    return path


def _newer(state: Path) -> None:
    _record(state, json.dumps({"name": "test999999", "number": 999999}))


def test_the_core_records_its_build_and_refuses_a_bot_a_newer_build_ran(tmp_path):
    state = tmp_path / "bot"
    state.mkdir()
    assert buildmark.refusal(state) == []
    assert buildmark.record(state)
    assert buildmark.bot_build(state) == buildmark.this_build()
    _newer(state)
    lines = buildmark.refusal(state)
    assert "test999999" in lines[0] and "did not start" in lines[0] and "update this BuildBot folder" in lines[1]
    with pytest.raises(buildmark.NewerBot):
        buildmark.check(state)


@pytest.mark.parametrize("text", ["{broken", "[" * 200000, '{"name": "test99", "number": 99, "pad": "' + "x" * 70000 + '"}',
                                  "\xff\xfe", '{"name": "test99", "number": 1e400}'],
                         ids=["broken", "deep", "huge", "not-utf8", "inf"])
def test_a_record_that_cant_be_read_never_stops_a_start(tmp_path, text):
    state = tmp_path / "bot"
    _record(state, text)
    assert buildmark.bot_build(state) is None and buildmark.refusal(state) == []


def test_a_record_that_is_a_folder_is_no_record_and_writing_it_fails_plainly(tmp_path, caplog):
    state = tmp_path / "bot"
    (state / "settings" / "build.json").mkdir(parents=True)
    assert buildmark.refusal(state) == []
    assert buildmark.record(state) is False
    assert "could not write which build ran this bot" in caplog.text and "It starts anyway" in caplog.text


def test_where_and_start_survive_a_deep_record(tmp_path, monkeypatch, capsys):
    state = tmp_path / "bot"
    _record(state, "[" * 200000)
    monkeypatch.setenv("PUFFPAI_STATE", str(state))
    assert cli.main(["where"]) == 0
    assert "last run by: no record" in capsys.readouterr().out
    from puffpai_core.api.app import create_app, start_core
    (state / "settings" / "build.json").unlink()
    (state / "settings" / "build.json").mkdir()
    app = create_app(state)
    monkeypatch.setattr("puffpai_core.api.app.wire_core", lambda a: (_ for _ in ()).throw(RuntimeError("got past")))
    with pytest.raises(RuntimeError, match="got past"):
        start_core(app)                                  # the guard and the record are passed, nothing raised there


def test_start_core_refuses_before_anything_starts(tmp_path):
    from puffpai_core.api.app import create_app, start_core
    state = tmp_path / "bot"
    _newer(state)
    app = create_app(state)
    with pytest.raises(buildmark.NewerBot):
        start_core(app)
    assert not (state / "settings" / "terminal.json").exists()
    assert json.loads((state / "settings" / "build.json").read_text())["number"] == 999999, "the record is left as it is"


@pytest.mark.parametrize("argv", [["serve"], ["setup"], ["start"], ["app"], ["update"], ["add", "x"], ["remove", "x"]])
def test_every_command_that_opens_the_bot_says_so_and_stops(tmp_path, monkeypatch, capsys, argv):
    state = tmp_path / "bot"
    _newer(state)
    monkeypatch.setenv("PUFFPAI_STATE", str(state))
    assert cli.main(argv) == 1
    assert "newer than this copy of BuildBot" in capsys.readouterr().out


def test_where_names_the_build_and_the_last_one_that_ran_the_bot(tmp_path, monkeypatch, capsys):
    state = tmp_path / "bot"
    state.mkdir()
    monkeypatch.setenv("PUFFPAI_STATE", str(state))
    assert cli.main(["where"]) == 0
    out = capsys.readouterr().out
    this = json.loads((REPO / "BUILD.json").read_text())     # whatever build this tree is: a stamp never breaks this
    this = f"{this['name']} (build {this['number']})"
    assert "  build:       " + this in out and "last run by: no record" in out
    buildmark.record(state)
    cli.main(["where"])
    assert "last run by: " + this in capsys.readouterr().out


# -- zip safety -------------------------------------------------------------------------------------------------------
def _zip(path: Path, entries: dict[str, bytes], links: tuple[str, ...] = ()) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for name in links:
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return path


GOOD = {"b/pyproject.toml": PYPROJECT.encode(), "b/core/puffpai_core/cli.py": b"",
        "b/BUILD.json": b'{"name": "test17", "number": 17}'}


@pytest.mark.parametrize("bad", ["/etc/x", "\\windows\\x", "C:/x.txt", "c:x.txt", "b/../../x", "../x", "b/a:stream",
                                 "b/CON.txt", "b/nul", "b/x. ", "b/x.", "b//x", "b/CONIN$", "b/conout$.log",
                                 "b/COM\u00b9", "b/LPT\u00b2.txt", "b/CON .txt", "b/aux .x", "b/a<b", "b/a|b", "b/a\x01b"])
def test_a_zip_entry_that_would_land_outside_or_on_a_device_is_refused(tmp_path, bad):
    root, problems, _ = ub.zip_plan(_zip(tmp_path / "z.zip", {**GOOD, bad: b"x"}))
    assert problems, bad


def test_a_zip_with_a_link_or_twins_is_refused(tmp_path):
    assert ub.zip_plan(_zip(tmp_path / "l.zip", GOOD, links=("b/core/evil",)))[1]
    assert ub.zip_plan(_zip(tmp_path / "t.zip", {**GOOD, "b/Read.md": b"1", "b/READ.md": b"2"}))[1]


def test_a_clean_zip_unpacks_only_inside_its_staging_folder(tmp_path):
    z = _zip(tmp_path / "ok.zip", {**GOOD, "b/.venv/pyvenv.cfg": b"x", "b/core/__pycache__/a.pyc": b"x",
                                   "b/docs/w\u00e4y.md": b"x"})
    root, problems, infos = ub.zip_plan(z)
    assert (root, problems) == ("b/", [])
    ub.unpack(z, root, infos, tmp_path / "stage")
    got = sorted(str(p.relative_to(tmp_path / "stage")).replace("\\", "/") for p in (tmp_path / "stage").rglob("*") if p.is_file())
    assert got == ["BUILD.json", "core/puffpai_core/cli.py", "docs/w\u00e4y.md", "pyproject.toml"]


def test_the_pip_line_is_quoted(tmp_path):
    line = ub.pip_line(tmp_path / "zip way" / "code")
    assert f'"{tmp_path / "zip way" / "code"}"' in line if ub.WINDOWS else "'" in line


# -- the updater, end to end on fake trees ----------------------------------------------------------------------------
def _tree(folder: Path, files: dict[str, str], encoding: str = "utf-8") -> Path:
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text, encoding=encoding)
    return folder


def snapshot(folder: Path) -> dict[str, str]:
    return {str(p.relative_to(folder)).replace("\\", "/"): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(folder.rglob("*")) if p.is_file()
            and not {"update-backups", ".git"} & set(p.relative_to(folder).parts) and p.name != "core.lock"}


PY = "Scripts/python.exe" if ub.WINDOWS else "bin/python"
EXE = "Scripts/puffpai.exe" if ub.WINDOWS else "bin/puffpai"
SITE = "Lib/site-packages" if ub.WINDOWS else "lib/python3.11/site-packages"
OLD_BUILD = {"pyproject.toml": PYPROJECT, "install.ps1": "# installer\n", "install.sh": "# installer\n",
             "core/puffpai_core/cli.py": "old cli\n", "core/puffpai_core/stale.py": "old module\n",
             "packages/desktop/puffpai.json": '{"id": "desktop"}', "docs/a.md": "old doc\n",
             "tests/test_old.py": "old test\n"}


def _list(name: str, files: dict[str, str]) -> str:
    """A shipped build list, as scripts/cut_build.py writes it."""
    import hashlib
    return json.dumps({"name": name, "files": {k: hashlib.sha256(v.encode().replace(b"\r\n", b"\n")).hexdigest()
                                               for k, v in files.items()}})


def make_trees(tmp: Path, folder: str = "BuildBotv2", pth_encoding: str = "utf-8") -> tuple[Path, Path, Path]:
    """(old test16 tree, unpacked new test17 build, the bot's own folder). The new build ships test16's file list."""
    home = tmp / "home"
    old = _tree(tmp / folder / "code", OLD_BUILD)
    _tree(old, {f".venv/{PY}": "python\n", f".venv/{EXE}": "puffpai\n",
                "Start BuildBot.cmd": f'@echo off\nset "PUFFPAI_BOT=fakebot"\nset "PUFFPAI_HOME={home}"\n',
                "my notes.txt": "mine\n", "puffpai.cmd": "launcher\n"})
    _tree(old, {f".venv/{SITE}/__editable__.puffpai_core-2.0.0.pth": str(old / "core")}, encoding=pth_encoding)
    new_files = {k: v for k, v in OLD_BUILD.items() if k not in ("core/puffpai_core/stale.py", "tests/test_old.py")}
    new = _tree(tmp / "unpacked" / "buildbot-test17", {
        **new_files, "core/puffpai_core/cli.py": "new cli\n", "core/puffpai_core/newmod.py": "new module\n",
        "update.ps1": "# updater\n", "scripts/cut_build.py": "# cut\n",
        "scripts/build-files/test16.json": _list("test16", OLD_BUILD),
        "BUILD.json": json.dumps({"name": "test17", "number": 17,
                                  "top": ["BUILD.json", "core", "docs", "install.ps1", "install.sh", "packages",
                                          "pyproject.toml", "scripts", "update.ps1"]})})
    bot = _tree(home / "fakebot", {
        "registry.db": "rows\n", "settings/wizard.json": "{}", "settings/ports.json": json.dumps({"port": FREE_PORT}),
        "vault/store/blob": "sealed\n", "chat/main.jsonl": "x\n",
        "packages/desktop/puffpai.json": "v16", "packages/installs.json": "{}", "packages/someapp/big.bin": "big\n",
        "packages/.started/desktop.json": "tree of v16",       # each app's start record: found by the proof run
        "packages/.staging/half/x": "temp\n",
        "data/desktop/layout.json": "{}", "data/someapp/model.bin": "huge\n", "data/knowledge/book.zim": "book\n",
        "cache/pycache/x": "c\n", "core.lock": ""})
    return old, new, bot


def tree_hash(folder: Path) -> dict[str, str]:
    """Every file (its bytes) and every folder under *folder*: what "a refusal leaves nothing" is checked against."""
    import hashlib
    out = {}
    for root, dirs, files in os.walk(folder):
        for d in dirs:
            out[os.path.relpath(os.path.join(root, d), folder)] = "folder"
        for f in files:
            full = os.path.join(root, f)
            out[os.path.relpath(full, folder)] = hashlib.sha256(Path(full).read_bytes()).hexdigest()
    return out


def fake_puffpai(target, bot, args, capture):
    if args == ["shutdown"]:
        return 1, "BuildBot is not running, so there is nothing to stop."
    if args == ["where"]:
        return 0, f"  build:       {ub.tree_marker(target)['name']} (build 17)\n"
    if args == ["update"]:
        (Path(bot["dir"]) / "packages" / "desktop" / "puffpai.json").write_text("v17")
        (Path(bot["dir"]) / "packages" / ".started" / "desktop.json").write_text("tree of v17")
        (Path(bot["dir"]) / "settings" / "build.json").write_text('{"name": "test17", "number": 17}')
    return 0, ""


class Box:
    def __init__(self, tmp: Path, monkeypatch, folder: str = "BuildBotv2", pth_encoding: str = "utf-8") -> None:
        self.tmp = tmp
        self.old, self.new, self.bot = make_trees(tmp, folder, pth_encoding)
        self.calls: list[list[str]] = []
        self.answers = ["yes"]
        monkeypatch.setattr(ub, "run_puffpai", self.puffpai)
        monkeypatch.setattr(builtins, "input", self.input)
        monkeypatch.setattr(ub, "processes", lambda: [])        # no real program runs from a fake tree
        monkeypatch.setenv("PUFFPAI_HOME", str(tmp / "home"))   # the data root it looks through: never the real one
        monkeypatch.setenv("LOCALAPPDATA", str(tmp / "local"))
        monkeypatch.delenv("PUFFPAI_UPDATE_FAIL_AT", raising=False)
        monkeypatch.delenv("PUFFPAI_UPDATE_KILL_AT", raising=False)

    def input(self, _q: str = "") -> str:
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def puffpai(self, target, bot, args, capture):
        self.calls.append(args)
        return fake_puffpai(target, bot, args, capture)

    def run(self, *extra: str, source: Path | None = None) -> int:
        if "--back" in extra:
            self.answers = self.answers or ["yes"]
        return ub.main(["--target", str(self.old), *(["--source", str(source or self.new)] if "--back" not in extra else []),
                        *extra])


@pytest.fixture
def box(tmp_path, monkeypatch):
    return Box(tmp_path, monkeypatch)


def test_an_update_keeps_the_venv_launchers_and_her_files_and_puts_old_modules_away(box, capsys):
    old_bot = snapshot(box.bot)
    assert box.run() == 0
    out = capsys.readouterr().out
    assert "Your BuildBot now: test16 or older" in out and "The new build:     test17 (build 17)" in out
    assert "nothing is downloaded" in out
    assert "The old build has these folders, the new one does not: tests" in out, "F: said before the Yes"
    assert (box.old / "core" / "puffpai_core" / "newmod.py").read_text() == "new module\n"
    assert not (box.old / "core" / "puffpai_core" / "stale.py").exists(), "no old module left to import"
    assert not (box.old / "tests").exists(), "a folder the new build drops goes with the old code"
    for kept in (".venv", "Start BuildBot.cmd", "my notes.txt", "puffpai.cmd"):
        assert (box.old / kept).exists(), kept
    assert box.calls == [["where"], ["update"]]
    rec = ub.records(box.old)[0].data
    assert rec["status"] == "done" and rec["from"]["number"] == 16 and rec["to"]["name"] == "test17"
    backup = Path(rec["bots"][0]["backup"]) / "files"
    assert snapshot(backup) == {k: v for k, v in old_bot.items() if not k.startswith(("cache/", "packages/someapp/",
                                "packages/.staging/", "data/someapp/", "data/knowledge/"))}
    code = next((box.old / "update-backups").glob("*/code"))
    assert (code / "core" / "puffpai_core" / "stale.py").exists() and (code / "tests" / "test_old.py").exists()
    helper = box.old / "update-backups" / ub.GO_BACK
    assert "--back" in helper.read_text() and str(helper.parent) in out


def test_going_back_mirrors_the_update_and_keeps_what_she_made_since(box, capsys):
    before_code, before_bot = snapshot(box.old), snapshot(box.bot)
    assert box.run() == 0
    (box.bot / "chat" / "after.jsonl").write_text("said after the update\n")
    (box.old / "core" / "my_after.txt").write_text("made on test17\n")
    capsys.readouterr()
    assert box.run("--back") == 0
    out = capsys.readouterr().out
    assert "made since the update, stay where they are: core/my_after.txt" in out
    assert (box.old / "core" / "my_after.txt").read_text() == "made on test17\n", "E: hers stays, going back too"
    after = snapshot(box.old)
    assert after.pop("core/my_after.txt") and after == before_code
    assert snapshot(box.bot) == before_bot
    assert box.run("--back") == 1 and "already undone" in capsys.readouterr().out
    box.answers = ["yes"]
    assert box.run() == 0, "a second update after going back works"


@pytest.mark.parametrize("step", ["swap", "pip", "update"])
def test_a_failure_in_the_middle_puts_everything_back_by_itself(box, monkeypatch, capsys, step):
    before_code, before_bot = snapshot(box.old), snapshot(box.bot)
    monkeypatch.setenv("PUFFPAI_UPDATE_FAIL_AT", step)
    assert box.run() == 1
    out = capsys.readouterr().out
    assert "Putting the folder back to test16" in out and "Everything is back as it was, on test16" in out
    assert snapshot(box.old) == before_code and snapshot(box.bot) == before_bot
    assert not list(box.old.glob(".update-staging-*"))
    assert ub.records(box.old)[0].data["status"] == "rolled-back"


def test_back_as_it_was_is_said_only_after_the_check(box, monkeypatch, capsys):
    monkeypatch.setenv("PUFFPAI_UPDATE_FAIL_AT", "update")
    monkeypatch.setattr(ub, "code_back", lambda target, rec: None)        # the code does not come back
    assert box.run() == 1
    out = capsys.readouterr().out
    assert "Everything is back as it was" not in out and "It is not back as it was" in out
    assert "Nothing is lost" not in out
    assert ub.records(box.old)[0].data["status"] == "going-back", "still open: the next run goes on going back"


def test_a_zip_works_the_same_and_shows_its_sha256(box, capsys):
    z = box.tmp / "buildbot-test17.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for p in box.new.rglob("*"):
            if p.is_file():
                zf.write(p, "buildbot-test17/" + str(p.relative_to(box.new)).replace("\\", "/"))
    assert box.run(source=z) == 0
    assert ub.sha256_of(z) in capsys.readouterr().out
    assert (box.old / "core" / "puffpai_core" / "newmod.py").exists()


# -- D254: nothing named gets the latest from GitHub (never in tests: the download is stood in for) -----------------
def _github_zip(new: Path, z: Path) -> Path:
    """A zip shaped as GitHub's of a branch: one wrapping folder, as git archive --prefix=PuffPAIBuildBot-main/ makes."""
    with zipfile.ZipFile(z, "w") as zf:
        for p in sorted(new.rglob("*")):
            if p.is_file():
                zf.write(p, "PuffPAIBuildBot-main/" + str(p.relative_to(new)).replace("\\", "/"))
    return z


def test_nothing_named_gets_the_latest_then_goes_the_zip_way(box, monkeypatch, capsys):
    z = _github_zip(box.new, box.tmp / "main.zip")
    got = []
    monkeypatch.setattr(ub, "fetch_latest", lambda dest: (got.append(Path(dest)), shutil.copy(z, dest)))
    assert ub.main(["--target", str(box.old)]) == 0
    out = capsys.readouterr().out
    assert ("Getting the latest BuildBot from https://github.com/CypherSisters/PuffPAIBuildBot over HTTPS (the "
            "download: https://github.com/CypherSisters/PuffPAIBuildBot/archive/refs/heads/main.zip).") in out
    assert got[0].parent == box.old / "update-backups", "written only under update-backups"
    assert ub.sha256_of(z) in out and "Compare it with the one you were given" not in out
    assert (box.old / "core" / "puffpai_core" / "newmod.py").exists() and ub.tree_marker(box.old)["name"] == "test17"
    assert ub.records(box.old)[0].data["mode"] == "zip" and box.calls == [["where"], ["update"]]
    assert not list((box.old / "update-backups").glob("latest-buildbot.zip*")), "the download goes when the run ends"


def test_a_failed_download_changes_nothing_and_says_the_offline_way(box, monkeypatch, capsys):
    import urllib.error

    def no_network(dest):
        Path(dest).write_bytes(b"PK half")                       # a part was written before it broke
        raise urllib.error.URLError("getaddrinfo failed")
    monkeypatch.setattr(ub, "fetch_latest", no_network)
    before, before_bot = tree_hash(box.old), tree_hash(box.bot)
    assert ub.main(["--target", str(box.old)]) == 1
    out = capsys.readouterr().out
    assert "The download did not work (getaddrinfo failed), so nothing was changed." in out
    assert "To update without the internet:" in out and "Download ZIP" in out
    assert tree_hash(box.old) == before and tree_hash(box.bot) == before_bot and box.calls == []


def test_a_certificate_that_cant_be_checked_is_said_in_plain_words(box, monkeypatch, capsys):
    import ssl
    import urllib.error

    def bad_cert(dest):
        raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate "
                                                                     "verify failed: unable to get local issuer"))
    monkeypatch.setattr(ub, "fetch_latest", bad_cert)
    assert ub.main(["--target", str(box.old)]) == 1
    out = capsys.readouterr().out
    assert ("The download did not work (this computer could not check GitHub's certificate, so the connection was not "
            "trusted), so nothing was changed.") in out and "SSL" not in out and "((" not in out


def test_a_download_a_stopped_run_left_goes_on_any_next_run_and_before_start(box, monkeypatch, capsys):
    left = [box.old / "update-backups" / ub.DOWNLOADED, box.old / "update-backups" / (ub.DOWNLOADED + ".part")]
    for way in (["--source", str(box.new)], ["--back"]):
        for f in left:
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(b"PK left by a killed run")
        box.answers = ["yes"]
        assert ub.main(["--target", str(box.old), *way]) == 0
        assert not any(f.exists() for f in left), way
    z = _github_zip(box.new, box.tmp / "main.zip")
    monkeypatch.setattr(ub, "fetch_latest", lambda dest: shutil.copy(z, dest))
    seen = []

    def puffpai(target, bot, args, capture):
        if args == ["app"]:
            seen.append(left[0].exists())
            return 0, ""
        return box.puffpai(target, bot, args, capture)
    monkeypatch.setattr(ub, "run_puffpai", puffpai)
    box.answers = ["yes"]
    assert ub.main(["--target", str(box.old), "--start"]) == 0
    assert seen == [False], "the zip is gone once the update is checked, before BuildBot starts"


def test_the_latest_being_what_she_has_says_so_and_changes_nothing(box, monkeypatch, capsys):
    (box.old / "BUILD.json").write_text(json.dumps({"name": "test17", "number": 17}))
    monkeypatch.setattr(ub, "fetch_latest", lambda dest: shutil.copy(_github_zip(box.new, box.tmp / "m.zip"), dest))
    before = tree_hash(box.old)
    assert ub.main(["--target", str(box.old)]) == 1
    assert "You already have the latest BuildBot, test17 (build 17). Nothing was changed." in capsys.readouterr().out
    assert tree_hash(box.old) == before and box.calls == []


def test_the_download_is_https_checked_github_only_and_limited(tmp_path, monkeypatch):
    import ssl
    import urllib.error
    import urllib.request
    req = urllib.request.Request(ub.LATEST)
    follow = ub.GitHubOnly()
    ok = "https://codeload.github.com/CypherSisters/PuffPAIBuildBot/zip/refs/heads/main"
    assert follow.redirect_request(req, None, 302, "Found", {}, ok).full_url == ok
    for bad in ("https://example.com/main.zip", "http://codeload.github.com/x", "https://github.com.example.com/x"):
        with pytest.raises(urllib.error.URLError):
            follow.redirect_request(req, None, 302, "Found", {}, bad)
    seen = {}

    class Resp:
        blocks = [b"x" * 600, b"x" * 600, b""]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return self.blocks.pop(0)

    class Opener:
        def open(self, url, timeout):
            seen["url"] = url
            return Resp()

    def build_opener(*handlers):
        seen["handlers"] = handlers
        return Opener()
    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    monkeypatch.setattr(ub, "MAX_ZIP_BYTES", 1000)
    with pytest.raises(ValueError, match="bigger than"):
        ub.fetch_latest(tmp_path / "d.zip")
    https = next(h for h in seen["handlers"] if isinstance(h, urllib.request.HTTPSHandler))
    assert https._context.verify_mode == ssl.CERT_REQUIRED and https._context.check_hostname
    assert ub.GitHubOnly in seen["handlers"] and seen["url"] == ub.LATEST


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_githubs_zip_of_this_repo_passes_the_zip_checks_and_holds_what_git_holds(tmp_path):
    z = tmp_path / "main.zip"
    subprocess.run(["git", "-C", str(REPO), "archive", "--format=zip", "--prefix=PuffPAIBuildBot-main/", "-o", str(z),
                    "HEAD"], check=True)
    root, problems, infos = ub.zip_plan(z)
    assert (root, problems) == ("PuffPAIBuildBot-main/", [])
    names = {i.filename for i in infos}
    assert root + "core/puffpai_core/cli.py" in names and ub.marker_from(ub.zip_read(z, root + "BUILD.json"))
    spec_cb = importlib.util.spec_from_file_location("cut_build", REPO / "scripts" / "cut_build.py")
    cb = importlib.util.module_from_spec(spec_cb)
    spec_cb.loader.exec_module(cb)
    assert cb.from_zip(str(z)) == cb.from_git("HEAD"), "the same files and digests the build lists are written from"


def test_no_yes_changes_nothing_and_the_question_has_no_default(box, capsys):
    before = snapshot(box.old)
    box.answers = ["", "maybe", "no"]
    assert box.run() == 1
    out = capsys.readouterr().out
    assert out.count("Please type yes or no.") == 2 and "Nothing was changed." in out
    box.answers = []
    assert box.run() == 1
    assert snapshot(box.old) == before and box.calls == [] and ub.records(box.old) == []


def test_a_dry_run_changes_nothing(box, capsys):
    before, before_bot = snapshot(box.old), snapshot(box.bot)
    assert box.run("--dry-run") == 0
    assert "Practice run done. Nothing was changed." in capsys.readouterr().out
    assert snapshot(box.old) == before and snapshot(box.bot) == before_bot
    assert not (box.old / "update-backups").exists() and box.calls == []


def test_refusals_change_nothing(box, capsys):
    before = snapshot(box.old)
    assert ub.main(["--target", str(box.old), "--source", str(box.old)]) == 1
    assert "the same folder" in capsys.readouterr().out
    (box.new / "BUILD.json").write_text(json.dumps({"name": "test15", "number": 15}))
    (box.old / "BUILD.json").write_text(json.dumps({"name": "test16x", "number": 16}))
    assert box.run() == 1 and "is older than the one you have" in capsys.readouterr().out
    (box.old / "BUILD.json").unlink()
    (box.new / "BUILD.json").unlink()
    assert box.run() == 1 and "does not say which build" in capsys.readouterr().out
    assert ub.main(["--target", str(box.bot), "--source", str(box.new)]) == 1
    assert "is not a BuildBot folder" in capsys.readouterr().out
    assert not (box.bot / "update-backups").exists()
    assert snapshot(box.old) == before and box.calls == []


def test_a_damaged_marker_in_the_folder_is_refused_never_taken_for_16(box, capsys):
    (box.old / "BUILD.json").write_text('{"name": "test18", "number": ')
    assert box.run() == 1
    assert "is there but can't be read" in capsys.readouterr().out and box.calls == []


def test_without_a_list_of_the_old_build_her_files_cant_be_told_apart_so_nothing_changes(box, capsys):
    (box.new / "scripts" / "build-files" / "test16.json").unlink()
    assert box.run() == 1
    assert "can't tell your own files from BuildBot's" in capsys.readouterr().out and ub.records(box.old) == []


def test_a_running_bot_that_cannot_be_stopped_changes_nothing(box, monkeypatch, capsys):
    before = snapshot(box.old)
    held = ub.BotLock(box.bot)
    assert held.take()
    monkeypatch.setattr(ub, "run_puffpai", lambda *a, **k: (1, "BuildBot did not stop:\n  - it is busy"))
    take = ub.FileLock.take
    monkeypatch.setattr(ub.FileLock, "take", lambda self, wait_s=0.0: take(self, min(wait_s, 0.3)))
    try:
        assert box.run() == 1
    finally:
        held.release()
    assert "could not be stopped, so nothing was changed" in capsys.readouterr().out
    assert snapshot(box.old) == before
    assert not (box.old / "update-backups").exists() and not (box.bot / "update-backups").exists()


def test_launchers_of_every_bot_are_found(tmp_path):
    root = _tree(tmp_path / "code", {"Start BuildBot.cmd": 'set "PUFFPAI_BOT=first"\n',
                                     "bots/second/Start BuildBot.cmd": 'set "PUFFPAI_BOT=second"\nset "PUFFPAI_HOME=D:\\B"\n',
                                     "bots/third/start-buildbot.sh": "export PUFFPAI_BOT=third\\ bot\n"
                                                                     "export PUFFPAI_HOME=/data/puffpai TMPDIR=/data/tmp\n"})
    got = {b["name"]: b["home"] for b in ub.find_bots(root, [])}
    assert got == {"first": "", "second": "D:\\B", "third bot": "/data/puffpai"}


# -- B: one updater at a time, a backup never written over -----------------------------------------------------------
def test_a_second_updater_on_the_same_folder_is_refused(box, capsys):
    (box.old / "update-backups").mkdir()
    other = ub.FileLock(box.old / "update-backups" / ub.TARGET_LOCK, 0)
    assert other.take()
    try:
        assert box.run() == 1
    finally:
        other.release()
    assert "Another updater is working on this BuildBot folder" in capsys.readouterr().out
    assert box.calls == [] and ub.records(box.old) == []


def test_a_change_while_the_question_waits_stops_it(box, capsys):
    def answer(_q=""):
        (box.old / "BUILD.json").write_text(json.dumps({"name": "test17", "number": 17}))
        return "yes"
    builtins.input = answer
    assert box.run() == 1
    assert "changed while the question waited" in capsys.readouterr().out
    assert ub.records(box.old) == [] and box.calls == []


def test_two_updates_in_one_second_never_share_a_backup(box, monkeypatch):
    monkeypatch.setattr(ub.time, "strftime", lambda fmt: "20990101-000000")
    assert box.run() == 0
    assert box.run("--back") == 0
    box.answers = ["yes"]
    assert box.run() == 0
    names = sorted(p.name for p in (box.old / "update-backups").iterdir() if p.is_dir())
    assert names == ["20990101-000000", "20990101-000000-2"]
    assert [r.data["status"] for r in ub.records(box.old)] == ["done", "restored"]


# -- E: one rule for her own files, both ways ----------------------------------------------------------------------
def test_her_files_and_folders_stay_where_they_are_both_ways(box, capsys):
    _tree(box.old, {"core/mine.txt": "hers\n", "packages/mynest/app.py": "her app\n", "packages/mynest/.git/HEAD": "x\n",
                    "tests/her_test_notes.txt": "hers, in a folder the new build drops\n"})
    before = snapshot(box.old)
    assert box.run() == 0
    out = capsys.readouterr().out
    for item in ("core/mine.txt", "packages/mynest", "tests/her_test_notes.txt"):
        assert item in out, f"the plan names {item}"
    assert (box.old / "core" / "mine.txt").read_text() == "hers\n"
    assert (box.old / "packages" / "mynest" / ".git" / "HEAD").exists()
    assert (box.old / "tests" / "her_test_notes.txt").exists() and not (box.old / "tests" / "test_old.py").exists()
    assert not list(box.old.glob("update-backups/*/code/core/mine.txt")), "nothing of hers went to the backup"
    assert box.run("--back") == 0
    assert snapshot(box.old) == before


@pytest.mark.parametrize("case", ["collision", "collision, a path another shipped list has", "edited", "bare pyc"])
def test_her_file_where_the_new_build_has_one_stops_it_before_any_change(box, capsys, case):
    if case.startswith("collision"):
        if case != "collision":                # the new build ships its own list too, which has this path
            _tree(box.new, {"scripts/build-files/test17.json": _list("test17", {"scripts/cut_build.py": "# cut\n"})})
        (box.old / "scripts").mkdir()
        (box.old / "scripts" / "cut_build.py").write_text("her own cut_build\n")
        want = "these of yours are at paths the new build has files of its own: scripts/cut_build.py"
    elif case == "edited":
        (box.old / "docs" / "a.md").write_text("her edit of a BuildBot file\n")
        want = "you changed these BuildBot files, and the new build has its own: docs/a.md"
    else:
        (box.old / "core" / "evil.pyc").write_bytes(b"\x00compiled")
        want = "compiled Python files sit outside __pycache__"
    before = snapshot(box.old)
    assert box.run() == 1
    out = capsys.readouterr().out
    assert want in out and "Nothing was changed" in out and "you changed" not in out.replace(want, "")
    assert snapshot(box.old) == before and ub.records(box.old) == [] and box.calls == []
    assert not (box.old / "update-backups").exists(), "a run that changed nothing leaves nothing, not even its lock"


def test_a_file_an_earlier_build_shipped_is_buildbots_and_other_bytes_at_such_a_path_are_hers(box, capsys):
    _tree(box.new, {"scripts/build-files/test15.json": _list("test15", {"docs/old15.md": "from 15\n",
                                                                       "docs/b15.md": "from 15\n"})})
    _tree(box.old, {"docs/old15.md": "from 15\n", "docs/b15.md": "her text\n"})
    assert box.run() == 0
    out = capsys.readouterr().out
    assert "docs/b15.md" in out and "docs/old15.md" not in out, "the plan names hers only"
    assert (box.old / "docs" / "b15.md").read_text() == "her text\n", "hers stays where it is"
    assert not (box.old / "docs" / "old15.md").exists() and list(box.old.glob("update-backups/*/code/docs/old15.md"))
    assert box.run("--back") == 0
    assert (box.old / "docs" / "old15.md").read_text() == "from 15\n" and (box.old / "docs" / "b15.md").exists()


def test_going_back_stops_before_any_move_when_she_changed_a_file_of_the_newer_build(box, capsys):
    assert box.run() == 0
    (box.old / "core" / "puffpai_core" / "newmod.py").write_text("her edit on test17\n")
    capsys.readouterr()
    now = snapshot(box.old)
    assert box.run("--back") == 1
    out = capsys.readouterr().out
    assert "you changed these BuildBot files since the update: core/puffpai_core/newmod.py" in out
    assert snapshot(box.old) == now and ub.records(box.old)[0].data["status"] == "done", "B: nothing moved"


# -- D: a damaged or missing list never jams ------------------------------------------------------------------------
def test_a_missing_old_list_is_made_again_from_the_backup(box, capsys):
    before = snapshot(box.old)
    assert box.run() == 0
    next(box.old.glob("update-backups/*/old-files.json")).unlink()
    capsys.readouterr()
    assert box.run("--back") == 0
    out = capsys.readouterr().out
    assert "the list is made again from them when going back starts" in out and "list of test16 or older" in out
    assert snapshot(box.old) == before


@pytest.mark.parametrize("spoil", ["appended line", "deleted doc", "added file"])
def test_a_rebuilt_list_is_checked_against_the_shipped_list_never_against_itself(box, capsys, spoil):
    assert box.run() == 0
    folder = next(box.old.glob("update-backups/*/old-files.json")).parent
    (folder / "old-files.json").unlink()
    code = folder / "code"
    if spoil == "appended line":
        with open(code / "core" / "puffpai_core" / "cli.py", "a") as fh:
            fh.write("# damaged\n")
        want = "core/puffpai_core/cli.py is not the file test16 or older"
    elif spoil == "deleted doc":
        (code / "docs" / "a.md").unlink()
        want = "docs/a.md is missing"
    else:
        (code / "core" / "puffpai_core" / "extra.py").write_text("not shipped\n")
        want = "core/puffpai_core/extra.py is not a file of test16 or older"
    updated = snapshot(box.old)
    capsys.readouterr()
    box.answers = ["yes"]                          # yes to setting the record aside
    assert box.run("--back") == 1
    out = capsys.readouterr().out
    assert "is damaged or incomplete" in out and want in out and "Nothing was changed" in out
    assert "files were checked" not in out and "back as it was" not in out
    assert snapshot(box.old) == updated and ub.records(box.old)[0].data["status"] == "set-aside"


# -- E: her file in scripts/build-files follows the one rule -----------------------------------------------------------
def test_her_file_in_the_build_lists_folder_stays_where_it_is_both_ways(box, capsys):
    _tree(box.old, {"scripts/build-files/her-notes.txt": "hers\n", "scripts/build-files/test99.json": '{"mine": 1}'})
    before = snapshot(box.old)
    assert box.run() == 0
    out = capsys.readouterr().out
    assert "scripts/build-files/her-notes.txt" in out and "scripts/build-files/test99.json" in out, "the plan names them"
    assert (box.old / "scripts" / "build-files" / "her-notes.txt").read_text() == "hers\n"
    assert (box.old / "scripts" / "build-files" / "test16.json").exists(), "the new build's list is in place"
    assert not [f for f in box.old.glob("update-backups/*/code/scripts/**/*") if f.is_file()], "none of hers in the backup"
    assert box.run("--back") == 0
    assert snapshot(box.old) == before


# -- F: a build ships the list of its own files --------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_the_tree_matches_the_list_of_the_build_its_build_json_names():
    """Fails until the lead cuts the build (scripts/cut_build.py <name> <number> writes BUILD.json and its list)."""
    spec_cb = importlib.util.spec_from_file_location("cut_build", REPO / "scripts" / "cut_build.py")
    cb = importlib.util.module_from_spec(spec_cb)
    spec_cb.loader.exec_module(cb)
    problems = cb.list_problems()
    assert problems == [], f"{len(problems)} differ; cut the build again: " + "; ".join(problems[:8])


def test_a_damaged_backup_is_said_and_can_be_set_aside_so_a_new_update_runs(box, capsys):
    assert box.run() == 0
    shutil.rmtree(next(box.old.glob("update-backups/*/code/core")))
    capsys.readouterr()
    box.answers = ["yes"]
    assert box.run("--back") == 1
    out = capsys.readouterr().out
    assert "is damaged or incomplete" in out and "Set aside" in out
    assert ub.records(box.old)[0].data["status"] == "set-aside"
    assert box.run("--back") == 1 and "no update to undo" in capsys.readouterr().out


# -- G and the final check ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("way", ["zip", pytest.param("git", marks=pytest.mark.skipif(shutil.which("git") is None,
                                                                                         reason="needs git"))])
@pytest.mark.parametrize("hole", ["stale file", "bare pyc", "no list"])
def test_the_final_check_catches_a_stray_file_a_bare_pyc_and_a_missing_list(tmp_path, monkeypatch, capsys, way, hole):
    if way == "zip":
        box = Box(tmp_path, monkeypatch)
        target, args = box.old, ["--source", str(box.new)]
    else:
        clone, sha, head16, bot = make_clone(tmp_path)
        Box.__init__(Box.__new__(Box), tmp_path / "unused", monkeypatch)
        monkeypatch.setenv("PUFFPAI_HOME", str(tmp_path / "home"))
        target, args = clone, ["--git-branch", "test17", "--git-commit", sha]
    before = snapshot(target)
    moved = ub.Record.moved

    def spoil(self, src, dst):
        moved(self, src, dst)
        if Path(dst).name == "core" and ".update-staging-" in str(src):
            if hole == "stale file":
                (Path(dst) / "puffpai_core" / "stale_added.py").write_text("left over\n")
            elif hole == "bare pyc":
                (Path(dst) / "evil.pyc").write_bytes(b"\x00")
            else:
                (self.folder / "new-files.json").unlink()
    monkeypatch.setattr(ub.Record, "moved", spoil)
    assert ub.main(["--target", str(target), *args]) == 1
    out = capsys.readouterr().out
    assert "now test17" not in out
    want = {"stale file": "core/puffpai_core/stale_added.py is there but is not part of test17",
            "bare pyc": "core/evil.pyc is there but is not part of test17",
            "no list": "is missing or empty, so the folder can't be checked"}[hole]
    assert want in out and "Everything is back as it was" in out
    after = snapshot(target)
    for extra in ("core/puffpai_core/stale_added.py", "core/evil.pyc"):
        after.pop(extra, None)
    assert after == before


# -- A: a crash at any step boundary, then one plain run ---------------------------------------------------------------
DRIVER = textwrap.dedent('''
    import builtins, importlib.util, json, sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("update_bot", sys.argv[1])
    ub = importlib.util.module_from_spec(spec); spec.loader.exec_module(ub)
    def fake(target, bot, args, capture):
        if args == ["shutdown"]:
            return 1, "BuildBot is not running, so there is nothing to stop."
        if args == ["where"]:
            return 0, "  build:       %s (build 17)\\n" % ub.tree_marker(target)["name"]
        if args == ["update"]:
            (Path(bot["dir"]) / "packages" / "desktop" / "puffpai.json").write_text("v17")
            (Path(bot["dir"]) / "packages" / ".started" / "desktop.json").write_text("tree of v17")
        return 0, ""
    ub.run_puffpai = fake
    ub.processes = lambda: []
    builtins.input = lambda q="": "yes"
    sys.exit(ub.main(sys.argv[2:]))
''')


def _drive(driver: Path, args: list[str], kill: str = "", show: bool = False) -> subprocess.CompletedProcess:
    case = Path(args[args.index("--target") + 1]).parents[1]
    env = {**os.environ, "PUFFPAI_UPDATE_KILL_AT": kill, "PUFFPAI_HOME": str(case / "home"),
           "LOCALAPPDATA": str(case / "local"), "PUFFPAI_UPDATE_SHOW_POINTS": "1" if show else ""}
    env.pop("PUFFPAI_UPDATE_FAIL_AT", None)
    return subprocess.run([sys.executable, "-I", str(driver), str(UPDATER), *args], capture_output=True, text=True,
                          env=env, timeout=120)


def test_a_crash_at_every_step_boundary_then_one_plain_rerun_leaves_one_build_or_the_other(tmp_path):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    seen_old = seen_new = 0
    for n in range(1, 200):
        case = tmp_path / f"k{n}"
        old, new, bot = make_trees(case)
        _tree(old, {"core/mine.txt": "hers\n"})
        old_code, old_bot = snapshot(old), snapshot(bot)
        args = ["--target", str(old), "--source", str(new)]
        got = _drive(driver, args, kill=f"update:{n}")
        if got.returncode != 9:
            assert got.returncode == 0, got.stdout[-2000:]
            break
        again = _drive(driver, args)
        out = again.stdout
        assert again.returncode in (0, 1), out[-2000:]
        assert ub.unfinished(old) is None, f"point {n}: {out[-1500:]}"
        assert (old / "core" / "mine.txt").read_text() == "hers\n", f"point {n}: hers stays where it is"
        if "You already have the latest BuildBot" in out:
            assert ub.records(old)[0].data["status"] == "done" and ub.tree_marker(old)["name"] == "test17"
            seen_new += 1
        else:
            assert "did not finish" in out and "Everything is back as it was, on test16" in out, f"point {n}: {out[-1500:]}"
            assert snapshot(old) == old_code and snapshot(bot) == old_bot, f"point {n}"
            seen_old += 1
        shutil.rmtree(case, ignore_errors=True)
    else:
        pytest.fail("the update never ran to its end")
    assert n > 20 and seen_old > 15 and seen_new >= 1, (n, seen_old, seen_new)


def test_a_crash_while_going_back_is_finished_by_the_next_run(tmp_path):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    for k in range(1, 100):
        case = tmp_path / f"b{k}"
        old, new, bot = make_trees(case)
        old_code, old_bot = snapshot(old), snapshot(bot)
        args = ["--target", str(old), "--source", str(new)]
        assert _drive(driver, args, kill="update:14").returncode == 9          # in the middle of the swap
        first = _drive(driver, args, kill=f"back:{k}")
        if first.returncode != 9:
            break
        if ub.unfinished(old) is not None:
            last = _drive(driver, args)
            assert last.returncode == 0 and "Everything is back as it was, on test16" in last.stdout, last.stdout[-1500:]
        assert snapshot(old) == old_code and snapshot(bot) == old_bot, f"back point {k}"
        shutil.rmtree(case, ignore_errors=True)
    assert k > 5


# -- non-ASCII -------------------------------------------------------------------------------------------------------
def test_an_update_in_a_folder_with_a_non_ascii_name_and_a_code_page_pth(tmp_path, monkeypatch, capsys):
    box = Box(tmp_path, monkeypatch, folder="zip w\u00e4y", pth_encoding="cp1252" if ub.WINDOWS else "utf-8")
    assert ub.editable_points_here(box.old)
    before = snapshot(box.old)
    assert box.run() == 0
    assert "nothing is downloaded" in capsys.readouterr().out
    assert box.run("--back") == 0
    assert snapshot(box.old) == before


# -- the git way: git is only read; .git is never written --------------------------------------------------------------
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_OPTIONAL_LOCKS": "0"}       # the test's own reads never refresh the index
GITIGNORE = ".venv/\nupdate-backups/\nStart BuildBot.cmd\npuffpai.cmd\n"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout


def make_clone(case: Path) -> tuple[Path, str, str, Path]:
    """A clone on branch test16 of a local origin that also has test17, installed: (clone, test17 sha, test16 sha, bot).
    test17 ships test16's list (with .gitignore, as cut_build.py records it from the commit)."""
    old, new, bot = make_trees(case)
    src = case / "src"
    src.mkdir(parents=True)
    for name in ("pyproject.toml", "install.ps1", "install.sh", "core", "packages", "docs", "tests"):
        (shutil.copytree if (old / name).is_dir() else shutil.copy)(old / name, src / name)
    _tree(src, {".gitignore": GITIGNORE})
    _git(src, "init", "-q", "-b", "test16")
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "test16")
    _git(src, "checkout", "-q", "-b", "test17")
    for f in new.rglob("*"):
        if f.is_file():
            _tree(src, {str(f.relative_to(new)): f.read_text()})
    _tree(src, {"scripts/build-files/test16.json": _list("test16", {**OLD_BUILD, ".gitignore": GITIGNORE})})
    (src / "core" / "puffpai_core" / "stale.py").unlink()
    shutil.rmtree(src / "tests")
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "test17")
    origin = case / "origin.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(origin)], check=True)
    clone = case / "gitway" / "code"
    subprocess.run(["git", "clone", "-q", "--branch", "test16", str(origin), str(clone)], check=True)
    shutil.copytree(old / ".venv", clone / ".venv")
    shutil.copy(old / "Start BuildBot.cmd", clone / "Start BuildBot.cmd")
    next((clone / ".venv").rglob("__editable__*.pth")).write_text(str(clone / "core"))
    _git(clone, "fetch", "-q", "origin", "+refs/heads/test17:refs/remotes/origin/test17")
    return clone, _git(clone, "rev-parse", "origin/test17").strip(), _git(clone, "rev-parse", "HEAD").strip(), bot


def git_state(clone: Path) -> tuple[str, str, str]:
    return (_git(clone, "rev-parse", "HEAD").strip(), _git(clone, "branch", "--show-current").strip(),
            _git(clone, "status", "--porcelain", "--untracked-files=no"))


def git_bytes(clone: Path) -> dict[str, str]:
    """Every file inside .git (refs, HEAD, index, objects, logs, config) by its SHA-256."""
    import hashlib
    root = clone / ".git"
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*"))
            if p.is_file()}


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@pytest.fixture
def gbox(tmp_path, monkeypatch):
    """A real clone on test16 with its bot, the updater's stand-ins set (answers, no programs, the data root)."""
    clone, sha, head16, bot = make_clone(tmp_path)
    box = Box.__new__(Box)
    Box.__init__(box, tmp_path / "unused", monkeypatch)
    monkeypatch.setenv("PUFFPAI_HOME", str(tmp_path / "home"))
    box.clone, box.sha, box.head16, box.gbot, box.case = clone, sha, head16, bot, tmp_path
    box.up = lambda sha=None: ub.main(["--target", str(clone), "--git-branch", "test17", "--git-commit", sha or box.sha])
    box.down = lambda: (box.answers.append("yes"), ub.main(["--target", str(clone), "--back"]))[1]
    return box


def run_lines(out: str) -> None:
    """Type the lines the updater printed for git (each starts with 'git -C'): her own step, never the updater's."""
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("git -C "):
            subprocess.run(line, shell=True, check=True, capture_output=True)


@needs_git
def test_in_a_clone_the_latest_goes_the_zip_way_and_never_writes_inside_git(gbox, monkeypatch, capsys):
    def fetch(dest):
        _git(gbox.clone, "archive", "--format=zip", "--prefix=PuffPAIBuildBot-main/", "-o", str(dest), gbox.sha)
    monkeypatch.setattr(ub, "fetch_latest", fetch)
    before_git = git_bytes(gbox.clone)
    assert ub.main(["--target", str(gbox.clone)]) == 0
    assert "This BuildBot folder is now test17" in capsys.readouterr().out
    assert git_bytes(gbox.clone) == before_git and ub.tree_marker(gbox.clone)["name"] == "test17"


@needs_git
def test_the_git_way_never_writes_inside_git_and_prints_the_lines_to_type(gbox, capsys):
    (gbox.clone / "core" / "puffpai_core" / "mine_local.py").write_text("her own, untracked\n")
    before, before_bot, before_git = snapshot(gbox.clone), snapshot(gbox.gbot), git_bytes(gbox.clone)
    assert gbox.up() == 0
    out = capsys.readouterr().out
    assert "This BuildBot folder is now test17" in out and "the updater did not change git" in out
    assert git_bytes(gbox.clone) == before_git, ".git is byte for byte as it was: refs, HEAD, index, objects"
    assert (gbox.clone / "core" / "puffpai_core" / "mine_local.py").exists() and ub.tree_marker(gbox.clone)["name"] == "test17"
    run_lines(out)                                    # she types the lines: git then shows the build the files are
    assert git_state(gbox.clone) == (gbox.sha, "test17", "")
    typed = git_bytes(gbox.clone)
    capsys.readouterr()
    assert gbox.down() == 0
    out = capsys.readouterr().out
    assert git_bytes(gbox.clone) == typed, "going back writes nothing inside .git either"
    assert snapshot(gbox.clone) == before and snapshot(gbox.gbot) == before_bot
    run_lines(out)
    assert git_state(gbox.clone) == (gbox.head16, "test16", "")


@needs_git
def test_her_commits_and_branches_and_origin_moving_leave_git_byte_identical_both_ways(gbox, capsys):
    clone = gbox.clone
    _tree(clone, {"core/her_tool.py": "hers, committed\n"})
    _git(clone, "add", "core/her_tool.py")
    _git(clone, "commit", "-q", "-m", "her own tool")
    hers = _git(clone, "rev-parse", "HEAD").strip()
    _git(clone, "branch", "test17", hers)            # her own branch test17, holding her commit
    src = gbox.case / "src"                         # origin's test17 moves on after she cloned
    _tree(src, {"docs/moved.md": "origin moved on\n"})
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "origin moves")
    _git(gbox.case / "origin.git", "fetch", "-q", str(src), "+test17:test17")
    _git(clone, "fetch", "-q", "origin", "+refs/heads/test17:refs/remotes/origin/test17")     # what update.sh does
    moved = _git(clone, "rev-parse", "origin/test17").strip()
    before, before_git = snapshot(clone), git_bytes(clone)
    assert gbox.up(moved) == 0
    out = capsys.readouterr().out
    assert git_bytes(clone) == before_git
    assert (clone / "core" / "her_tool.py").read_text() == "hers, committed\n", "her committed file stays in place"
    assert "core/her_tool.py" in out and "branch buildbot-test17 " in out, "her test17 is never the one moved"
    assert _git(clone, "rev-parse", "test17").strip() == hers and _git(clone, "rev-parse", "test16").strip() == hers
    capsys.readouterr()
    assert gbox.down() == 0
    out = capsys.readouterr().out
    assert git_bytes(clone) == before_git and snapshot(clone) == before
    assert "the updater did not change git. git shows test16" in out, "nothing to type: git never moved"


@needs_git
@pytest.mark.parametrize("committed", [False, True])
def test_git_way_her_edit_to_a_buildbot_file_is_refused_by_the_list_committed_or_not(gbox, capsys, committed):
    (gbox.clone / "core" / "puffpai_core" / "cli.py").write_text("her edit\n")
    if committed:
        _git(gbox.clone, "commit", "-q", "-am", "her edit")
    before, before_git = snapshot(gbox.clone), git_bytes(gbox.clone)
    assert gbox.up() == 1
    out = capsys.readouterr().out
    assert "you changed these BuildBot files, and the new build has its own: core/puffpai_core/cli.py" in out
    assert snapshot(gbox.clone) == before and git_bytes(gbox.clone) == before_git and ub.records(gbox.clone) == []


@needs_git
def test_her_nested_repo_and_files_stay_in_place_both_ways(gbox, capsys):
    app = gbox.clone / "packages" / "myapp"
    _tree(app, {"app.py": "v1\n"})
    _git(app, "init", "-q")
    _git(app, "add", "-A")
    _git(app, "commit", "-q", "-m", "her app")
    before_git = git_bytes(gbox.clone)
    assert gbox.up() == 0
    assert "packages/myapp" in capsys.readouterr().out
    assert (app / "app.py").read_text() == "v1\n" and (app / ".git").is_dir()
    (app / "app.py").write_text("v2, changed on test17\n")
    assert gbox.down() == 0
    assert (app / "app.py").read_text() == "v2, changed on test17\n" and (app / ".git").is_dir()
    assert git_bytes(gbox.clone) == before_git and git_state(gbox.clone) == (gbox.head16, "test16", "")


@needs_git
def test_git_way_her_file_where_the_new_build_has_one_is_refused(gbox, capsys):
    (gbox.clone / "core" / "puffpai_core" / "newmod.py").write_text("hers, same name as the new build's\n")
    assert gbox.up() == 1
    assert "these of yours are at paths the new build has files of its own: core/puffpai_core/newmod.py" in \
        capsys.readouterr().out


@needs_git
def test_git_way_a_crash_at_every_step_boundary_then_one_plain_rerun(tmp_path):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    old_side = new_side = 0
    for n in range(1, 200):
        case = tmp_path / f"g{n}"
        clone, sha, head16, bot = make_clone(case)
        before, before_bot, before_git = snapshot(clone), snapshot(bot), git_bytes(clone)
        args = ["--target", str(clone), "--git-branch", "test17", "--git-commit", sha]
        got = _drive(driver, args, kill=f"update:{n}")
        if got.returncode != 9:
            assert got.returncode == 0 and ub.tree_marker(clone)["name"] == "test17", got.stdout[-1500:]
            assert git_bytes(clone) == before_git
            break
        again = _drive(driver, args)
        assert ub.unfinished(clone) is None, f"point {n}: {again.stdout[-1500:]}"
        assert git_bytes(clone) == before_git, f"point {n}: .git never written"
        if "You already have the latest BuildBot" in again.stdout or "already" in again.stdout:
            assert ub.records(clone)[0].data["status"] == "done" and ub.tree_marker(clone)["name"] == "test17"
            new_side += 1
        else:
            assert "Everything is back as it was, on test16" in again.stdout, f"point {n}: {again.stdout[-1500:]}"
            assert snapshot(clone) == before and snapshot(bot) == before_bot, f"point {n}"
            old_side += 1
        shutil.rmtree(case, ignore_errors=True)
    else:
        pytest.fail("the update never ran to its end")
    assert n > 20 and old_side > 15 and new_side >= 1, (n, old_side, new_side)


# -- C: a folder in use is found before the first move -----------------------------------------------------------------
def _holder(tmp: Path, folder: Path) -> subprocess.Popen:
    """A program whose working folder is *folder* (as a command window opened there): Windows then can't rename it."""
    script = tmp / "holder.py"
    script.write_text("import time\ntime.sleep(120)\n")
    return subprocess.Popen([sys.executable, str(script)], cwd=str(folder))


@pytest.mark.skipif(not ub.WINDOWS, reason="only Windows refuses to rename a folder a program has open")
@pytest.mark.parametrize("where", ["docs", "core/puffpai_core"])
def test_a_folder_in_use_is_found_before_anything_moves_both_ways(box, capsys, where):
    before, all_before, bot_before = snapshot(box.old), tree_hash(box.old), tree_hash(box.bot)
    hold = _holder(box.tmp, box.old / where)
    try:
        assert box.run() == 1
        out = capsys.readouterr().out
        assert "is in use" in out and "Nothing was changed" in out and "WinError" not in out
        assert tree_hash(box.old) == all_before and tree_hash(box.bot) == bot_before, "the refusal left nothing"
    finally:
        hold.kill()
        hold.wait()
    box.answers = ["yes"]
    assert box.run() == 0
    updated, bot_updated = tree_hash(box.old), tree_hash(box.bot)
    hold = _holder(box.tmp, box.old / where)
    try:
        capsys.readouterr()
        assert box.run("--back") == 1
        out = capsys.readouterr().out
        assert "is in use" in out and "Nothing was moved" in out and "WinError" not in out
        assert tree_hash(box.old) == updated and tree_hash(box.bot) == bot_updated, "record.json byte for byte too"
    finally:
        hold.kill()
        hold.wait()
    box.answers = ["yes"]
    assert box.run("--back") == 0 and snapshot(box.old) == before


def test_a_stop_between_the_two_renames_of_the_in_use_check_is_put_right_first(box, capsys):
    (box.old / ub.BACKUPS).mkdir()
    (box.old / "docs").rename(box.old / "docs.in-use-check")
    ub.write_json(box.old / ub.BACKUPS / ub.PROBE, {"from": str(box.old / "docs"), "to": str(box.old / "docs.in-use-check")})
    assert box.run() == 0
    assert "has its name back" in capsys.readouterr().out and not (box.old / "docs.in-use-check").exists()


# -- a refused run leaves nothing; her "no" writes nothing ---------------------------------------------------------------
def _cannot_stop(box, monkeypatch, bot_dir: Path):
    """The bot can't be stopped: its lock is held (by this test) and its own stop command fails."""
    held = ub.BotLock(bot_dir)
    assert held.take()
    monkeypatch.setattr(ub, "run_puffpai", lambda *a, **k: (1, "BuildBot did not stop:\n  - it is busy"))
    take = ub.FileLock.take
    monkeypatch.setattr(ub.FileLock, "take", lambda self, wait_s=0.0: take(self, min(wait_s, 0.3)))
    return held


@pytest.mark.parametrize("way", ["zip", pytest.param("git", marks=pytest.mark.skipif(shutil.which("git") is None,
                                                                                         reason="needs git"))])
def test_a_refused_update_leaves_nothing_in_the_folder_or_the_bot(tmp_path, monkeypatch, capsys, way):
    if way == "zip":
        box = Box(tmp_path, monkeypatch)
        target, bot, run = box.old, box.bot, box.run
    else:
        clone, sha, _, bot = make_clone(tmp_path)
        box = Box.__new__(Box)
        Box.__init__(box, tmp_path / "unused", monkeypatch)
        monkeypatch.setenv("PUFFPAI_HOME", str(tmp_path / "home"))
        target = clone
        run = lambda: ub.main(["--target", str(clone), "--git-branch", "test17", "--git-commit", sha])  # noqa: E731
    before, before_bot = tree_hash(target), tree_hash(bot)
    held = _cannot_stop(box, monkeypatch, bot)
    try:
        assert run() == 1
    finally:
        held.release()
    out = capsys.readouterr().out
    assert "could not be stopped, so nothing was changed" in out
    assert tree_hash(target) == before, "no update-backups, no record, no helper: every file and folder as it was"
    assert tree_hash(bot) == before_bot


def test_a_refused_update_puts_back_the_helpers_of_an_earlier_update(box, monkeypatch, capsys):
    assert box.run() == 0
    assert box.run("--back") == 0
    helper = box.old / "update-backups" / "update_bot.py"
    helper.write_bytes(b"# the copy an earlier updater left\n")
    before, before_bot = tree_hash(box.old), tree_hash(box.bot)
    box.answers = ["yes"]
    held = _cannot_stop(box, monkeypatch, box.bot)
    try:
        assert box.run() == 1
    finally:
        held.release()
    assert tree_hash(box.old) == before and tree_hash(box.bot) == before_bot


def test_a_refused_going_back_leaves_the_record_and_every_file_as_they_were(box, monkeypatch, capsys):
    assert box.run() == 0
    _tree(box.old, {"core/made-after.txt": "hers, made on test17\n"})      # so going back has her items to note
    before, before_bot = tree_hash(box.old), tree_hash(box.bot)
    box.answers = ["yes"]
    held = _cannot_stop(box, monkeypatch, box.bot)
    try:
        assert box.run("--back") == 1
    finally:
        held.release()
    out = capsys.readouterr().out
    assert "This run moved no file" in out
    assert tree_hash(box.old) == before, "record.json byte for byte: no 'was', no 'carry_back'"
    assert tree_hash(box.bot) == before_bot


@pytest.mark.parametrize("why", ["missing list", "her new file"])
def test_answering_no_to_going_back_writes_nothing(box, capsys, why):
    assert box.run() == 0
    if why == "missing list":
        next(box.old.glob("update-backups/*/old-files.json")).unlink()
    else:
        _tree(box.old, {"core/made-after.txt": "hers, made on test17\n"})
    before, before_bot = tree_hash(box.old), tree_hash(box.bot)
    capsys.readouterr()
    box.answers = ["no"]
    assert box.run("--back") == 1
    assert "Nothing was changed" in capsys.readouterr().out
    assert tree_hash(box.old) == before, "no rebuilt old-files.json, no record change"
    assert tree_hash(box.bot) == before_bot
    box.answers = ["yes"]
    assert box.run("--back") == 0, "the same going back works when she says yes"


def test_a_half_written_in_use_journal_is_gone_after_the_next_run(box, capsys):
    assert box.run() == 0
    tmp = box.old / "update-backups" / (ub.PROBE + ".tmp")
    tmp.write_text('{"from": "half')                    # a stop while the journal was being written
    assert box.run() == 1 and "You already have the latest BuildBot" in capsys.readouterr().out
    assert not tmp.exists() and not (box.old / "update-backups" / ub.PROBE).exists()


# -- the lines to type never leave a commit of hers without a branch ----------------------------------------------------
def reachable(clone: Path, commit: str) -> bool:
    return bool(_git(clone, "for-each-ref", "--contains", commit, "refs/heads").strip())


@needs_git
def test_on_no_branch_the_lines_first_keep_her_commit_on_a_new_branch(gbox, capsys):
    clone = gbox.clone
    _git(clone, "checkout", "-q", "--detach")
    _tree(clone, {"docs/her.md": "hers, committed on no branch\n"})
    _git(clone, "add", "docs/her.md")
    _git(clone, "commit", "-q", "-m", "her work, on no branch")
    hers = _git(clone, "rev-parse", "HEAD").strip()
    assert not reachable(clone, hers)
    before_git = git_bytes(clone)
    assert gbox.up() == 0
    out = capsys.readouterr().out
    assert git_bytes(clone) == before_git
    assert f"git is on no branch now, at commit {hers[:12]}" in out and f"branch my-work-{hers[:12]} {hers}" in out
    run_lines(out)                                     # she types them
    assert reachable(clone, hers), "her commit is on a branch after the lines"
    assert git_state(clone)[:2] == (gbox.sha, "test17")


@needs_git
def test_going_back_on_no_branch_the_lines_keep_her_commit_too(gbox, capsys):
    clone = gbox.clone
    _git(clone, "checkout", "-q", "--detach")
    assert gbox.up() == 0
    _git(clone, "commit", "-q", "--allow-empty", "-m", "her work after the update, on no branch")
    hers = _git(clone, "rev-parse", "HEAD").strip()
    before_git = git_bytes(clone)
    capsys.readouterr()
    assert gbox.down() == 0
    out = capsys.readouterr().out
    assert git_bytes(clone) == before_git
    assert f"branch my-work-{hers[:12]} {hers}" in out
    run_lines(out)
    assert reachable(clone, hers) and git_state(clone) == (gbox.head16, "", "")


@needs_git
def test_when_git_names_no_commit_it_says_git_was_left_as_it_was_and_prints_no_lines(gbox, capsys):
    clone = gbox.clone
    _git(clone, "update-ref", "-d", "refs/heads/test16")      # she deleted test16 while git was on it
    before_git = git_bytes(clone)
    assert gbox.up() == 0
    capsys.readouterr()
    assert gbox.down() == 0
    out = capsys.readouterr().out
    assert "git was left exactly as it was, and nothing is wrong with that" in out
    assert "git -C " not in out and git_bytes(clone) == before_git


# -- processes: only programs from this folder count ------------------------------------------------------------------
def _sleeper(folder: Path) -> subprocess.Popen:
    script = folder / "sleeper.py"
    script.write_text("import time\ntime.sleep(120)\n")
    return subprocess.Popen([sys.executable, str(script)])


def test_a_program_running_from_this_folder_that_no_bot_accounts_for_stops_it(tmp_path, monkeypatch, capsys):
    box = Box(tmp_path, monkeypatch)
    monkeypatch.setattr(ub, "processes", REAL_PROCESSES)
    other = _sleeper(box.old)
    try:
        before = snapshot(box.old)
        assert box.run() == 1
        out = capsys.readouterr().out
        assert f"process {other.pid} (" in out and "runs from this BuildBot folder" in out
        assert snapshot(box.old) == before and ub.records(box.old) == [] and box.calls == []
    finally:
        other.kill()
        other.wait()


def test_only_a_program_truly_running_from_the_folder_counts(tmp_path):
    t = tmp_path / "code"
    venv = str(t / ".venv" / "Scripts" / "python.exe")
    yes = [{"exe": venv, "cmd": ""}, {"exe": "C:/x/python.exe", "cmd": f'"{venv}" "{t}/.venv/Scripts/puffpai.exe" serve'},
           {"exe": "/usr/bin/python3.11", "cmd": f"{t}/.venv/bin/python {t}/.venv/bin/puffpai serve"},
           {"exe": "/usr/bin/python3.11", "cmd": f"python3 -I {t}/scripts/x.py"}]
    no = [{"exe": "C:/Git/bin/bash.exe", "cmd": f'bash -c "cd {t} && ls"'},
          {"exe": "C:/Code/Code.exe", "cmd": f'"C:/Code/Code.exe" "{t}"'},
          {"exe": "/usr/bin/python3", "cmd": f"python3 -c 'print(1)' {t}"},
          {"exe": "/usr/bin/bash", "cmd": "bash", "cwd": str(t)}, {"exe": "", "cmd": ""},
          {"exe": "C:/Program Files/Git/cmd/git.exe", "cmd": f'git -C "{t}" status'}]
    assert all(ub.from_here({"pid": 1, **p}, t) for p in yes)
    assert not any(ub.from_here({"pid": 1, **p}, t) for p in no)


def test_a_known_bots_core_with_its_launchers_is_stopped_not_refused(box, monkeypatch):
    exe = str(box.old / ".venv" / "Scripts" / "puffpai.exe")
    vpy = str(box.old / ".venv" / "Scripts" / "python.exe")
    procs = [{"pid": 10, "ppid": 1, "exe": "C:/Windows/System32/cmd.exe", "cmd": "cmd /c Start BuildBot.cmd"},
             {"pid": 11, "ppid": 10, "exe": exe, "cmd": f'"{exe}" serve'},
             {"pid": 12, "ppid": 11, "exe": vpy, "cmd": f'"{vpy}" "{exe}" serve'},
             {"pid": 13, "ppid": 12, "exe": "C:/py/python.exe", "cmd": f'"{vpy}" "{exe}" serve'},
             {"pid": 14, "ppid": 13, "exe": vpy, "cmd": f'"{vpy}" -m toolsmith'}]
    monkeypatch.setattr(ub, "processes", lambda: procs)
    monkeypatch.setattr(ub, "lock_holder", lambda d: 13 if Path(d) == box.bot else None)
    ub.nothing_else_runs(box.old, [{"name": "fakebot", "dir": str(box.bot), "home": ""}], before_stop=True)
    with pytest.raises(ub.Stop, match="process 11 "):
        ub.nothing_else_runs(box.old, [{"name": "fakebot", "dir": str(box.bot), "home": ""}], before_stop=False)


def test_another_bots_lock_counts_only_when_its_holder_runs_from_this_folder(box, monkeypatch, capsys):
    other = box.bot.parent / "x1"
    other.mkdir()
    sleeper = _sleeper(box.old)
    monkeypatch.setattr(ub, "processes", REAL_PROCESSES)
    held = ub.FileLock(other / "core.lock", ub.LOCK_AT, {"kind": "core", "pid": sleeper.pid})
    assert held.take()
    try:
        assert box.run() == 1
        out = capsys.readouterr().out
        assert f"process {sleeper.pid} (" in out and f"for the bot folder {other}" in out
    finally:
        sleeper.kill()
        sleeper.wait()
        held.release()
    vanished = ub.FileLock(other / "core.lock", ub.LOCK_AT, {"kind": "core", "pid": 999999})
    assert vanished.take()
    try:
        (box.old / "sleeper.py").unlink()
        box.answers = ["yes"]
        assert box.run() == 0, "a program that ended or can't be read is no reason to stop"
    finally:
        vanished.release()


def test_buildbots_own_chat_from_this_folder_is_named_in_the_plan_and_closed_after_the_stop(tmp_path, monkeypatch,
                                                                                             capsys):
    box = Box(tmp_path, monkeypatch)
    monkeypatch.setattr(ub, "processes", REAL_PROCESSES)
    fake = box.old / "puffpai"
    fake.write_text("import time\ntime.sleep(120)\n")
    chat = subprocess.Popen([sys.executable, str(fake), "start"])
    try:
        assert box.run() == 0
        out = capsys.readouterr().out
        plan = out[:out.index("Type yes or no")] if "Type yes or no" in out else out
        assert f"process {chat.pid} (" in out.split("Step 1 of 7")[0], "F: named before the Yes"
        assert f"Closed BuildBot's start program (process {chat.pid}" in out and "now test17" in out
        assert chat.wait(timeout=20) is not None
    finally:
        if chat.poll() is None:
            chat.kill()


# -- a folder name cmd would change ---------------------------------------------------------------------------------
@pytest.mark.skipif(not ub.WINDOWS, reason="cmd.exe")
def test_a_folder_with_a_percent_gets_the_powershell_way_back(tmp_path, monkeypatch, capsys):
    box = Box(tmp_path, monkeypatch, folder="we %OS% x")
    assert box.run() == 0
    out = capsys.readouterr().out
    helper = box.old / "update-backups" / "go-back.ps1"
    assert helper.exists() and "in PowerShell:" in out and str(helper) in out


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
def test_a_pipe_in_place_of_the_record_never_hangs_a_start(tmp_path):
    state = tmp_path / "bot"
    (state / "settings").mkdir(parents=True)
    os.mkfifo(state / "settings" / "build.json")
    assert buildmark.bot_build(state) is None and buildmark.refusal(state) == []


# -- the scripts themselves -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["scripts/update_bot.py", "update.ps1", "update.sh", "Update BuildBot.cmd", "scripts/cut_build.py"])
def test_the_updater_files_are_ascii(name):
    assert (REPO / name).read_bytes().isascii(), name


def _bash() -> str | None:
    """bash, but on Windows only Git's own (System32's bash.exe would start a Linux system, which these tests never do)."""
    found = shutil.which("bash")
    if found and sys.platform == "win32" and "\\git\\" not in found.lower():
        return None
    return found


@pytest.mark.skipif(_bash() is None, reason="needs bash (on Windows, Git's own)")
def test_update_sh_parses():
    assert subprocess.run([_bash(), "-n", (REPO / "update.sh").as_posix()]).returncode == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_update_ps1_parses():
    cmd = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('" + str(REPO / "update.ps1")
           + "', [ref]$null, [ref]$e); if ($e.Count) { $e | ForEach-Object { $_.Message }; exit 1 }")
    got = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True)
    assert got.returncode == 0, got.stdout


def test_the_cmd_wrapper_is_one_line_and_passes_the_exit_code_on():
    lines = [ln for ln in (REPO / "Update BuildBot.cmd").read_text().splitlines() if ln and not ln.lower().startswith(("rem", "@echo"))]
    assert lines == ['powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %* & call exit /b %%errorlevel%%']


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe")
def test_the_cmd_wrapper_passes_the_code_through_a_path_with_a_bang_and_a_non_ascii_letter(tmp_path):
    folder = tmp_path / "a!b \u00e4"
    folder.mkdir()
    shutil.copy(REPO / "Update BuildBot.cmd", folder / "Update BuildBot.cmd")
    (folder / "update.ps1").write_text("param([string]$F = '')\nif ($F -ne 'x!y') { exit 3 }\nexit 7\n")
    got = subprocess.run(["cmd", "/d", "/c", "call", str(folder / "Update BuildBot.cmd"), "x!y"], capture_output=True)
    assert got.returncode == 7


STAND_IN = "import json, sys\nprint('ARGS ' + json.dumps(sys.argv[1:]))\n"     # update_bot.py: says what it got


def _shell_folders(tmp: Path, python) -> tuple[Path, Path, Path]:
    """(her installed BuildBot folder, an unpacked new build, a zip), each with the real update scripts and a stand-in
    update_bot.py; *python* puts a .venv Python in her folder."""
    bb, unpacked = tmp / "Build Bot", tmp / "new build"
    for folder in (bb, unpacked):
        for name in ("Update BuildBot.cmd", "update.ps1", "update.sh"):
            (folder / "scripts").mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / name, folder / name)
        (folder / "scripts" / "update_bot.py").write_text(STAND_IN, newline="\n")
    python(bb / ".venv")
    z = tmp / "PuffPAIBuildBot-main.zip"
    z.write_bytes(b"PK")
    return bb, unpacked, z


def _got(out: str) -> list[str]:
    line = next(ln for ln in out.splitlines() if ln.startswith("ARGS "))
    return [Path(a).name if ("/" in a or "\\" in a) else a for a in json.loads(line[5:])]


WAYS = [("bb", [], ["--target", "Build Bot"]),                                       # online: nothing named
        ("bb", ["zip"], ["--target", "Build Bot", "--source", "PuffPAIBuildBot-main.zip"]),   # offline: a dropped zip
        ("bb", ["unpacked"], ["--target", "Build Bot", "--source", "new build"]),     # a dropped unpacked build
        ("unpacked", ["bb"], ["--target", "Build Bot", "--source", "new build"])]     # as before: from the new build


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe and Windows PowerShell")
def test_the_cmd_takes_nothing_a_dropped_zip_or_build_as_the_source_and_its_own_folder_as_the_target(tmp_path):
    def python(venv: Path) -> None:                 # a real venv Python: the launcher and its pyvenv.cfg
        (venv / "Scripts").mkdir(parents=True)
        shutil.copy(sys.executable, venv / "Scripts" / "python.exe")
        shutil.copy(Path(sys.executable).parents[1] / "pyvenv.cfg", venv / "pyvenv.cfg")
    bb, unpacked, z = _shell_folders(tmp_path, python)
    where = {"bb": bb, "unpacked": unpacked, "zip": z}
    for at, drop, want in WAYS:
        got = subprocess.run(["cmd", "/d", "/c", "call", str(where[at] / "Update BuildBot.cmd"),
                              *[str(where[d]) for d in drop]], capture_output=True, text=True,
                             env={**os.environ, "PUFFPAI_NO_PAUSE": "1"}, stdin=subprocess.DEVNULL)
        assert _got(got.stdout) == want, (at, drop, got.stdout)


@pytest.mark.skipif(_bash() is None, reason="needs bash (on Windows, Git's own)")
def test_update_sh_takes_nothing_a_zip_or_build_as_the_source_and_its_own_folder_as_the_target(tmp_path):
    def python(venv: Path) -> None:                 # a stand-in Python: prints what update.sh gave the script
        (venv / "bin").mkdir(parents=True)
        stub = venv / "bin" / "python"
        stub.write_text(f'#!/bin/sh\nshift 2\nexec "{Path(sys.executable).as_posix()}" -I "$@"\n', newline="\n")
        stub.chmod(0o755)
    bb, unpacked, z = _shell_folders(tmp_path, python)
    where = {"bb": bb, "unpacked": unpacked, "zip": z}
    for at, drop, want in WAYS:
        got = subprocess.run([_bash(), (where[at] / "update.sh").as_posix(), *[where[d].as_posix() for d in drop]],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert _got(got.stdout) == want, (at, drop, got.stdout, got.stderr)
    quoted = subprocess.run([_bash(), (bb / "update.sh").as_posix(), f'"{z.as_posix()}" '], capture_output=True,
                            text=True, stdin=subprocess.DEVNULL)            # a dragged zip arrives quoted: as update.ps1
    assert _got(quoted.stdout) == WAYS[1][2], (quoted.stdout, quoted.stderr)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_cut_build_next_counts_on_and_names_the_build_2_0_n(tmp_path):
    repo = tmp_path / "repo"
    _tree(repo, {"a.txt": "a\n", "scripts/build-files/test20.json": _list("test20", {"a.txt": "a\n"}),
                 "BUILD.json": json.dumps({"name": "test20", "number": 20, "top": ["BUILD.json", "a.txt", "scripts"]})})
    shutil.copy(REPO / "scripts" / "cut_build.py", repo / "scripts" / "cut_build.py")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "test20")
    for n in (21, 22):
        got = subprocess.run([sys.executable, "-I", str(repo / "scripts" / "cut_build.py"), "--next"],
                             capture_output=True, text=True)
        assert got.returncode == 0, got.stdout
        marker = ub.marker_from((repo / "BUILD.json").read_text())
        assert (marker["name"], marker["number"]) == (f"2.0.{n}", n)
        listed = repo / "scripts" / "build-files" / f"2.0.{n}.json"
        assert ub.is_build_list(listed) and {"a.txt", "BUILD.json", "scripts/cut_build.py"} <= set(
            json.loads(listed.read_text())["files"])
    assert (repo / "scripts" / "build-files" / "test20.json").is_file(), "the lists of older builds stay"
    (repo / "BUILD.json").write_text("not json")
    got = subprocess.run([sys.executable, "-I", str(repo / "scripts" / "cut_build.py"), "--next"], capture_output=True,
                         text=True)
    assert got.returncode == 1 and "Not written" in got.stdout


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_update_sh_is_executable_in_git():
    got = subprocess.run(["git", "-C", str(REPO), "ls-files", "-s", "update.sh"], capture_output=True, text=True).stdout
    assert got.startswith("100755"), "./update.sh must run on Linux and Mac"
