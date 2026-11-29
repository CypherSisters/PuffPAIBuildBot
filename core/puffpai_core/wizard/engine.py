r"""The wizard engine: runs step records, keeps progress, calls the other lanes (03 Part 1).

One function drives every step for both renderers::

    screen = engine.submit(step_id, answers, renderer="browser" | "terminal")

Send ``{}`` to start (or resume) a step, then one or more answers at a time.
The reply is one screen (``openapi.yaml`` ``POST /v1/wizard/{step}``):
``status`` is ``ask`` (``field`` is the next question), ``show`` (a
``show_once`` value to show, then ``field``), ``done``, ``waiting``,
``not_built``, ``working`` (the step goes on by itself: send ``{}``
again after ``poll_s`` seconds; only new ``lines`` come each time), or
``open`` (D172: the plan screen's Change: open the step ``open`` names, then
this one again). The renderers only draw screens; every rule and line is here.

D172: setup asks the goal first. A step with ``behind`` (where things are kept,
the Bridge, Toolsmith's model, More) is not walked in order: the plan screen
(``review``) shows its default and opens it on Change, and its "Looks good"
settles each one still open with its defaults. A choice with one option is not
asked: that option is taken and shown. D179: a field marked ``no_default`` (going
online) has no default and no Enter: only her own pick answers it, and "Looks good"
settles nothing that has one.

Rules kept here (D36):
- A field that ``show_when`` hides is never asked. A hidden answer that
  arrives anyway is dropped with a line, never silently.
- Path answers are expanded (``~``, ``%VAR%``, ``$VAR``, ``${VAR}``) and shown
  back; an unknown variable is a plain error.
- Examples are the ones for this platform only.
- A secret is used the moment it arrives (the PIN seals the vault; a key goes
  to the vault, or to the vault inbox while it is locked) and is never kept
  in progress. A secret with no home that can keep it is not asked.
- The recovery code is shown once; after the typed-back code matches, the
  screen says ``clear`` with the line for that renderer. ``new`` at that
  question makes a new code, with the PIN typed again; that PIN also opens
  the vault this setup is finishing if it has locked (D106).
- The brain's state is read by name before the goal step uses it.

Progress lives in ``settings\wizard.json``:
``{"steps": {id: {"state", "at", "by"}}, "partial": {id: {"answers", "settled"}}, "build", "complete"}``.
Only non-secret answers are written there.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import bot as bot_mod, jsonfile
from ..zone2 import ollama, persona
from . import census as census_mod
from . import lines as L
from .fields import SECRET_TYPES, PathError, default_data_folder, example, expand_path, synced_folder, this_platform, visible
from .services import Services
from .steps import load_steps

#: Field types answered by picking one of ``options`` (a ``theme`` is a choice of the bot's looks: the browser
#: draws swatches for it, the terminal a list of names; a ``review`` is the plan screen, D172: its first option
#: keeps the plan, each other one opens a step to change).
CHOICE_TYPES = ("choice", "theme", "review")
#: How long setup's finding waits for the brain's download before it plans without it (D172).
FIND_WAIT_S = 3600.0
#: How long the name step waits for the brain's suggestions before it goes on with the default name.
IDEAS_WAIT_S = 90.0
IDEAS_SYSTEM = ("You help name a home AI bot. From the owner's goal, suggest 3 short, friendly names for the bot "
                "(one or two words each, at most 20 characters, letters and spaces only, no names of real people), "
                "and pick the one look below that fits the goal best.\nLooks: {looks}\n"
                'Answer JSON only: {{"names": ["...", "...", "..."], "theme": "<a look id>"}}')


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def tries_on_here(state: Any) -> bool:
    """D231: is find-and-try on for this bot (``toolsmith.recommend.tries_on``, the one switch)? Off: no build spends,
    and a project she names is added with its own card, never tried."""
    from ..zone3.toolsmith import recommend
    from ..zone3.toolsmith_host import settings as toolsmith_settings
    return recommend.tries_on(toolsmith_settings.read(state))


def project_problem(value: Any) -> str:
    """The plain line for a project box that is not exactly one GitHub project on github.com itself (the strict reader,
    ``recommend.repo_in``: no git@, git://, port or other host), or "" when it is one."""
    from ..zone3.toolsmith import recommend
    urls = recommend.repo_in(value)
    if len(urls) > 1:
        return recommend.TWO_REPOS_LINE
    from ..wiring import NOT_GITHUB_LINE
    return "" if urls else NOT_GITHUB_LINE


class Ask(Exception):
    """An answer that can't be taken: ask the field again with this plain error. *again* names an earlier
    field of the same step to ask instead (the PIN, when the PIN typed again does not match)."""

    def __init__(self, message: str, again: str | None = None) -> None:
        super().__init__(message)
        self.again = again


class Task:
    """One slow part running in the background (``Engine.task``)."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.started = time.monotonic()
        self.done_event = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None
        self.told = 0                            # how many progress lines were said
        threading.Thread(target=self._run, args=(fn,), name="wizard-task", daemon=True).start()

    def _run(self, fn: Callable[[], Any]) -> None:
        try:
            self.result = fn()
        except BaseException as exc:  # noqa: BLE001 - said by the step that asked
            self.error = exc
        finally:
            self.done_event.set()

    @property
    def done(self) -> bool:
        return self.done_event.is_set()

    def progress(self, first: str, again: str, every_s: float = 30.0) -> list[str]:
        """The first line once, then one "still working" line every *every_s* seconds."""
        if self.told == 0:
            self.told = 1
            return [first]
        seconds = int(time.monotonic() - self.started)
        if seconds >= self.told * every_s:
            self.told += 1
            return [again.format(seconds=seconds)]
        return []


class Engine:
    def __init__(self, state: Path | str, services: Services, steps: list[dict] | None = None,
                 preset: dict | None = None, registry: Any = None, bus: Any = None,
                 platform: str | None = None, env: dict | None = None,
                 census_fn: Callable[[], dict] | None = None, brain_wait_s: float = 30.0,
                 sleep: Callable[[float], None] = time.sleep, quick_s: float = 1.0) -> None:
        self.state = Path(state)
        self.quick_s = quick_s                 # a slow part goes on in the background after this long
        self._tasks: dict[str, Task] = {}
        self._tasks_lock = threading.Lock()
        self.services = services
        self.registry = registry
        self.bus = bus
        self.platform = platform or this_platform()
        self.env = env
        self.census_fn = census_fn or census_mod.run_census
        self.brain_wait_s = brain_wait_s
        self.sleep = sleep
        if steps is None:
            steps, more, _ = load_steps(self.state, registry)
            preset = {**more, **(preset or {})}
        self.steps = steps
        self.preset = dict(preset or {})
        self.hooks: dict[str, StepHooks] = {
            "scan": ScanStep(self), "brain": BrainStep(self), "vault": VaultStep(self),
            "bridge": BridgeStep(self), "toolsmith": ToolsmithStep(self), "goal": GoalStep(self),
            "name": NameStep(self), "look": LookStep(self), "plan": PlanStep(self), "places": PlacesStep(self),
            "more": MoreStep(self), "review": ReviewStep(self), "done": DoneStep(self),
        }

    # -- the plan screen's defaults, and the finding at the end (D172) ------------
    def settle(self, step_id: str, renderer: str = "browser") -> list[str]:
        """Answer one step with its defaults (each question's Enter), as "Looks good" on the plan screen does for a
        step she did not open. Its finish lines, or why it did not finish."""
        screen = self.submit(step_id, {}, renderer=renderer)
        for _ in range(20):
            if screen.get("status") not in ("ask", "show") or not screen.get("field"):
                break
            screen = self.submit(step_id, {screen["field"]["id"]: ""}, renderer=renderer)
        if screen.get("status") == "done":
            return list(screen.get("lines") or [])
        return list(screen.get("lines") or []) + [L.NOT_SETTLED.format(title=screen.get("title") or step_id)]

    def find_later(self) -> list[str]:
        """D165 and D172: Toolsmith finds the plan for her goal in the background, once the brain she picked is ready
        (or after :data:`FIND_WAIT_S`), and its card waits on Your turn and Builder. The lines that say so."""
        ts, goal = self.services.toolsmith, self.goal_text()
        if ts is None or not goal:
            return [L.DONE_PLAIN]
        if self.build_id():
            return [L.CARDS_WAITING]
        # D179: offline (her No, or the Bridge or Toolsmith's search off) is said, never a silent empty plan.
        # Nothing here opens anything: with the Bridge closed every search is refused on this computer.
        offline = self.online_now() is False
        self._finding("looking", L.FINDING_NOW_OFFLINE if offline else L.FINDING_NOW, offline=offline)
        self.drop_task("find:" + goal)
        self.task("find:" + goal, self._find_said)
        return [L.FINDING_LATER_OFFLINE if offline else L.FINDING_LATER]

    def online_now(self) -> bool | None:
        """May Toolsmith's search go out now (the Bridge open and its search on)? None: this Core can't say."""
        on = getattr(self.services.bridge, "search_on", None)
        if not callable(on):
            return None
        try:
            return bool(on())
        except Exception:  # noqa: BLE001 - can't tell is offline: only words and Home's banner depend on it
            return False

    def online_answer(self) -> str | None:
        """Her own answer to "go online?" (D179): ``search`` or ``closed``, or None while she has not picked."""
        got = (self._progress().get("online") or {}).get("answer")
        return got if got in ("search", "closed") else None

    def record_online(self, answer: str, renderer: str) -> None:
        prog = self._progress()
        prog["online"] = {"answer": answer, "at": _now(), "by": renderer}
        self._save(prog)

    def note(self, key: str, value: Any) -> None:
        prog = self._progress()
        prog.setdefault("notes", {})[key] = value
        self._save(prog)

    def find_again(self) -> dict:
        """Home's Try again and "Let it go online and look again" (``POST /v1/wizard/find``): the finding once more.
        While one still runs it is not started twice: if the Bridge now lets Toolsmith search, that finding searches
        when it gets there, so it is no longer said as offline."""
        if (self._progress().get("finding") or {}).get("state") == "looking":
            if self.online_now():
                prog = self._progress()
                prog["finding"].update(offline=False, line=L.FINDING_NOW)
                self._save(prog)
            return self.overview().get("finding") or {}
        prog = self._progress()
        prog.pop("build", None)
        self._save(prog)
        self.find_later()
        return self.overview().get("finding") or {}

    def _finding(self, state: str, line: str, offline: bool | None = None) -> None:
        prog = self._progress()
        was = prog.get("finding") if isinstance(prog.get("finding"), dict) else {}
        prog["finding"] = {"state": state, "line": line, "at": _now(),
                           "offline": bool(was.get("offline")) if offline is None else bool(offline)}
        self._save(prog)

    def _find_said(self) -> None:
        """:meth:`_find`, with what happened kept for Home: looking, done (the plan card is up), or failed and why."""
        try:
            why = self._find()
        except Exception as exc:  # noqa: BLE001 - said plainly on Home, with Try again
            why = str(exc) or exc.__class__.__name__
        offline = bool((self._progress().get("finding") or {}).get("offline"))
        if why:
            self._finding("failed", L.FINDING_FAILED.format(why=why))
        else:
            self._finding("done", L.CARDS_WAITING_OFFLINE if offline else L.CARDS_WAITING)

    def _find(self) -> str:
        """The finding itself. "" when the plan is made, else why not."""
        ts, goal = self.services.toolsmith, self.goal_text()
        state = GoalStep(self)._state()
        for _ in range(int(FIND_WAIT_S // 5)):
            if state.get("state") not in ("not_downloaded", "loading"):
                break
            self.sleep(5.0)
            state = GoalStep(self)._state()
        result = ts.interpret(goal, state.get("state") == "ready") or {}
        build = result.get("build")
        if not build or not result.get("jobs"):
            return L.FINDING_NO_JOBS
        self.set_build(build)
        project = str(self.answers_of("more").get("project") or "").strip()
        if project:
            got = ts.plan(build, project) or {}
            if got.get("build"):
                self.set_build(got["build"])
                build = got["build"]
        else:
            start = getattr(ts, "plan_start", None)
            for _ in range(int(FIND_WAIT_S // 5)):     # the card is made when the plan is ready
                if not callable(start) or (start(build) or {}).get("ready", True):
                    break
                self.sleep(5.0)
        plan = ts.plan(build) or {}
        return "" if plan.get("summary") else " ".join(str(x) for x in plan.get("items") or [])[:300] or L.FINDING_NO_PLAN

    # -- slow parts -------------------------------------------------------------
    def task(self, key: str, fn: Callable[[], Any]) -> "Task":
        """*fn* once per *key*, in the background; waits up to ``quick_s`` for it first. A step whose part is
        slow (the brain's first answer) answers ``working`` meanwhile, so both renderers show a line."""
        with self._tasks_lock:
            t = self._tasks.get(key)
            if t is None:
                t = self._tasks[key] = Task(fn)
        t.done_event.wait(self.quick_s)
        return t

    # -- the brain's ideas for the bot's name and look (one small JSON ask) ----------
    def goal_text(self) -> str:
        return " ".join(str(self.answers_of("goal").get("goal") or self.preset.get("goal") or "").split())

    def ideas_task(self) -> "Task | None":
        """The one ask for names and a look, from her goal, in the background. None when there is no goal or no
        brain to ask (the name is then Puff, the look puff)."""
        goal, ask = self.goal_text(), getattr(self.services, "brain", None)
        if not goal or not callable(ask):
            return None
        return self.task("ideas:" + goal, lambda: ask_ideas(ask, goal))

    def ideas(self) -> dict:
        """``{"names": [up to 3], "theme": id or None, "asked": bool}``; empty when the brain was not asked, has
        not answered, or answered something that can't be used."""
        t = self.ideas_task()
        if t is None or not t.done or t.error is not None or not isinstance(t.result, dict):
            return {"names": [], "theme": None, "asked": False}
        return dict(t.result, asked=True)

    def drop_task(self, key: str) -> None:
        with self._tasks_lock:
            self._tasks.pop(key, None)

    # -- files ----------------------------------------------------------------
    @property
    def settings(self) -> Path:
        return self.state / "settings"

    def read_setting(self, name: str, default: Any = None) -> Any:
        return jsonfile.read(self.settings / name, default)

    def write_setting(self, name: str, data: Any) -> None:
        jsonfile.write(self.settings / name, data)

    def _progress(self) -> dict:
        data = jsonfile.read(self.settings / "wizard.json", {})
        data.setdefault("steps", {})
        data.setdefault("partial", {})
        data.setdefault("answers", {})
        data.setdefault("complete", False)
        return data

    def _save(self, prog: dict) -> None:
        jsonfile.write(self.settings / "wizard.json", prog)

    def build_id(self) -> str | None:
        return self._progress().get("build")

    def set_build(self, build: str) -> None:
        prog = self._progress()
        prog["build"] = build
        self._save(prog)

    def answers_of(self, step_id: str) -> dict:
        prog = self._progress()
        return {**prog["answers"].get(step_id, {}), **prog["partial"].get(step_id, {}).get("answers", {})}

    # -- the step list --------------------------------------------------------
    def step(self, step_id: str) -> dict:
        for s in self.steps:
            if s["id"] == step_id:
                return s
        raise KeyError(step_id)

    def overview(self) -> dict:
        prog = self._progress()
        rows = [{"id": s["id"], "title": s["title"], "required": bool(s.get("required")),
                 "state": prog["steps"].get(s["id"], {}).get("state", "todo")} for s in self.steps]
        for r, s in zip(rows, self.steps):
            if s.get("behind"):
                r["behind"] = s["behind"]           # opened from that step's Change, never walked in order (D172)
        current = next((r["id"] for r in rows if r["state"] not in ("done", "not_built") and not r.get("behind")), None)
        out = {"steps": rows, "current": current, "complete": bool(prog["complete"]), "platform": self.platform}
        if isinstance(prog.get("finding"), dict):     # D172: the finding after Finish, for Home's one line
            out["finding"] = dict(prog["finding"])
        return out

    def next_step(self, step_id: str) -> str | None:
        """The step after this one: a step opened from the plan screen goes back there (D172)."""
        here = self.step(step_id)
        if here.get("behind"):
            return here["behind"]
        ids = [s["id"] for s in self.steps if not s.get("behind")]
        i = ids.index(step_id)
        return ids[i + 1] if i + 1 < len(ids) else None

    def hook(self, step_id: str) -> "StepHooks":
        return self.hooks.get(step_id) or StepHooks(self)

    # -- one call for both renderers -----------------------------------------
    def submit(self, step_id: str, answers: dict | None = None, renderer: str = "browser") -> dict:
        step = self.step(step_id)
        renderer = renderer if renderer in ("browser", "terminal") else "browser"
        incoming = dict(answers or {})
        hook = self.hook(step_id)
        live = hook.live(step, incoming, renderer)
        if live is not None:
            return self._finish_screen(step, live, renderer)
        prog = self._progress()
        if not incoming and prog["steps"].get(step_id, {}).get("state") == "done":
            prog["partial"].pop(step_id, None)          # a done step opened again starts over
            self._save(prog)
            prog = self._progress()
        part = prog["partial"].setdefault(step_id, {"answers": {}, "settled": []})
        known: dict = dict(part["answers"])
        settled: list = list(part["settled"])
        lines: list[str] = []
        screen: dict[str, Any] = {"step": step_id, "title": step["title"], "lines": lines}

        stop = hook.before(step, known)
        if stop is not None:
            return self._finish_screen(step, stop, renderer)
        if not incoming:
            # What the step shows comes on its opening screen only: a later screen (after an answer) is added
            # under it on the page, so the same lines would show again (the plan summary twice, lane I4a).
            lines.extend(hook.view_lines(step, known))

        for field in step["fields"]:
            fid = field["id"]
            if not hook.wanted(field, known):       # nothing to ask this time (an offer field with no offers)
                incoming.pop(fid, None)
                known.pop(fid, None)
                if fid in settled:
                    settled.remove(fid)
                continue
            if not visible(field, known):
                if fid in incoming:
                    lines.append(self._not_used(step, field, incoming[fid], known))
                    incoming.pop(fid)
                known.pop(fid, None)
                if fid in settled:
                    settled.remove(fid)
                continue
            if fid in settled:
                continue
            if fid not in incoming and field["type"] in CHOICE_TYPES and not field.get("no_default"):
                only = self.options(step, field, known) or []
                if len(only) == 1:                      # one option is no question (D172): it is taken and shown
                    incoming[fid] = only[0]["value"]
            if self._cannot_keep(step, field):
                lines.append(hook.cannot_keep_line(field, known))
                continue
            if fid not in incoming:
                if field["type"] == "show_once":         # made by an earlier answer (the PIN)
                    continue
                return self._ask(step, field, known, settled, lines, renderer, prog, screen)
            value = incoming.pop(fid)
            try:
                result = self._take(step, field, value, known, renderer, lines)
            except Ask as err:
                back = next((f for f in step["fields"] if f["id"] == err.again), None) if err.again else None
                if back is not None:                      # the questions after it hang on its answer
                    later = [f["id"] for f in step["fields"][step["fields"].index(back):]]
                    settled = [s for s in settled if s not in later]
                self._store(prog, step_id, known, settled)
                return self._ask(step, back or field, known, settled, lines, renderer, prog, screen, error=str(err))
            settled.append(fid)
            if result and result.get("show"):
                shown = result["show"]
                if field["type"] == "secret_confirm":   # a new code: it still has to be typed back
                    settled.remove(fid)
                if shown["field"] not in settled:
                    settled.append(shown["field"])
                self._store(prog, step_id, known, settled)
                screen["status"] = "show"
                line = L.SHOWN_ONCE_TERMINAL if renderer == "terminal" else L.SHOWN_ONCE
                screen["show"] = {"field": shown["field"], "value": shown["value"],
                                  "line": f"{L.OLD_CODE_GONE} {line}" if shown.get("replaces") else line}
                nxt = self._next_unsettled(step, known, settled)
                screen["answered"] = self._answered(step, known, settled)
                screen["field"] = self.resolve(step, nxt, known, renderer) if nxt else None
                return screen
            if result and result.get("clear"):
                screen["clear"] = True
                lines.append(L.CLEARED[renderer])

        for fid, value in incoming.items():           # answers for fields this step does not have
            lines.append(f"This step has no question {fid}, so that answer was not used.")
        self._store(prog, step_id, known, settled)
        result = hook.finish(step, known, renderer)
        result["lines"] = lines + result.get("lines", [])
        return self._finish_screen(step, result, renderer, answered=self._answered(step, known, settled),
                                   clear=screen.get("clear"))

    # -- pieces of submit -------------------------------------------------------
    def _store(self, prog: dict, step_id: str, known: dict, settled: list) -> None:
        prog["partial"][step_id] = {"answers": known, "settled": settled}
        self._save(prog)

    def _next_unsettled(self, step: dict, known: dict, settled: list) -> dict | None:
        for field in step["fields"]:
            if visible(field, known) and field["id"] not in settled and field["type"] != "show_once" \
                    and not self._cannot_keep(step, field) and self.hook(step["id"]).wanted(field, known):
                return field
        return None

    def _ask(self, step, field, known, settled, lines, renderer, prog, screen, error=None) -> dict:
        self._store(prog, step["id"], known, settled)
        screen.update(status="ask", field=self.resolve(step, field, known, renderer),
                      answered=self._answered(step, known, settled))
        if error:
            screen["error"] = error
            if error == L.NEW_CODE_LOCKED_HERE:
                screen["unlock"] = True                 # D172: the window asks for the PIN itself, on the vault route
        # The code was shown on an earlier screen. A hook's own label means this question asks something else now.
        if field["type"] == "secret_confirm" and known.get("_shown_before") \
                and not self.hook(step["id"]).label(field, known):
            screen["lines"].append(L.CODE_LOST)
        return screen

    def _finish_screen(self, step, result, renderer, answered=None, clear=None) -> dict:
        status = result.get("status", "done")
        sid = step["id"]
        prog = self._progress()
        if status == "open":                            # D172: Change on the plan screen; it asks again after
            prog["partial"].pop(sid, None)
            self._save(prog)
        if status in ("done", "not_built", "waiting"):
            prog["steps"][sid] = {"state": status, "at": _now(), "by": renderer}
            if status == "done":
                part = prog["partial"].pop(sid, None) or {}
                answers = {k: v for k, v in part.get("answers", {}).items() if not k.startswith("_")}
                prog["answers"][sid] = answers
            self._save(prog)
            self._publish(sid, status)
        out = {"status": status, "step": sid, "title": step["title"], "lines": result.get("lines", []),
               "answered": answered or [], "next": self.next_step(sid)}
        for key in ("lane", "jobs", "field", "poll_s", "asked", "error", "summary", "alive", "repeat", "vault", "open", "unlock"):
            if key in result:
                out[key] = result[key]
        if clear:
            out["clear"] = True
        return out

    def _publish(self, step_id: str, state: str) -> None:
        if self.bus is None:
            return
        from ..bus import BUS_SOURCE
        self.bus.publish(self.bus.message("wizard.progress", {"step": step_id, "state": state}, BUS_SOURCE))

    def _cannot_keep(self, step: dict, field: dict) -> bool:
        """A vault secret outside the vault step is asked only while the vault can keep it (D36(a))."""
        if field["type"] != "secret" or step["id"] == "vault":
            return False
        if not str(field.get("home", "")).startswith("vault:"):
            return False
        vault = self.services.vault
        return vault is None or vault.status() not in ("open", "locked")

    def _not_used(self, step: dict, field: dict, value: Any, known: dict) -> str:
        noun = field["id"].replace("_", " ")
        picked = []
        for other in (field.get("show_when") or {}):
            src = next((f for f in step["fields"] if f["id"] == other), None)
            label = self._option_label(step, src, known.get(other), known) if src else None
            picked.append(label or str(known.get(other)))
        why = f"You picked {' and '.join(picked)}, so" if picked else "So"
        if field["type"] in SECRET_TYPES:
            return f"{why} the {noun} you typed was not used, and BuildBot did not keep it."
        return f"{why} the {noun} you typed ({value}) was not used."

    def _option_label(self, step: dict, field: dict, value: Any, known: dict) -> str | None:
        for opt in self.options(step, field, known, saved=True) or []:
            if opt["value"] == value:
                return opt["label"]
        return None

    def options(self, step: dict, field: dict, known: dict, *, saved: bool = False) -> list[dict] | None:
        """What she may pick. An option marked ``hidden`` is never offered or taken (D109); *saved* adds it back, so
        an answer saved before it was hidden still has its words."""
        given = self.hook(step["id"]).options(field, known)
        if field["type"] not in CHOICE_TYPES:
            return given if field["type"] == "text" else None     # a text field's suggestions (the name)
        if given is None:
            given = [o if isinstance(o, dict) else {"value": o, "label": str(o)} for o in field.get("options", [])]
        return given if saved else [o for o in given if not o.get("hidden")]

    def resolve(self, step: dict, field: dict, known: dict, renderer: str) -> dict:
        hook = self.hook(step["id"])
        hints = L.HINT[renderer]
        out = {"id": field["id"], "type": field["type"],
               "label": hook.label(field, known) or field.get("label", field["id"]),
               "help": hook.help(field, known) or field.get("help", ""),
               "required": field.get("required", True) is not False,
               "hidden": field["type"] in SECRET_TYPES}
        board = None
        ex = example(field, self.platform, board)
        if ex:
            out["example"] = ex
            out["example_line"] = f"For example: {ex}"
        if field.get("suggestions"):                   # D172: tap one to fill the box (the browser); said once here
            out["suggestions"] = [str(x) for x in field["suggestions"]]
            out.setdefault("example_line", "For example: " + "; ".join(out["suggestions"]))
        if field.get("collapsed"):                     # D172: the pick is shown, the list behind Change
            out["collapsed"] = True
        default = hook.default(field, known)
        opts = self.options(step, field, known)
        extra = hook.extra(field, known)
        if extra:
            out.update(extra)                          # D179: the plan screen's rows, drawn by both renderers
        if field.get("no_default"):
            out["no_default"] = True
        if opts is not None:
            out["options"] = opts
            if default is None and opts and not field.get("no_default"):
                default = next((o["value"] for o in opts if o.get("note", "").startswith("Recommended")),
                               opts[0]["value"])
        if default is not None:
            out["default"] = default
        if field["type"] in CHOICE_TYPES:
            label = next((o["label"] for o in opts or [] if o["value"] == default), None)
            out["hint"] = hints["choice"].format(default=label) if label else hints["choice_nodefault"]
        elif opts and default not in (None, ""):          # suggestions she may pick, or type her own
            out["hint"] = hints["suggest"].format(default=default)
        elif field["type"] == "confirm":
            out["hint"] = hints["confirm"]
        elif out["hidden"]:
            # An optional key (D93): hidden, and Enter (or an empty box) skips it.
            skip = "" if out["required"] else hints["skip"]
            out["hint"] = " ".join(h for h in (hints["hidden"], skip) if h)
        elif default not in (None, ""):
            out["hint"] = hints["use"].format(default=default)
            # The hint names the exact value Enter uses; a general example next to it would name another
            # folder (the data folder's example has no bot name in it, while Enter adds it).
            out.pop("example", None)
            out.pop("example_line", None)
        elif not out["required"]:
            out["hint"] = hints["skip"]
        else:
            out["hint"] = ""
        if field["type"] == "confirm" and default is False and renderer == "terminal":
            out["hint"] = L.CONFIRM_NO_HINT
        return out

    def _answered(self, step: dict, known: dict, settled: list) -> list[dict]:
        out = []
        for field in step["fields"]:
            fid = field["id"]
            if fid not in settled or not visible(field, known):
                continue
            if field["type"] in SECRET_TYPES:
                shown = L.SHOWN_SKIPPED if known.get(f"_{fid}_skipped") else L.SHOWN_SECRET
            elif field["type"] == "show_once":
                shown = L.SHOWN_ONCE_DONE
            elif field["type"] in CHOICE_TYPES:
                shown = self._option_label(step, field, known.get(fid), known) or str(known.get(fid, ""))
            elif field["type"] == "confirm":
                shown = "Yes" if known.get(fid) else "No"
            else:
                shown = "" if known.get(fid) in (None, "") else str(known.get(fid))
            out.append({"field": fid, "label": self.hook(step["id"]).label(field, known) or field.get("label", fid),
                        "shown": shown})
        return out

    def _take(self, step: dict, field: dict, value: Any, known: dict, renderer: str, lines: list) -> dict | None:
        """Check one answer and use it. Raises :class:`Ask` to ask again."""
        hook = self.hook(step["id"])
        kind = field["type"]
        required = field.get("required", True) is not False
        if kind in ("secret", "secret_confirm"):
            if not isinstance(value, str) or not value.strip():
                if kind == "secret" and not required:     # an optional key (D93): Enter skips, nothing is kept
                    known[f"_{field['id']}_skipped"] = True
                    known.pop(f"_{field['id']}_kept", None)
                    return None
                raise Ask(L.NEEDED)
            try:
                value.encode("utf-8")
            except UnicodeError:                          # a lone surrogate: wrong input, never a raw error
                raise Ask(L.CANT_READ) from None
            known.pop(f"_{field['id']}_skipped", None)
            if kind == "secret_confirm":
                return hook.confirm(field, value.strip(), known, renderer)
            handled = hook.on_secret(field, value.strip(), known, lines)
            return handled if handled is not None else self.keep_secret(field, value.strip(), known, lines)
        if kind == "show_once":
            return None
        if isinstance(value, str):
            value = value.strip()
        if value in (None, "") and (kind != "confirm" or hook.default(field, known) is not None):
            default = hook.default(field, known)
            if default not in (None, "") or kind == "confirm":
                value = default
            elif field.get("no_default"):                 # D179: only her own pick answers it, never Enter
                raise Ask(L.PICK_ONE)
            elif kind in CHOICE_TYPES:
                opts = self.options(step, field, known) or []
                if not opts:
                    raise Ask(L.PICK_ONE)
                value = next((o["value"] for o in opts if o.get("note", "").startswith("Recommended")),
                             opts[0]["value"])
            elif required:
                raise Ask(L.NEEDED)
            else:
                known[field["id"]] = ""
                return None
        if kind in CHOICE_TYPES:
            opts = self.options(step, field, known) or []
            if value not in [o["value"] for o in opts]:
                raise Ask(L.PICK_ONE)
        elif kind == "confirm":
            if isinstance(value, bool):
                pass
            elif str(value).strip().lower() in ("yes", "y", "true", "1"):
                value = True
            elif str(value).strip().lower() in ("no", "n", "false", "0"):
                value = False
            else:
                raise Ask(L.YES_OR_NO)
        elif kind == "number":
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise Ask(L.A_NUMBER) from None
            if value < 0:
                raise Ask(L.A_NUMBER)
        elif kind == "path":
            try:
                value = expand_path(value, self.platform, self.env)
            except PathError as exc:
                raise Ask(str(exc)) from None
            lines.append(f"Using {value}")
            service = synced_folder(value)
            if service:
                lines.append(f"{value} is inside {service}, which copies it to the internet. "
                             f"Pick a folder outside {service} to keep it on this computer.")
        hook.check(field, value, known)
        known[field["id"]] = value
        return None

    def keep_secret(self, field: dict, value: str, known: dict, lines: list) -> None:
        """File a secret at its home: the vault when open, the vault inbox while locked (D36(a))."""
        home = str(field.get("home", ""))
        home = re.sub(r"<([a-z]+)-id>", lambda m: str(known.get(m.group(1), m.group(0))), home)
        vault = self.services.vault
        if vault is None:
            raise Ask("BuildBot can't keep this yet (the vault is not built), so it was not taken. "
                      + L.NOT_BUILT)
        name = home.split(":", 1)[1] if home.startswith("vault:") else home
        status = vault.status()
        if status == "open":
            vault.put_secret(name, value)
            lines.append("Your key is saved in your vault.")
        elif status == "locked" or home.startswith("package:"):
            vault.deposit(name, value)
            lines.append("Your key is sealed in your vault. BuildBot files it the next time you unlock.")
        else:
            raise Ask("Set up the vault first, so this has a safe home.")
        known[f"_{field['id']}_kept"] = "vault" if status == "open" else "inbox"
        return None


class StepHooks:
    """What a step does beyond asking its fields. The default: keep the answers, done."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine

    def before(self, step: dict, known: dict) -> dict | None:
        return None

    def live(self, step: dict, incoming: dict, renderer: str) -> dict | None:
        """A step that runs by itself (the build): the whole screen, or None for the usual fields."""
        return None

    def view_lines(self, step: dict, known: dict) -> list[str]:
        return []

    def extra(self, field: dict, known: dict) -> dict | None:
        """More for this question's screen (D179: the plan screen's ``plan``), or None."""
        return None

    def options(self, field: dict, known: dict) -> list[dict] | None:
        return None

    def wanted(self, field: dict, known: dict) -> bool:
        """False leaves the field out this time (there is nothing to ask), the way ``show_when`` does."""
        return True

    def help(self, field: dict, known: dict) -> str | None:
        """The field's help said with what only this computer knows, or None for the package's own words."""
        return None

    def label(self, field: dict, known: dict) -> str | None:
        return None

    def default(self, field: dict, known: dict) -> Any:
        return None

    def check(self, field: dict, value: Any, known: dict) -> None:
        return None

    def cannot_keep_line(self, field: dict, known: dict) -> str:
        return f"{field.get('label', field['id'])}: set up the vault first, so it has a safe home. This was not asked."

    def on_secret(self, field: dict, value: str, known: dict, lines: list) -> dict | None:
        return None

    def confirm(self, field: dict, value: str, known: dict, renderer: str) -> dict | None:
        return None

    def finish(self, step: dict, known: dict, renderer: str) -> dict:
        return {"status": "done", "lines": []}

    def not_built(self, lane: str, line: str | None = None) -> dict:
        return {"status": "not_built", "lane": lane, "lines": [line or L.NOT_BUILT]}


class ScanStep(StepHooks):
    def scan(self) -> tuple[dict, str | None]:
        """This computer's census and the model slot's look for Ollama, kept in ``settings/hardware.json``. The
        built-in wizard has no scan step since D172: the brain step runs this silently, before its question."""
        census = self.e.census_fn()
        found = self._runtime()
        if found is not None:
            census.setdefault("programs", {})["ollama_address"] = found
        self.e.write_setting("hardware.json", census)
        return census, found

    def finish(self, step, known, renderer):
        census, found = self.scan()
        out = [L.FIRST_LOOK] + brain_look(census)            # D205: the same plain words as the brain step
        if found:
            out.append(L.OLLAMA_FOUND.format(address=found))
        elif found is not None:
            out.append(L.OLLAMA_NOT_FOUND)
        return {"status": "done", "lines": out}

    def _runtime(self) -> str | None:
        """The model slot's own look for a running Ollama (it keeps the address); None when it can't look."""
        find = getattr(self.e.services.models, "find_runtime", None)
        if not callable(find):
            return None
        try:
            return str(find() or "")
        except Exception:  # noqa: BLE001 - not found is said plainly
            return ""


_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-_]?"
                      r"|\x9b[0-?]*[ -/]*[@-~]?|[\x90\x98\x9d\x9e\x9f][^\x07\x9c\x1b]*(?:\x07|\x9c|\x1b\\)?")
#: Control characters, and the invisible ones that turn or hide text (bidirectional marks, zero-width characters).
_CONTROLS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def _plain(text: Any) -> str:
    """A string the computer reported (a processor's or a card's name), safe to print: escape sequences and
    control characters taken out, spaces tidied."""
    return " ".join(_CONTROLS.sub("", _ESCAPES.sub("", str(text or ""))).split())


def _num(value: Any, above_zero: bool = False) -> float | None:
    """A size or count from the census (a number, or digits stored as text). Not a finite number, below zero, or
    (*above_zero*) zero: None, said as not read."""
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value.strip() if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n) or n < 0 or (above_zero and n == 0):
        return None
    return n


def brain_look(census: dict) -> list[str]:
    """D205: what the census found, in plain words for the brain step. Hardware only: sizes and model names, never a
    path. Something not read is said as not read, with no promise of a question. The census itself is unchanged
    (other code reads it); only these words are the wizard's."""
    census = census if isinstance(census, dict) else {}

    def part(key: str) -> dict:
        got = census.get(key)
        return got if isinstance(got, dict) else {}

    mem, cpu, acc, disk, soc = part("memory"), part("cpu"), part("accelerator"), part("disk"), part("soc")

    def said(part: dict) -> str:
        return L.LOOK_YOU_SAID if part.get("source") == "stated" else ""

    out = []
    ram = _num(mem.get("total_gb"), above_zero=True)
    out.append(L.LOOK_MEMORY.format(gb=ram) + said(mem) if ram is not None else "Memory: " + L.NOT_READ)
    model, cores = _plain(cpu.get("model")), _num(cpu.get("logical_cores"), above_zero=True)
    whole = cores is not None and cores == int(cores)
    parts = [x for x in (model, L.LOOK_CORES.format(cores=int(cores)) if whole else "") if x]
    out.append(L.LOOK_PROCESSOR.format(model=", ".join(parts)) + said(cpu) if parts else "Processor: " + L.NOT_READ)
    if soc.get("is_jetson") and _plain(soc.get("model")):
        out.append(L.LOOK_BOARD.format(model=_plain(soc.get("model"))))
    kind, name, vram = acc.get("kind"), _plain(acc.get("name")), _num(acc.get("vram_gb"), above_zero=True)
    if kind == "nvidia_dgpu":
        name = name or "an NVIDIA card"
        out.append(L.LOOK_GPU.format(name=L.LOOK_GPU_MEMORY.format(name=name, gb=vram) if vram else name) + said(acc))
    elif kind in ("jetson_integrated", "apple_silicon"):
        out.append(L.LOOK_GPU_SHARED.format(name=name or "built in") + said(acc))
    elif kind == "none":
        out.append(L.LOOK_GPU_NONE)
    else:
        out.append(L.LOOK_GPU_UNKNOWN)
    free, total = _num(disk.get("free_gb")), _num(disk.get("total_gb"), above_zero=True)
    out.append(L.LOOK_DISK.format(free=free, total=total) if free is not None and total is not None and free <= total
               else "Free disk space: " + L.NOT_READ)
    room = _num(census.get("model_budget_gb"), above_zero=True)
    if room is not None:
        out.append(L.LOOK_ROOM.format(gb=room))
    for note in census.get("notes") or []:
        plain = next((v for k, v in L.LOOK_NOTES.items() if str(note).startswith(k)), None)
        if plain and plain not in out:
            out.append(plain)
    return out


class BrainStep(StepHooks):
    def _census(self) -> dict:
        census = self.e.read_setting("hardware.json")
        if not census:
            census, _found = ScanStep(self.e).scan()      # D172: the scan runs silently, here
        return census

    def _fit(self) -> dict:
        """L2's ``fit(census)``: ``{options, recommended, already_here, too_big, message}``."""
        out = self.e.services.models.fit(self._census())
        return out if isinstance(out, dict) else {}

    def _menu(self) -> list[dict]:
        """The fit's options, in the words this step shows: name, title, size_gb, installed, reason."""
        rows = []
        for o in self._fit().get("options") or []:
            if not isinstance(o, dict) or not (o.get("id") or o.get("name")):
                continue
            rows.append({"name": str(o.get("id") or o.get("name")),
                         "title": o.get("label") or o.get("title") or str(o.get("id") or o.get("name")),
                         "size_gb": o.get("disk_gb") if o.get("disk_gb") is not None else o.get("size_gb"),
                         "installed": bool(o.get("installed")), "recommended": bool(o.get("recommended")),
                         "reason": o.get("reason") or "", "warning": o.get("warning") or ""})
        return rows

    def _here(self) -> dict | None:
        """The model the Enter (or Next) default is: the Recommended one when it is already downloaded, else
        the strongest model already here that fits (the menu is strongest first). None when none is here.
        A download is never the default while a model that fits is already on this computer."""
        menu = self._menu()
        rec = next((m for m in menu if m.get("recommended")), None)
        if rec is not None and rec.get("installed"):
            return rec
        return next((m for m in menu if m.get("installed")), None)

    def view_lines(self, step, known):
        if self.e.services.models is None:
            return []
        # D205: what this computer has, above the pick (hardware only, in plain words: brain_look), then the fit's
        # own recommendation, never a claim the fit does not make.
        census = self._census()
        out = [L.BRAIN_LOOK] + brain_look(census)
        fit = self._fit()
        rec = next((m for m in self._menu() if m.get("recommended")), None)   # the pick its row calls Recommended
        if rec is not None:
            out.append(L.BRAIN_LOOK_FIT.format(model=_plain(rec.get("title") or rec["name"])))
            disk = census.get("disk") if isinstance(census.get("disk"), dict) else {}
            free, total, need = _num(disk.get("free_gb")), _num(disk.get("total_gb")), _num(rec.get("size_gb"))
            free = free if free is not None and (total is None or free <= total) else None
            if not rec.get("installed") and free is not None and need is not None and free < need:
                out.append(L.BRAIN_LOOK_DISK.format(need=need, free=free))
        if (census.get("programs") or {}).get("ollama_address") == "":
            out.append(L.OLLAMA_NOT_FOUND)               # the scan looked and found none: said before the pick
        message = str(fit.get("message") or "")
        if message:
            plain = next((v for k, v in L.LOOK_FIT_MESSAGES.items() if message.startswith(k)), None)
            if plain is None:
                out.append(message)
            else:                                      # what she can do, as this screen really is
                out.append(plain + " " + (L.LOOK_TYPE_NAME if not self._menu() else L.LOOK_PICK_OTHER))
        return out                  # D180: the pick's own row says Recommended and already here or its size

    def default(self, field, known):
        if field["id"] != "model":
            return None
        here = self._here()
        return here["name"] if here is not None else None

    def before(self, step, known):
        if self.e.services.models is None:
            return self.not_built("L2", "Picking the brain is not built yet, so this step waits for it.")
        return None

    def options(self, field, known):
        if field["id"] != "model":
            return None
        out = []
        for m in self._menu():
            # D180: one line, "Recommended" and either already here or the download's size; the warning stays.
            where = L.BRAIN_HERE if m.get("installed") else f"{m['size_gb']:g} GB download" if m.get("size_gb") else ""
            said = ", ".join(x for x in ("Recommended" if m.get("recommended") else "", where) if x)
            note = [said[:1].upper() + said[1:] + "."] if said else []
            if m.get("warning"):
                note.append(m["warning"])
            # Why it fits, behind Change in the window and after the note in the terminal: the reason without its
            # "Recommended: <name> (<size>)." head, which the label and the note say already.
            why, head = str(m.get("reason") or ""), f"Recommended: {m.get('title') or m['name']} ("
            if why.startswith(head) and ")." in why:
                why = why.split(").", 1)[1].strip()
            out.append({"value": m["name"], "label": m.get("title") or m["name"], "note": " ".join(note),
                        **({"why": why} if why else {})})
        out.append({"value": "other", "label": "Use another model",
                    "note": "Any model name on this computer's Ollama. A hosted (cloud) model is not used here."})
        return out

    def check(self, field, value, known):
        """Lane I17: the brain runs on this computer. A name that is not a local Ollama model (a cloud tag, a
        slash, an address) is refused, and so is one Ollama itself says is hosted."""
        if field["id"] != "other":
            return
        from ..zone2 import roles
        said = roles.name_problem(str(value or ""))
        if said:
            raise Ask(said)
        if ollama.only_model() and str(value).strip() != ollama.only_model():
            raise Ask(ollama.ONLY_LINE.format(only=ollama.only_model(), model=str(value).strip()))
        remote = getattr(self.e.services.models, "is_remote", None)
        if callable(remote) and remote(str(value).strip()):
            raise Ask(roles.NOT_LOCAL.format(model=str(value).strip()))

    def finish(self, step, known, renderer):
        name = known.get("other") if known.get("model") == "other" else known.get("model")
        row = next((m for m in self._menu() if m["name"] == name), {"name": name, "title": name})
        # settings\model.json is lane L2's one model setting: keep its fields, add the choice.
        record = self.e.read_setting("model.json", {})
        record = dict(record) if isinstance(record, dict) else {}
        record.update({"name": name, "chosen_at": _now(), "by": "wizard"})
        if known.get("model") == "other":
            record["other"] = name                # the one model outside the catalog a role may use (lane I17)
        self.e.write_setting("model.json", record)
        choose = getattr(self.e.services.models, "choose", None)
        if callable(choose):
            choose(name)                          # lane L2: zone2.settings.save(model=name)
        title = row.get("title") or name
        # D180: one line, said on the next screen only (setup.js)
        if row.get("installed"):
            out = [f"Your bot's brain: {title}, {L.BRAIN_HERE}."]
        elif ollama.only_model():
            out = [ollama.NO_PULL_LINE.format(only=ollama.only_model(), model=name)]
        elif callable(getattr(self.e.services.models, "pull", None)):
            said = self.e.services.models.pull(name)       # X12 refused the address: the plain refusal
            size = f" ({row['size_gb']:g} GB)" if row.get("size_gb") else ""
            out = [said] if isinstance(said, str) and said else \
                [f"Downloading {title}{size} in the background. You can go on while it downloads."]
        else:
            out = [f"Starting the download of {title} from here is not built yet. For now, run: ollama pull {name}"]
        return {"status": "done", "lines": out}


class VaultStep(StepHooks):
    def label(self, field, known):
        if field["id"] == "pin" and known.get("where") == "existing":
            return "Type your vault's PIN"         # opening a vault: no new PIN is picked here
        if field["id"] == "recovery_confirm" and self._new_code_pin:
            return "Type your vault's PIN"         # she typed new: this answer is the PIN, not the code
        return None

    def options(self, field, known):
        """A bot with a vault comes back through this step by "A vault I already have", since a second vault is
        refused, so it keeps that choice. A new bot has nothing to open (D111)."""
        vault = self.e.services.vault
        if field["id"] != "where" or vault is None or vault.status() == "missing":
            return None
        return [{**o, "hidden": False} if o["value"] == "existing" else o for o in field.get("options", [])]

    def before(self, step, known):
        if self.e.services.vault is None:
            return self.not_built("L3", "The vault is not built yet, so the PIN and recovery code can't be set "
                                        "up yet. This step waits for it.")
        return None

    def default(self, field, known):
        if field["id"] == "data_folder":
            return default_data_folder(self.e.state, self.e.platform, self.e.env)
        if field["id"] == "knowledge_folder":             # Enter keeps where they are: with the data folder at first
            from ..zone1 import fetched
            return fetched.chosen(self.e.state) or known.get("data_folder") or self.default({"id": "data_folder"}, known)
        return None

    def help(self, field, known):
        if field["id"] != "knowledge_folder":
            return None
        from ..zone1 import fetched
        where = self.default(field, known)
        free = fetched.free_bytes(where) if where else None
        room = "" if free is None else f" Press Enter to keep them in {where}: {fetched.drive_of(where)} has " \
                                       f"{fetched.size_said(free)} free."
        return f"{field.get('help', '')}{room}"

    def check(self, field, value, known):
        if field["id"] != "knowledge_folder":
            return
        from ..zone1 import fetched, knowledge_folder
        from ..zone1.folders import canon
        data = known.get("data_folder") or self.default({"id": "data_folder"}, known)
        if value and data and canon(value) == canon(data):
            return                                        # the default place: books and downloads go with the data
        problem = knowledge_folder.problem(self.e.state, value, data=data)
        if problem:
            raise Ask(problem)

    def _knowledge_place(self, known, data_now, kept, out) -> dict:
        """Where books and downloads go: ``kept`` with its ``knowledge`` key as it should be. Files already kept
        are never left behind here: that is a move, with its own progress (``puffpai knowledge move``)."""
        from ..zone1 import fetched, knowledge_folder
        from ..zone1.folders import canon
        want = str(known.get("knowledge_folder") or "").strip()
        was = kept.get("knowledge") if isinstance(kept.get("knowledge"), str) else ""
        new = "" if not want or canon(want) == canon(data_now) else want
        if new and canon(new) != canon(was or data_now):
            problem = knowledge_folder.problem(self.e.state, new, data=data_now)
            if problem:
                out.append(f"{new} is not used for books and downloads: {problem}")
                new = was
        moved = (new or "") != (was or "") and (bool(was) or fetched.has_files(self.e.state))
        if moved:
            out.append(f"Your books and downloads stay where they are for now. To move them to {new or data_now}: "
                       f"puffpai knowledge move {new or 'default'}")
            new = was
        kept = {k: v for k, v in kept.items() if k != "knowledge"}
        if new:
            try:
                Path(new, "knowledge").mkdir(parents=True, exist_ok=True)
                knowledge_folder.write_marker(self.e.state, Path(new) / "knowledge")
            except OSError:
                out.append(f"{new} could not be used, so books and downloads go with your data folder.")
                new = ""
        if new:
            kept["knowledge"] = new
        where = new or data_now
        free = fetched.free_bytes(where)
        room = "" if free is None else f" ({fetched.size_said(free)} free)"
        out.append(f"Your books and downloads: {where}{room}")
        return kept

    def cannot_keep_line(self, field, known):
        return "The vault can't keep this yet, so it was not asked."

    def __init__(self, engine: "Engine") -> None:
        super().__init__(engine)
        # A new PIN waits here, in memory only (never in progress), until it is typed again; then it seals
        # the vault and is dropped. A step list with no "pin_again" field seals at the first PIN.
        self._pin: str | None = None
        # She typed new, so the next answer to the same hidden question is her PIN (D106). Only this yes or no is
        # kept, in memory: the PIN itself is used once and dropped, and a restart goes back to the code question.
        self._new_code_pin = False

    def on_secret(self, field, value, known, lines):
        if field["id"] not in ("pin", "pin_again"):
            return None
        vault = self.e.services.vault
        if field["id"] == "pin" and known.get("where") == "existing":
            # On a finished bot no wizard path opens a vault (D106): this route takes an owner API key, her unlock
            # does not. Settings says "Run any step again", so an open vault still goes on: PIN checked, nothing opened.
            finished = bool(self.e._progress().get("complete"))
            if finished and vault.status() != "open":
                raise Ask(L.SETUP_DONE_VAULT)
            try:
                (vault.confirm_open if finished else vault.open_existing)(known.get("folder"), value)
            except ValueError as exc:                   # no vault here (saved before D111): she can pick again
                raise Ask(str(exc), again="where" if vault.status() == "missing" else None) from None
            lines.append("Your vault is open.")
            return {}
        step = self.e.step("vault")
        confirm = any(f["id"] == "pin_again" and visible(f, known) for f in step["fields"])
        if field["id"] == "pin" and confirm:
            check = getattr(vault, "check_pin", None)
            problem = check(value) if callable(check) else ""
            if problem:
                raise Ask(problem)
            self._pin = value
            return {}
        if field["id"] == "pin_again":
            pin, self._pin = self._pin, None
            if pin is None:
                raise Ask(L.PIN_AGAIN_LOST, again="pin")
            if value != pin:
                raise Ask(L.PIN_MISMATCH, again="pin")
            value = pin
        try:
            code = vault.create(known.get("where", "here"), known.get("folder"), value)
        except ValueError as exc:
            if known.get("where") == "folder":          # saved before D109 hid it, and refused: she can pick again
                raise Ask(str(exc), again="where") from None
            raise Ask(str(exc), again="pin" if field["id"] == "pin_again" else None) from None
        known["_shown_before"] = True
        return {"show": {"field": "recovery", "value": code}}

    def confirm(self, field, value, known, renderer):
        vault = self.e.services.vault
        said_new = value.strip().lower() == "new"       # a code is 25 characters and a PIN at least 8: never "new"
        # The vault this setup made and has not had typed back yet: create sets this and a match clears it.
        finishing = bool(known.get("_shown_before")) and not self.e._progress().get("complete")
        if said_new or self._new_code_pin:
            problem = vault.new_code_problem()          # gone, unreadable or safe mode: not simply locked
            if problem:
                self._new_code_pin = False
                raise Ask(problem)
        if self._new_code_pin:
            if said_new:
                raise Ask(L.NEW_CODE_ASK_PIN if vault.status() == "open" else L.NEW_CODE_ASK_PIN_LOCKED)
            self._new_code_pin = False                  # one try: a wrong PIN goes back to the code question
            try:
                code = vault.rotate_recovery(value, may_open=finishing)
            except ValueError as exc:
                raise Ask(str(exc)) from None
            return {"show": {"field": "recovery", "value": code, "replaces": True}}
        if said_new:
            is_open = vault.status() == "open"
            if not is_open and not finishing:
                raise Ask(L.NEW_CODE_LOCKED_HERE if renderer == "browser" else L.NEW_CODE_LOCKED)
            self._new_code_pin = True
            raise Ask(L.NEW_CODE_ASK_PIN if is_open else L.NEW_CODE_ASK_PIN_LOCKED)
        try:
            matched = vault.test_recovery(value)
        except ValueError as exc:                       # too many tries: the vault's own wait, in plain words
            raise Ask(str(exc)) from None
        if not matched:
            raise Ask(L.CODE_MISMATCH)
        known.pop("_shown_before", None)
        return {"clear": True}

    def finish(self, step, known, renderer):
        if not any(f.get("id") == "data_folder" for f in step.get("fields") or []):
            return {"status": "done", "lines": [L.VAULT_READY]}   # D172: the folders are on the plan screen
        return self.folders(known)

    def folders(self, known) -> dict:
        # Every folder here goes through the one folder check (zone1.folders.folder_problem, lane I18f), the same
        # one Library.link and the Developer page use: never PuffPAI's own folder or a vault, nor one inside or
        # holding one. A refused folder is left out with a plain line; the step still finishes.
        from ..zone1.folders import canon, folder_problem
        out = []
        kept = jsonfile.read(self.e.settings / "folders.json", {})
        kept = kept if isinstance(kept, dict) else {}
        folder = known.get("data_folder") or self.default({"id": "data_folder"}, known)
        refused = folder_problem(self.e.state, folder, as_data=True) if folder else ""
        if refused:
            out.append(f"{folder} is not used as your data folder: {refused}")
            folder = None
        elif folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
        data_now = folder or kept.get("data") or str(self.e.state / "data")
        before = [p for p in kept.get("linked") or [] if isinstance(p, str) and p.strip()]
        seen = {canon(p) for p in before}
        linked, missing = [], []
        for part in re.split(r"[;\n]", str(known.get("linked") or "")):
            if not part.strip():
                continue
            try:
                path = expand_path(part, self.e.platform, self.e.env)
            except PathError as exc:
                out.append(str(exc))
                continue
            if not Path(path).is_dir():
                missing.append(path)
                continue
            problem = folder_problem(self.e.state, path, data=data_now)
            if problem:
                out.append(f"{path} was not linked: {problem}")
                continue
            if canon(path) not in seen:
                seen.add(canon(path))
                linked.append(path)
        for path in missing:
            out.append(f"{path} is not there, so it was not linked.")
        for path in linked:
            out.append(f"Linked {path}. It is read where it is, never copied or changed.")
        self.e.write_setting("data.json", {"data_folder": folder, "linked": linked})
        # The Library and Toolsmith's zone read settings/folders.json (lane L3), never data.json: the same
        # answer goes there too (lane I18f). Folders linked before stay linked (and stay "never" for Toolsmith).
        kept = dict(kept, data=folder or kept.get("data"), linked=before + linked)
        out.append(f"Your data folder: {data_now}")
        self.e.write_setting("folders.json", self._knowledge_place(known, data_now, kept, out))
        return {"status": "done", "lines": out}


class PlacesStep(VaultStep):
    """Where things are kept (D172): the data folder, books and downloads, linked folders. Opened from the plan
    screen; the same folder rules as the vault step had."""

    def before(self, step, known):
        return None

    def finish(self, step, known, renderer):
        return self.folders(known)


def online_help() -> str:
    """D179: the online question's consent text in one paragraph (the terminal shows a field's help as one line)."""
    from ..zone3.bridge import online_consent
    c = online_consent()
    return " ".join(c["lines"] + ["Every place it may look: " + "; ".join(c["places"]) + "."])


class BridgeStep(StepHooks):
    """Going online (D179): the plan screen's first row asks it, and Home's banner and the Bridge page answer it the
    same way, through this step. No default and no Enter (``no_default``): only her own pick answers it. Her answer
    goes at once to the Bridge's own setup path (``WizardBridge.set_posture``: Yes opens the Bridge, turns on
    Toolsmith's search and keeps her Yes with the words she was shown), and is kept as ``online`` in progress."""

    def label(self, field, known):
        from ..zone3.bridge import ONLINE_QUESTION
        return ONLINE_QUESTION if field["id"] == "posture" else None

    def help(self, field, known):
        return online_help() if field["id"] == "posture" else None

    def live(self, step, incoming, renderer):
        """A new answer (here, the plan screen, Home's banner, the Bridge page) starts the step again from it, so an
        older half answer never stands in for it."""
        if "posture" in incoming:
            prog = self.e._progress()
            if prog["partial"].pop(step["id"], None) is not None:
                self.e._save(prog)
        return None

    def finish(self, step, known, renderer):
        posture = known.get("posture")
        bridge = self.e.services.bridge
        if bridge is None:
            return self.not_built("L4", "The Bridge is not built yet. Setup keeps your answer, but nothing "
                                        "uses it until the Bridge is built.")
        try:
            bridge.set_posture(posture)
        except ValueError as exc:                      # safe mode, no machine key: it stays as it was, said plainly
            return {"status": "waiting", "lines": [str(exc)]}
        self.e.record_online(posture, renderer)
        # What the Bridge really is now, in the words puffpai bridge status and the Desktop use
        # (zone3.bridge.plain over the saved posture), never what she asked for.
        said = getattr(bridge, "said", None)
        from ..zone3.bridge import ONLINE_NO_LINE
        return {"status": "done", "lines": (list(said()) if callable(said) else [])
                + ([ONLINE_NO_LINE] if posture == "closed" else [])}


#: The toolsmith step's GitHub key field (D93); its home is ``vault:toolsmith.github`` (``GITHUB_KEY_NAME``).
GITHUB_FIELD = "github"


class ToolsmithStep(StepHooks):
    def _providers(self) -> list[dict]:
        ts = self.e.services.toolsmith
        if ts is None:
            return []
        return list(ts.providers() or [])

    def _provider(self, known) -> dict | None:
        return next((p for p in self._providers() if p["id"] == known.get("provider")), None)

    def view_lines(self, step, known):
        if not self._providers():
            return ["No cloud model for Toolsmith is installed, so Toolsmith uses this computer."]
        return []

    def options(self, field, known):
        if field["id"] == "where":
            opts = [dict(o) for o in field.get("options", [])]
            return opts if self._providers() else [o for o in opts if o["value"] != "cloud"]
        if field["id"] == "provider":
            out = []
            for p in self._providers():
                model = next((m for m in p.get("models", []) if m["id"] == p.get("default_model")),
                             (p.get("models") or [{}])[0])
                prices = model.get("prices") or {}
                label = f"{p['company']}: {model.get('name', model.get('id', ''))}"
                if "in" in prices and "out" in prices:
                    label += (f", ${prices['in']:g} per million tokens sent, "
                              f"${prices['out']:g} per million received")
                out.append({"value": p["id"], "label": label})
            return out
        return None

    def label(self, field, known):
        """D201: a short question, said large; the company's whole consent text is the field's help, right under
        it in both renderers. D202: the key's label names the company's key."""
        p = self._provider(known) if field["id"] in ("consent", "key") else None
        if not p:
            return None
        company = p.get("company") or p.get("id")
        return (L.TOOLSMITH_CONSENT_ASK if field["id"] == "consent" else L.TOOLSMITH_KEY_LABEL).format(company=company)

    def help(self, field, known):
        """The consent text word for word (its sha is what she says Yes to); the key's help, then where to get one."""
        p = self._provider(known) if field["id"] in ("consent", "key") else None
        if not p:
            return None
        if field["id"] == "consent":
            return p.get("consent") or None
        link = (p.get("key") or {}).get("get_it")
        # D245 round 2: what goes before her Yes, in the consent sentence's own words (its first sentence, D241)
        said = str(p.get("consent") or "")
        at = said.find(". ")
        first = said[:at + 1] if said.startswith("While Toolsmith makes a plan, ") and at > 0 else ""
        nxt = said.find(". ", at + 2) if first else -1
        if nxt > 0 and said.startswith("When you ask Toolsmith to find something, ", at + 2):
            first = said[:nxt + 1]                 # D251: her ask goes before any Yes too, said in its own words
        sent = f"{first} {L.TOOLSMITH_KEY_ELSE}" if first else L.TOOLSMITH_KEY_NONE
        return " ".join(x for x in (field.get("help", ""), sent, L.TOOLSMITH_KEY_GET.format(link=link) if link else "")
                        if x) or None

    def default(self, field, known):
        if field["id"] == "cost_cap":
            p = self._provider(known)
            return (p or {}).get("cost_cap_usd", 5)          # D43
        return None

    def check(self, field, value, known):
        if field["id"] == "consent" and value is not True:
            company = (self._provider(known) or {}).get("company", "this company")
            raise Ask(L.TOOLSMITH_CONSENT_NO.format(company=company), again="where")   # she can always go back

    def cannot_keep_line(self, field, known):
        if field["id"] == GITHUB_FIELD:
            return ("There is no vault yet, so BuildBot can't keep a GitHub key. Toolsmith searches GitHub as a "
                    "visitor. You can add a key later on the Developer page.")
        return ("Set up the vault first, so your key has a safe home. Your choice is kept, and Toolsmith waits "
                "for the key before its first run.")

    def on_secret(self, field, value, known, lines):
        """Her GitHub key (D93) has to have a key's strict shape first, the same check as the Desktop's GitHub
        block (``PUT /v1/github/key``) and Toolsmith before it ever sends one. Then the engine files it at its
        home, ``vault:toolsmith.github`` (the vault, or its inbox while locked). It is never said back."""
        if field["id"] == GITHUB_FIELD:
            from ..zone3.toolsmith_host.service import github_key_ok
            if not github_key_ok(value):
                from ..api.groups.github import BAD_SHAPE_LINE
                raise Ask(BAD_SHAPE_LINE + " Press Enter to skip it for now.")
        return None

    def finish(self, step, known, renderer):
        result = self._finish(step, known, renderer)
        if any(f.get("id") == GITHUB_FIELD for f in step.get("fields") or []):
            result["lines"] = list(result.get("lines") or []) + self._github_lines(known)
        return result

    @staticmethod
    def _github_lines(known) -> list[str]:
        if known.get(f"_{GITHUB_FIELD}_kept"):
            return ["Toolsmith adds your GitHub key only to its own GitHub searches and to reading your project list, on api.github.com."]
        if known.get(f"_{GITHUB_FIELD}_skipped"):
            return ["No GitHub key was added now. Without one, Toolsmith searches GitHub as a visitor (10 searches "
                    "a minute). You can add one later on the Developer page."]
        return []

    def _finish(self, step, known, renderer):
        choose = getattr(self.e.services.toolsmith, "choose", None)
        if known.get("where") != "cloud":
            if callable(choose):
                choose({"where": "local"})                 # lane L6's own setting (settings\toolsmith.json)
            else:
                self.e.write_setting("toolsmith.json", {"where": "local"})
            if self.e.services.models is None:
                return self.not_built("L2", "Your choice is saved: Toolsmith will use the brain on this computer. "
                                            "Picking the brain is not built yet, so this step waits for it.")
            if self.e._progress()["steps"].get("brain", {}).get("state") != "done":
                return {"status": "waiting", "lines": ["Your choice is saved: Toolsmith will use the brain on "
                                                       "this computer, once you pick one in the brain step."]}
            return {"status": "done", "lines": ["Toolsmith uses the brain on this computer."]}
        p = self._provider(known) or {}
        consent = p.get("consent", "")
        record = {"where": "cloud", "provider": p.get("id"), "model": p.get("default_model"),
                  "cost_cap_usd": known.get("cost_cap", p.get("cost_cap_usd", 5)),
                  "consent": {"sha": p.get("consent_sha") or hashlib.sha256(consent.encode("utf-8")).hexdigest(),
                              "at": _now(), "by": "owner"}}
        if callable(choose):                           # lane L6 checks the sha she said yes to, the model, the cap
            got = choose({"where": "cloud", "provider": record["provider"], "model": record["model"],
                          "consent_sha": record["consent"]["sha"], "cost_cap_usd": record["cost_cap_usd"]}) or {}
            if not got.get("ok"):
                return {"status": "waiting", "lines": [got.get("reason") or "Toolsmith did not take that choice."]}
        else:
            self.e.write_setting("toolsmith.json", record)
        out = [f"Toolsmith uses {p.get('company', 'the cloud model')} for builds, up to "
               f"${record['cost_cap_usd']:g} per build."]
        if not known.get("_key_kept"):
            out.append("Toolsmith will wait for your key before its first run. Open Settings to add it, "
                       "or let Toolsmith use this computer.")
        return {"status": "done", "lines": out}


class MoreStep(ToolsmithStep):
    """More (D172), behind the plan screen: her GitHub key and a GitHub project she knows, both optional."""

    def check(self, field, value, known):
        if field["id"] == "project" and str(value or "").strip():
            problem = project_problem(value)       # D231: the strict reader, as every other way she names a project
            if problem:
                raise Ask(problem)

    def finish(self, step, known, renderer):
        out = self._github_lines(known)
        self.e.note("github_key", bool(known.get(f"_{GITHUB_FIELD}_kept")))     # the plan screen's Extras row (D179)
        if str(known.get("project") or "").strip():
            out.append(L.PROJECT_KEPT if tries_on_here(self.e.state) else L.PROJECT_ADDED)   # D231
        return {"status": "done", "lines": out}


class ReviewStep(StepHooks):
    """"Here's the plan" (D172, D179): the online question first, with its consent text and no default, then each
    other step behind it as a row: its title, what it is set to now, and Change. Change opens that step, then this
    one comes again. "Looks good" settles each one still open with its defaults; going online has none, so it is
    asked until she picks, and only her pick (``online`` in this step's answers) ever answers it."""

    ONLINE = "online"

    def _behind(self) -> list[dict]:
        return [s for s in self.e.steps if s.get("behind") == "review"]

    def _rows(self) -> list[dict]:
        """The rows with Change: every step behind this one but going online, which is asked on the screen itself."""
        return [s for s in self._behind() if s["id"] != "bridge"]

    def _done(self, sid: str) -> bool:
        return self.e._progress()["steps"].get(sid, {}).get("state") == "done"

    def _short(self, path: Any) -> str:
        from pathlib import PurePosixPath, PureWindowsPath
        text = str(path or "")
        p = PureWindowsPath(text) if self.e.platform == "windows" else PurePosixPath(text)
        if not p.name:
            return text
        return L.PLAN_IN.format(name=p.name, parent=p.parent.name) if p.parent.name \
            else L.PLAN_ON.format(name=p.name, drive=p.anchor or text)

    def _said(self, sid: str) -> str:
        """What a row is set to now, in a few words."""
        a = self.e.answers_of(sid) if self._done(sid) else {}
        if sid == "places":
            hook = PlacesStep(self.e)
            data = a.get("data_folder") or hook.default({"id": "data_folder"}, {}) or ""
            books = a.get("knowledge_folder") or hook.default({"id": "knowledge_folder"}, {"data_folder": data}) or data
            same = str(books).rstrip("\\/").lower() == str(data).rstrip("\\/").lower()
            return L.PLAN_PLACES_SAID.format(data=self._short(data) or L.PLAN_PLACES_DEFAULT,
                                             books=L.PLAN_BOOKS_WITH if same else self._short(books))
        if sid == "toolsmith":
            if a.get("where") == "cloud":
                p = ToolsmithStep(self.e)._provider(a) or {}
                said = L.PLAN_TOOLSMITH_CLOUD if self._tries_on() else L.PLAN_TOOLSMITH_CLOUD_FROZEN     # D231
                return said.format(company=p.get("company", "a cloud model"),
                                   cap=float(a.get("cost_cap") or p.get("cost_cap_usd", 5)))
            return L.PLAN_TOOLSMITH_LOCAL
        if sid == "more":
            key = bool((self.e._progress().get("notes") or {}).get("github_key")) and self._done("more")
            project = str(a.get("project") or "").strip()
            return L.PLAN_MORE_SAID.format(key=L.PLAN_KEY_ADDED if key else L.PLAN_NONE, project=project or L.PLAN_NONE)
        return next((s["title"] for s in self._behind() if s["id"] == sid), sid)

    def _row(self, s: dict) -> dict:
        """One row: its title, what it is set to now, and (D202) for Toolsmith on this computer, a line that says its
        link is where a cloud model key goes, naming the companies installed, with the link worded to match."""
        row = {"id": s["id"], "label": s["title"], "said": self._said(s["id"])}
        if s["id"] == "toolsmith" and row["said"] == L.PLAN_TOOLSMITH_LOCAL:
            companies = sorted({str(p.get("company") or p.get("id")) for p in ToolsmithStep(self.e)._providers()})
            if companies:
                add = L.PLAN_TOOLSMITH_ADD if self._tries_on() else L.PLAN_TOOLSMITH_ADD_FROZEN     # D231
                row.update(add=add.format(companies=", ".join(companies)), change=L.PLAN_TOOLSMITH_ADD_LINK)
        return row

    def _tries_on(self) -> bool:
        return tries_on_here(self.e.state)

    def _online_options(self) -> list[dict]:
        """The bridge step's own two options (its ``posture`` field): one source for the words."""
        try:
            field = next(f for f in self.e.step("bridge")["fields"] if f["id"] == "posture")
        except (KeyError, StopIteration):
            return []
        return [{"value": o["value"], "label": o["label"]} for o in field.get("options") or [] if isinstance(o, dict)]

    def label(self, field, known):
        from ..zone3.bridge import ONLINE_QUESTION
        return ONLINE_QUESTION if field["id"] == self.ONLINE else None

    def help(self, field, known):
        return online_help() if field["id"] == self.ONLINE else None

    def options(self, field, known):
        if field["id"] == self.ONLINE:
            return self._online_options()
        if field["id"] != "change":
            return None
        out = [{"value": "ok", "label": L.PLAN_OK, "note": "Recommended"}]
        for r in (self._row(s) for s in self._rows()):       # the terminal: the row's own line, then its link words
            out.append({"value": r["id"], "label": f"{r['label']}: {r['said']}" + (f". {r['add']}" if r.get("add") else ""),
                        "note": r.get("change") or L.PLAN_CHANGE})
        return out

    def default(self, field, known):
        if field["id"] == self.ONLINE:
            return self.e.online_answer()             # her own earlier pick, never a default of the code's
        return "ok" if field["id"] == "change" else None

    def extra(self, field, known):
        """The whole plan for the window (both questions of this step draw the same screen)."""
        from ..zone3.bridge import online_consent
        picked = known.get(self.ONLINE) or self.e.online_answer()
        intro = next((f.get("help", "") for f in self.e.step("review")["fields"] if f["id"] == "change"), "")
        return {"plan": {"intro": intro, "online": dict(online_consent(), picked=picked, options=self._online_options()),
                         "rows": [self._row(s) for s in self._rows()],
                         "ready": picked in ("search", "closed"), "ok": L.PLAN_OK, "change": L.PLAN_CHANGE}}

    def _apply(self, answer: str, renderer: str) -> dict:
        """Her online answer, through the bridge step (the Bridge's own setup path). Its screen."""
        prog = self.e._progress()
        prog["partial"].pop("bridge", None)            # an older half answer there never stands in for this one
        self.e._save(prog)
        return self.e.submit("bridge", {"posture": answer}, renderer)

    def live(self, step, incoming, renderer):
        """Her pick on the online row is used the moment she makes it, and Change opens its step even before she
        picked. Runs before this step reads its progress, so the bridge step's own save is never written over."""
        answer = incoming.get(self.ONLINE)
        if answer in ("search", "closed"):
            prog = self.e._progress()
            if prog["partial"].pop(step["id"], None) is not None:
                self.e._save(prog)                     # a new pick: this screen's answers start again from it
            if not (answer == self.e.online_answer() and self._done("bridge")):
                got = self._apply(answer, renderer)
                if got.get("status") != "done":
                    field = next(f for f in step["fields"] if f["id"] == self.ONLINE)
                    return {"status": "ask", "field": self.e.resolve(step, field, {}, renderer), "lines": [],
                            "error": " ".join(got.get("lines") or []) or L.NOT_SETTLED.format(title=got.get("title") or "")}
        pick = incoming.get("change")
        if isinstance(pick, str) and pick in [s["id"] for s in self._rows()]:
            return {"status": "open", "open": pick, "lines": []}
        return None

    def finish(self, step, known, renderer):
        pick = known.get("change") or "ok"
        if pick != "ok":
            return {"status": "open", "open": pick, "lines": []}
        answer = known.get(self.ONLINE)
        if answer not in ("search", "closed"):          # never reached: the field has no default
            return {"status": "waiting", "lines": [L.PLAN_ONLINE_NEEDED]}
        if not self._done("bridge") or self.e.online_answer() != answer:
            got = self._apply(answer, renderer)
            if got.get("status") != "done":
                return {"status": "waiting", "lines": list(got.get("lines") or [])}
        out = []
        for s in self._rows():
            if not self._done(s["id"]):
                said = self.e.settle(s["id"], renderer)
                if not self._done(s["id"]):             # D179: Finish no longer repeats the plan, only a problem
                    out += said
        return {"status": "done", "lines": out}


def ask_ideas(ask: Callable[[str, str], Any], goal: str) -> dict:
    """One small JSON ask to the local brain: up to 3 names and the look that fits *goal*. Only names that pass
    the name rules (``bot.check_name``, at most 24 characters) and a known look id are kept."""
    looks = "; ".join(f"{t['id']} ({t['line']})" for t in bot_mod.THEMES)
    got = ask(IDEAS_SYSTEM.format(looks=looks), f"The owner's goal: {goal[:600]}")
    raw = got.get("names") if isinstance(got, dict) else got if isinstance(got, list) else []
    names: list[str] = []
    for n in raw if isinstance(raw, list) else []:
        try:
            name = bot_mod.check_name(n)
        except ValueError:
            continue
        if len(name) <= 24 and name.lower() not in [x.lower() for x in names]:
            names.append(name)
    theme = got.get("theme") if isinstance(got, dict) else None
    return {"names": names[:3], "theme": theme if theme in bot_mod.theme_ids() else None}


class _IdeasStep(StepHooks):
    """The name and look steps: both use the brain's one ask for ideas (``Engine.ideas``), and wait for it a
    while (``working``) the first time; past :data:`IDEAS_WAIT_S` they go on with the defaults."""

    def before(self, step, known):
        task = self.e.ideas_task()
        if task is None or task.done or time.monotonic() - task.started > IDEAS_WAIT_S:
            return None
        return {"status": "working", "poll_s": 2.0, "lines": task.progress(L.IDEAS_WORKING, L.IDEAS_STILL)}


#: D180: friendly names to offer when no brain suggested any: plain words, about no subject, product or character.
NAME_IDEAS = ("Clover", "Maple", "Juniper", "Wren", "Sunny", "Willow", "Hazel", "Biscuit", "Fern", "Basil", "Poppy",
              "Marigold")


def names_from_goal(goal: str) -> list[str]:
    """Three names from :data:`NAME_IDEAS`, picked by the goal's words (the same goal, the same three), no model."""
    words = " ".join(str(goal or "").lower().split())
    if not words:
        return []
    start = int(hashlib.sha256(words.encode("utf-8")).hexdigest()[:8], 16) % len(NAME_IDEAS)
    return [NAME_IDEAS[(start + 5 * k) % len(NAME_IDEAS)] for k in range(3)]


class NameStep(_IdeasStep):
    """D180: one question, the box filled with a name, and up to three names to tap. With goal first there is no brain
    yet, so the names come from :func:`names_from_goal` unless a brain already here suggested some."""

    def _names(self) -> list[str]:
        return list(self.e.ideas()["names"]) or [bot_mod.DEFAULT_NAME] + names_from_goal(self.e.goal_text())

    def options(self, field, known):
        if field["id"] != "name":
            return None
        return [{"value": n, "label": n} for n in self._names()[:4]]     # the box's name first, as 1 in the terminal

    def default(self, field, known):
        return self._names()[0] if field["id"] == "name" else None

    def check(self, field, value, known):
        if field["id"] == "name":
            try:
                bot_mod.check_name(value)
            except ValueError as exc:
                raise Ask(str(exc)) from None

    def finish(self, step, known, renderer):
        try:
            got = bot_mod.save(self.e.state, name=known.get("name"), by="wizard")
        except ValueError as exc:
            return {"status": "waiting", "lines": [str(exc)]}
        return {"status": "done", "lines": [f"Your bot is called {got['name']}."]}


class LookStep(_IdeasStep):
    def _picked(self) -> str | None:
        return self.e.ideas()["theme"]

    def view_lines(self, step, known):
        picked = self._picked()
        if not picked or picked == bot_mod.DEFAULT_THEME:
            return []
        return [L.LOOK_PICKED.format(name=bot_mod.theme_name(picked), default=bot_mod.theme_name(bot_mod.DEFAULT_THEME))]

    def options(self, field, known):
        if field["id"] != "theme":
            return None
        return [{"value": t["id"], "label": t["name"], "note": t["line"], "mode": t["mode"]}
                for t in bot_mod.THEMES]

    def default(self, field, known):
        # D90: Clean is the default for a new bot; the brain's pick is only a suggestion (view_lines).
        return bot_mod.DEFAULT_THEME if field["id"] == "theme" else None

    def finish(self, step, known, renderer):
        try:
            got = bot_mod.save(self.e.state, theme=known.get("theme"), by="wizard")
        except ValueError as exc:
            return {"status": "waiting", "lines": [str(exc)]}
        return {"status": "done", "lines": [L.LOOK_SAVED.format(name=bot_mod.theme_name(got["theme"]))]}


def brain_line(state: dict) -> str | None:
    """The 03 1.4 line for a brain state, or None when it is ready."""
    name = state.get("state")
    if name == "ready":
        return None
    if name == "not_downloaded":
        if state.get("done_gb") is not None and state.get("size_gb"):
            return L.BRAIN["not_downloaded"].format(done=f"{state['done_gb']:g}", size=f"{state['size_gb']:g}")
        return L.BRAIN["not_downloaded_plain"]
    if name == "loading":
        return L.BRAIN["loading"]
    if name == "timed_out":
        return L.BRAIN["timed_out"]
    return L.BRAIN["error"].format(reason=state.get("reason") or "the reason was not given")


class GoalStep(StepHooks):
    def _state(self) -> dict:
        models = self.e.services.models
        name = (self.e.read_setting("model.json") or {}).get("name")
        if models is None or not name:
            return {"state": "error", "reason": L.NO_BRAIN_SET}
        try:
            return dict(models.state(name) or {"state": "error", "reason": "the model slot gave no state"})
        except Exception as exc:                       # the real reason, never a guess
            return {"state": "error", "reason": str(exc) or exc.__class__.__name__}

    def _first(self) -> bool:
        """D172: the goal comes before the brain, so it is only kept here; the finding runs when setup ends."""
        ids = [s["id"] for s in self.e.steps]
        return "plan" not in ids or ("brain" in ids and ids.index("goal") < ids.index("brain"))

    def view_lines(self, step, known):
        if self._first():
            return []
        line = brain_line(self._state())
        return [line] if line else []

    def default(self, field, known):
        return self.e.preset.get("goal") if field["id"] == "goal" else None

    def _interpret(self, goal: str) -> tuple[dict, dict]:
        state = self._state()
        waited = 0.0
        while state.get("state") == "loading" and waited < self.e.brain_wait_s:
            self.e.sleep(2.0)
            waited += 2.0
            state = self._state()
        return state, self.e.services.toolsmith.interpret(goal, state.get("state") == "ready") or {}

    def finish(self, step, known, renderer):
        persona.write_plain(self.e.state, str(known.get("goal") or ""))     # D180: who the bot is, before any model
        if self._first():
            return {"status": "done", "lines": []}
        ts = self.e.services.toolsmith
        if ts is None:
            return self.not_built("L6", "Toolsmith is not part of this Core, so your goal can't be turned into "
                                        "jobs yet. Your goal is kept.")
        key = "goal:" + str(known["goal"])
        task = self.e.task(key, lambda: self._interpret(known["goal"]))
        if not task.done:                          # the brain's first answer can take minutes: say so
            return {"status": "working", "lines": task.progress(L.GOAL_WORKING, L.GOAL_STILL), "poll_s": 2.0}
        self.e.drop_task(key)
        if task.error is not None:
            raise task.error
        state, result = task.result
        if result.get("build"):
            self.e.set_build(result["build"])
        out = []
        line = brain_line({"state": result["brain"], **result}) if result.get("brain") else brain_line(state)
        if line:
            out.append(line)
        jobs = result.get("jobs") or []
        for i, job in enumerate(jobs, 1):
            ask = f" (try: \"{job['ask']}\")" if job.get("ask") else ""
            out.append(f"Job {i}: {job['name']}{ask}")
        if jobs and result.get("left_out_line"):  # D84: what is not a job yet, and how to add it
            out.append(str(result["left_out_line"]))
        if not jobs:
            out.append("No jobs yet. Say a little more about what the bot should do.")
            return {"status": "waiting", "lines": out}
        return {"status": "done", "lines": out, "jobs": jobs}


class _BuildStep(StepHooks):
    def _build(self) -> str | None:
        build = self.e.build_id()
        ts = self.e.services.toolsmith
        if build is None and ts is not None and self.e.preset.get("goal"):
            result = ts.interpret(self.e.preset["goal"], False) or {}
            build = result.get("build")
            if build:
                self.e.set_build(build)
        return build

    def before(self, step, known):
        if self.e.services.toolsmith is None:
            return self.not_built("L6", "Toolsmith is not part of this Core, so this step waits for it.")
        if self._build() is None:
            return {"status": "waiting", "lines": ["There is no goal yet. Answer the goal step first."]}
        return None


class PlanStep(_BuildStep):
    def __init__(self, engine: "Engine") -> None:
        super().__init__(engine)
        self.shown: dict[str, str] = {}

    def live(self, step, incoming, renderer):
        """While Toolsmith plans (minutes: the search places, READMEs, the brain's order), show what it does now."""
        ts = self.e.services.toolsmith
        start = getattr(ts, "plan_start", None)
        if incoming or not callable(start):
            return None
        build = self.e.build_id()
        if build is None:
            return None
        got = start(build) or {}
        if got.get("ready", True):
            return None
        now = str(got.get("now") or "")
        lines = []
        if build not in self.shown:
            lines.append(L.PLAN_WORKING)
        if now and now != self.shown.get(build):
            lines.append(now)
        self.shown[build] = now
        return {"status": "working", "lines": lines, "poll_s": 2.0}

    def view_lines(self, step, known):
        plan = self.e.services.toolsmith.plan(self._build()) or {}
        if plan.get("build"):
            self.e.set_build(plan["build"])
        out = [plan["summary"]] if plan.get("summary") else []
        line = brain_line(GoalStep(self.e)._state())
        if line:
            out.append(line)
        return out + list(plan.get("items") or [])

    def check(self, field, value, known):
        """A pasted project must be a GitHub project address (any common form); else it is asked again."""
        if field["id"] == "project" and str(value or "").strip():
            problem = project_problem(value)       # D231: the strict reader, as every other way she names a project
            if problem:
                raise Ask(problem)

    def finish(self, step, known, renderer):
        ts = self.e.services.toolsmith
        if known.get("project"):
            from ..zone3.toolsmith import recommend
            problem = project_problem(known["project"])
            if problem:                                # never reached past check(); said plainly all the same
                return {"status": "waiting", "lines": [problem]}
            url = recommend.repo_in(known["project"])[0]
            full = url.split("github.com/", 1)[1]
            if not tries_on_here(self.e.state):
                # D231: her project is added with its own "Add <name>?" card (wiring's plan -> ToolsmithHost.her_repo);
                # her goal's plan goes on as it is.
                added = ts.plan(self._build(), url) or {}
                plan = ts.plan(self._build()) or {}
                lines = list(added.get("items") or [])
                if not plan.get("summary"):
                    return {"status": "waiting", "lines": lines + list(plan.get("items") or [])}
                return {"status": "done", "lines": lines}
            before = ts.plan(self._build()) or {}
            shown = set([before.get("summary")] + list(before.get("items") or []))   # on the opening screen
            plan = ts.plan(self._build(), f"https://github.com/{full}") or {}
            if plan.get("build"):
                self.e.set_build(plan["build"])
            if not plan.get("summary"):
                return {"status": "waiting", "lines": list(plan.get("items") or [])}
            new = [x for x in [plan["summary"]] + list(plan.get("items") or []) if x not in shown]
            return {"status": "done", "lines": [f"Toolsmith tries github.com/{full} only."] + new}
        plan = ts.plan(self._build()) or {}
        if not plan.get("summary"):
            again = getattr(ts, "again", None)
            if callable(again):
                self.e.set_build(again(self._build()))
            return {"status": "waiting", "lines": []}
        return {"status": "done", "lines": []}


#: The finish step's question (D172): the home network, off until she says Yes here or in Settings (D168).
PHONE_FIELD = "phone"


class DoneStep(StepHooks):
    def label(self, field, known):
        return L.PHONE_ASK if field["id"] == PHONE_FIELD else None

    def help(self, field, known):
        if field["id"] != PHONE_FIELD:
            return None
        from ..api.network import CONSENT              # D168's own line, beside the switch, word for word
        return CONSENT

    def default(self, field, known):
        return False if field["id"] == PHONE_FIELD else None

    def finish(self, step, known, renderer):
        prog = self.e._progress()
        missing = [s["title"] for s in self.e.steps
                   if s.get("required") and prog["steps"].get(s["id"], {}).get("state") != "done"]
        if missing:
            return {"status": "waiting", "lines": [f"Not done yet: {', '.join(missing)}. The window opens anyway, "
                                                   f"and Setup stays there until it is done.", L.STORE_MORE]}
        phone = []
        if known.get(PHONE_FIELD) is True:
            turn = getattr(self.e.services, "network", None)
            phone = list(turn(True) or []) if callable(turn) else [L.PHONE_NOT_HERE]
        prog = self.e._progress()
        prog["complete"] = True
        self.e._save(prog)
        if not any(s["id"] == "plan" for s in self.e.steps):
            # D172: the plan is found now, in the background, with the brain she picked and the Bridge as she left it.
            lines = phone + self.e.find_later() + [L.STORE_MORE]
            if renderer == "terminal":                 # the expert path: the chat in a terminal (D86)
                from .terminal import chat_line
                lines.append(chat_line())
            who = getattr(self.e.services.toolsmith, "done_lines", None)   # lane I12: who the bot is, last
            return {"status": "done", "lines": lines + (list(who() or []) if callable(who) else []), "summary": True}
        # A summary: every job is listed again here, even where the Prove step's line read the same. The store
        # line takes the place of lane I8d's Apps step (lane I10c); who the bot is comes last (lane I12).
        who = getattr(self.e.services.toolsmith, "done_lines", None)
        from .terminal import chat_line            # D86: the chat in a terminal, one line, both renderers
        return {"status": "done", "lines": self._said() + [L.STORE_MORE, L.MODELS_LATER, chat_line()]
                + (list(who() or []) if callable(who) else []), "summary": True}

    def _said(self) -> list[str]:
        """What really happened, job by job (D36(c): never claim more than is true)."""
        build, ts = self.e.build_id(), self.e.services.toolsmith
        results: list = []
        if build and callable(getattr(ts, "results", None)):
            try:
                results = list(ts.results(build) or [])
            except Exception:  # noqa: BLE001 - never "set up" when the jobs could not be read
                return [L.DONE_UNREAD]
        if not results:
            return [L.DONE_PLAIN]
        if not any(s["id"] == "yes" for s in self.e.steps) and any(r.get("state") in (None, "planned", "waiting_yes")
                                                                   for r in results):
            return [L.CARDS_WAITING]               # D165: the plan was found here; its Yes is on the Desktop
        jobs = [r for r in results if r.get("kind") != "knowledge"]     # the knowledge line is not a job
        reading = sum(1 for r in jobs if r.get("state") == "working" and r.get("library"))   # D123: no app yet
        working = sum(1 for r in jobs if r.get("state") == "working") - reading
        head = (L.DONE_ALL if working == len(jobs) else L.DONE_SOME if working
                else L.DONE_READING if reading == len(jobs) else L.DONE_NONE)
        return [head] + L.job_result_lines(results) + ([] if working == len(jobs) else [L.DONE_NEXT])
