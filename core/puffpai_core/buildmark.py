r"""Which build this is, and which build last ran a bot (D247).

The code folder holds ``BUILD.json``, written by ``scripts/cut_build.py`` when a build is cut::

    {"name": "test17", "number": 17, "top": [<its top-level names>]}

``number`` only goes up. It names no commit: a file in the tree can't name the commit that holds it. A code folder with
no ``BUILD.json`` is "test 16 or older", number 16: test 16 was the last build cut before the marker existed. A
``BUILD.json`` that is there but can't be read is an unknown build: this Core then neither refuses a bot nor records
anything.

At every Core start (``api.app.start_core``) the bot's own folder records the build that ran it, in
``settings\build.json`` (name, number). A Core never starts a bot a NEWER build last ran: the newer build may have
changed the bot's files in ways this one can't read. An old build can never have this check, so it protects every
build from this one on. A record that can't be read (damaged, huge, a folder, a pipe) counts as no record, so it never
keeps the owner from starting her own bot, and a record that can't be written is logged and the start goes on. The
trade: with a damaged record, an older build may run a bot a newer build ran. Only a plain file is ever opened.
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
from pathlib import Path

MARKER = "BUILD.json"
RECORD = ("settings", "build.json")
#: At most this much of either file is read: both are a few hundred bytes.
MAX_BYTES = 64 * 1024
#: What a code folder or a bot with no marker is: the last build before D247.
UNMARKED = {"name": "test16 or older", "number": 16}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
log = logging.getLogger(__name__)


class NewerBot(RuntimeError):
    """This bot was last run by a newer build. :meth:`lines` says so, and how to go forward."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__(" ".join(lines))
        self._lines = lines

    def lines(self) -> list[str]:
        return list(self._lines)


def clean(data: object) -> dict | None:
    """A marker's name and number when they are usable, else None."""
    if not isinstance(data, dict):
        return None
    name, number = data.get("name"), data.get("number")
    if not isinstance(name, str) or not _NAME.match(name):
        return None
    if type(number) is not int or not 1 <= number <= 1_000_000:
        return None
    return {"name": name, "number": number}


def _read(path: Path) -> tuple[bool, dict | None]:
    """(is there, its fields). Anything that goes wrong reading or parsing it gives (True, None)."""
    try:
        if not os.path.lexists(path):
            return False, None
        if not stat.S_ISREG(os.stat(path).st_mode):    # a folder, a pipe or a device: never opened (a pipe could hang)
            return True, None
        with open(path, "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return True, None
        return True, clean(json.loads(raw.decode("utf-8")))
    except Exception:  # noqa: BLE001 - a folder, no permission, bad bytes, nesting too deep: all mean "can't be read"
        return True, None


def code_dir() -> Path:
    """The code folder this Core runs from (the folder with ``core/`` in it)."""
    return Path(__file__).resolve().parents[2]


def this_build(code: Path | None = None) -> dict | None:
    """This code folder's build; :data:`UNMARKED` with no marker; None when its marker can't be read."""
    there, got = _read(Path(code or code_dir()) / MARKER)
    return got if there else dict(UNMARKED)


def bot_build(state: Path | str) -> dict | None:
    """The build that last ran this bot, or None when nothing usable is recorded."""
    return _read(Path(state).joinpath(*RECORD))[1]


def words(build: dict | None) -> str:
    """A build in plain words: ``test17 (build 17)``."""
    if not build:
        return "test16 or older (no record)"
    return f"{build['name']} (build {build['number']})"


def refusal(state: Path | str, code: Path | None = None) -> list[str]:
    """The lines that say why this code must not run this bot, or [] when it may."""
    mine, last = this_build(code), bot_build(state)
    if mine is None or last is None or last["number"] <= mine["number"]:
        return []
    return [f"This bot was last run by BuildBot {words(last)}, which is newer than this copy of BuildBot, "
            f"{words(mine)}. Older code could damage what the newer build wrote, so BuildBot did not start it.",
            f"To go forward, update this BuildBot folder to {last['name']} or newer (README, How to update your "
            "BuildBot). If you updated with the updater and want the older build back, its --back puts the older "
            "code and this bot's older files back together."]


def check(state: Path | str, code: Path | None = None) -> None:
    """Raise :class:`NewerBot` when :func:`refusal` says no."""
    lines = refusal(state, code)
    if lines:
        raise NewerBot(lines)


def record(state: Path | str, code: Path | None = None) -> bool:
    """Write this build into the bot's own folder, when it is not already what is there. A failure is logged and the
    start goes on. Returns whether the record now names this build."""
    mine = this_build(code)
    if mine is None:
        return False
    path = Path(state).joinpath(*RECORD)
    if bot_build(state) == mine:
        return True
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(mine), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError as exc:
        log.warning("BuildBot could not write which build ran this bot to %s (%s). It starts anyway.", path,
                    exc.strerror or type(exc).__name__)
        return False
