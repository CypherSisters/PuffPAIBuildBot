"""The Core's own ``zone2.embedder`` (D187): Ollama's ``/api/embed`` on this computer, for search by meaning.

    embedder.for_state(state) -> OllamaEmbedder, or None while search by meaning is off
    embedder.view(state)      -> {on, model, size_gb, problem} for the Knowledge page

Off until she turns it on (``<state>\\settings\\meaning.json``: ``{"on": true, "model": "..."}``). Turning it on
downloads the embedding model only after its own Yes card, by the same path as any model (``zone2.roles.ask_pull``).
The model name is a setting; :data:`DEFAULT_MODEL` when none is set.

**This computer only.** It asks the Ollama the chat model uses, and only when that Ollama is on this computer
(``ModelSettings.where() == "local"``): never a home address, a hosted model or the Bridge. A model name that is
hosted (``roles.name_problem``) is never used. While the bot is set to one model only (D132), it is off. What it is
given is only text already in the plain knowledge index (``zone1.meaning``).
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Optional

from .. import jsonfile
from . import settings as model_settings
from .ollama import _opener, only_model

#: Small (639 MB), Apache 2.0, made for search, and it can give short vectors (checked on ollama.com 11-12).
DEFAULT_MODEL = "qwen3-embedding:0.6b"
#: Download sizes the card can say, in GB. Another name's size is said as it downloads.
SIZES_GB = {"qwen3-embedding:0.6b": 0.6}
FILE = "meaning.json"
#: Vector length asked for. Short vectors keep a search over 50,000 pieces under a second in plain Python.
DIMS = 256
#: A question's own budget: past this, search answers by words.
QUERY_S = 3.0
#: A batch of pieces in the background (the first one may wait for the model to load).
BATCH_S = 120.0
#: What a model wants in front of a question or a passage, by model family (from each model's own card).
QUERY_PREFIX = {"qwen3-embedding": "Instruct: Given a question, find the passages that answer it\nQuery: ",
                "nomic-embed-text": "search_query: ", "embeddinggemma": "task: search result | query: "}
DOC_PREFIX = {"nomic-embed-text": "search_document: ", "embeddinggemma": "title: none | text: "}
LABEL = "Search by meaning"


def path(state: Path | str) -> Path:
    return Path(state) / "settings" / FILE


def saved(state: Path | str) -> dict:
    got = jsonfile.read(path(state), {})
    return got if isinstance(got, dict) else {}


def save(state: Path | str, **fields: Any) -> None:
    jsonfile.write(path(state), {**saved(state), **fields})


def model_name(state: Path | str) -> str:
    got = saved(state).get("model")
    return got.strip() if isinstance(got, str) and got.strip() else DEFAULT_MODEL


def problem(state: Path | str) -> str:
    """Why search by meaning can't run here, in plain words; "" when it can."""
    from .roles import name_problem
    model = model_name(state)
    said = name_problem(model)
    if said:
        return said
    if only_model() and only_model() != model:
        return f"This bot is set to use {only_model()} only, so it does not search by meaning."
    if model_settings.load(Path(state)).where() != "local":
        return "Search by meaning needs the model server on this computer."
    return ""


def _family(model: str) -> str:
    return model.split(":", 1)[0].lower()


class OllamaEmbedder:
    """One embedding model on this computer's Ollama (the ``Embedder`` protocol, ``zone2.slots``)."""

    def __init__(self, address: str, model: str) -> None:
        self.address = address.rstrip("/")
        self.model = model

    def _post(self, texts: list[str], timeout: float) -> list[list[float]]:
        body = {"model": self.model, "input": texts, "dimensions": DIMS, "truncate": True}
        req = urllib.request.Request(self.address + "/api/embed", data=json.dumps(body).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        with _opener().open(req, timeout=timeout) as resp:
            got = json.loads(resp.read() or b"{}")
        out = got.get("embeddings") if isinstance(got, dict) else None
        if not isinstance(out, list) or len(out) != len(texts):
            raise ValueError("the model server gave no embeddings")
        return out

    def is_available(self) -> bool:
        try:
            with _opener().open(self.address + "/api/version", timeout=3.0):
                return True
        except (OSError, ValueError):
            return False

    def info(self) -> dict:
        return {"model": self.model, "dims": DIMS}

    def embed(self, texts: list[str]) -> list[list[float]]:
        pre = DOC_PREFIX.get(_family(self.model), "")
        return self._post([pre + t for t in texts], BATCH_S)

    def embed_query(self, text: str) -> list[float]:
        return self._post([QUERY_PREFIX.get(_family(self.model), "") + text], QUERY_S)[0]


def for_state(state: Path | str) -> Optional[OllamaEmbedder]:
    """The embedder while search by meaning is on and allowed here; None otherwise. Reads one small file and asks
    nothing over the network."""
    if saved(state).get("on") is not True or problem(state):
        return None
    return OllamaEmbedder(model_settings.load(Path(state)).address, model_name(state))


def view(state: Path | str) -> dict:
    model = model_name(state)
    return {"on": saved(state).get("on") is True, "model": model, "size_gb": SIZES_GB.get(model),
            "problem": problem(state)}


__all__ = ["DEFAULT_MODEL", "OllamaEmbedder", "for_state", "model_name", "problem", "save", "saved", "view"]
