"""D210: an app's own state and settings are not knowledge, and her own folder never silently leaves search.

Inside ``<bot>\\data\\<id>`` of an app installed now (a Registry row that is not removed), the walk leaves out only state
files by type (``.json``, ``.yaml``, ``.db``, ``.log``, no extension...); documents there are still read. Nothing else
changes: a removed app's row, a try's download in ``packages``, the Core's own folders, a folder she named, a data folder
she chose, a folder she linked and a document she added. The next index pass takes out only what the walk now leaves out.
The three cases an independent verifier reproduced against the first rule are pinned here."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from puffpai_core.zone1.folders import Library, app_folders, app_state_file, app_state_folder, index_view


def _put(path, text="{}"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _row(state, i, status="running"):
    state.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(state / "registry.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS rows (id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,"
                   " row TEXT NOT NULL, updated_at TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO rows VALUES (?, 'app', ?, '{}', '')", (i, status))


def _index(lib, paths):
    with closing(sqlite3.connect(lib.db_path)) as db, db:
        for p in paths:
            key = str(p.resolve())
            db.execute("INSERT INTO files (path, status) VALUES (?, 'indexed')", (key,))
            db.execute("INSERT INTO chunks (path, n, text) VALUES (?, 0, 'x')", (key,))
            db.execute("INSERT INTO vectors (chunk, path, n, model, vec) VALUES ((SELECT max(rowid) FROM chunks), ?, 0, 'm', x'00')", (key,))


def _left(lib):
    with closing(sqlite3.connect(lib.db_path)) as db:
        return {t: sorted(r[0] for r in db.execute(f"SELECT path FROM {t}")) for t in ("files", "chunks", "vectors")}


def test_the_rule_by_name_and_by_type():
    assert app_state_folder("desktop") and app_state_folder("notes-app")
    for core in ("knowledge", "uploads", "my files", "Recipes"):
        assert not app_state_folder(core), core
    for state_file in ("layout.json", "events.jsonl", "a.YAML", "b.yml", "c.toml", "d.ini", "e.cfg", "f.db", "g.sqlite",
                       "h.sqlite3", "run.log", "x.lock", ".env", ".npmrc"):
        assert app_state_file(state_file), state_file
    for doc in ("notes.md", "a.txt", "b.pdf", "c.docx", "d.csv", "groceries"):     # no extension, not looked at: kept
        assert not app_state_file(doc), doc


def test_only_apps_installed_now_count(state):
    _row(state, "desktop")
    _row(state, "notes-app", "broken")
    _row(state, "recipes", "removed")
    _row(state, "uploads")
    (state / "packages" / "notes").mkdir(parents=True)     # a try's download is not an app
    assert app_folders(state) == {"desktop", "notes-app"}


def test_her_folder_named_like_a_removed_app_is_read(state):
    """Verifier's case 1: a removed app's Registry row ``recipes`` dropped her ``data\\recipes\\soup.md``."""
    _row(state, "recipes", "removed")
    f = _put(state / "data" / "recipes" / "soup.md", "her soup")
    assert f in Library(None, state)._files()


def test_her_folder_named_like_a_try_download_is_read(state):
    """Verifier's case 2: a try's download at ``packages\\notes`` dropped her ``data\\notes``."""
    (state / "packages" / "notes").mkdir(parents=True)
    f = _put(state / "data" / "notes" / "todo.md", "her notes")
    assert f in Library(None, state)._files()


def test_an_app_installed_later_never_takes_her_document_out(state, monkeypatch):
    """Verifier's case 3: she installs ``calendar`` after her ``data\\calendar\\family.md`` was indexed."""
    f = _put(state / "data" / "calendar" / "family.md", "birthdays")
    lib = Library(None, state)
    _index(lib, [f])
    _row(state, "calendar")
    monkeypatch.setattr(lib, "scan_file", lambda p: {"status": "unchanged", "reason": "", "held": 0})
    lib.scan()
    assert f in lib._files() and index_view(state)["files"] == 1 and _left(lib)["files"] == [str(f.resolve())]


def test_the_walk_leaves_out_only_an_installed_apps_state_files(state, tmp_path):
    _row(state, "desktop")
    _row(state, "notes-app")
    data = state / "data"
    _put(data / "desktop" / "layout.json")                           # the bot's own state, through its system package
    _put(data / "notes-app" / "state.json")
    _put(data / "notes-app" / "deep" / "cache.db.log", "x")
    _put(data / "notes-app" / "LICENSE", "x")
    keep = [_put(data / "notes-app" / "deep" / "meeting.md", "an app's document is still a document"),
            _put(data / "knowledge" / "gutenberg" / "b.txt", "a book"), _put(data / "My files" / "plan.md", "mine"),
            _put(data / "uploads" / "sent.md", "sent"), _put(data / "Recipes" / "soup.json", "{}"), _put(data / "top.json"),
            _put(data / "notes" / "a.json", "her own folder: no app has it")]
    linked = tmp_path / "linked"
    keep.append(_put(linked / "desktop" / "settings.json"))         # a .json in a folder she linked stays a document
    added = _put(tmp_path / "mine" / "budget.md", "her list")
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "folders.json").write_text(json.dumps({"linked": [str(linked)], "added": [str(added)]}), encoding="utf-8")
    got = Library(None, state)._files()
    assert sorted(map(str, got)) == sorted(map(str, keep + [added]))


def test_a_data_folder_she_chose_is_hers_whole(state, tmp_path):
    _row(state, "desktop")
    hers = tmp_path / "PuffPAI data"
    f = _put(hers / "desktop" / "settings.json", "her own folder that happens to be called desktop")
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "folders.json").write_text(json.dumps({"data": str(hers)}), encoding="utf-8")
    assert Library(None, state)._files() == [f]


def test_the_next_index_pass_takes_out_only_what_the_walk_leaves_out(state, monkeypatch):
    _row(state, "desktop")
    _row(state, "notes-app")
    data = state / "data"
    old = [_put(data / "desktop" / "layout.json"), _put(data / "notes-app" / "deep" / "x.yaml", "x")]
    kept = [_put(data / "notes-app" / "deep" / "meeting.md", "doc"), _put(data / "My files" / "plan.md", "mine"),
            _put(data / "knowledge" / "gutenberg" / "b.txt", "book"), _put(data / "desktop.json"),
            _put(data / "notes" / "a.json", "hers")]
    lib = Library(None, state)
    _index(lib, old + kept)
    assert index_view(state)["files"] == 7
    monkeypatch.setattr(lib, "scan_file", lambda p: {"status": "unchanged", "reason": "", "held": 0})
    lib.scan()
    want = sorted(str(p.resolve()) for p in kept)
    assert _left(lib) == {"files": want, "chunks": want, "vectors": want}
    view = index_view(state)
    assert view["files"] == 5 and view["made_of"]["data"] == 4 and view["made_of"]["fetched"] == 1


# -- round two of the verifier: never silent, and her plain notes are not taken ----------------------------------------
def test_what_is_left_out_is_counted_for_the_knowledge_page(state):
    from puffpai_core.zone1.folders import app_settings_count
    _row(state, "recipes")
    _row(state, "notes")
    _row(state, "old", "removed")
    d = state / "data"
    _put(d / "recipes" / "soup.yaml", "title: soup")                     # left out: yaml in an installed app's folder
    _put(d / "notes" / "n1.json", '{"text": "call mum"}')                # left out
    _put(d / "notes" / ".env", "KEY=x")                                   # left out: a dotfile is settings by name
    _put(d / "recipes" / "soup.md", "soup")                               # read: a document
    _put(d / "old" / "settings.json", "{}")                               # read: no app has that folder now
    _put(d / "My files" / "budget.json", "{}")                            # read: the Core's own folder
    Library(None, state)                                                  # its index exists, so the count is given
    assert app_settings_count(state) == 3 and index_view(state)["made_of"]["app_settings"] == 3
    assert app_settings_count(state / "nothing") == 0


def test_a_file_with_no_extension_is_left_out_only_when_empty_or_binary(state, tmp_path):
    _row(state, "notes")
    d = state / "data" / "notes"
    plain = _put(d / "groceries", "milk eggs")
    empty = _put(d / "lock", "")
    binary = d / "blob"
    binary.write_bytes(b"\x00\x01\x02binary")
    assert not app_state_file("groceries", plain)
    assert app_state_file("lock", empty) and app_state_file("blob", binary)


def test_her_folder_differing_only_in_case_is_the_same_folder_on_windows(state, monkeypatch):
    import os
    _row(state, "calendar")
    f = _put(state / "data" / "Calendar" / "events.json", '{"birthday": "mum"}')
    doc = _put(state / "data" / "Calendar" / "family.md", "birthdays")
    lib = Library(None, state)
    walked = lib._files()
    _index(lib, [f, doc])
    monkeypatch.setattr(lib, "scan_file", lambda p: {"status": "unchanged", "reason": "", "held": 0})
    lib.scan()
    left = _left(lib)["files"]
    if os.name == "nt":                     # data\calendar is data\Calendar: the app's own folder, walked and swept alike
        assert f not in walked and str(f.resolve()) not in left
    else:
        assert f in walked and str(f.resolve()) in left
    assert doc in walked and str(doc.resolve()) in left              # her document stays either way
