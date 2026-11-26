"""The chat's routine tools (D169), offered by Concierge on a turn whose words are about a schedule.

``add_routine``, ``remove_routine`` and ``pause_routine`` change something, so each asks her Yes first on a core card
(``wiring.core_question``) that says the ask and the schedule in plain words. ``list_routines`` only reads. The
fields are simple enough for a small local model: ``time`` "07:00", ``days`` "every day" | "weekdays" | day names,
or ``every_hours``, or ``date`` for one time only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..zone2.tools import BadArgs, Tool, make
from .store import RoutineError, RoutineStore, make_when, next_words, view, when_words

#: Words that make a turn about a schedule, so only those turns spend tool slots on these (as the tool server tools).
WORDS = frozenset({"routine", "routines", "every", "daily", "morning", "evening", "night", "weekday", "weekdays",
                   "weekend", "weekends", "weekly", "hourly", "hour", "hours", "schedule", "scheduled", "am", "pm",
                   "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "pause", "clock"})
#: The names of the tools below, for the program name rule (``zone2.programs.brain_tools``, D208).
NAMES = ("add_routine", "list_routines", "remove_routine", "pause_routine")
WHY = "It makes your bot do something on its own, so it asks first."
ON_ITS_OWN = ("The answer shows up as a notice. A routine can read, but never changes anything without you.")


def _when(a: dict) -> dict:
    try:
        return make_when(a.get("time"), a.get("days"), a.get("every_hours"), a.get("date"))
    except RoutineError as exc:
        raise BadArgs(str(exc)) from None


def _named(store: RoutineStore, a: dict) -> dict:
    r = store.find(a.get("name"))
    if r is None:
        names = ", ".join(str(x.get("name")) for x in store.list()[:10]) or "none yet"
        raise BadArgs(f"there is no routine called that. The routines: {names}")
    return r


def tools(state: Path, keep: Callable[[str], str]) -> list[Tool]:
    store = RoutineStore.for_bot(state)

    def add_question(a: dict, _c: dict) -> dict:
        when = _when(a)
        ask = keep(" ".join(str(a.get("ask") or "").split())[:200])
        said = when_words(when)
        return {"kind": "core_change", "tool": "add_routine", "title": "May I save this routine?",
                "arguments": [f"asks: {ask}", f"when: {said}"],
                "what": f"{said}, your bot is asked: \"{ask}\". {ON_ITS_OWN}", "why": WHY}

    def add(a: dict, _c: dict) -> Any:
        try:
            r = store.add(keep(str(a.get("ask") or "")), _when(a), keep(str(a.get("name") or "")))
        except RoutineError as exc:
            return {"ok": False, "said": f"Nothing was saved: {exc}"}
        return {"ok": True, "said": f"Saved the routine \"{r['name']}\": {when_words(r['when'])}. "
                                    f"The first run is {next_words(r['next_run']).lower()}. {ON_ITS_OWN}"}

    def listed(_a: dict, _c: dict) -> Any:
        rows = [view(r) for r in store.list()]
        if not rows:
            return {"ok": True, "routines": [], "said": "No routines yet."}
        return {"ok": True, "routines": [{"name": r["name"], "asks": r["ask"], "when": r["when_words"],
                                          "on": r["on"], "next": r["next_words"], "last_result": r["last_result"]}
                                         for r in rows]}

    def change_question(verb: str):
        def question(a: dict, _c: dict) -> dict:
            r = _named(store, a)
            on = verb == "pause" and a.get("on") is True
            title = (f"May I turn the routine \"{r['name']}\" back on?" if on else
                     f"May I {verb} the routine \"{r['name']}\"?")
            return {"kind": "core_change", "tool": f"{verb}_routine", "title": title,
                    "arguments": [f"name: {r['name']}", f"when: {when_words(r['when'])}"],
                    "what": "Remove it for good." if verb == "remove" else
                    ("Turn it back on." if on else "Turn it off until you turn it back on."),
                    "why": "It changes what your bot does on its own, so it asks first."}
        return question

    def remove(a: dict, _c: dict) -> Any:
        r = _named(store, a)
        store.remove(r["id"])
        return {"ok": True, "said": f"Removed the routine \"{r['name']}\"."}

    def pause(a: dict, _c: dict) -> Any:
        r = _named(store, a)
        on = a.get("on") is True
        try:
            store.switch(r["id"], on)
        except RoutineError as exc:
            return {"ok": False, "said": str(exc)}
        return {"ok": True, "said": f"The routine \"{r['name']}\" is {'on' if on else 'off'} now."}

    s = lambda props, req: {"type": "object", "properties": props, "required": req,  # noqa: E731
                            "additionalProperties": False}
    name = {"name": {"type": "string", "description": "The routine's name, as listed."}}
    return [
        make("add_routine", "Save a routine: something the bot does by itself on a schedule and shows the owner, "
             "like \"every morning at 7 give me a space update\" or \"remind me every Friday to back up my files\". "
             "It shows her the plan and asks her Yes, so call it at once.",
             s({"ask": {"type": "string", "description": "What to do each time, as one sentence in the owner's words, "
                                                          "like \"Give me today's space update\"."},
                "time": {"type": "string", "description": "The time of day, like 07:00 or 19:30."},
                "days": {"type": "string", "description": "every day, weekdays, weekends, or day names like "
                                                           "\"monday, friday\". Leave out for every day."},
                "every_hours": {"type": "integer", "description": "Instead of a time: every this many hours."},
                "date": {"type": "string", "description": "Only for one time only: the date, like 2026-11-20."},
                "name": {"type": "string", "description": "A short name for it."}}, ["ask"]),
             add, changes=True, question=add_question),
        make("list_routines", "List the owner's routines: what each does, when, and its last result.", s({}, []),
             listed),
        make("remove_routine", "Remove one of the owner's routines for good.", s(name, ["name"]), remove,
             changes=True, question=change_question("remove")),
        make("pause_routine", "Turn one of the owner's routines off, or back on with on true.",
             s({**name, "on": {"type": "boolean", "description": "true to turn it back on."}}, ["name"]), pause,
             changes=True, question=change_question("pause")),
    ]


__all__ = ["WORDS", "tools"]
