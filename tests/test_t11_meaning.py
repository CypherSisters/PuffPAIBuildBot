"""Lane t11-meaning (D187): search by meaning. A question finds a passage that shares none of its words; the word
results stay as they were, blended by reciprocal rank; absent, slow or failing, search answers by words; vectors are
made only from the plain index's own text (never a private find); they go when a file's pieces go, and are made again
for another model. The embedder is a fake that maps words to a few topics, so no model is needed."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing

import pytest

from puffpai_core.zone1 import meaning
from puffpai_core.zone1.folders import Library
from z1kit import make

TOPICS = {
    "sky": {"sky", "night", "dark", "darkness", "star", "stars", "universe", "light", "cosmos", "cosmic", "glow", "olbers"},
    "food": {"bread", "flour", "yeast", "dough", "bake", "loaf", "hungry", "eat", "rise"},
    "money": {"tax", "refund", "salary", "bank", "account", "pay", "paid"},
    "plants": {"tomato", "garden", "seed", "seeds", "water", "watering", "leaf", "leaves", "wilt", "wilting"},
}


class Topics:
    """A stand-in embedder: one number per topic, how many of the text's words belong to it."""

    def __init__(self, model="fake-embed:1", fail=False, slow=0.0):
        self.model, self.fail, self.slow = model, fail, slow
        self.seen: list[str] = []
        self.queries: list[str] = []

    def is_available(self):
        return True

    def info(self):
        return {"model": self.model, "dims": len(TOPICS) + 1}

    def _vec(self, text):
        words = ["".join(c for c in w if c.isalnum()) for w in text.lower().split()]
        return [float(sum(w in topic for w in words)) for topic in TOPICS.values()] + [0.01]

    def embed(self, texts):
        if self.fail:
            raise OSError("the model server is not running")
        self.seen += list(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        self.queries.append(text)
        if self.slow:
            time.sleep(self.slow)
        if self.fail:
            raise OSError("the model server is not running")
        return self._vec(text)


NOTES = {
    "olbers.md": "Olbers' paradox. If the universe were endless and full of stars, every line of sight would end on a "
                 "star, and the whole sky would shine. Darkness tells us the cosmos is young and light is slow.",
    "bread.md": "Sourdough. Mix flour, water and a spoon of yeast, let the dough rise overnight, then bake the loaf.",
    "garden.md": "Garden notes. Tomato seedlings wilting in the heat: water at dawn, shade the leaves at noon.",
}


@pytest.fixture
def lib(state, monkeypatch):
    a, *_ = make(state)
    lib = Library(a)
    lib.data_folder.mkdir(parents=True, exist_ok=True)
    for name, text in NOTES.items():
        (lib.data_folder / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(meaning, "provider", lambda state: None)        # off while indexing: no thread
    assert lib.scan()["indexed"] == 3
    return lib


def _on(monkeypatch, emb):
    monkeypatch.setattr(meaning, "provider", lambda state: emb)
    return emb


def _names(hits):
    return [h["path"].replace("\\", "/").rsplit("/", 1)[-1] for h in hits]


def _vectors(lib):
    with closing(sqlite3.connect(lib.db_path)) as db:
        return db.execute("SELECT path, n, model FROM vectors ORDER BY path, n").fetchall()


# -- off: words exactly as before ---------------------------------------------------------------------------------
def test_off_search_is_by_words_exactly_as_before(lib):
    assert lib.search("why is the sky dark at night") == [h for h in lib.search("why is the sky dark at night")]
    hits = lib.search("tomato water")
    assert _names(hits)[0] == "garden.md" and all(set(h) == {"path", "chunk", "snippet"} for h in hits)
    assert lib.search("how do plants survive a hot afternoon") == []    # shares no word: words find nothing
    assert _vectors(lib) == []                                           # off: nothing is embedded


# -- on: a question finds what it means ---------------------------------------------------------------------------
def test_a_question_with_no_shared_words_finds_the_passage(lib, monkeypatch):
    emb = _on(monkeypatch, Topics())
    assert meaning.run(lib.state, lib.db_path) == 3
    hits = lib.search("how come it is black up there after sunset when stars are out")
    assert _names(hits)[0] == "olbers.md"
    hits = lib.search("what helps a hungry family at breakfast")
    assert _names(hits)[0] == "bread.md" and hits[0]["by"] == "meaning"
    assert set(hits[0]) == {"path", "chunk", "snippet", "by"} and hits[0]["snippet"].startswith("Sourdough.")
    assert emb.queries[-1] == "what helps a hungry family at breakfast"
    assert lib.search("a question about nothing here at all") == []      # nothing close: nothing found


@pytest.mark.parametrize("private", ["4111 1111 1111 1111", "password: Tr0ub4dor&3", "ssn 078-05-1120",
                                     "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"])
def test_a_question_holding_a_private_value_never_reaches_the_embedder(lib, monkeypatch, private):
    emb = _on(monkeypatch, Topics())
    assert meaning.run(lib.state, lib.db_path) == 3
    plain = lib.search("tomato water")                                   # what words alone find
    emb.queries.clear()
    hits = lib.search(f"tomato water {private}")
    assert emb.queries == []                                             # not sent, not even once
    assert _names(hits)[0] == "garden.md" and all("by" not in h for h in hits)   # the word results
    lib.search("why is the sky dark at night")
    assert emb.queries == ["why is the sky dark at night"]               # a clean question still goes
    assert plain


def test_blend_puts_a_piece_both_found_first_and_keeps_word_hits(lib, monkeypatch):
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    hits = lib.search("water the bread dough")       # words: bread.md and garden.md both say water; meaning: bread
    assert _names(hits)[0] == "bread.md" and "by" not in hits[0] and "[" in hits[0]["snippet"]   # her words marked
    assert "garden.md" in _names(hits)
    words = [{"path": "a", "chunk": 0, "snippet": "A", "rowid": 1, "share": 1.0},
             {"path": "b", "chunk": 0, "snippet": "B", "rowid": 2, "share": 0.5},
             {"path": "d", "chunk": 0, "snippet": "D", "rowid": 4, "share": 1.0}]          # no vector yet
    near = ([{"path": "c", "chunk": 0, "snippet": "C", "score": 0.9, "rowid": 3},
             {"path": "b", "chunk": 0, "snippet": "b", "score": 0.8, "rowid": 2}], {1: 0.2, 2: 0.8})
    got = meaning.blend(words, near, 10)
    # b: 0.8 + 0.125; c: 0.9; d: 0.35 + 0.25; a: 0.2 + 0.25 (a word hit far in meaning is kept, last)
    assert [h["path"] for h in got] == ["b", "c", "d", "a"] and got[0]["snippet"] == "B" and got[1]["by"] == "meaning"
    assert all("rowid" not in h and "score" not in h and "share" not in h for h in got)
    assert [h["path"] for h in meaning.blend(words, near, 1)] == ["b"] and meaning.blend([], ([], {}), 5) == []


def test_one_everyday_word_in_common_does_not_beat_meaning_but_a_name_still_wins(lib, monkeypatch):
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    monkeypatch.setattr(meaning, "provider", lambda state: None)
    assert _names(lib.search("cosmic glow before dawn")) == ["garden.md"]   # by words: "dawn", by chance
    _on(monkeypatch, Topics())
    assert _names(lib.search("cosmic glow before dawn"))[:2] == ["olbers.md", "garden.md"]
    assert _names(lib.search("Sourdough"))[0] == "bread.md"              # her one word, no topic: words still find it


# -- never in the way -----------------------------------------------------------------------------------------------
def test_absent_failing_or_slow_embedder_gives_the_word_results(lib, monkeypatch):
    words = lib.search("tomato water")
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    _on(monkeypatch, Topics(fail=True))
    assert lib.search("tomato water") == words and lib.search("hungry at breakfast") == []
    monkeypatch.setattr(meaning, "QUERY_S", 0.2)
    _on(monkeypatch, Topics(slow=2.0))
    start = time.monotonic()
    assert lib.search("tomato water") == words
    assert time.monotonic() - start < 1.5                                # the question's budget, not the model's
    def broken(state):
        raise ValueError("a broken setting")
    monkeypatch.setattr(meaning, "provider", broken)
    assert lib.search("tomato water") == words
    _on(monkeypatch, Topics(fail=True))
    assert meaning.run(lib.state, lib.db_path) == 0                      # making vectors fails quietly too


def test_indexing_never_waits_for_vectors(state, monkeypatch):
    a, *_ = make(state)
    lib = Library(a)
    lib.data_folder.mkdir(parents=True, exist_ok=True)
    (lib.data_folder / "bread.md").write_text(NOTES["bread.md"], encoding="utf-8")
    gate = threading.Event()

    class Held(Topics):
        def embed(self, texts):
            gate.wait(10)
            return super().embed(texts)
    _on(monkeypatch, Held())
    start = time.monotonic()
    assert lib.scan()["indexed"] == 1 and time.monotonic() - start < 5   # the scan ends while the embedder waits
    assert _vectors(lib) == []
    gate.set()
    assert meaning.wait(lib.db_path, 10)
    assert [r[2] for r in _vectors(lib)] == ["fake-embed:1"]


def test_pieces_indexed_before_it_was_on_get_vectors_at_the_next_search(lib, monkeypatch):
    _on(monkeypatch, Topics())
    lib.search("tomato")                                                 # starts the backfill, answers at once
    assert meaning.wait(lib.db_path, 10) and len(_vectors(lib)) == 3
    assert _names(lib.search("what helps a hungry family at breakfast"))[0] == "bread.md"


# -- only the plain index's own text ----------------------------------------------------------------------------------
def test_vectors_are_made_only_from_the_plain_index_never_a_private_find(state, monkeypatch):
    a, *_ = make(state)
    lib = Library(a)
    lib.data_folder.mkdir(parents=True, exist_ok=True)
    (lib.data_folder / "tax.txt").write_text("Tax notes. SSN 219-09-9999. Account number 12345678901. Refund pending.",
                                             encoding="utf-8")
    (lib.data_folder / "bread.md").write_text(NOTES["bread.md"], encoding="utf-8")
    emb = _on(monkeypatch, Topics())
    report = lib.scan()
    assert report["indexed"] == 2 and report["held"] >= 2
    assert meaning.wait(lib.db_path, 10)
    with closing(sqlite3.connect(lib.db_path)) as db:
        chunks = {r[0] for r in db.execute("SELECT text FROM chunks")}
    assert emb.seen and set(emb.seen) <= chunks                         # every text embedded is a piece of the index
    assert not any("219-09-9999" in t or "12345678901" in t for t in emb.seen)
    assert b"219-09-9999" not in lib.db_path.read_bytes()
    hits = lib.search("what do I owe the bank")
    assert _names(hits) == ["tax.txt"] and "219-09-9999" not in hits[0]["snippet"]


def test_a_file_not_indexed_has_no_vectors(lib, monkeypatch):
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    (lib.data_folder / "garden.md").write_bytes(b"\x00\x01\x02 binary now" * 50)
    lib.scan()
    assert meaning.wait(lib.db_path, 10)
    assert "garden.md" not in _names([{"path": r[0]} for r in _vectors(lib)])


# -- kept in step -------------------------------------------------------------------------------------------------------
def test_removing_or_reindexing_a_file_takes_its_vectors(lib, monkeypatch, tmp_path):
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    assert len(_vectors(lib)) == 3
    lib.forget(lib.data_folder / "olbers.md")
    assert "olbers.md" not in _names([{"path": r[0]} for r in _vectors(lib)])
    assert "olbers.md" not in _names(lib.search("how come it is black up there after sunset when stars are out"))
    garden = lib.data_folder / "garden.md"
    garden.write_text("Garden notes, rewritten. Now about bank account pay and tax.", encoding="utf-8")
    monkeypatch.setattr(meaning, "provider", lambda state: None)        # re-indexed while off: its vector goes
    lib.scan()
    assert "garden.md" not in _names([{"path": r[0]} for r in _vectors(lib)])
    _on(monkeypatch, Topics())
    meaning.run(lib.state, lib.db_path)
    with closing(sqlite3.connect(lib.db_path)) as db:
        new = db.execute("SELECT chunk FROM vectors WHERE path = ?", (str(garden.resolve()),)).fetchall()
    assert len(new) == 1                                                 # a new vector, of the new text
    assert _names(lib.search("my salary"))[0] == "garden.md"            # the new text, not the old
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "more.md").write_text("Stars at night over the dark sky.", encoding="utf-8")
    lib.link(linked)
    lib.scan()
    meaning.run(lib.state, lib.db_path)
    assert any("more.md" in r[0] for r in _vectors(lib))
    lib.unlink(linked)
    assert not any("more.md" in r[0] for r in _vectors(lib))


def test_a_piece_indexed_again_while_it_was_embedded_keeps_no_old_vector(lib, monkeypatch):
    bread = lib.data_folder / "bread.md"

    class Racing(Topics):
        def embed(self, texts):
            out = super().embed(texts)
            if not getattr(self, "done", False):
                self.done = True
                bread.write_text("Now this is about the tax refund and the bank.", encoding="utf-8")
                monkeypatch.setattr(meaning, "soon", lambda *a: None)
                lib.scan_file(bread)
            return out
    _on(monkeypatch, Racing())
    meaning.run(lib.state, lib.db_path)
    with closing(sqlite3.connect(lib.db_path)) as db:
        rows = db.execute("SELECT c.text FROM vectors v JOIN chunks c ON c.rowid = v.chunk WHERE v.path = ?",
                          (str(bread.resolve()),)).fetchall()
    assert rows and all("tax refund" in r[0] for r in rows)
    assert _names(lib.search("my salary"))[0] == "bread.md"


def test_another_model_replaces_the_old_vectors(lib, monkeypatch):
    _on(monkeypatch, Topics("fake-embed:1"))
    meaning.run(lib.state, lib.db_path)
    assert {r[2] for r in _vectors(lib)} == {"fake-embed:1"}
    second = _on(monkeypatch, Topics("fake-embed:2"))
    second.queries.clear()
    assert lib.search("what helps a hungry family at breakfast") == []   # the old model's vectors are never used
    assert meaning.wait(lib.db_path, 10)                                 # that search started the new ones
    assert {r[2] for r in _vectors(lib)} == {"fake-embed:2"} and len(_vectors(lib)) == 3
    assert _names(lib.search("what helps a hungry family at breakfast"))[0] == "bread.md"


def test_an_index_made_before_stemming_drops_its_vectors(state):
    db_path = state / "index" / "knowledge.db"
    db_path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE VIRTUAL TABLE chunks USING fts5(path UNINDEXED, n UNINDEXED, text)")
        db.execute("INSERT INTO chunks (path, n, text) VALUES ('/a/b.md', 0, 'The doctor said running helps')")
        meaning.make(db)
        db.execute("INSERT INTO vectors VALUES (1, '/a/b.md', 0, 'x', x'00')")
    Library(None, state)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 0


# -- the Core's embedder and the Knowledge page's switch ------------------------------------------------------------
def test_the_embedder_is_off_until_turned_on_and_only_on_this_computer(state, monkeypatch):
    from puffpai_core.zone2 import embedder
    from puffpai_core.zone2 import settings as model_settings
    model_settings.save(state, address="http://127.0.0.1:9", model="qwen3.5:9b")
    assert embedder.for_state(state) is None and embedder.view(state)["on"] is False
    embedder.save(state, on=True)
    got = embedder.for_state(state)
    assert got.model == embedder.DEFAULT_MODEL and got.address == "http://127.0.0.1:9"
    embedder.save(state, model="nomic-embed-text:cloud")
    assert embedder.for_state(state) is None and embedder.problem(state)
    embedder.save(state, model="nomic-embed-text")
    monkeypatch.setenv("PUFFPAI_ONLY_MODEL", "qwen3.5:9b")
    assert embedder.for_state(state) is None and "only" in embedder.problem(state)
    monkeypatch.delenv("PUFFPAI_ONLY_MODEL")
    model_settings.save(state, address="http://192.168.1.20:11434", lan_hosts=["192.168.1.20"])
    assert embedder.for_state(state) is None and "on this computer" in embedder.problem(state)


class FakeOllama:
    def __init__(self, names=("qwen3.5:9b",)):
        self.names, self.pulled, self.release = list(names), [], threading.Event()
        self.release.set()

    def models(self):
        return [{"name": n, "size_bytes": 1, "context": None, "params": "1B"} for n in self.names]

    def pull(self, model, on_progress=None):
        self.release.wait(30)
        self.pulled.append(model)
        self.names.append(model)
        return True

    def state(self, model):
        return {"model": model, "state": "ready", "reason": ""}

    def show(self, model):
        return {"details": {"format": "gguf"}}

    def cancel(self, model):
        return False


@pytest.fixture
def api(core):
    client = core.app.test_client()
    device = {"Authorization": "Bearer " + core.tokens.issue_device("laptop")}
    owner = {"Authorization": "Bearer " + core.tokens.issue_owner_key()}
    return client, device, owner


def _wait(cond, s=10):
    end = time.monotonic() + s
    while time.monotonic() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_turning_it_on_asks_her_yes_before_any_download(api, state, core, monkeypatch):
    from puffpai_core.zone2 import embedder, models, roles
    from puffpai_core.zone2 import settings as model_settings
    fake = FakeOllama()
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: fake)
    model_settings.save(state, address="http://127.0.0.1:9", model="qwen3.5:9b")
    client, device, owner = api
    assert client.post("/v1/knowledge/meaning", json={"on": True}, headers=owner).status_code == 403
    v = client.get("/v1/knowledge/index", headers=device).json["meaning"]
    assert v["on"] is False and v["line"] == "Search by meaning: off. Search finds the words you type."
    assert v["button"] == "Turn on (downloads qwen3-embedding:0.6b, 0.6 GB)"
    assert client.post("/v1/knowledge/meaning", json={"on": "yes"}, headers=device).status_code == 400
    fake.release.clear()
    r = client.post("/v1/knowledge/meaning", json={"on": True}, headers=device)
    assert r.status_code == 202, r.json
    text = " ".join(r.json["lines"])
    assert r.json["title"] == "Download qwen3-embedding:0.6b?" and "about 0.6 GB" in text and "around the Bridge" in text
    assert "search by meaning in your knowledge" in text
    rec = core.consent.get(r.json["consent_id"])
    assert rec["scope"] == {"kind": "model_pull", "target": "model:qwen3-embedding:0.6b"}
    time.sleep(0.3)
    assert fake.pulled == [] and embedder.saved(state).get("on") is not True     # nothing before her Yes
    core.consent.answer(r.json["consent_id"], "yes", "tap", by="owner", card_sha=rec["card_sha"])
    fake.release.set()
    assert _wait(lambda: embedder.saved(state).get("on") is True)
    assert fake.pulled == ["qwen3-embedding:0.6b"]
    assert _wait(lambda: (roles.pulls(state).get("qwen3-embedding:0.6b") or {}).get("state") == "done")
    assert "Search by meaning is on" in roles.pulls(state)["qwen3-embedding:0.6b"]["line"]
    v = client.get("/v1/knowledge/index", headers=device).json["meaning"]
    assert v["on"] is True and v["button"] == "Turn off"
    off = client.post("/v1/knowledge/meaning", json={"on": False}, headers=device)
    assert off.status_code == 200 and off.json["meaning"]["on"] is False and embedder.for_state(state) is None
    again = client.post("/v1/knowledge/meaning", json={"on": True}, headers=device)   # here now: no card, no download
    assert again.status_code == 200 and again.json["meaning"]["on"] is True and fake.pulled == ["qwen3-embedding:0.6b"]


def test_a_no_downloads_nothing_and_one_model_only_refuses(api, state, core, monkeypatch):
    from puffpai_core.zone2 import embedder, models, roles
    from puffpai_core.zone2 import settings as model_settings
    fake = FakeOllama()
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: fake)
    model_settings.save(state, address="http://127.0.0.1:9", model="qwen3.5:9b")
    client, device, _ = api
    r = client.post("/v1/knowledge/meaning", json={"on": True}, headers=device)
    core.consent.answer(r.json["consent_id"], "no", by="owner")
    assert _wait(lambda: (roles.pulls(state).get("qwen3-embedding:0.6b") or {}).get("state") == "declined")
    assert fake.pulled == [] and embedder.saved(state).get("on") is not True
    monkeypatch.setenv("PUFFPAI_ONLY_MODEL", "qwen3.5:9b")
    r = client.post("/v1/knowledge/meaning", json={"on": True}, headers=device)
    assert r.status_code == 409 and "only" in r.json["error"] and fake.pulled == []
