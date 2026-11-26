"""This bot's own install id (D212): 128 random bits, made once, kept in ``<bot>/settings/install_id.json``.

It goes on every Docker thing BuildBot makes from now on (``com.puffpai.install``, D191), and every removal by label
needs it to match, so two bots whose folders share a name (two ``PUFFPAI_HOME``\\ s, two Windows users on one Docker
Desktop, ``My Bot`` and ``My_Bot``) never remove each other's boxes.

**Never from the name or the path.** The file also keeps a fingerprint of the folder it was made in (``corelock.bot_id``:
a hash of the full path). A bot folder copied or restored somewhere else reads a fingerprint that is not its own and
makes a NEW id, so the copy never owns the original's Docker things. A bot moved with ``puffpai`` export and import
(``bot_move``) never carries this file: the new bot makes its own.

**Kept like the Core's other small files in the bot folder:** written once to a temp file opened only for this user
(0o600 where that means something) and moved into place. A file that can't be read, or is not this shape, is made
again: nothing of value is lost, since only labels name it.

HONEST LIMIT: it is local and random, not a secret. A container someone made by hand with BuildBot's labels and this
id copied in can't be told apart from BuildBot's own.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

FILE = "install_id.json"
_ID = re.compile(r"^[0-9a-f]{32}$")
_cache: dict[str, str] = {}


def path(state: Path | str) -> Path:
    return Path(state) / "settings" / FILE


def get(state: Path | str) -> str:
    """This bot folder's install id, made on first use. Always 32 lowercase hex characters."""
    from .corelock import bot_id
    here = bot_id(state)
    hit = _cache.get(here)
    if hit:
        return hit
    p = path(state)
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = None
    if isinstance(got, dict) and isinstance(got.get("id"), str) and _ID.match(got["id"]) and got.get("for") == here:
        _cache[here] = got["id"]
        return got["id"]
    new = secrets.token_hex(16)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{FILE}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(fd, json.dumps({"id": new, "for": here}).encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, p)
    _cache[here] = new
    return new


def peek(state: Path | str) -> str:
    """The install id if this folder has one of its own already, else "" (never makes one: for a listing)."""
    from .corelock import bot_id
    try:
        got = json.loads(path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    ok = isinstance(got, dict) and isinstance(got.get("id"), str) and _ID.match(got["id"]) and got.get("for") == bot_id(state)
    return got["id"] if ok else ""


__all__ = ["FILE", "get", "path", "peek"]
