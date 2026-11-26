"""Majordomo's routines (D169): asks the bot runs on its own, on a schedule, and shows as a notice.

- ``store``: what a routine is, the schedule maths, ``routines.json``.
- ``turn``: one routine turn: the chat's own brain turn, where nothing that changes things runs.
- ``scheduler``: the Core's one routine thread, started and stopped with the Core.
- ``chat``: the chat tools ``add_routine``, ``list_routines``, ``remove_routine``, ``pause_routine``.
"""

from .store import RoutineError, RoutineStore, make_when, next_after, when_words

__all__ = ["RoutineError", "RoutineStore", "make_when", "next_after", "when_words"]
