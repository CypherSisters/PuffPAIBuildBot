"""D203 and D204 (the owner's test 11, "should this be indexing what we just downloaded?"): the Indexing tile says a
search by meaning pass is still reading only while the Core's own job really runs, with its counts once; and it says
what the searchable files are made of, with true counts by where each file is. The words on the page are checked in
tests/js/logic.test.js and tests/js/v3_add_documents.test.js."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing

import pytest

from puffpai_core.zone1 import meaning
from puffpai_core.zone1.folders import Library, index_view

MODEL = "qwen3-embedding:0.6b"


class _Runtime:
    def models(self):
        return [{"name": MODEL}, {"name": "qwen3.5:9b"}]


@pytest.fixture
def on(state, monkeypatch):
    """Search by meaning on, its model on this computer (a stand-in model server), and 3 pieces with 1 vector."""
    from puffpai_core.zone2 import embedder, models
    from puffpai_core.zone2 import settings as model_settings
    model_settings.save(state, address="http://127.0.0.1:9", model="qwen3.5:9b")
    embedder.save(state, on=True)
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: _Runtime())
    lib = Library(None, state)
    with closing(sqlite3.connect(lib.db_path)) as db, db:
        db.executemany("INSERT INTO chunks (path, n, text) VALUES (?, ?, ?)", [("a", 0, "x"), ("a", 1, "y"), ("b", 0, "z")])
        rowid = db.execute("SELECT rowid FROM chunks LIMIT 1").fetchone()[0]
        db.execute("INSERT INTO vectors (chunk, path, n, model, vec) VALUES (?, 'a', 0, ?, x'0000803f')", (rowid, MODEL))
    return lib


def _view(state):
    from puffpai_core.api.groups.knowledge import _meaning_view
    return _meaning_view(state)


def test_while_its_job_reads_the_line_leaves_the_counts_to_the_headline(state, on, monkeypatch):
    monkeypatch.setitem(meaning._jobs, str(on.db_path), {"again": False})
    v = _view(state)
    assert v["reading"] is True and (v["ready"], v["pieces"]) == (1, 3)
    assert v["line"] == f"Search by meaning: on, with {MODEL}." and v["button"] == "Turn off"
    assert " of " not in v["line"] and "pieces" not in v["line"]          # never the same counts twice


def test_with_nothing_reading_it_says_what_really_starts_the_rest(state, on):
    assert not meaning.reading(on.db_path)
    v = _view(state)
    assert v["reading"] is False
    assert v["line"] == (f"Search by meaning: on, with {MODEL}. 1 of 3 pieces are ready. "
                         "The rest are read the next time you search.")
    assert "background" not in v["line"]


def test_the_counts_have_thousands_commas(state, on):
    with closing(sqlite3.connect(on.db_path)) as db, db:
        db.executemany("INSERT INTO chunks (path, n, text) VALUES ('c', ?, 'w')", [(n,) for n in range(2504)])
    assert "1 of 2,507 pieces are ready." in _view(state)["line"]


def test_all_read_or_the_model_gone_is_never_reading(state, on, monkeypatch):
    from puffpai_core.zone2 import models
    monkeypatch.setitem(meaning._jobs, str(on.db_path), {"again": False})
    with closing(sqlite3.connect(on.db_path)) as db, db:
        db.execute("DELETE FROM chunks WHERE rowid NOT IN (SELECT chunk FROM vectors)")
    v = _view(state)
    assert v["reading"] is False and "A question finds passages" in v["line"]
    with closing(sqlite3.connect(on.db_path)) as db, db:
        db.execute("INSERT INTO chunks (path, n, text) VALUES ('d', 0, 'q')")
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: type("R", (), {"models": lambda self: []})())
    v = _view(state)
    assert v["reading"] is False and "is not on this computer" in v["line"]


def test_the_real_job_is_reading_while_it_runs_and_not_after(state, on, monkeypatch):
    go = threading.Event()

    class Slow:
        def info(self):
            return {"model": MODEL}

        def embed(self, texts):
            go.wait(10)
            return [[1.0, 0.0] for _ in texts]
    monkeypatch.setattr(meaning, "provider", lambda state: Slow())
    meaning.soon(state, on.db_path)
    try:
        assert meaning.reading(on.db_path) and _view(state)["reading"] is True
    finally:
        go.set()
    assert meaning.wait(on.db_path, 10)
    v = _view(state)
    assert meaning.reading(on.db_path) is False and v["reading"] is False and v["ready"] == v["pieces"] == 3


def test_a_job_that_stops_at_a_failing_batch_is_not_reading(state, on, monkeypatch):
    class Gone:
        def info(self):
            return {"model": MODEL}

        def embed(self, texts):
            raise OSError("the model server is not running")
    monkeypatch.setattr(meaning, "provider", lambda state: Gone())
    meaning.soon(state, on.db_path)
    assert meaning.wait(on.db_path, 10)
    v = _view(state)
    assert v["reading"] is False and v["ready"] < v["pieces"] and "the next time you search" in v["line"]


# -- D204: what the searchable files are made of -------------------------------------------------------------------
def _settings(state, **kw):
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "folders.json").write_text(json.dumps(kw), encoding="utf-8")


def _indexed(lib, paths, status="indexed"):
    with closing(sqlite3.connect(lib.db_path)) as db, db:
        db.executemany("INSERT INTO files (path, status) VALUES (?, ?)", [(str(p.resolve()), status) for p in paths])


def test_a_bot_that_never_indexed_is_made_of_nothing(tmp_path):
    view = index_view(tmp_path)
    assert view["made_of"] == {"yours": 0, "fetched": 0, "folders": 0, "data": 0, "other": 0, "app_settings": 0}
    assert list(tmp_path.iterdir()) == []


def test_each_searchable_file_counts_once_by_where_it_is(state, tmp_path):
    linked, mine = tmp_path / "Recipes", tmp_path / "mine"
    linked.mkdir()
    mine.mkdir()
    _settings(state, linked=[str(linked)], pinned=[str(mine / "will.docx")], added=[str(mine / "notes.md")])
    lib = Library(None, state)
    data = state / "data"
    books = [data / "knowledge" / "gutenberg" / f"b{n}.txt" for n in range(30)]
    _indexed(lib, books + [data / "desktop" / "layout.json", data / "My files" / "Made by BuildBot" / "plan.md",
                           data / "uploads" / "sent.pdf", mine / "will.docx", mine / "notes.md",
                           linked / "soup.md", linked / "deep" / "bread.md", tmp_path / "gone" / "old.md"])
    _indexed(lib, [data / "knowledge" / "gutenberg" / "bad.txt"], status="not_indexed")
    view = index_view(state)
    assert view["made_of"] == {"yours": 3, "fetched": 30, "folders": 2, "data": 2, "other": 1, "app_settings": 0}
    assert sum(v for k, v in view["made_of"].items() if k != "app_settings") == view["files"] == 38 and view["not_read"] == 1


def test_books_and_downloads_in_a_place_of_her_own_still_count_as_fetched(state, tmp_path):
    place = tmp_path / "E drive"
    place.mkdir()
    _settings(state, knowledge=str(place))
    lib = Library(None, state)
    _indexed(lib, [place / "knowledge" / "wikipedia" / "a.txt", state / "data" / "knowledge" / "wikipedia" / "old.txt"])
    assert index_view(state)["made_of"] == {"yours": 0, "fetched": 1, "folders": 0, "data": 1, "other": 0, "app_settings": 0}


def test_a_folder_named_like_another_is_not_inside_it(state, tmp_path):
    linked = tmp_path / "Recipes"
    linked.mkdir()
    _settings(state, linked=[str(linked)])
    lib = Library(None, state)
    _indexed(lib, [tmp_path / "Recipes2" / "x.md", linked / "y.md"])
    assert index_view(state)["made_of"]["folders"] == 1 and index_view(state)["made_of"]["other"] == 1


def test_the_route_says_both(core):
    client = core.app.test_client()
    r = client.get("/v1/knowledge/index", headers={"Authorization": f"Bearer {core.tokens.issue_device('laptop')}"})
    assert r.status_code == 200
    assert set(r.get_json()["made_of"]) == {"yours", "fetched", "folders", "data", "other", "app_settings"}
    assert r.get_json()["meaning"]["reading"] is False
    from conftest import REPO
    spec = (REPO / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
    assert '"made_of": {"yours": n, "fetched": n, "folders": n, "data": n, "other": n, "app_settings": n}' in spec and '"reading": bool' in spec


def test_reading_is_only_this_bots_job(state, tmp_path, monkeypatch):
    monkeypatch.setitem(meaning._jobs, str(tmp_path / "other" / "index" / "knowledge.db"), {"again": False})
    assert meaning.reading(state / "index" / "knowledge.db") is False


def test_with_the_model_server_down_the_rest_wait_for_it(state, on, monkeypatch):
    """Verifier's reproduction: the next search's job stops at its first batch when the model server is down, so the
    line says what really reads the rest."""
    from puffpai_core.zone2 import models

    def down(state_dir=None):
        raise OSError("the model server is not running")
    monkeypatch.setattr(models, "runtime", down)
    monkeypatch.setitem(meaning._jobs, str(on.db_path), {"again": False})      # even a job that is still listed
    v = _view(state)
    assert v["installed"] is None and v["reading"] is False
    assert v["line"] == (f"Search by meaning: on, with {MODEL}. 1 of 3 pieces are ready. "
                         "The rest are read after the model server is running again, the next time you search.")
    assert "The rest are read the next time you search" not in v["line"]        # only after it runs again
