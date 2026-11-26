"""The Core's one routine thread (D169): Majordomo runs each routine when it is due, one at a time.

Started and stopped with the Core (``wiring.start`` / ``wiring.stop``), like Caretaker: one thread that ticks every
:data:`TICK_S` seconds, and a Stop that leaves nothing running (a routine turn still running hears the stop between
its steps). Each tick:

- a routine that is on and due runs ONE routine turn (``routines.turn``) and its answer is posted as a notice titled
  with the routine's name. If a turn is already running (her chat), it waits for a later tick, never interleaving;
- a run missed while the bot was off is made up once, if it was due within the last 24 hours; an older one is
  skipped. Either way the next time counts from now, so a missed day never runs twice;
- a run that fails posts a plain notice saying it did not run and why, and the routine stays on. The third failure
  in a row turns it off, with a notice that says so.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Callable, Optional

from . import turn as routine_turn
from .store import MAX_FAILS, MISSED_WINDOW, RoutineStore, iso, next_after, short

logger = logging.getLogger(__name__)

TICK_S = 30.0
NOTICE_FROM = "routines"
NOTICE_TEXT = 600
TITLE_MAX = 120
WANTED_LINE = ("It wanted to change something, and a routine never changes anything without you, so nothing was "
               "changed. What it wanted: {what}. You can do it yourself, or ask in chat.")
FAILED_LINE = "It did not run: {why}. It stays on and tries again at its next time."
OFF_LINE = ("It did not run: {why}. That is {n} times in a row, so it is turned off now. Turn it back on from the "
            "Routines page when the problem is fixed.")
NO_ANSWER = "the brain gave no answer"
MISSED_ONCE = "Missed: BuildBot was off at that time."


class Scheduler:
    """``brain()``: the running chat brain (built when first needed). ``post(title, text)``: one notice.
    ``clock()``: local time now (tests pass their own)."""

    def __init__(self, store: RoutineStore, brain: Callable[[], Any], post: Callable[[str, str], None], *,
                 clock: Callable[[], datetime] = datetime.now, tick_s: float = TICK_S) -> None:
        self.store, self.brain, self.post, self.clock, self.tick_s = store, brain, post, clock, tick_s
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._asked: list[str] = []                 # Run now: ids, run at the next tick
        self._lock = threading.Lock()

    # -- start and stop, as Caretaker does -----------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - one bad tick never stops the clock
                    logger.exception("routines: a tick failed")
                self._wake.wait(self.tick_s)
                self._wake.clear()
        self._thread = threading.Thread(target=loop, name="routines", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_now(self, rid: str) -> None:
        """Run one routine at the next tick, now (the owner's Run now)."""
        with self._lock:
            if rid not in self._asked:
                self._asked.append(rid)
        self._wake.set()

    # -- one tick ---------------------------------------------------------------------------------------
    def _busy(self) -> bool:
        try:
            fn = getattr(self.brain(), "busy", None)
            return bool(callable(fn) and fn())
        except Exception:  # noqa: BLE001 - no brain to ask: the run says why
            return False

    def tick(self) -> None:
        with self._lock:
            asked, self._asked = self._asked, []
        for i, rid in enumerate(asked):
            if self._stop.is_set():
                return
            if self._busy():
                with self._lock:
                    self._asked[:0] = [r for r in asked[i:] if r not in self._asked]
                return
            r = self.store.get(rid)
            if r is not None:
                self.run(r, self.clock(), by_hand=True)
        for r in self.store.list():
            if self._stop.is_set():
                return
            if not r.get("on") or not r.get("next_run"):
                continue
            now = self.clock()
            due = datetime.fromisoformat(r["next_run"])
            if due > now:
                continue
            if now - due > MISSED_WINDOW:
                nxt = next_after(r["when"], now)
                self.store.change(r["id"], next_run=iso(nxt), on=bool(r["on"] and nxt), last_result=MISSED_ONCE)
                continue
            if self._busy():
                return                                # her chat first: try again at a later tick
            self.run(r, now)

    def run(self, r: dict, now: datetime, by_hand: bool = False) -> None:
        """One routine, now. Its notice is posted here; nothing is raised."""
        name = str(r.get("name") or "A routine")[:TITLE_MAX]
        if by_hand:
            moved = {}                                # Run now keeps the schedule as it is
        else:
            nxt = next_after(r["when"], now)
            moved = {"next_run": iso(nxt)} if nxt is not None else {"next_run": None, "on": False}
        try:
            got = routine_turn.run(self.brain(), r, cancelled=self._stop)
            why = NO_ANSWER if got["empty"] else ""
        except Exception as exc:  # noqa: BLE001 - BrainError carries a plain message; anything else, its kind
            got, why = None, str(getattr(exc, "message", "") or exc or type(exc).__name__)
        if why:
            fails = int(r.get("fails") or 0) + 1
            off = fails >= MAX_FAILS
            self.store.change(r["id"], last_run=iso(now), fails=fails, last_result=short("Did not run: " + why),
                              **moved, **({"on": False} if off else {}))
            line = OFF_LINE.format(why=short(why, 200), n=fails) if off else FAILED_LINE.format(why=short(why, 200))
            self._post(f"{name}: did not run", line)
            return
        self.store.change(r["id"], last_run=iso(now), fails=0, last_result=short(got["text"]), **moved)
        text = str(got["text"]).strip()
        if got["wanted"]:
            note = WANTED_LINE.format(what=short("; ".join(got["wanted"][:3]), 200))
            room = NOTICE_TEXT - len(note) - 2
            text = (short(text, room) + "\n\n" + note) if text else note
        self._post(name, short_keep_lines(text, NOTICE_TEXT))

    def _post(self, title: str, text: str) -> None:
        try:
            self.post(title[:TITLE_MAX], text[:NOTICE_TEXT])
        except Exception:  # noqa: BLE001 - logged; the routine's own row still says what happened
            logger.exception("routines: notice not posted")


def short_keep_lines(text: str, limit: int) -> str:
    """*text* within *limit* characters, its line breaks kept."""
    return text if len(text) <= limit else text[:limit - 4].rstrip() + " ..."


# -- with the Core --------------------------------------------------------------------------------------
def _chat_brain(core: Any) -> Callable[[], Any]:
    """The running chat brain (``api.groups.chat.brain``): the same one her chat uses, so ``busy`` is shared."""
    def get() -> Any:
        with core.app.app_context():
            from ..api.groups.chat import brain
            return brain()
    return get


def _poster(core: Any) -> Callable[[str, str], None]:
    def post(title: str, text: str) -> None:
        notices = getattr(core, "notices", None)
        if notices is None:
            raise RuntimeError("no notices here")
        notices.post(NOTICE_FROM, {"title": title, "text": text})
    return post


def start(core: Any) -> Optional[Scheduler]:
    """With the Core: the routine thread, once. A Core with no app (an offline tool) runs no routines."""
    if getattr(core, "app", None) is None or getattr(core, "state", None) is None:
        return None
    clock = getattr(core, "routines", None)
    if not isinstance(clock, Scheduler):
        clock = core.routines = Scheduler(RoutineStore.for_bot(core.state), _chat_brain(core), _poster(core))
    clock.start()
    return clock


def stop(core: Any) -> None:
    clock = getattr(core, "routines", None)
    if isinstance(clock, Scheduler):
        clock.stop()


__all__ = ["Scheduler", "TICK_S", "start", "stop"]
