"""One routine turn (D169): the chat's own brain turn, with no owner present, so nothing that changes things runs.

A routine turn is :meth:`Brain.turn` on a copy of the running chat brain, with the routine's ``ask`` as the text, in
the routine's own conversation (``routine-<id>``), never in her chat. The copy differs in four ways only, and each one
takes something away:

1. **No Yes.** ``consent`` is None, so any question a tool asks gets no answer and the tool does not run
   (``zone2.tools.call``: no ``ask``, nothing runs). There is no auto-approve path.
2. **No changing tool runs.** The turn's tool table is wrapped (:class:`RoutineTable`): a package tool the Registry or
   Drawbridge's one rule counts as changing, and every core tool not on :data:`READ_ONLY`, is swapped for a stand-in
   that runs nothing and says so. A read-only core tool that would ask first (``read_app`` on a stopped app) does not
   run either. Drawbridge's review still sees every package call that is left, and one it counts as changing does not
   run (:func:`_review`).
3. **No Toolsmith** (and no ``stop_build``, D216), and the first question of a new persona stays for her own chat.
4. **No "You" notes** (``personal`` False), as for any caller that is not her paired device.

What it wanted to change is kept (``wanted``), so the notice can say it and she can do it herself.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any, Callable, Optional

from ..zone2.brain import arg_summary
from ..zone2.tools import ToolTable

#: Core tools that only read, so a routine may use them.
READ_ONLY = frozenset({"list_installed", "open_package", "search_knowledge", "read_app", "read_pinned", "skill_view",
                       "list_tool_servers", "list_routines"})
NOT_IN_ROUTINE = ("Not done: this is a routine, running with nobody here to say Yes, so it changes nothing. Answer with "
                  "what you found, and say plainly what you wanted to change, so the owner can do it herself.")
PREFIX = "routine-"


class NotInRoutine(RuntimeError):
    """A stand-in's answer: the tool did not run (the model hears it as a tool that did not work)."""


def conversation_id(rid: str) -> str:
    return PREFIX + rid


class RoutineTable(ToolTable):
    """The turn's tool table, read through: every tool the model may call is looked at when it is called, so a
    package's tools that ``open_package`` adds mid-turn are wrapped too."""

    def __init__(self, inner: ToolTable, keep: Callable[[str], str], wanted: list[str]) -> None:
        super().__init__()
        self.inner, self.keep, self.wanted = inner, keep, wanted

    def add(self, tool) -> None:
        self.inner.add(tool)

    def names(self) -> list[str]:
        return self.inner.names()

    def specs(self) -> list[dict]:
        return self.inner.specs()

    def __len__(self) -> int:
        return len(self.inner)

    def find(self, name: str):
        tool = self.inner.find(name)
        if tool is None:
            return None
        if tool.package:
            return self._stand_in(tool) if tool.changes else tool
        if tool.name not in READ_ONLY or tool.changes:
            return self._stand_in(tool)
        if tool.question is None:
            return tool
        ask, run = tool.question, tool.fn

        def read_only(args: dict, ctx: dict) -> Any:
            q = ask(args, ctx)
            if q:
                self._note(str(q.get("title") or tool.name), {})
                raise NotInRoutine(NOT_IN_ROUTINE)
            return run(args, ctx)
        return replace(tool, question=None, fn=read_only)

    def _note(self, what: str, args: dict) -> None:
        said = "; ".join(arg_summary(args, self.keep)) if args else ""
        line = f"{what} ({said})" if said else what
        if line not in self.wanted:
            self.wanted.append(line)

    def _stand_in(self, tool):
        def refuse(args: dict, _ctx: dict) -> Any:
            self._note(tool.name, args)
            raise NotInRoutine(NOT_IN_ROUTINE)
        return replace(tool, fn=refuse, changes=False, package=None, question=None, extra={})


def _review(review: Optional[Callable[[dict], dict]], wanted: list[str]):
    """Drawbridge's review for a routine turn: a call it counts as changing does not run, Yes or not."""
    if review is None:
        return None

    def check(call: dict) -> dict:
        def refused() -> dict:
            what = str(call.get("tool") or call.get("name") or "a tool")
            said = "; ".join(str(x) for x in call.get("summary") or [] if isinstance(x, str))
            line = f"{what} ({said})" if said and said != "(no details)" else what
            if line not in wanted:
                wanted.append(line)
            return {"run": False, "changing": True, "asked": False, "end": False, "line": NOT_IN_ROUTINE}
        if call.get("changes"):
            return refused()
        verdict = review(call)
        if isinstance(verdict, dict) and verdict.get("run") is True and verdict.get("changing") is not False:
            return refused()
        return verdict
    return check


def routine_brain(brain: Any, wanted: list[str], table: type = RoutineTable) -> Any:
    """A copy of the chat brain for one routine turn (see the module's note). The copy shares the conversation store
    and the count of running turns with the chat brain. *table*: a narrower kind of :class:`RoutineTable` (an outside
    AI's turn, D184)."""
    rb = copy.copy(brain)
    rb.consent = None
    rb.toolsmith = None
    rb.stop_build = None                # D216: no stop_build tool at all (it needs her Yes, and nobody is here)
    rb.opens = False
    rb.review = _review(brain.review, wanted)
    base = type(brain).concierge

    def concierge(gate: Any, *, skills_on: bool = True) -> Any:
        c = base(rb, gate, skills_on=skills_on)
        plain = c.table_for
        c.table_for = lambda text, budget, pinned=None: table(plain(text, budget, pinned), gate.keep, wanted)
        return c
    rb.concierge = concierge
    return rb


def run(brain: Any, routine: dict, cancelled: Any = None) -> dict:
    """One routine turn. ``{"text": the answer in the store's locked form, "empty", "wanted": [what it did not
    change]}``. Raises what :meth:`Brain.turn` raises."""
    wanted: list[str] = []
    rb = routine_brain(brain, wanted)
    conv = conversation_id(routine["id"])
    got = rb.turn(str(routine["ask"]), conversation=conv, cancelled=cancelled, personal=False)
    said = [m for m in rb.store.load(conv, limit=2) if m.get("role") == "assistant"]
    text = str(said[-1].get("content") or "") if said else ""          # the gate's locked form (X6)
    return {"text": text, "empty": bool(got.get("empty")) or not text.strip(), "wanted": wanted}


__all__ = ["NOT_IN_ROUTINE", "READ_ONLY", "RoutineTable", "conversation_id", "routine_brain", "run"]
