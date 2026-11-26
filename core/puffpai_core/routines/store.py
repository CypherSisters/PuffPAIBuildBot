"""Majordomo's routines (D169): what a routine is, when it runs next, and the one file that keeps them.

A routine is one plain sentence the bot is asked (``ask``, exactly as if the owner typed it in chat) and a
``when``. Kept in ``<bot>/routines.json`` beside ``checklist.json``, written whole under the JSON files' lock.
Times are this computer's local time, without a zone (``2026-11-12T07:00:00``).

``when`` is one of:
- ``{"kind": "daily", "time": "07:00"}``: every day at that time;
- ``{"kind": "days", "days": [0, 4], "time": "07:00"}``: those weekdays (Monday is 0);
- ``{"kind": "hours", "every": 3}``: every 3 hours;
- ``{"kind": "once", "at": "2026-11-20T07:00"}``: one time only.

:func:`make_when` turns the simple fields chat, the window and the API all send (``time``, ``days``,
``every_hours``, ``date``) into one of those. Nothing here asks the owner anything: the callers do.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .. import jsonfile

FILE = "routines.json"
MAX_ROUTINES = 50
MAX_ASK = 500
MAX_NAME = 80
MAX_RESULT = 300
MAX_EVERY_HOURS = 168
#: A run missed while the bot was off is made up once, if it was due within this long.
MISSED_WINDOW = timedelta(hours=24)
#: Failures in a row before a routine turns itself off.
MAX_FAILS = 3

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
_DAY_KEYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_EVERY_DAY = {"every", "day", "days", "daily", "each", "all", "on", "and", "the", "at", "everyday"}
_TIME = re.compile(r"^(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|a|p)?$")
FULL_LINE = f"You have {MAX_ROUTINES} routines, the most a bot keeps. Remove one first."


class RoutineError(ValueError):
    """A routine or a schedule that can't be kept, in plain words."""


# -- the schedule ------------------------------------------------------------------------------------
def parse_time(value: Any) -> str:
    """``"7"``, ``"7am"``, ``"7:30 pm"``, ``"19:30"``, ``"noon"`` -> ``"HH:MM"``. Raises RoutineError."""
    text = " ".join(str(value or "").lower().split())
    if text in ("noon", "midday"):
        return "12:00"
    if text == "midnight":
        return "00:00"
    m = _TIME.match(text.replace(" o'clock", "").replace("o'clock", ""))
    if not m:
        raise RoutineError("Say a time of day, like 07:00 or 7:30 PM.")
    h, mins, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")[:1]
    if half:
        if not 1 <= h <= 12:
            raise RoutineError("With AM or PM, the hour is 1 to 12.")
        h = (h % 12) + (12 if half == "p" else 0)
    if h > 23 or mins > 59:
        raise RoutineError("Say a time of day, like 07:00 or 7:30 PM.")
    return f"{h:02d}:{mins:02d}"


def parse_days(value: Any) -> Optional[list[int]]:
    """Plain days -> weekday numbers (Monday 0), or None for every day. Takes "every day", "weekdays",
    "weekends", day names ("monday and friday", "Fri") or a list of them. Raises RoutineError."""
    parts = value if isinstance(value, (list, tuple)) else [value]
    words = [w for p in parts for w in re.split(r"[^a-z]+", str(p or "").lower()) if w]
    found: set[int] = set()
    for w in words:
        if w in ("weekday", "weekdays", "workday", "workdays"):
            found |= {0, 1, 2, 3, 4}
        elif w in ("weekend", "weekends"):
            found |= {5, 6}
        elif len(w) >= 3 and w[:3] in _DAY_KEYS and DAY_NAMES[_DAY_KEYS[w[:3]]].lower().startswith(w.rstrip("s") or w):
            found.add(_DAY_KEYS[w[:3]])
        elif w not in _EVERY_DAY:
            raise RoutineError("Days are: every day, weekdays, weekends, or day names like Monday and Friday.")
    return None if not found or len(found) == 7 else sorted(found)


def make_when(time: Any = None, days: Any = None, every_hours: Any = None, date_: Any = None) -> dict:
    """The simple fields -> one ``when``. Raises RoutineError with what to fix."""
    if every_hours not in (None, "", 0, "0"):
        try:
            n = int(every_hours)
        except (TypeError, ValueError):
            raise RoutineError("Every how many hours? Say a whole number, like 3.") from None
        if not 1 <= n <= MAX_EVERY_HOURS:
            raise RoutineError(f"Every 1 to {MAX_EVERY_HOURS} hours.")
        return {"kind": "hours", "every": n}
    if date_ not in (None, ""):
        text = str(date_).strip().replace(" ", "T", 1)
        day_part, _, time_part = text.partition("T")
        try:
            day = date.fromisoformat(day_part)
        except ValueError:
            raise RoutineError("Say the date like 2026-11-20.") from None
        hhmm = parse_time(time if time not in (None, "") else (time_part[:5] or "09:00"))
        return {"kind": "once", "at": f"{day.isoformat()}T{hhmm}"}
    if time in (None, ""):
        raise RoutineError("Say when: a time like 07:00, or every few hours.")
    hhmm = parse_time(time)
    picked = parse_days(days)
    return {"kind": "daily", "time": hhmm} if picked is None else {"kind": "days", "days": picked, "time": hhmm}


def _at(day: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


def next_after(when: dict, after: datetime) -> Optional[datetime]:
    """When *when* comes next, strictly after *after* (local time), or None when it never will again."""
    kind = when.get("kind")
    if kind == "hours":
        return after.replace(second=0, microsecond=0) + timedelta(hours=int(when["every"]))
    if kind == "once":
        at = datetime.fromisoformat(str(when["at"]))
        return at if at > after else None
    days = set(range(7)) if kind == "daily" else set(when.get("days") or [])
    if not days:
        return None
    for i in range(8):
        day = after.date() + timedelta(days=i)
        if day.weekday() in days:
            at = _at(day, when["time"])
            if at > after:
                return at
    return None


def clock_words(hhmm: str) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def day_words(at: datetime) -> str:
    """``Thursday 12 November 2026``."""
    return f"{DAY_NAMES[at.weekday()]} {at.day} {MONTHS[at.month - 1]} {at.year}"


def when_words(when: dict) -> str:
    """The schedule in plain words: ``Every day at 7:00 AM``, ``Mondays and Fridays at 7:00 AM``."""
    kind = when.get("kind")
    if kind == "hours":
        n = int(when["every"])
        return "Every hour" if n == 1 else f"Every {n} hours"
    if kind == "once":
        at = datetime.fromisoformat(str(when["at"]))
        return f"Once, on {day_words(at)} at {clock_words(at.strftime('%H:%M'))}"
    at = clock_words(when["time"])
    if kind == "daily":
        return f"Every day at {at}"
    days = list(when.get("days") or [])
    if days == [0, 1, 2, 3, 4]:
        return f"Weekdays at {at}"
    if days == [5, 6]:
        return f"Weekends at {at}"
    return f"{_join([DAY_NAMES[d] + 's' for d in days])} at {at}"


def next_words(next_run: Optional[str], now: Optional[datetime] = None) -> str:
    """``Today at 7:00 AM``, ``Tomorrow at 7:00 AM``, ``Thursday 12 November 2026 at 7:00 AM``, or ``""``."""
    if not next_run:
        return ""
    at = datetime.fromisoformat(next_run)
    today = (now or datetime.now()).date()
    day = ("Today" if at.date() == today else "Tomorrow" if at.date() == today + timedelta(days=1)
           else day_words(at))
    return f"{day} at {clock_words(at.strftime('%H:%M'))}"


def iso(at: Optional[datetime]) -> Optional[str]:
    return at.replace(microsecond=0).isoformat() if at is not None else None


def short(text: Any, limit: int = MAX_RESULT) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= limit else words[:limit - 4].rstrip() + " ..."


# -- the one file ------------------------------------------------------------------------------------
class RoutineStore:
    """``routines.json``: a list of routines, read and written whole under :data:`jsonfile.LOCK`."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @classmethod
    def for_bot(cls, state: Path | str) -> "RoutineStore":
        return cls(Path(state) / FILE)

    def _load(self) -> list[dict]:
        got = jsonfile.read(self.path, [])
        return [r for r in got if isinstance(r, dict) and r.get("id")] if isinstance(got, list) else []

    def list(self) -> list[dict]:
        return self._load()

    def get(self, rid: str) -> Optional[dict]:
        return next((r for r in self._load() if r["id"] == rid), None)

    def find(self, name: Any) -> Optional[dict]:
        """By id, by its whole name, or by a part of one name only (any case)."""
        key = " ".join(str(name or "").lower().split())
        if not key:
            return None
        rows = self._load()
        exact = [r for r in rows if key in (r["id"], str(r.get("name") or "").lower(), str(r.get("ask") or "").lower())]
        if exact:
            return exact[0]
        part = [r for r in rows if key in str(r.get("name") or "").lower() or key in str(r.get("ask") or "").lower()]
        return part[0] if len(part) == 1 else None

    def add(self, ask: Any, when: dict, name: Any = None, now: Optional[datetime] = None) -> dict:
        ask = " ".join(str(ask or "").split())
        if not ask:
            raise RoutineError("Say what it should do, in one sentence.")
        if len(ask) > MAX_ASK:
            raise RoutineError(f"Keep what it should do under {MAX_ASK} characters.")
        now = now or datetime.now()
        first = next_after(when, now)
        if first is None:
            raise RoutineError("That time has passed. Pick a time still to come.")
        name = " ".join(str(name or "").split())[:MAX_NAME] or short(ask, 60)
        routine = {"id": "r" + uuid.uuid4().hex[:10], "name": name, "ask": ask, "when": when, "on": True,
                   "created": iso(now), "last_run": None, "last_result": "", "next_run": iso(first), "fails": 0}
        with jsonfile.LOCK:
            rows = self._load()
            if len(rows) >= MAX_ROUTINES:
                raise RoutineError(FULL_LINE)
            rows.append(routine)
            jsonfile.write(self.path, rows)
        return routine

    def change(self, rid: str, **fields: Any) -> Optional[dict]:
        with jsonfile.LOCK:
            rows = self._load()
            for r in rows:
                if r["id"] == rid:
                    r.update(fields)
                    jsonfile.write(self.path, rows)
                    return r
        return None

    def switch(self, rid: str, on: bool, now: Optional[datetime] = None) -> Optional[dict]:
        """On or off. Back on, it counts from now, and its failures start again."""
        r = self.get(rid)
        if r is None:
            return None
        if not on:
            return self.change(rid, on=False)
        first = next_after(r["when"], now or datetime.now())
        if first is None:
            raise RoutineError("Its one time has passed. Remove it, or add a new one.")
        return self.change(rid, on=True, fails=0, next_run=iso(first))

    def remove(self, rid: str) -> bool:
        with jsonfile.LOCK:
            rows = self._load()
            kept = [r for r in rows if r["id"] != rid]
            if len(kept) == len(rows):
                return False
            jsonfile.write(self.path, kept)
        return True


def view(r: dict, now: Optional[datetime] = None) -> dict:
    """A routine as the window, the terminal and the API show it: with its schedule in plain words."""
    return {**r, "when_words": when_words(r["when"]), "next_words": next_words(r.get("next_run"), now) if r.get("on") else ""}


__all__ = ["FILE", "FULL_LINE", "MAX_FAILS", "MAX_ROUTINES", "MISSED_WINDOW", "RoutineError", "RoutineStore",
           "clock_words", "iso", "make_when", "next_after", "next_words", "parse_days", "parse_time", "short", "view",
           "when_words"]
