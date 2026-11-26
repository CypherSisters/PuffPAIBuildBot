"""Lane T11: the Library's search answers plain-language questions. Small words skipped, any word may match, the
best chunk first, porter stemming, the owner's text never read as search syntax, and an older index copied over."""

import sqlite3
from contextlib import closing

import pytest

from puffpai_core.zone1.folders import Library
from z1kit import make


@pytest.fixture
def lib(state):
    a, *_ = make(state)
    lib = Library(a)
    lib.data_folder.mkdir(parents=True, exist_ok=True)
    notes = {
        "knee.md": "Visit notes. The doctor looked at my knee and said to rest it for two weeks.",
        "garden.md": "Garden notes. The knee pads are in the shed next to the trowel and the seed trays.",
        "running.md": "Training log. A run of five kilometres on Sunday along the river path, slowly.",
    }
    for name, text in notes.items():
        (lib.data_folder / name).write_text(text, encoding="utf-8")
    assert lib.scan()["indexed"] == 3
    return lib


def _names(hits):
    return [h["path"].replace("\\", "/").rsplit("/", 1)[-1] for h in hits]


def test_a_plain_language_question_finds_the_right_chunk_first(lib):
    hits = lib.search("what did my doctor say about my knee")
    assert hits and _names(hits)[0] == "knee.md"
    assert "garden.md" in _names(hits)                             # any word may match: knee alone still counts


def test_the_chunk_matching_more_words_ranks_first(lib):
    assert _names(lib.search("knee doctor"))[:2] == ["knee.md", "garden.md"]
    assert _names(lib.search("knee shed trowel"))[0] == "garden.md"


def test_a_stemmed_word_matches(lib):
    assert _names(lib.search("running")) == ["running.md"]             # "run" in the text
    assert _names(lib.search("kilometre")) == ["running.md"] and _names(lib.search("week")) == ["knee.md"]
    assert _names(lib.search("resting")) == ["knee.md"]                 # "rest" in the text
    assert _names(lib.search("trays")) == _names(lib.search("tray")) == ["garden.md"]


def test_a_query_of_only_small_words_still_searches_them(lib):
    assert _names(lib.search("the")) and set(_names(lib.search("The THE the"))) <= {"knee.md", "garden.md", "running.md"}
    assert lib.search("why were") == []                             # nothing has those words, and nothing breaks


@pytest.mark.parametrize("query", ['"knee', 'knee AND NOT doctor', 'NEAR(knee doctor, 2)', 'kne*', '(knee) OR (',
                                   'text: knee', 'path:knee', '^knee', 'knee + - "" \'', 'col:"x" AND *'])
def test_search_syntax_in_her_words_is_just_words(lib, query):
    hits = lib.search(query)                                       # never raises
    assert all(h["path"] for h in hits)
    assert lib.search("NEAR AND OR NOT") == []                     # operators are plain words here, found nowhere


def test_an_index_made_before_stemming_is_copied_over_at_open(state):
    db_path = state / "index" / "knowledge.db"
    db_path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE VIRTUAL TABLE chunks USING fts5(path UNINDEXED, n UNINDEXED, text)")
        db.execute("INSERT INTO chunks (path, n, text) VALUES ('/a/b.md', 0, 'The doctor said running helps')")
    lib = Library(None, state)
    with closing(sqlite3.connect(db_path)) as db:
        sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'chunks'").fetchone()[0]
        assert "porter" in sql and not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'chunks_porter'").fetchone()
        assert db.execute("SELECT COUNT(*) FROM chunks_docsize").fetchone()[0] == 1
    assert [h["path"] for h in lib.search("doctors run")] == ["/a/b.md"]
    Library(None, state)                                           # a second open leaves it as it is
    assert [h["path"] for h in lib.search("doctor")] == ["/a/b.md"]


def test_a_fresh_index_is_made_with_stemming(state):
    Library(None, state)
    with closing(sqlite3.connect(state / "index" / "knowledge.db")) as db:
        assert "porter" in db.execute("SELECT sql FROM sqlite_master WHERE name = 'chunks'").fetchone()[0]
