"""Search by meaning (D187): one vector per piece of the knowledge index, kept beside it in ``knowledge.db``.

    meaning.soon(state, db_path)                     -> vectors for new pieces, in the background
    meaning.run(state, db_path)                      -> the same, now (the background job's body)
    meaning.reading(db_path)                         -> is that job running now (D203)
    meaning.nearest(state, db_path, embedder, query) -> the pieces closest in meaning, [] when it can't say
    meaning.blend(words, near, limit)                -> one list: closeness in meaning plus her words

**What it holds.** Table ``vectors`` (chunk = the piece's rowid in ``chunks``, path, n, model, vec = float32
bytes, unit length). Only pieces already in the plain FTS index get a vector, and only from that index's own
text: the gated text, where every private find is a handle and the value stays in the vault. Nothing is read
from a file, the vault or the sealed inbox here. So this table is exactly as sensitive as the index beside it.

**Kept in step.** Every place that takes a file's pieces out of the index takes its vectors too
(``zone1.folders``); a piece indexed again gets a new vector; vectors of another model are dropped and made
again. A vector is stored only if its piece's text is still what was embedded.

**Never in the way.** Indexing and search never wait for it. Off, absent, slow (``QUERY_S``) or failing: search
answers by words exactly as before.
"""

from __future__ import annotations

import heapq
import logging
import math
import sqlite3
from operator import mul
import threading
from array import array
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

TABLE = ("CREATE TABLE IF NOT EXISTS vectors (chunk INTEGER PRIMARY KEY, path TEXT NOT NULL, n INTEGER NOT NULL,"
         " model TEXT NOT NULL, vec BLOB NOT NULL)")
INDEX = "CREATE INDEX IF NOT EXISTS vectors_path ON vectors(path)"
#: Pieces per call to the embedder.
BATCH = 16
#: How much a piece having all of the question's words adds to its closeness in meaning (cosine). Enough that a
#: name or a number she typed still comes first; small enough that one shared everyday word does not beat meaning.
WORD_WEIGHT = 0.25
#: Each side gives this many candidates to the blend.
POOL = 20
#: A meaning hit below this closeness (cosine) is not a hit: a question about nothing here finds nothing. Set by
#: qwen3-embedding:0.6b at 256 numbers on real text (11-12): answers 0.56 to 0.77, a question about nothing here
#: at most 0.27. Another model may want another value.
MIN_SCORE = 0.35
#: How long a question may take to embed before search answers by words.
QUERY_S = 3.0
SNIPPET = 240


def _default(state: Path) -> Any:
    from ..zone2.embedder import for_state
    return for_state(state)


#: The ``zone2.embedder`` for a bot folder, or None while search by meaning is off. Tests put a fake here.
provider: Callable[[Path], Any] = _default


def embedder(state: Path | str) -> Any:
    try:
        return provider(Path(state))
    except Exception:  # noqa: BLE001 - a broken setting is search by words
        logger.warning("search by meaning is off: its settings could not be read")
        return None


def make(db: sqlite3.Connection) -> None:
    db.execute(TABLE)
    db.execute(INDEX)


def _model(emb: Any) -> str:
    return str((emb.info() or {}).get("model") or "")


def _pack(vec: Any) -> Optional[bytes]:
    try:
        v = array("f", [float(x) for x in vec])
    except (TypeError, ValueError):
        return None
    size = math.sqrt(sum(x * x for x in v))
    if not v or not size or math.isnan(size) or math.isinf(size):
        return None
    return array("f", [x / size for x in v]).tobytes()


# -- the background job ----------------------------------------------------------------------------------------
_lock = threading.Lock()
_jobs: dict[str, dict] = {}            # db path -> {"thread", "again"}
_complete: dict[str, str] = {}         # db path -> the model every piece has a vector of, at the last look


def soon(state: Path | str, db_path: Path | str) -> None:
    """Vectors for pieces that have none, in a background thread. Returns at once; a job already running looks
    again when it ends."""
    key = str(db_path)
    with _lock:
        _complete.pop(key, None)
        job = _jobs.get(key)
        if job is not None:
            job["again"] = True
            return
    if embedder(state) is None:
        return
    with _lock:
        if key in _jobs:
            _jobs[key]["again"] = True
            return
        job = _jobs[key] = {"again": False}

    def work() -> None:
        try:
            while True:
                with _lock:
                    job["again"] = False
                run(state, db_path)
                with _lock:
                    if not job["again"]:
                        _jobs.pop(key, None)
                        return
        except Exception:  # noqa: BLE001 - the next indexed file or search tries again
            logger.exception("search by meaning could not add vectors")
            with _lock:
                _jobs.pop(key, None)
    job["thread"] = threading.Thread(target=work, name="meaning-vectors", daemon=True)
    job["thread"].start()


def wait(db_path: Path | str, timeout: float = 30.0) -> bool:
    """True when no background job runs for *db_path* (it ended within *timeout*)."""
    with _lock:
        job = _jobs.get(str(db_path))
    t = (job or {}).get("thread")
    if t is not None:
        t.join(timeout)
    with _lock:
        return str(db_path) not in _jobs


def run(state: Path | str, db_path: Path | str) -> int:
    """Vectors for every piece of the index that has none for the current model, a batch at a time. Returns how
    many were stored. Stops at the first batch the embedder can't do (the next indexed file or search tries
    again)."""
    emb = embedder(state)
    if emb is None or not Path(db_path).is_file():
        return 0
    model = _model(emb)
    stored = 0
    with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
        make(db)
        db.execute("DELETE FROM vectors WHERE model != ?", (model,))                 # a model change: made again
        db.execute("DELETE FROM vectors WHERE chunk NOT IN (SELECT rowid FROM chunks)")   # a piece gone: its vector too
    while True:
        with closing(sqlite3.connect(db_path, timeout=10)) as db:
            todo = db.execute("SELECT c.rowid, c.path, c.n, c.text FROM chunks c LEFT JOIN vectors v ON v.chunk = c.rowid"
                              " WHERE v.chunk IS NULL LIMIT ?", (BATCH,)).fetchall()
        if not todo:
            with _lock:
                _complete[str(db_path)] = model
            return stored
        try:
            vecs = emb.embed([r[3] for r in todo])
        except Exception as exc:  # noqa: BLE001 - absent or slow: search by words meanwhile
            logger.info("search by meaning: the embedder did not answer (%s)", type(exc).__name__)
            return stored
        if not isinstance(vecs, list) or len(vecs) != len(todo):
            return stored
        with closing(sqlite3.connect(db_path, timeout=10)) as db, db:
            for (rowid, p, n, text), vec in zip(todo, vecs):
                blob = _pack(vec)
                now = db.execute("SELECT path, n, text FROM chunks WHERE rowid = ?", (rowid,)).fetchone()
                if blob is None or now is None or tuple(now) != (p, n, text):
                    continue                             # indexed again meanwhile: the next look embeds the new text
                db.execute("INSERT OR REPLACE INTO vectors (chunk, path, n, model, vec) VALUES (?, ?, ?, ?, ?)",
                           (rowid, p, n, model, blob))
                stored += 1
        if stored == 0 and all(_pack(v) is None for v in vecs):
            return stored                                # the embedder gives nothing usable: stop, don't spin


def reading(db_path: Path | str) -> bool:
    """D203: a background job is making vectors for *db_path* now. There is no other reader: pieces left when it
    ends (it stops at a batch the embedder can't do) wait for the next indexed file, search, or turning it on."""
    with _lock:
        return str(db_path) in _jobs


def complete(db_path: Path | str, model: str) -> bool:
    with _lock:
        return _complete.get(str(db_path)) == model


# -- search ------------------------------------------------------------------------------------------------------
def _query_vector(emb: Any, query: str) -> Optional[array]:
    """The question's vector within ``QUERY_S``, or None."""
    got: dict = {}

    def ask() -> None:
        try:
            one = getattr(emb, "embed_query", None)
            got["vec"] = one(query) if callable(one) else emb.embed([query])[0]
        except Exception as exc:  # noqa: BLE001
            got["error"] = type(exc).__name__
    t = threading.Thread(target=ask, name="meaning-query", daemon=True)
    t.start()
    t.join(QUERY_S)
    if "vec" not in got:
        logger.info("search by meaning: the question was not embedded in time (%s); words only", got.get("error", "slow"))
        return None
    blob = _pack(got["vec"])
    return array("f", blob) if blob else None


def _snippet(text: str) -> str:
    words = " ".join(str(text).split())
    if len(words) <= SNIPPET:
        return words
    cut = words[:SNIPPET].rsplit(" ", 1)[0]
    return cut + "..."


def _private(query: str) -> bool:
    """D187: the question holds a value the floor hides (a key, a password, ID, card or bank numbers and the rest), or
    the floor check could not run. Then it is never sent to the embedder, and search answers by words only. The floor
    and default detectors only (``classify_with``, no labels provider): about 0.1 to 0.3 ms for a question."""
    from .classify import FloorError, classify_with
    try:
        return any(h.by == "core:floor" for h in classify_with(query, "chat", None, None).hits)
    except (FloorError, ValueError):
        return True


def nearest(state: Path | str, db_path: Path | str, emb: Any, query: str, k: int = POOL,
            also: Any = ()) -> Optional[tuple[list[dict], dict[int, float]]]:
    """The *k* pieces closest in meaning to *query*, closest first (``[{path, chunk, snippet, score}]``, at least
    ``MIN_SCORE``), and the closeness of the pieces in *also* (their rowids) that have a vector. None when the
    question can't be embedded in time or the vectors can't be read: search answers by words."""
    if emb is None or not str(query).strip() or _private(str(query)):
        return None
    try:
        model = _model(emb)
        q = _query_vector(emb, str(query))
        if q is None:
            return None
        dims, also = len(q), set(also)
        best: list[tuple[float, int]] = []
        seen: dict[int, float] = {}
        with closing(sqlite3.connect(db_path, timeout=5)) as db:
            for rowid, blob in db.execute("SELECT chunk, vec FROM vectors WHERE model = ?", (model,)):
                if len(blob) != dims * 4:
                    continue
                v = array("f")
                v.frombytes(blob)
                score = sum(map(mul, q, v))
                if rowid in also:
                    seen[rowid] = score
                if score >= MIN_SCORE:
                    if len(best) < k:
                        heapq.heappush(best, (score, rowid))
                    elif score > best[0][0]:
                        heapq.heapreplace(best, (score, rowid))
            out = []
            for score, rowid in sorted(best, reverse=True):
                row = db.execute("SELECT c.path, c.n, c.text FROM chunks c JOIN vectors v ON v.chunk = c.rowid"
                                 " WHERE c.rowid = ? AND v.path = c.path AND v.n = c.n", (rowid,)).fetchone()
                if row is not None:
                    out.append({"path": row[0], "chunk": row[1], "snippet": _snippet(row[2]), "score": score,
                                "rowid": rowid})
            return out, seen
    except (sqlite3.Error, OSError, ValueError, TypeError):
        logger.info("search by meaning could not read its vectors; words only")
        return None


def blend(words: list[dict], near: tuple[list[dict], dict[int, float]], limit: int) -> list[dict]:
    """Word hits and meaning hits in one list, by closeness in meaning plus ``WORD_WEIGHT`` times the share of the
    question's words a piece has. A word hit is never dropped for being far in meaning (a name or a number may
    be); a piece with no vector yet counts as ``MIN_SCORE`` close. A piece both found keeps its word snippet (her
    words marked); one only meaning found says ``by: meaning``. Same shape as word search.

    *words*: ``[{path, chunk, snippet, rowid, share}]`` best first; *near*: :func:`nearest`'s answer."""
    meant, seen = near
    ranked: dict[int, tuple[float, int, dict]] = {}
    for at, h in enumerate(words):
        score = seen.get(h["rowid"], MIN_SCORE) + WORD_WEIGHT * float(h.get("share") or 0.0)
        ranked[h["rowid"]] = (score, -at, {"path": h["path"], "chunk": h["chunk"], "snippet": h["snippet"]})
    for h in meant:
        if h["rowid"] not in ranked:
            ranked[h["rowid"]] = (h["score"], -len(words), {"path": h["path"], "chunk": h["chunk"],
                                                             "snippet": h["snippet"], "by": "meaning"})
    order = sorted(ranked.values(), key=lambda r: (r[0], r[1]), reverse=True)
    return [r[2] for r in order[:max(0, int(limit))]]


__all__ = ["blend", "complete", "embedder", "make", "nearest", "reading", "run", "soon", "wait"]
