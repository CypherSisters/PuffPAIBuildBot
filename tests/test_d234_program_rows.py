"""D234: after she adds a program, its row says what her bot can and cannot do with it, and "open <program>" in chat
really opens it.

A harmless stand-in program with a window: a small Python environment made here, in a folder whose name has a space,
whose start writes one line to a marker file and ends (its own ``.pth`` line). It is added and opened through the real
routes and the real start (``os.startfile``), never one of her apps. The working folder is a temp folder holding a decoy
folder of the program's name (test 13: her bot runs in her HOME, which holds folders named like programs).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import REPO
from zone2_doubles import call
from test_d138_programs import _answer, _brain, _turn
from puffpai_core.consent import card_view
from puffpai_core.zone2 import programs

NODE = shutil.which("node")
WINDOWS = sys.platform == "win32"
HER = {"keep": str, "her_device": True, "audit": lambda r: None}


@pytest.fixture(autouse=True)
def no_real_lists(monkeypatch):
    monkeypatch.setattr(programs, "_start_menu", lambda **_k: [])


@pytest.fixture
def decoy_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Stand In").mkdir(parents=True)              # a folder named like the program, where the bot stands
    monkeypatch.chdir(home)
    return home


@pytest.fixture(scope="module")
def stand_in(tmp_path_factory):
    """``<tmp>/Stand In/Scripts/Stand In.exe``: a Python start with no window that writes "started" to the file named in
    ``D234_MARK`` and ends."""
    if not WINDOWS:
        pytest.skip("the stand-in is a Windows program (.exe); the start on Mac and Linux is covered by D138's fakes")
    root = tmp_path_factory.mktemp("standin") / "Stand In"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(root)], check=True, timeout=180,
                   capture_output=True)
    (root / "Lib" / "site-packages" / "standin.pth").write_text(
        'import os; p = os.environ.get("D234_MARK"); p and open(p, "w").write("started")\n', encoding="utf-8")
    exe = root / "Scripts" / "Stand In.exe"
    shutil.copyfile(root / "Scripts" / "pythonw.exe", exe)
    return exe


@pytest.fixture
def mark(tmp_path, monkeypatch):
    path = tmp_path / "mark.txt"
    monkeypatch.setenv("D234_MARK", str(path))
    return path


def _started(mark: Path) -> bool:
    for _ in range(150):
        if mark.exists() and mark.read_text(encoding="utf-8") == "started":
            return True
        time.sleep(0.1)
    return False


def _device(core):
    return {"Authorization": f"Bearer {core.tokens.issue_device('Sam laptop')}"}


# -- point 4: the launch route really opens an added program with a window ------------------------------------------
def test_an_added_window_program_opens_through_the_route(core, stand_in, mark, decoy_home):
    client, dev = core.app.test_client(), _device(core)
    added = client.post("/v1/programs", json={"kind": "desktop", "path": str(stand_in)}, headers=dev)
    assert added.status_code == 200, added.json
    row = added.json["program"]
    assert row["kind"] == "desktop" and row["name"] == "Stand-In" and row["path"] == str(stand_in)
    listed = client.get("/v1/programs", headers=dev).json["programs"]
    assert [p["here"] for p in listed] == [True]               # the row can say the bot can open it
    assert not mark.exists()
    r = client.post(f"/v1/programs/{row['id']}/launch", json={}, headers=dev)
    assert r.status_code == 200 and r.json == {"ok": True}
    assert _started(mark)


def test_a_program_that_is_gone_is_said_on_its_row_and_does_not_open(core, tmp_path, decoy_home, monkeypatch):
    exe = tmp_path / "Gone.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(programs, "_ok_kind", lambda _p, _k: True)
    client, dev = core.app.test_client(), _device(core)
    row = client.post("/v1/programs", json={"kind": "desktop", "path": str(exe)}, headers=dev).json["program"]
    exe.unlink()
    assert client.get("/v1/programs", headers=dev).json["programs"][0]["here"] is False
    r = client.post(f"/v1/programs/{row['id']}/launch", json={}, headers=dev)
    assert r.status_code == 400 and "is not at" in r.json["error"]


# -- "open Stand In" in chat: open_in_program with no file ------------------------------------------------------------
def test_open_by_name_in_chat_asks_once_then_opens_for_real(state, freshtable, core, stand_in, mark, decoy_home,
                                                           monkeypatch):
    # The stand-in is a renamed pythonw.exe, which the shell rule catches by its version resource (tested below); here
    # it stands in for an ordinary app, so it is judged by its file name only.
    monkeypatch.setattr(programs, "pe_names", lambda _p: [])
    row = programs.register(state, "desktop", path=str(stand_in))
    brain, _rt, records = _brain(state, freshtable, core, [call("open_in_program", program="Stand In"), {"text": "Opened."}])
    t, _events, _got = _turn(brain)
    rec = _answer(core, "yes")
    seen = card_view(rec["card"], False)
    assert seen["title"] == "May I open Stand-In?"      # its file name; she said "Stand In"
    assert "File: No file, only the program" in seen["lines"] and "Opening a file in it still asks first." in seen["lines"][0]
    t.join(60)
    assert _started(mark)
    assert records == [{"actor": "concierge", "action": "own_program_opened", "program": row["id"]}]
    assert programs._load(state)["open_yes"] == [programs.START_KEY.format(pid=row["id"])]
    # the second time: no card
    assert programs.open_question(state, {"program": "Stand In"}, HER) is None
    # a Yes to start it never covers opening a file in it
    doc = state / "data" / "letter.docx"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("words", encoding="utf-8")
    assert programs.open_question(state, {"program": "Stand In", "file": "letter.docx"}, HER)["title"] == "May I open files in Stand-In?"
    # removing it takes its Yes away too
    assert programs.remove(state, row["id"]) and programs._load(state)["open_yes"] == []


def test_open_by_name_refusals(state, tmp_path, monkeypatch, decoy_home):
    started = []
    monkeypatch.setattr(programs, "_start_window", lambda target, file="": started.append((target, file)))
    monkeypatch.setattr(programs, "_ok_kind", lambda _p, _k: True)
    exe = tmp_path / "Letters.exe"
    exe.write_text("", encoding="utf-8")
    row = programs.register(state, "desktop", path=str(exe))
    with pytest.raises(programs.ProgramError, match="not approved"):          # no Yes: nothing starts
        programs.open_tool(state, {"program": "Letters"}, HER)
    with pytest.raises(programs.ProgramError, match="no program by that name"):
        programs.open_question(state, {"program": "Stand In"}, HER)            # the decoy folder is not hers
    with pytest.raises(programs.ProgramError, match="Say which program"):
        programs.open_question(state, {}, HER)
    with pytest.raises(programs.ProgramError, match="own chat"):
        programs.open_question(state, {"program": "Letters"}, {"her_device": True})
    with pytest.raises(ValueError, match="safe mode"):
        programs.open_question(state, {"program": "Letters"}, dict(HER, safe_mode=lambda: True))
    # a Yes, but not on her own device: the next start asks again
    programs.open_tool(state, {"program": "Letters"}, dict(HER, said_yes=True))
    assert programs.open_question(state, {"program": "Letters"}, dict(HER, her_device=False)) is not None
    # a start Yes written into the file by anything else is no Yes (the seal covers it)
    raw = (state / programs.FILE).read_text(encoding="utf-8")
    (state / programs.FILE).write_text(raw.replace(row["path"].replace("\\", "\\\\"), row["path"].replace("\\", "\\\\") + "x", 1),
                                       encoding="utf-8")
    assert programs._load(state)["open_yes"] == []
    assert started == [(row["path"], "")]


def test_a_yes_for_files_covers_starting_it(state, tmp_path, monkeypatch, decoy_home):
    monkeypatch.setattr(programs, "_start_window", lambda target, file="": None)
    monkeypatch.setattr(programs, "_ok_kind", lambda _p, _k: True)
    exe = tmp_path / "Letters.exe"
    exe.write_text("", encoding="utf-8")
    row = programs.register(state, "desktop", path=str(exe))
    data = programs._load(state)
    data["open_yes"] = [row["id"]]
    programs._save(state, data)
    assert programs.open_question(state, {"program": "Letters"}, HER) is None
    assert programs.open_tool(state, {"program": "Letters"}, HER) == {"opened": True, "in": "Letters"}


def test_the_brain_is_told_it_can_open_a_program_on_its_own(state, tmp_path, monkeypatch):
    monkeypatch.setattr(programs, "_ok_kind", lambda _p, _k: True)
    exe = tmp_path / "Letters.exe"
    exe.write_text("", encoding="utf-8")
    programs.register(state, "desktop", path=str(exe))
    assert "Can open it, or open files in it" in programs.listing(state)[0]["description"]
    assert "leave file empty" in programs.OPEN_WORDS and programs.OPEN_SCHEMA["required"] == []


# -- the page's lines ------------------------------------------------------------------------------------------------
def test_the_page_knows_the_cores_shell_note_word_for_word():
    js = (REPO / "packages" / "desktop" / "web" / "ownprograms.js").read_text(encoding="utf-8")
    assert f'const SHELL_HELP = "{programs.SHELL_NOTE}";' in js
    assert chr(0x2014) not in js


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("name", ["d234_ownprograms.test.js", "ownprograms.test.js"])
def test_the_page_model(name):
    got = subprocess.run([NODE, str(REPO / "tests" / "js" / name)], capture_output=True, text=True, timeout=120)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stderr


# -- fix round: which program a name means, the card's file, a shell asks every time ---------------------------------
#: Decoys where the bot stands, named like the programs below (test 13: her bot runs in her HOME).
DECOY_DIRS = ("Proton Mail", "Proton-Mail", "Shell Window", "mail app")
DECOY_FILES = ("proton_mail.exe", "pm.exe", "x.exe", "cmd.exe", "Letters.exe", "notes.txt", "letter.txt")


@pytest.fixture
def started(tmp_path, monkeypatch):
    """Stand-in starts only: nothing on this computer is started. The working folder holds decoys of every name."""
    got = []
    monkeypatch.setattr(programs, "_start_window", lambda target, file="": got.append((target, file)))
    monkeypatch.setattr(programs, "_ok_kind", lambda _p, _k: True)
    home = tmp_path / "decoys"
    for name in DECOY_DIRS:
        (home / name).mkdir(parents=True)
    for name in DECOY_FILES:
        (home / name).write_text("", encoding="utf-8")
    monkeypatch.chdir(home)
    return got


def _exe(tmp_path, sub, name):
    p = tmp_path / sub / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("", encoding="utf-8")
    return str(p)


def _add(state, tmp_path, sub, file, name=""):
    return programs.register(state, "desktop", path=_exe(tmp_path, sub, file), name=name)


def _keep_start_yes(state, *rows_):
    data = programs._load(state)
    data["open_yes"] += [programs.START_KEY.format(pid=r["id"]) for r in rows_]
    programs._save(state, data)


def _lines(q):
    """The card's lines as every surface shows them, from the card as the consent store keeps it."""
    card = {**programs.open_card(q), "puffpai_yes": {"scope": {"kind": "tool_call", "target": "concierge.open_in_program"}}}
    return card_view(card, False)["lines"]


def _doc_in_data(state, name):
    doc = state / "data" / name
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text("words", encoding="utf-8")
    return doc


def test_alike_names_case_a_the_exact_name_wins_and_a_loose_tie_asks_which(state, tmp_path, started):
    a = _add(state, tmp_path, "a", "pm.exe", "Proton Mail")
    b = _add(state, tmp_path, "b", "pmb.exe", "Proton-Mail")
    q = programs.open_question(state, {"program": "Proton-Mail"}, HER)
    assert q["program"] == "Proton-Mail" and q["starts"] == b["path"]           # was: the card for Proton Mail
    assert programs.open_question(state, {"program": "proton mail"}, HER)["starts"] == a["path"]
    assert programs._desktop_named(state, "PROTON-MAIL")["id"] == b["id"]       # exact, any case
    for said in ("proton_mail", "Proton  _ Mail"):                              # only loosely: both, so it asks
        with pytest.raises(programs.ProgramError) as why:
            programs.open_question(state, {"program": said}, HER)
        assert str(why.value) == programs.WHICH_ONE.format(names="Proton Mail, Proton-Mail")
    _keep_start_yes(state, a, b)                                                # even with both kept, a tie starts none
    with pytest.raises(programs.ProgramError, match="Which one"):
        programs.open_tool(state, {"program": "proton_mail"}, dict(HER, said_yes=True))
    assert started == []


def test_name_case_b_a_name_beats_another_programs_file_name(state, tmp_path, started):
    bridge = _add(state, tmp_path, "a", "proton_mail.exe", "Bridge Tool")
    mail = _add(state, tmp_path, "b", "x.exe", "Proton Mail")
    for said in ("Proton Mail", "proton-mail", "proton_mail"):                  # a name, exact or loose, wins
        assert programs._desktop_named(state, said)["id"] == mail["id"], said
    assert programs._desktop_named(state, "Bridge Tool")["id"] == bridge["id"]
    _keep_start_yes(state, bridge, mail)
    programs.open_tool(state, {"program": "Proton Mail"}, HER)
    assert started == [(mail["path"], "")]


def test_a_file_name_counts_only_when_no_name_matches(state, tmp_path, started):
    bridge = _add(state, tmp_path, "a", "proton_mail.exe", "Bridge Tool")
    assert programs._desktop_named(state, "Proton Mail")["id"] == bridge["id"]  # last resort: its file name
    assert programs._desktop_named(state, "Proton") is None                      # never a part of a name
    _add(state, tmp_path, "b", "x.exe", "Proton Mail")
    assert programs._desktop_named(state, "Proton Mail")["id"] != bridge["id"]


def test_three_way_ties_start_nothing(state, tmp_path, started):
    _doc_in_data(state, "a.txt")
    # three names alike (spaces, - and _ read alike), none exactly what she said
    names = (("1", "Proton Mail"), ("2", "Proton-Mail"), ("3", "Proton--Mail"))
    rows3 = [_add(state, tmp_path, s, "a.exe", n) for s, n in names]
    with pytest.raises(programs.ProgramError) as why:
        programs.open_question(state, {"program": "Proton_Mail"}, HER)
    assert str(why.value) == programs.WHICH_ONE.format(names="Proton Mail, Proton-Mail, Proton--Mail")
    # three file names alike, and no name matches
    files = [_add(state, tmp_path, s, f, n) for s, f, n in (("4", "Mail App.exe", "One"), ("5", "mail-app.exe", "Two"),
                                                             ("6", "mail_app.exe", "Three"))]
    with pytest.raises(programs.ProgramError) as why:
        programs.open_question(state, {"program": "mail app"}, HER)
    assert str(why.value) == programs.WHICH_ONE.format(names="One, Two, Three")
    _keep_start_yes(state, *rows3, *files)
    for said in ("Proton_Mail", "mail app"):
        with pytest.raises(programs.ProgramError, match="Which one"):
            programs.open_tool(state, {"program": said}, dict(HER, said_yes=True))
        with pytest.raises(programs.ProgramError, match="Which one"):
            programs.open_tool(state, {"program": said, "file": "a.txt"}, dict(HER, said_yes=True))
        with pytest.raises(programs.ProgramError, match="Which one"):
            programs.open_question(state, {"program": said, "file": "a.txt"}, HER)
    assert started == []


def test_the_card_carries_the_file_the_core_holds(state, tmp_path, started):
    row = _add(state, tmp_path, "a", "pm.exe", "Proton Mail")
    q = programs.open_question(state, {"program": "proton-mail"}, HER)          # her words, the Core's file
    assert _lines(q) == [
        "Open Proton Mail on this screen, with no file. After this yes I open Proton Mail without asking again. "
        f"Opening a file in it still asks first. The file Proton Mail starts: {row['path']}",
        "Program: Proton Mail", "File: No file, only the program"]
    _doc_in_data(state, "letter.txt")
    q = programs.open_question(state, {"program": "Proton Mail", "file": "letter.txt"}, HER)
    assert _lines(q)[0].endswith(f"The file Proton Mail starts: {row['path']}")
    # a hidden character in a path is written out on the card, never hidden
    assert "[U+202E]" in programs.open_card(dict(q, starts="C:\\a\u202eexe.txt"))["what"]


def test_a_changed_path_voids_the_kept_yes(state, core, tmp_path, started):
    row = _add(state, tmp_path, "a", "Letters.exe", "Letters")
    q = programs.open_question(state, {"program": "Letters"}, HER)
    programs.open_tool(state, {"program": "Letters"}, dict(HER, said_yes=True, yes_for=q))
    assert programs.open_question(state, {"program": "Letters"}, HER) is None            # kept, bound to its path
    # the Developer page's change route changes Always allow only: a path or name in its body changes nothing
    dev = {"Authorization": f"Bearer {core.tokens.issue_device('Sam laptop')}"}
    other = _exe(tmp_path, "b", "Letters.exe")
    r = core.app.test_client().patch(f"/v1/programs/{row['id']}", headers=dev,
                                     json={"always_allow": False, "path": other, "name": "Mail"})
    assert r.status_code == 200
    assert programs.get(state, row["id"])["path"] == row["path"] and programs.get(state, row["id"])["name"] == "Letters"
    programs.open_tool(state, {"program": "Letters"}, HER)
    assert started == [(row["path"], ""), (row["path"], "")]
    # the path changed in the file by anything else: the seal fails and the kept Yes is gone
    raw = json.loads((state / programs.FILE).read_text(encoding="utf-8"))
    raw["programs"][0]["path"] = other
    (state / programs.FILE).write_text(json.dumps(raw), encoding="utf-8")
    assert programs._load(state)["open_yes"] == []
    assert programs.open_question(state, {"program": "Letters"}, HER)["starts"] == other
    with pytest.raises(programs.ProgramError, match="not approved"):
        programs.open_tool(state, {"program": "Letters"}, HER)
    # a Yes on a card that showed another file starts nothing
    _doc_in_data(state, "a.txt")
    with pytest.raises(programs.ProgramError, match="not the file you said yes to"):
        programs.open_tool(state, {"program": "Letters"}, dict(HER, said_yes=True, yes_for=q))
    with pytest.raises(programs.ProgramError, match="not the file you said yes to"):
        programs.open_tool(state, {"program": "Letters", "file": "a.txt"}, dict(HER, said_yes=True, yes_for=q))
    assert len(started) == 2
    # removed and added again at another place: a new id, and it asks
    programs.remove(state, row["id"])
    again = _add(state, tmp_path, "c", "Letters.exe", "Letters")
    assert again["id"] != row["id"] and programs.open_question(state, {"program": "Letters"}, HER) is not None


@pytest.mark.parametrize("file", ["cmd.exe", "powershell.exe", "pwsh.exe", "wt.exe", "bash.exe", "wsl.exe",
                                  "python.exe", "python3.12.exe", "pythonw.exe", "node.exe", "wscript.exe",
                                  "WindowsTerminal.exe", "git-bash.exe", "mshta.exe"])
def test_a_shell_asks_every_time(state, tmp_path, started, file):
    row = _add(state, tmp_path, "s", file, "Shell Window")
    for _ in range(2):
        q = programs.open_question(state, {"program": "Shell Window"}, HER)
        assert q["title"] == "May I open Shell Window? It is a command shell." and q["each_time"] is True
        assert programs.SHELL_EACH.format(where="Shell Window") in _lines(q)[0]
        programs.open_tool(state, {"program": "Shell Window"}, dict(HER, said_yes=True, yes_for=q))
        assert programs._load(state)["open_yes"] == []                          # never kept
    with pytest.raises(programs.ProgramError, match="not approved"):
        programs.open_tool(state, {"program": "Shell Window"}, HER)
    # a Yes kept before this rule covers nothing: starting it or opening files in it
    data = programs._load(state)
    data["open_yes"] = [row["id"], programs.START_KEY.format(pid=row["id"])]
    programs._save(state, data)
    assert programs.open_question(state, {"program": "Shell Window"}, HER)["each_time"] is True
    with pytest.raises(programs.ProgramError, match="not approved"):
        programs.open_tool(state, {"program": "Shell Window"}, HER)
    _doc_in_data(state, "notes.txt")
    q = programs.open_question(state, {"program": "Shell Window", "file": "notes.txt"}, HER)
    assert q["each_time"] is True and "command shell" in q["title"]
    with pytest.raises(programs.ProgramError, match="not approved"):
        programs.open_tool(state, {"program": "Shell Window", "file": "notes.txt"}, HER)
    assert started == [(row["path"], ""), (row["path"], "")]


def test_an_ordinary_program_is_not_called_a_shell(state, tmp_path, started):
    _add(state, tmp_path, "a", "Letters.exe", "Letters")
    q = programs.open_question(state, {"program": "Letters"}, HER)
    assert "each_time" not in q and "command shell" not in q["title"]


def test_a_renamed_interpreter_is_known_by_its_own_bytes(state, stand_in, decoy_home):
    # The stand-in is pythonw.exe under another name: its version resource says so, and it asks every time.
    row = programs.register(state, "desktop", path=str(stand_in))
    q = programs.open_question(state, {"program": "Stand In"}, HER)
    assert q["each_time"] is True and q["starts"] == row["path"] and "command shell" in q["title"]


def test_in_chat_the_shell_card_shows_its_file_and_asks_again_after_a_yes(state, freshtable, core, tmp_path, started):
    row = _add(state, tmp_path, "s", "cmd.exe", "Shell Window")
    brain, _rt, records = _brain(state, freshtable, core, [call("open_in_program", program="shell window"),
                                                          {"text": "Opened."}])
    t, _events, _got = _turn(brain)
    rec = _answer(core, "yes")
    seen = card_view(rec["card"], False)
    assert seen["title"] == "May I open Shell Window? It is a command shell."
    assert seen["lines"] == [
        "Open Shell Window on this screen, with no file. Shell Window is a command shell, or a program that can start "
        f"other programs, so I ask you every time, even after a yes. The file Shell Window starts: {row['path']}",
        "Program: Shell Window", "File: No file, only the program"]
    t.join(60)
    assert started == [(row["path"], "")] and programs._load(state)["open_yes"] == []
    assert records == [{"actor": "concierge", "action": "own_program_opened", "program": row["id"]}]
    assert programs.open_question(state, {"program": "Shell Window"}, HER)["each_time"] is True   # a card again
    with pytest.raises(programs.ProgramError, match="not approved"):
        programs.open_tool(state, {"program": "Shell Window"}, HER)
    assert started == [(row["path"], "")]
