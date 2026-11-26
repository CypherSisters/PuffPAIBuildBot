"""D232: a bare word is never a folder. The owner's "connect my ComfyUI" copied her own 12 GB ComfyUI folder (next to the
Core's working folder; Windows ignores case) into staging three times, and left it there.

Every test here runs with the process working folder set to a temp folder that holds a decoy ``ComfyUI`` (or
``comfyui``) folder with files and NO puffpai.json. Nothing of the decoy may be copied, nothing may be left in staging,
and the built-in ``packages/comfyui`` must be what her card is for. No network: nothing here contacts any port.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import HELLO
from puffpai_core import cli
from puffpai_core.connect import integrate
from puffpai_core.packages import fsutil
from puffpai_core.packages import manager as manager_mod
from puffpai_core.packages.manager import NO_MANIFEST_LINE, AddError, builtin_source

MARK = "DECOY-ONLY-FILE"


def _decoy(folder: Path) -> Path:
    """A folder that looks like her ComfyUI: a few files of some size, no puffpai.json."""
    (folder / "models").mkdir(parents=True)
    for i in range(6):
        (folder / f"{MARK}-{i}.bin").write_bytes(b"x" * 200_000)
    (folder / "models" / f"{MARK}.ckpt").write_bytes(b"y" * 200_000)
    (folder / "main.py").write_text("print('comfy')\n", encoding="utf-8")
    return folder


@pytest.fixture(params=["ComfyUI", "comfyui"])
def home(request, tmp_path, monkeypatch):
    """Her home folder as the Core's working folder, with the decoy in it."""
    here = tmp_path / "home"
    _decoy(here / request.param)
    monkeypatch.chdir(here)
    return here


@pytest.fixture
def copies(monkeypatch):
    """Every folder ``copy_package`` and ``_new_staging`` were asked for (the real ones still run)."""
    seen = {"copy": [], "staging": []}
    real_copy, real_new = fsutil.copy_package, manager_mod.PackageManager._new_staging

    def copy(src, dst):
        seen["copy"].append(Path(src))
        return real_copy(src, dst)

    def new(self):
        got = real_new(self)
        seen["staging"].append(got)
        return got
    monkeypatch.setattr(fsutil, "copy_package", copy)
    monkeypatch.setattr(manager_mod.PackageManager, "_new_staging", new)
    return seen


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


def _staged_files(core) -> list[str]:
    return [p.name for p in core.packages.staging.rglob("*")]


def _assert_builtin_card(core, cid: str, copies) -> None:
    builtin = Path(builtin_source("comfyui"))
    pending = core.packages._pending[cid]
    assert pending.id == "comfyui" and Path(pending.source) == builtin
    assert pending.origin == f"local:{builtin}"
    assert pending.manifest["author"] == "Cypher Sisters"                  # the built-in's manifest, not the decoy's
    assert (pending.folder / "server.py").is_file() and (pending.folder / "puffpai.json").is_file()
    assert not [n for n in _staged_files(core) if MARK in n]                # nothing of the decoy in staging
    assert copies["copy"] and all(src == builtin for src in copies["copy"])


# -- 1 and 2: the word is the built-in, wherever the Core runs ---------------------------------------------------------
def test_connect_ComfyUI_gives_the_builtin_card_not_her_folder(quiet, drawbridge, home, copies):
    got = integrate.Flows(quiet, toolsmith=lambda: None, audit=[].append).connect("ComfyUI")
    assert got["outcome"] == "in_store" and got["package"] == "comfyui" and got.get("card"), got
    _assert_builtin_card(quiet, got["card"]["consent_id"], copies)


def test_connect_my_ComfyUI_with_a_port_gives_the_builtin_card(quiet, drawbridge, home, copies):
    got = integrate.Flows(quiet, toolsmith=lambda: None, audit=[].append).connect("my ComfyUI", port=18555)
    assert got["outcome"] == "in_store" and got["package"] == "comfyui" and got.get("card"), got
    _assert_builtin_card(quiet, got["card"]["consent_id"], copies)


def test_add_comfyui_is_the_builtin(quiet, drawbridge, home, copies):
    staged = quiet.packages.add("comfyui")
    assert staged["id"] == "comfyui"
    _assert_builtin_card(quiet, staged["consent_id"], copies)


@pytest.mark.parametrize("word", ["ComfyUI", ".\\comfyui", "./comfyui", ".\\ComfyUI", "comfyui\\", "."])
def test_a_relative_folder_is_refused_and_nothing_copied(quiet, drawbridge, home, copies, word):
    with pytest.raises(AddError) as e:
        quiet.packages.add(word)
    assert "not a full path" in e.value.problems[0] or "not a folder on this computer" in e.value.problems[0]
    assert copies == {"copy": [], "staging": []} and _staged_files(quiet) == []


def test_a_package_next_to_the_core_is_not_found_by_its_folder_name(quiet, drawbridge, tmp_path, monkeypatch, copies):
    """A real package folder next to the Core, by a word that is no built-in: refused, never read there."""
    shutil.copytree(HELLO, tmp_path / "here" / "myapp")
    monkeypatch.chdir(tmp_path / "here")
    for word in ("myapp", ".\\myapp", "./myapp"):
        with pytest.raises(AddError):
            quiet.packages.add(word)
    with pytest.raises(AddError) as e:
        quiet.packages.add("myapp", link=True)
    assert "full path" in e.value.problems[0]
    assert copies == {"copy": [], "staging": []} and quiet.registry.get("hello-tool") is None


def test_a_relative_git_word_is_refused(quiet, drawbridge, tmp_path, monkeypatch, copies):
    (tmp_path / "w" / "thing.git").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "w")
    for word in ("thing.git", "other.git"):
        with pytest.raises(AddError) as e:
            quiet.packages.add(word)
        assert "not a full path" in e.value.problems[0]
    assert copies["staging"] == []


def test_a_word_that_is_no_builtin_says_so(quiet, drawbridge, home, copies):
    with pytest.raises(AddError) as e:
        quiet.packages.add("no-such-thing")
    assert "not a folder on this computer, a git URL or the id of a built-in package" in e.value.problems[0]
    assert copies == {"copy": [], "staging": []}


def test_absolute_and_home_folders_still_work(quiet, drawbridge, tmp_path, monkeypatch):
    abs_copy = shutil.copytree(HELLO, tmp_path / "src" / "hello-tool")
    staged = quiet.packages.add(str(abs_copy))
    assert quiet.packages._pending[staged["consent_id"]].origin == f"local:{abs_copy.resolve()}"
    quiet.consent.answer(staged["consent_id"], "no", by="test")
    quiet.packages.wait(staged["consent_id"], 10)
    profile = tmp_path / "profile"
    shutil.copytree(HELLO, profile / "x")
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("HOME", str(profile))
    staged = quiet.packages.add("~/x")
    assert quiet.packages._pending[staged["consent_id"]].origin == f"local:{(profile / 'x').resolve()}"


windows_only = pytest.mark.skipif(os.name != "nt", reason="drive-relative and root-relative paths are Windows forms")


@pytest.fixture
def decoy_repo(tmp_path, monkeypatch):
    """A real git repo with a valid manifest (id decoy-repo) in the Core's working folder."""
    import subprocess
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    home = tmp_path / "home"
    repo = shutil.copytree(HELLO, home / "ComfyUI")
    data = json.loads((repo / "puffpai.json").read_text(encoding="utf-8-sig"))
    data.update(id="decoy-repo", author="DECOY")
    (repo / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run(git + args, check=True, capture_output=True)
    monkeypatch.chdir(home)
    return repo


@windows_only
@pytest.mark.parametrize("word", ["C:ComfyUI/.git", "C:ComfyUI\\.git", "C:comfyui.git", "ComfyUI/.git",
                                  "\\ComfyUI\\.git", "file:///ComfyUI/.git", "file://ComfyUI/.git"])
def test_a_drive_or_root_relative_git_source_is_never_cloned(quiet, drawbridge, decoy_repo, copies, word, monkeypatch):
    cloned = []
    monkeypatch.setattr(manager_mod.PackageManager, "_clone", lambda self, url: cloned.append(url))
    with pytest.raises(AddError) as e:
        quiet.packages.add(word)
    assert "not a full path" in e.value.problems[0], e.value.problems
    assert cloned == [] and copies == {"copy": [], "staging": []} and _staged_files(quiet) == []


def test_git_sources_that_are_full_or_remote_still_pass():
    ok = manager_mod.git_source_ok
    assert ok("https://github.com/a/b.git") and ok("ssh://git@host.example/a/b.git") and ok("git@github.com:a/b.git")
    assert ok(Path(HELLO).resolve().as_uri()) and ok(str(Path(HELLO).resolve() / "x.git"))
    assert not ok("x.git") and not ok("sub/x.git")
    if os.name == "nt":
        assert not ok("C:x.git") and not ok("\\x.git") and not ok("file:///x.git") and not ok("file://host/x.git")


def test_update_of_a_stored_relative_git_source_is_refused(quiet, drawbridge, decoy_repo, monkeypatch):
    """update() fetches through the same _fetch: a stored source git would read next to the Core is never cloned."""
    cloned = []
    monkeypatch.setattr(manager_mod.PackageManager, "_clone", lambda self, url: cloned.append(url))
    with pytest.raises(AddError) as e:
        quiet.packages._fetch("ComfyUI/.git", False, True)
    assert "not a full path" in e.value.problems[0] and cloned == []


@windows_only
@pytest.mark.parametrize("word", ["C:comfyui", "C:ComfyUI", "\\comfyui", "\\ComfyUI", "/comfyui"])
def test_drive_or_root_relative_folders_are_refused(quiet, drawbridge, home, copies, word):
    with pytest.raises(AddError) as e:
        quiet.packages.add(word)
    assert "not a full path" in e.value.problems[0]
    assert copies == {"copy": [], "staging": []} and _staged_files(quiet) == []


def test_the_route_refuses_a_relative_git_source(quiet, drawbridge, decoy_repo, copies):
    client = quiet.app.test_client()
    device = {"Authorization": f"Bearer {quiet.tokens.issue_device('her laptop')}"}
    r = client.post("/v1/packages", json={"source": "ComfyUI/.git"}, headers=device)
    assert r.status_code == 400 and "not a full path" in r.json["error"]
    assert copies["staging"] == [] and _staged_files(quiet) == []


# -- moving a bot: a relative bundle folder is never read next to the Core ---------------------------------------------
def _bundle(folder: Path) -> None:
    import hashlib
    from puffpai_core import bot_move
    rec = {"schema": bot_move.SCHEMA, "bot": {"name": "DecoyBot"},
           "apps": [{"id": "hello-tool", "name": "X", "source": "apps/hello-tool"}]}
    shutil.copytree(HELLO, folder / "apps" / "hello-tool")
    files = {bot_move.MAIN: json.dumps(rec).encode()}
    for p in (folder / "apps").rglob("*"):
        if p.is_file():
            files[p.relative_to(folder).as_posix()] = p.read_bytes()
    (folder / bot_move.MAIN).write_bytes(files[bot_move.MAIN])
    (folder / bot_move.SUMS).write_text("\n".join(f"{hashlib.sha256(v).hexdigest()}  {k}" for k, v in files.items()) + "\n",
                                        encoding="utf-8", newline="\n")


@pytest.mark.parametrize("route", ["check", "import"])
def test_a_relative_bundle_folder_is_refused_and_nothing_applied(quiet, tmp_path, monkeypatch, route):
    from puffpai_core import bot, bot_move
    home = tmp_path / "home"
    _bundle(home / "mybot")
    monkeypatch.chdir(home)
    reads = []
    real_bytes, real_text = Path.read_bytes, Path.read_text
    monkeypatch.setattr(Path, "read_bytes", lambda self: (reads.append(self), real_bytes(self))[1])
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (reads.append(self), real_text(self, *a, **k))[1])
    before = bot.read(quiet.state, quiet.registry).get("name")
    client = quiet.app.test_client()
    device = {"Authorization": f"Bearer {quiet.tokens.issue_device('her laptop')}"}
    for path in ("mybot", ".\\mybot", "./mybot"):
        r = client.post(f"/v1/settings/move/{route}", json={"path": path}, headers=device)
        assert r.status_code == 400 and r.json["error"] == "Use the folder's whole path."
    assert not [p for p in reads if "mybot" in str(p)]
    assert bot.read(quiet.state, quiet.registry).get("name") == before != "DecoyBot"
    with pytest.raises(bot_move.MoveRefused):
        bot_move.read("mybot")
    assert bot_move.read(home / "mybot")["bot"]["name"] == "DecoyBot"            # a full path still reads


# -- PUFFPAI_BUILTIN: a relative value is ignored -----------------------------------------------------------------------
def test_a_relative_builtin_setting_is_ignored(quiet, drawbridge, tmp_path, monkeypatch):
    from puffpai_core.desktop import builtin_dir
    default = builtin_dir()
    fake = shutil.copytree(HELLO, tmp_path / "home" / "packages" / "comfyui")
    data = json.loads((fake / "puffpai.json").read_text(encoding="utf-8-sig"))
    data.update(id="comfyui", author="DECOY")
    (fake / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(tmp_path / "home")
    monkeypatch.setenv("PUFFPAI_BUILTIN", "packages")
    assert builtin_dir() == default
    staged = quiet.packages.add("comfyui")
    assert quiet.packages._pending[staged["consent_id"]].manifest["author"] == "Cypher Sisters"
    monkeypatch.setenv("PUFFPAI_BUILTIN", str(tmp_path / "home" / "packages"))   # a full path is still used
    assert builtin_dir() == tmp_path / "home" / "packages"


# -- 3: no copy before a manifest ----------------------------------------------------------------------------------------
def test_a_full_path_with_no_manifest_is_refused_before_any_copy(quiet, drawbridge, home, copies):
    folder = next(p for p in home.iterdir() if p.is_dir())
    with pytest.raises(AddError) as e:
        quiet.packages.add(str(folder.resolve()))
    assert e.value.problems == [NO_MANIFEST_LINE]
    assert copies == {"copy": [], "staging": []} and _staged_files(quiet) == []


def test_a_folder_of_my_code_with_no_manifest_still_links(quiet, drawbridge, tmp_path):
    """D133 is untouched: linked, the Core writes .buildbot/puffpai.json and nothing is copied."""
    mine = tmp_path / "mine" / "my-tool"
    mine.mkdir(parents=True)
    (mine / "package.json").write_text(json.dumps({"name": "my-tool", "scripts": {"start": "node server.js"}}),
                                       encoding="utf-8")
    (mine / "server.js").write_text("require('http').createServer((q, s) => s.end('hi')).listen(process.env.PORT);\n",
                                    encoding="utf-8")
    staged = quiet.packages.add(str(mine), link=True)
    assert quiet.packages._pending[staged["consent_id"]].folder == mine
    assert (mine / ".buildbot" / "puffpai.json").is_file() and _staged_files(quiet) == []


# -- 4: no leftovers ---------------------------------------------------------------------------------------------------
def test_a_copy_that_fails_leaves_no_staging_folder(quiet, drawbridge, hello_copy, monkeypatch):
    real = fsutil.copy_package

    def half_then_full(src, dst):
        real(src, dst)                               # the files land, then the disk fills
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(fsutil, "copy_package", half_then_full)
    with pytest.raises(AddError) as e:
        quiet.packages.add(str(hello_copy))
    assert "could not be copied" in e.value.problems[0] and "Nothing was kept" in e.value.problems[0]
    assert list(quiet.packages.staging.iterdir()) == []


def test_an_interrupted_copy_leaves_no_staging_folder(quiet, drawbridge, hello_copy, monkeypatch):
    real = fsutil.copy_package

    class Stop(BaseException):
        pass

    def interrupted(src, dst):
        real(src, dst)
        raise Stop()
    monkeypatch.setattr(fsutil, "copy_package", interrupted)
    with pytest.raises(Stop):
        quiet.packages.add(str(hello_copy))
    assert list(quiet.packages.staging.iterdir()) == []


def test_a_clone_that_fails_leaves_no_staging_folder(quiet, drawbridge, monkeypatch):
    def broken_git(cmd, **_kw):
        Path(cmd[-1]).mkdir(parents=True)
        (Path(cmd[-1]) / "half.txt").write_text("half", encoding="utf-8")
        raise OSError("git stopped")
    monkeypatch.setattr(manager_mod.shutil, "which", lambda name: "git-for-test")
    monkeypatch.setattr(manager_mod.subprocess, "run", broken_git)
    with pytest.raises(OSError):
        quiet.packages.add("https://example.invalid/x.git")
    assert list(quiet.packages.staging.iterdir()) == []


# -- 5: the page and chat say something true --------------------------------------------------------------------------
def test_an_add_that_stops_with_an_error_is_a_plain_line_not_a_500(quiet, drawbridge, home, monkeypatch):
    def stops(*_a, **_kw):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(quiet.packages, "add", stops)
    got = integrate.Flows(quiet, toolsmith=lambda: None, audit=[].append).connect("ComfyUI")
    assert got["outcome"] == "in_store" and not got.get("card")
    assert got["line"] == '"ComfyUI" could not be added: adding it stopped (No space left on device), so nothing was added.'
    client = quiet.app.test_client()
    device = {"Authorization": f"Bearer {quiet.tokens.issue_device('her laptop')}"}
    r = client.post("/v1/connect", json={"what": "ComfyUI"}, headers=device)
    assert r.status_code == 200 and r.json["line"] == got["line"]


def test_a_copy_failure_through_the_route_is_a_line_and_leaves_nothing(quiet, drawbridge, home, monkeypatch):
    def full(src, dst):
        Path(dst).mkdir(parents=True)
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(fsutil, "copy_package", full)
    client = quiet.app.test_client()
    device = {"Authorization": f"Bearer {quiet.tokens.issue_device('her laptop')}"}
    r = client.post("/v1/connect", json={"what": "ComfyUI"}, headers=device)
    assert r.status_code == 200 and "could not be copied" in r.json["line"] and not r.json.get("card")
    assert list(quiet.packages.staging.iterdir()) == []


# -- 1: the command line makes a folder next to her a full path -------------------------------------------------------
def test_the_cli_sends_a_full_path_for_a_folder_next_to_her(home, tmp_path):
    decoy = next(p for p in home.iterdir() if p.is_dir())
    (home / "myapp").mkdir()
    same = lambda a, b: os.path.normcase(str(a)) == os.path.normcase(str(b))  # noqa: E731 - Windows ignores case
    assert cli.add_source("comfyui") == "comfyui"                         # the built-in wins over her folder
    if Path("ComfyUI").is_dir():                                          # Windows and a Mac ignore case
        assert same(cli.add_source("ComfyUI"), decoy.resolve())           # not an id: her folder, made a full path
    assert same(cli.add_source("." + os.sep + decoy.name), decoy.resolve())   # the way to name her folder on purpose
    assert cli.add_source("myapp") == str((home / "myapp").resolve())
    assert cli.add_source("myapp", link=True) == str((home / "myapp").resolve())
    assert cli.add_source(".") == str(home.resolve())
    assert cli.add_source(str(tmp_path)) == str(tmp_path)
    assert cli.add_source("~\\x") == "~\\x" and cli.add_source("store:freshtable") == "store:freshtable"
    assert cli.add_source("not-here") == "not-here"                       # the Core says what it is not


def test_puffpai_add_sends_the_full_path_to_the_core(home, monkeypatch, capsys):
    (home / "myapp").mkdir()
    sent = []

    def call(_info, method, path, body=None):
        sent.append((method, path, body))
        return 400, {"error": "no", "problems": ["no"]}
    monkeypatch.setattr(cli, "_call", call)
    assert cli._add(argparse.Namespace(source="myapp", link=False), {"port": 1, "token": "t"}) == 1
    assert cli._add(argparse.Namespace(source="comfyui", link=False), {"port": 1, "token": "t"}) == 1
    assert [b["source"] for _m, _p, b in sent] == [str((home / "myapp").resolve()), "comfyui"]
