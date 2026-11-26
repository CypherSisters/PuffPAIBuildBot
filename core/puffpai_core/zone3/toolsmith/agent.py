# Harvested from PuffPAIBuildBot@63c8a037:src/puffpai/build/pipeline.py (rewritten-from)
"""Toolsmith's own process: plan a build, or run one (03 Part 1 steps 6-10, Part 3).

The Core starts this process (``python -I -m puffpai_core.zone3.toolsmith``)
for one build and one task, and gives it a Toolsmith token on stdin. Every
way out goes through the Core (``link``).

- :func:`plan`: FIND for each job (the owner's four questions, ``find``); before
  the Yes a company model is asked only for the search words and topics, when the
  Core says so (D241). The plan goes to the Core, which
  keeps it, writes the ONE Yes card from it and asks her.
- :func:`build`: runs only after her Yes (the Core checked it). Jobs run one
  at a time; a job waiting on a "Your turn" step or on the vault steps
  aside, and the next job goes on. Each job: reuse a package that fits;
  else, on a cloud build with no pasted project, one conversation works out what
  the job needs and goes to find it (``scout``, D121); else each candidate is
  tried (``tries``), installed through the
  Core (``adopt``), and proven (``prove``). The first one that works ends the
  job. A candidate Drawbridge couldn't fully check is set aside (the Core
  keeps what was held; nothing ran in it); only when no fully checked one
  worked does the job ask for ONE card listing those set aside, and tries
  just the ones she ticks (lane I4b).
- A job she ticked an offer for (an installed package one brain ask picked)
  reuses it: the Core put it on the plan at her Yes. A job with no tick
  searches as planned.
- The job's last line names every candidate tried, each with its plain
  reason, in the order tried (her pasted project first).
- **Nothing unexpected stops the build loop.** Any error in a job, of any
  kind, holds that job with a plain line, and its open try is ended by the
  Core (its programs stopped by job object, its folder removed junction-safe).
  If this whole process dies, the Core does the same for every job and try it
  left (``toolsmith_host.service``).

v1 sources in ``build/pipeline.py``: ``plan`` :269, ``run_job`` :323,
``run_after_yes`` :487 (rewritten: its own process, the Core link).
"""

from __future__ import annotations

import sys
import tempfile
import contextlib
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import adopt, find, knowledge, make, prove, recommend, redact, scout, tries
from . import held as held_words
from .errors import CloudError, JobHeld, NotBuilt, Refused
from .names import cut_text

NOTHING_LINE = "Nothing found yet. Paste a GitHub address for this job."
#: D182: the one line for anything unexpected; the error's technical name goes to the log and the job's detail.
UNEXPECTED_LINE = held_words.UNEXPECTED_LINE
VAULT_HELD_LINE = ("Your vault stayed locked while Toolsmith waited, so this job is held. Unlock your vault, then "
                   "check again to retry.")
#: A job on a cloud build tries no more apps once ``failed_per_job`` have failed for it (D171).
ENOUGH_LINE = "Toolsmith stopped after {n} apps did not work for this job, to save your limit."
#: The job states the Core holds when this process ends (``toolsmith_host.store.ACTIVE``): not a last state.
ACTIVE = ("planned", "building", "waiting_you", "waiting_vault")
#: The agent log line the Core reads when a job was left without its last state (``service._child_done``).
LEFT_MARK = "ended without its last status: "
#: How long a newly kept service waits for Caretaker to read its tools and check its health (D124).
SERVICE_WAIT_S = 120.0
#: The first agent log line of each build run: the log is appended to, so the Core reads only after the last one.
BUILD_STARTED = "build started"


def log(line: str) -> None:
    """One line in Toolsmith's agent log (this process's stderr, ``logs/toolsmith/agent-<build>.log``),
    scrubbed of keys and tokens."""
    try:
        print("Toolsmith: " + redact.scrub_text(" ".join(str(line).split()))[:600], file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 - a log line never stops a job
        pass


def log_error(where: str, exc: BaseException) -> None:
    """*where* went wrong: the error's class name and its message, scrubbed."""
    log(f"{where}: {type(exc).__name__}: {str(exc)[:300]}")


#: D183: a found app that installed but did not start and answer once is not done.
NOT_RUNNING = "it was installed, but it did not start and answer: {why}"


def why_of(name: str, why: str) -> str:
    """A reason without the app's own name in front ("superset: superset: You said No" was said twice)."""
    why = " ".join(str(why or "").split())
    low = name.lower() if name else ""
    for _ in range(3):
        if low and why.lower().startswith(f"{low}: "):
            why = why[len(name) + 2:]
        elif low and why.lower().startswith(f"{low} "):             # "X changed after ..." -> "it changed ..."
            why = "it " + why[len(name) + 1:]
    return why or "it did not work"


def tried_line(tried: list[dict]) -> str:
    """One plain line per candidate tried, with its reason, in the order tried."""
    return " ".join(f"{t['name']}: {why_of(t['name'], t['why']).rstrip('.')}." for t in tried)


def _who_gave(asked: dict) -> str:
    """D241: who answered the topic asks (``knowledge.topics``' counts; the Core says per ask), for the log line."""
    cloud, asks = int(asked.get("cloud") or 0), int(asked.get("asked") or 0)
    if not asks:
        return "no model was asked; her own words"
    if not cloud:
        return "the brain on this computer"
    return "your company model" if cloud >= asks else "your company model and the brain on this computer"


def _plan_books(link: Any, got: dict, js: list[dict], now: Any) -> None:
    """Find more books (D136): her own words are the topic. No app looked for, no model asked. D239, her words asked for
    reading (``read_ask``): no app looked for either; the topics are her subjects in the form when she gave some, else
    the brain's for the job text (as setup's build asks), else the phrases of her words the Core kept."""
    b = got["build"]
    picked = [j["name"] for j in js]
    asked = {"jobs": len(js), "gave": len(picked), "no_answer": 0, "timed_out": 0}
    sources: list = []                             # D245: whose topics, for the card
    if b.get("read_ask"):
        fixed = b.get("read_subjects")
        if isinstance(fixed, list) and fixed:
            picked = [str(s) for s in fixed if isinstance(s, str) and s][:3]
        elif b.get("read_dropped") or b.get("read_listed"):   # a subject that may not be sent, or (D248) her own list
            picked = [str(t) for t in b.get("read_fallback") or [] if isinstance(t, str) and t][:10]
        else:
            now("asking which knowledge topics to read")
            asked = {}
            picked = knowledge.topics(link, b["goal"], js, asked, sources=sources)
            if not picked:
                picked = [str(t) for t in b.get("read_fallback") or [] if isinstance(t, str) and t][:10]
        log(f"knowledge topics for a reading ask: {_who_gave(asked)} gave {asked.get('gave', 0)}, {len(picked)} used")
    fn = getattr(link, "knowledge_find", None)
    if callable(fn) and got.get("search_places"):
        now("looking for books and offline libraries")
        try:
            fn(picked)
        except Exception as exc:  # noqa: BLE001 - no downloads on the card, never no plan
            log(f"knowledge downloads: not looked for ({type(exc).__name__})")
    link.put_plan({"jobs": [], "knowledge": {"topics": picked, "asked": asked},     # no job: no app to find or try
                   "words_from": {"queries": [], "topics": sources}})                  # D245: whose topics


def plan(link: Any, cache: Path) -> None:
    """FIND for every job; the plan goes to the Core."""
    got = link.build()
    b = got["build"]
    now = getattr(link, "now", None) or (lambda _line: None)
    js = find.jobs_for(b["goal"], b.get("jobs_in"))
    if b.get("books_only"):
        _plan_books(link, got, js, now)
        return
    # D99: the plan's own limit leaves room to write the plan; no place or slow brain may lose it.
    wait = float(((got.get("settings") or {}).get("timing") or {}).get("plan_wait_s") or 0)
    share = float(find.sources()["budget"]["plan_share"])
    ends_at = time.time() + wait * share if wait else None
    searched: list[str] | None = None
    if b.get("agent_ask"):                         # D249: her ask goes to the ask loop first; its model decides
        now("reading your ask")
        loop = knowledge.ask_loop(link, b.get("ask") or b["goal"], ends_at or time.time() + 450)
        log(f"ask loop: {len(loop['calls'])} calls, route {loop['route']}, {len(loop['queries'])} searches sent, "
            f"{len(loop['picks'])} picks")
        words = loop["route"] == "none" and b.get("read_rule") is True
        if words:                                  # no model or no usable reply: the word rule read her words, as before
            for t in [str(t) for t in b.get("read_fallback") or [] if isinstance(t, str) and t][:knowledge.MAX_CALLS]:
                sent = link.knowledge_search(t)
                if sent.get("sent") and sent.get("query") not in loop["queries"]:
                    loop["queries"].append(str(sent["query"]))
            loop["route"] = "read"
        if loop["route"] == "read":
            link.put_plan({"jobs": [], "knowledge": {"topics": loop["queries"], "asked": {"jobs": 1, "gave": len(loop["queries"])}},
                           "agent": {"route": "read", "picks": loop["picks"], "by": "words" if words else "model",
                                     "say": loop["say"]},
                           "words_from": {"queries": [], "topics": [{"by": "local", "topics": loop["queries"]}]}})
            return
        if loop["route"] == "apps" and loop["queries"]:
            searched = loop["queries"]             # it searched first: what it found stays on the app path's card
    finder = find.Finder(link, Path(cache), now=now, ends_at=ends_at,
                         from_files=(got.get("settings") or {}).get("where") == "cloud",   # D116
                         places=got.get("search_places"), web_ready=got.get("web_ready"),
                         owner_rows=got.get("owner_apis"),
                         context=" ".join([b["goal"]] + [f"{j['name']} {j['does']}" for j in js]))
    finder.notes = []
    finder.say = finder.notes.append
    # D181: the build's subject (the job split's, else the goal's own words) travels with every job.
    finder.subject = find.build_subject(next((j["subject"] for j in js if j.get("subject")), []), b["goal"])
    finder.other = find.other_words(b["goal"], [], finder.subject)     # with each job's own words, per job
    finder.field = find.field_words(b["goal"], finder.subject)
    finder.goal_text = b["goal"]
    if not finder.from_files:                      # a cloud plan asks nothing here (D143)
        finder._now(f"asking for search words for {len(js)} job{'s' if len(js) != 1 else ''}")
    phrases = finder.search_words(js, b["goal"])
    if finder.subject and not finder.from_files and not all(j.get("pasted") for j in js):
        finder.subject_shelf()                     # D181: once, before the jobs' own searches
        finder.pick_tag()                          # D181: the tag whose projects the judge says fit her goal
    finder.start_places(js, phrases)               # every other place, all at once, from here on (D99)
    reg = link.registry()
    finder.store_rows = [a for a in reg.get("store") or [] if isinstance(a, dict)]    # lane I10c
    out = []
    for i, j in enumerate(js, 1):
        finder.label = f"Job {i} of {len(js)}, {j['name']}"
        finder.jobs_left = len(js) - i + 1           # its share of the searches: what is left over the jobs to go
        finder._now("looking at what is already on your bot")
        finder.notes.clear()
        p = finder.plan_job(j, phrases.get(j["n"], []), reg.get("rows") or [], reg.get("proven") or {})
        p["notes"] = list(dict.fromkeys(list(p.get("notes") or []) + finder.notes))[:5]   # why nothing came
        out.append({**j, "plan": p})
    find.one_first_each(out, phrases)              # D181: one project, one job
    finder.judge_offers(out)                       # D181: only a skill or store app the judge said yes to is offered
    if finder.subject and not finder.from_files:   # D181: the subject's best-starred others, each unticked
        finder.label = ""
        finder._now("reading what else is popular for this subject")
        term = finder.popular_term()
        for c in finder.popular(out):
            out.append({"n": len(out), "name": f"Also popular for {term}: {c['name']}"[:80], "does": c["description"][:300],
                        "sample_ask": f"What does {c['name']} show right now?"[:300], "pasted": [], "popular": True,
                        "plan": {"reuse": None, "candidates": [c], "not_used": [], "notes": [], "code": [], "look": []}})
    finder.label = ""
    asked: dict = {}
    picked: list[str] = []
    sources: list = []                             # D245: whose topics, for the card
    fixed = b.get("read_subjects")
    if searched is not None:                       # D249: the ask loop searched these before it chose apps
        picked = searched[:3]
    elif isinstance(fixed, list):                  # D233 (reading form): her own subjects, as the Core kept them; no brain asked
        picked = [str(s) for s in fixed if isinstance(s, str) and s][:3]
    elif b.get("reads_knowledge") is True:         # the setup wizard's own build only: the brain picks its topics
        finder._now("asking which knowledge topics to read for each job")
        picked = knowledge.topics(link, b["goal"], js, asked, stop=finder.over, sources=sources)
    fn = getattr(link, "knowledge_find", None)
    if picked and callable(fn) and got.get("search_places") and searched is None:
        finder._now("looking for downloads about those topics")
        try:
            fn(picked)                             # the Core's own asks, within their own time (D99)
        except Exception as exc:  # noqa: BLE001 - no downloads on the card, never no plan
            log(f"knowledge downloads: not looked for ({type(exc).__name__})")
    if finder.from_files:                          # every job is searched by now, so a slow brain costs none its search (D143)
        for i, row in enumerate(out, 1):
            finder.label = f"Job {i} of {len(js)}, {row['name']}"
            row["plan"] = finder.asks_after(row, row["plan"], reg.get("rows") or [])
        finder.label = ""
    # The build log (D84): how many topics the brain gave, for how many jobs, and asks with no answer. Counts
    # only, never the words. The Core adds how many it kept.
    log(f"knowledge topics: {_who_gave(asked)} gave {asked.get('gave', 0)} for {asked.get('jobs', 0)} jobs; "
        f"{asked.get('no_answer', 0)} asks had no answer, {asked.get('timed_out', 0)} of them timed out")
    finder.round.finish()
    finder._now("writing the plan")
    # D245: whose words each job's searches used and whose topics, as decided above; the Core's card reads only this
    link.put_plan({"jobs": out, "knowledge": {"topics": picked, "asked": asked}, "places": finder.places_said(),
                   **({"agent": {"route": "apps"}} if searched else {}),     # D249: the app path, and these read
                   "words_from": {"queries": [finder.words_from.get(j["n"], "own") for j in js], "topics": sources}})


class _Hooks(tries.Hooks):
    def __init__(self, runner: "Builder", job_id: str) -> None:
        self.runner, self.job_id = runner, job_id
        self.vault_probe: Callable[[], bool] | None = None
        self._stop = False
        self._next = False
        self.label = ""

    def now(self, line: str) -> None:
        """What the try does right now: one plain line, replaced each time (the wizard and the Desktop)."""
        self._send(now=(f"{self.label}: {line}" if self.label else line)[:300])

    def _send(self, **fields: Any) -> None:
        speak = getattr(self.runner.link, "speaking", None)
        if callable(speak):
            speak(self)                            # D182: a wait on this thread speaks for this job
        try:
            got = self.runner.link.job_status(self.job_id, **fields)
        except Exception as exc:
            self.runner._write_failed(self.job_id, fields.get("state"), exc)
            raise
        self._stop = self._stop or bool(got.get("stop"))
        self._next = self._next or bool(got.get("next"))

    def say(self, line: str) -> None:
        self._send(say=line[:300])

    def status(self, state: str, line: str = "", **more: Any) -> None:
        self._send(state=state, line=line, **more)

    def stopped(self) -> bool:
        self._send()
        return self._stop

    def next_wanted(self) -> bool:
        if self._next:
            self._next = False
            return True
        return False

    def _wait(self, ready: Callable[[], Any], limit_s: float) -> Any:
        """Step aside (other jobs go on) until *ready* returns something."""
        self.runner.slot.release()
        try:
            end = time.monotonic() + limit_s
            while not self.stopped():
                got = ready()
                if got:
                    return got
                if time.monotonic() >= end:
                    return None
                self.runner.sleep(float(self.runner.settings["timing"]["poll_s"]))
            return None
        finally:
            self.runner.slot.acquire()

    def wait_step(self, step_id: str) -> str:
        def ready() -> str:
            state = self.runner.link.step_state(step_id)
            return state if state in ("done", "skipped", "gone") else ""
        return self._wait(ready, 7 * 24 * 3600) or "skipped"

    def wait_for(self, ready: Callable[[], Any], limit_s: float) -> Any:
        return self._wait(ready, limit_s)

    def wait_vault(self) -> bool:
        if self.vault_probe is None:
            return False
        return bool(self._wait(self.vault_probe, float(self.runner.settings["timing"]["vault_wait_s"])))


class Builder:
    """One build's run, in Toolsmith's process."""

    tried_text = staticmethod(tried_line)

    def __init__(self, link: Any, *, sleep: Callable[[float], None] = time.sleep, cache: Path | None = None) -> None:
        self.link, self.sleep, self.cache = link, sleep, cache
        info = self.info = link.build()
        self.b = info["build"]
        self.settings = info["settings"]
        self.shell, self.os_name = str(info.get("shell") or "PowerShell"), str(info.get("os_name") or "Windows")
        self.slot = threading.Semaphore(1)
        self._store_lock = threading.Lock()
        self._store_said: dict[str, str | None] = {}   # a store app asked for: "" on her bot, else why not (None: asking)
        st = self.settings
        self.models = tries.Models(link, {"company": st.get("company"), "model": st.get("model")}
                                   if st.get("where") == "cloud" else None)

    def run(self) -> None:
        if not self.b.get("yes"):
            return
        workers = []
        if self.b.get("knowledge"):
            # The knowledge fetch runs beside the jobs (it is the Core's own reading, no try, no slot).
            th = threading.Thread(target=self._knowledge, daemon=True)
            workers.append(th)
            th.start()
        self._add_skills()                     # D167: the found skills she kept, before the jobs start
        # "Check again" (lane I18e): a job that has its answer stays as it is.
        left = [j for j in self.b["jobs"] if ((j.get("run") or {}).get("state") or "planned") == "planned"]
        # D152: on a cloud build the goal's jobs are one conversation. A reused app or her pasted project stays its own.
        # D154: a local build too, when its model can drive tools.
        talks = self.models.cloud is not None or bool((self.info.get("local_goal") or {}).get("talks"))
        talks = talks and recommend.tries_on(self.settings)     # D231: the goal's conversation finds apps to try: frozen
        together = [j for j in left if talks and not j.get("pasted") and not (j.get("plan") or {}).get("reuse")]
        if together:
            th = threading.Thread(target=self._compose, args=(together,), daemon=True)
            workers.append(th)
            th.start()
        for j in left:
            if not any(j is x for x in together):
                th = threading.Thread(target=self._run_job, args=(j,), daemon=True)
                workers.append(th)
                th.start()
        for th in workers:
            th.join()
        if self.b.get("knowledge"):
            self._library()

    def _library(self) -> None:
        """The jobs and the knowledge fetch have ended: a job no app works for may be proved by this build's
        library (D71, 03 Part 4 "Knowledge"). The Core decides and writes the job; an app that worked still wins."""
        for j in self.b["jobs"]:
            try:
                got = self.link.library_check(j["id"])
            except Exception as exc:  # noqa: BLE001 - the job keeps its own line
                log_error(f"job {j['id']}: the library check did not run", exc)
                continue
            if got.get("working"):
                log(f"job {j['id']} works from your library")

    def _knowledge(self) -> None:
        """Step the Core's knowledge fetch to its end. Any error ends it; the Core says how far it got."""
        try:
            knowledge.fetch(self.link)
        except Exception as exc:  # noqa: BLE001 - the Core ends an unfinished fetch with a plain line
            log_error("the knowledge fetch ended", exc)

    def _ends(self) -> tuple[set, dict]:
        """(the jobs whose last state reached the Core, {job: the class of its last failed status write})."""
        return self.__dict__.setdefault("_final", set()), self.__dict__.setdefault("_missed", {})

    def _write_failed(self, job_id: str, state: Any, exc: BaseException) -> None:
        self._ends()[1][job_id] = type(exc).__name__
        log_error(f"job {job_id}: its status write{f' ({state})' if state else ''} did not reach the Core", exc)

    def _status(self, job_id: str, state: str, line: str = "", **more: Any) -> None:
        try:
            self.link.job_status(job_id, state=state, line=line, **more)
        except Exception as exc:  # noqa: BLE001 - logged; the Core holds a job it never heard about at the end
            self._write_failed(job_id, state, exc)
            return
        if state not in ACTIVE:
            self._ends()[0].add(job_id)

    def _run_job(self, job: dict, looked: Any = None) -> None:
        current: dict = {"try": None}
        self._guarded(lambda: [job], current, lambda: self._job(job, current, looked))

    def _guarded(self, jobs: Callable[[], list[dict]], current: dict, work: Callable[[], None]) -> None:
        """*work* holding the slot. Whatever ends it early holds *jobs()*: the jobs with no answer yet."""
        self.slot.acquire()
        what = ""                                # the class of the error that ended the job, if one did
        try:
            work()
        except JobHeld as exc:
            # Nothing waits on this job once its thread ends, so its last state is held (lane I18a: a waiting
            # state left here became the Core's generic stopped line when the process ended).
            cause = held_words.cause_of_code(exc.code)          # D182: the real cause, said once, in her words
            for jid in [j["id"] for j in jobs()]:
                log_error(f"job {jid} is held ({exc.code})", exc)
                self._status(jid, "held", VAULT_HELD_LINE if exc.code == "vault" else exc.reason, trying=None,
                             cause=cause)
        except (NotBuilt, Refused) as exc:      # their words are plain lines already
            for jid in [j["id"] for j in jobs()]:
                log_error(f"job {jid} is held", exc)
                self._status(jid, "held", f"{exc} The job is held. Check again to retry.", trying=None,
                             cause=held_words.OTHER)
        except Exception as exc:  # noqa: BLE001 - nothing unexpected stops the build: the job holds
            what = type(exc).__name__
            for jid in [j["id"] for j in jobs()]:
                log_error(f"job {jid} ended on an error", exc)
                # D182: the class name goes to the log and the job's detail, never to her main line
                self._status(jid, "held", UNEXPECTED_LINE, trying=None, cause=held_words.OTHER, detail=what)
        finally:
            ended = [j["id"] for j in jobs()]
            try:
                t = current.get("try")
                if t is not None and not t.closed:
                    t.close()
            except Exception as exc:  # noqa: BLE001 - the Core ends a try this process left open
                log_error(f"job {ended[:1]}: its try could not be closed", exc)
            finally:
                self.slot.release()
            final, missed = self._ends()
            for jid in ended:
                if jid not in final and (what or jid in missed):
                    log(f"job {jid} {LEFT_MARK}{what or missed[jid]}")

    def _hooks(self, jid: str) -> "_Hooks":
        hooks = _Hooks(self, jid)
        hooks.models = self.models
        if self.models.cloud is not None:
            def probe() -> bool:
                try:
                    return self.link.model_probe()
                except CloudError:
                    return False
            hooks.vault_probe = probe
        return hooks

    def _compose(self, jobs: list[dict]) -> None:
        """One conversation for the goal's jobs (D152). The model can't be used: each job left walks its plan's apps."""
        current: dict = {"try": None}
        search = scout.Search(self, jobs, {j["id"]: self._hooks(j["id"]) for j in jobs}, current)
        walk: list[dict] = []

        def work() -> None:
            if not search.run() and not search.lead.stopped():
                walk.extend(search.open.values())
        self._guarded(lambda: [] if walk else list(search.open.values()), current, work)
        workers = [threading.Thread(target=self._run_job, args=(j, search), daemon=True) for j in walk]
        for th in workers:
            th.start()
        for th in workers:
            th.join()

    def _cover(self, job: dict, pkg_id: str, hooks: "_Hooks") -> str:
        """A package on her bot answers this job, because the company's model chose it for the whole goal (D152): the job
        works when the package does. Its own health says so, or, for a skill, that it is installed for the brain to read.
        One plain line for the model, and the job's own state."""
        def seen() -> dict | None:
            row = next((r for r in self.link.registry().get("rows") or [] if r.get("id") == pkg_id), None)
            ready = row is not None and (row.get("kind") == "skill" or (row.get("health") or {}).get("checked_at"))
            return row if ready or (row is not None and row.get("status") not in ("running", "installing")) else None
        row = hooks.wait_for(seen, SERVICE_WAIT_S) or next((r for r in self.link.registry().get("rows") or [] if r.get("id") == pkg_id), None) or {}
        name, health = str(row.get("name") or pkg_id), row.get("health") or {}
        result = {"package": pkg_id, "url": "", "proof": {"result": "", "health": health, "kind": "chosen"}, "notes": []}
        if row.get("kind") == "skill" and row.get("status") in ("stopped", "running", "needs_you"):
            line = f"{name} is a skill on your bot: your bot's brain reads it when this comes up."
        elif row.get("status") == "running" and health.get("ok"):
            line = f"{name} is on your bot for this, and its health check passes."
        else:
            why = (f"{name} is on your bot but is {row.get('status') or 'not there'}." if row.get("status") != "running"
                   else f"{name} is on your bot, but its health check did not pass: {health.get('reason') or 'not checked yet'}.")
            result["proof"]["result"] = "not_yet"
            self._status(job["id"], "not_yet", why, trying=None, result=result)
            return f"{job['id']} is not working yet: {why}"
        result["proof"]["result"] = "working"
        self._status(job["id"], "working", line, trying=None, result=result)
        return f"{job['id']} ({job.get('name')}) works with it."

    def _job(self, job: dict, current: dict, looked: Any = None) -> None:
        jid = job["id"]
        plan_ = job["plan"]
        if plan_["reuse"]:
            rows = self.link.registry().get("rows") or []
            row = next((r for r in rows if r.get("id") == plan_["reuse"]), None)
            if row is None and plan_.get("reuse_by") == "store":
                # She ticked a PuffPAI store app, but it was not added (her No on its card, or it failed).
                name = plan_.get("reuse_name") or plan_["reuse"]
                # A row of the store's index may be gone by now (D96), so this does not promise it can be added.
                later = "" if plan_.get("from_index") else " You can add it from the PuffPAI store on your Desktop."
                # D189: her No on its own card stands (it is not asked again), and her Yes on the make card still counts.
                if (self.__dict__.get("info") or {}).get("makes") and self._last_way(
                        {**job, "plan": {**plan_, "reuse": None, "store": {}}}, self._hooks(jid), current, [], None):
                    return
                self._status(jid, "nothing_found", f"{name} from the PuffPAI store was not added, so this job "
                                                   f"has nothing to use.{later}")
                return
            if row is not None and (row.get("kind") == "skill" or plan_.get("reuse_by") == "store"):
                # A skill is text the brain reads: no page and no tools to ask (D152). D189: a store app her store card's Yes
                # added is proven as a store app added during a build always was (D154): by its own health.
                self._cover(job, row["id"], self._hooks(jid))
            elif row is not None and row.get("abilities"):
                self._prove_tools(job, row)        # a package with tools: its own health, then the chat
            else:
                with self._proving(self._hooks(jid)):  # D206: her stop ends its page wait here too
                    self._prove(job, plan_["reuse"], None)
            return
        cands = list(plan_["candidates"])
        hooks = looked.hooks[jid] if looked is not None else self._hooks(jid)
        tried: list[dict] = looked.tried[jid] if looked is not None else []
        set_aside: list[dict] = looked.set_aside[jid] if looked is not None else []
        if looked is not None:                     # the conversation could not use the model: the plan's apps, in order
            hooks.status("building", scout.LOOKING, trying=None)
            cands = [c for c in cands if c["ref"] not in looked.refs]
        if not cands and not tried and not set_aside:
            if self._last_way(job, hooks, current, tried, looked):
                return
            line = held_words.said_no_line(job, self.info) or find.nothing_line(job, find.pasted_any(self.b.get("jobs")))
            offer = plan_.get("offer") or {}
            if offer.get("package"):
                line = f"You did not tick {offer.get('name') or offer['package']}, so Toolsmith searched. {line}"
            self._status(jid, "nothing_found", line[:600])
            return
        for i, cand in enumerate(cands, 1):
            if hooks.stopped():
                return
            if self.enough(tried):
                break
            got = self._try_one(job, cand, f"{cand['name']} (app {i} of {len(cands)})", hooks, current, tried)
            if got == "done":
                return
            if got == "held":
                set_aside.append(cand)
        if set_aside and not hooks.stopped() and not self.enough(tried):
            picked = self._ask_holds(job, set_aside, hooks, tried)
            for i, cand in enumerate(picked, 1):
                if hooks.stopped():
                    return
                if self.enough(tried):
                    break
                if self._try_one(job, cand, f"{cand['name']} (set aside, {i} of {len(picked)})", hooks, current,
                                 tried) == "done":
                    return
        stop = self.enough(tried)
        if stop:
            self._status(jid, "not_yet", f"{find.not_yet_words(tried)} {stop} {tried_line(tried)}"[:600], trying=None)
            return
        if self._last_way(job, hooks, current, tried, looked):
            return
        self._status(jid, "not_yet", f"{find.not_yet_words(tried)} {tried_line(tried)}"[:600], trying=None)

    def enough(self, tried: list[dict]) -> str:
        """Why a job tries no more apps, or "": its share of the cap is spent, or ``failed_per_job`` apps failed for it
        (each try on a cloud model has no step limit, so working down every app could take the whole cap)."""
        spent = next((str(t["share"]) for t in tried if t.get("share")), "")
        if spent:
            return spent
        most = int((self.settings.get("budgets") or {}).get("failed_per_job") or 0)
        if self.models.cloud is not None and most > 0 and len(tried) >= most:     # a local try has its own limits
            return ENOUGH_LINE.format(n=len(tried))
        return ""

    def _try_one(self, job: dict, cand: dict, label: str, hooks: "_Hooks", current: dict,
                 tried: list[dict], chosen: bool = False) -> str:
        """One candidate: ``done`` (it works and is proven), ``held`` (set aside: Drawbridge couldn't check
        some files, or found a tunnel) or ``failed`` (its reason is on the job). *chosen*: the company's model chose it
        for the whole goal (D152), so a service is proven by its tools and health, with no ask of the small brain."""
        jid = job["id"]
        hooks.label = label
        self._status(jid, "building", cand["name"], trying=cand["name"])
        t = tries.Try(job, cand, link=self.link, settings=self.settings, hooks=hooks,
                      shell=self.shell, os_name=self.os_name)
        current["try"] = t
        tries.drive(t, hooks.models)
        if getattr(t, "held", False):
            t.close()
            return "held"
        if not t.result:
            why = why_of(cand["name"], t.ended or "it did not work")
            mine = cand.get("source") == "pasted" or self.models.cloud is not None     # a local plan as it was (D116)
            share = bool(getattr(t, "share_out", False))
            if mine and not share and not cand.get("readme_steps") and cand.get("tries_in") != "docker" and not adopt.made(cand):
                # The project's README gave no steps (D63(c), D116): say that, then what stopped the try.
                why = f"its README does not say how to start it, and Toolsmith's try from its files ended: {why}"
            tried.append({"name": cand["name"], "why": why, "closed": t.stopped_by_closed(),
                          **({"share": t.ended} if share else {})})
            self.link.job_status(jid, tried={"name": cand["name"], "ref": cand["ref"], "why": why})
            t.close()
            return "failed"
        got = adopt.install(t, self.link)
        if not got["ok"]:
            why = why_of(cand["name"], got["said"])
            tried.append({"name": cand["name"], "why": why})
            self.link.job_status(jid, tried={"name": cand["name"], "ref": cand["ref"], "why": why})
            t.close()
            return "failed"
        current["try"], current["pkg"] = None, got["id"]
        self.__dict__.setdefault("_built", {})[got["id"]] = cand
        if ((got["manifest"] or {}).get("abilities") or {}).get("mcp"):
            self._prove_service(job, got["id"], got["manifest"], hooks, chosen)
            return "done"
        with self._proving(hooks):                 # D206: this job's line and stop while it waits for its page
            proof = self._prove(job, got["id"], got["manifest"], notes=t.notes)
        if not (proof or {}).get("answered"):
            # D183: done means installed, started and answered once. One that is installed but does not run is not
            # done: the job says so and the next candidate goes on (stop after 2, D171).
            why = why_of(cand["name"], NOT_RUNNING.format(why=why_of(cand["name"], (proof or {}).get("why") or "")))
            tried.append({"name": cand["name"], "why": why})
            self.link.job_status(jid, tried={"name": cand["name"], "ref": cand["ref"], "why": why})
            return "failed"
        return "done"

    def _add_skills(self) -> None:
        """The skills found on the plan that she kept (D167): each one's ``SKILL.md`` read from GitHub, then added through the
        made-skill path a model's own skill takes (D152), with its own Yes card. With no model at all. One that can't be
        read or added says so on its job."""
        from .shelves import skill_raws
        if self.b.get("again"):                    # added on her first Yes; Check again does not add them twice
            return
        planned = [j for j in self.b.get("jobs") or [] if ((j.get("run") or {}).get("state") or "planned") == "planned"]
        for s in self.b.get("skills") or []:
            if not isinstance(s, dict):
                continue
            job = next((j for j in planned if j.get("n") == s.get("job")), None) or next(iter(planned), None)
            if job is None:
                return                             # every job is off or answered: nothing to say it on
            hooks = self._hooks(job["id"])
            current: dict = {"try": None}
            text, said = "", "its SKILL.md could not be read"
            for raw in skill_raws(s.get("url")):
                try:
                    status, _h, body = self.link.http_get(raw, max_bytes=200_000)
                except Exception:  # noqa: BLE001 - the next address, then its plain line
                    continue
                if status == 200 and body:
                    text = body.decode("utf-8", errors="replace")
                    break
            try:
                # D189: its address, so the Core can see it is a skill her plan Yes kept (not an app to write)
                cand = self.link.found_add(job["id"], {"made": True, "what": f"{s.get('name') or 'A skill'}, a skill found for this goal",
                                                       "skill_url": str(s.get("url") or "")}).get("cand") if text else None
            except Refused as exc:
                cand, said = None, str(exc)
            if isinstance(cand, dict):
                try:
                    pid = self._write_skill(job, cand, text, hooks, current, [], source=str(s.get("url") or ""))
                except Exception as exc:  # noqa: BLE001 - one skill never stops the build
                    pid, said = "", type(exc).__name__
                if pid:
                    hooks.say(cut_text(f"Added the skill {s.get('name') or pid}: your bot's brain reads it when this comes up.", 300))
                    continue
                said = "it was not added"
            hooks.say(cut_text(f"The skill {s.get('name') or ''} was not added: {said}. You can add it by hand from {s.get('url')}.", 300))
            self._status(job["id"], "planned", "", trying=None)

    def may_make(self) -> bool:
        """May this build make an app (D177)? A cloud build: her Yes covers what it finds and builds after her Yes
        (``tries_found``, as ``build_app`` needs). A local one: this computer's Toolsmith can make one (D154). D189: the Core
        says it from her answer on the make card (``makes``); the Core refuses a make without it anyway. D231: never while
        find-and-try is frozen (a make is a try with no download)."""
        if not recommend.tries_on(self.settings):
            return False
        if "makes" in self.info:
            return bool(self.info["makes"])
        if self.models.cloud is not None:
            return bool(self.info.get("tries_found"))
        return bool((self.info.get("local_goal") or {}).get("makes"))

    def _last_way(self, job: dict, hooks: "_Hooks", current: dict, tried: list[dict], looked: Any) -> bool:
        """Nothing else gave this job an answer (D154): "even without opus". The store app its plan matched, on its own
        card, then an app made for it (D177), on a local and a cloud build alike. True when the job has its answer. Her
        pasted project stays that one only."""
        if job.get("pasted") or hooks.stopped() or not self.may_make():
            return False
        offer = (job.get("plan") or {}).get("store") or {}
        pid = str(offer.get("package") or "").split(":", 1)[-1]
        if pid and self._store_once(pid, str(offer.get("name") or pid), job["id"], hooks):
            self._cover(job, pid, hooks)
            return True
        return not hooks.stopped() and self._make_app(job, hooks, current, tried)

    def _store_once(self, pid: str, name: str, jid: str, hooks: "_Hooks") -> bool:
        """Is this store app on her bot, asking her once however many jobs want it? These jobs' threads run side by side:
        one raises the card, the others wait for her answer, stepping aside as any wait does."""
        with self._store_lock:
            mine = pid not in self._store_said
            if mine:
                self._store_said[pid] = None
        if mine:
            here = any(r.get("id") == pid and r.get("status") != "removed" for r in self.link.registry().get("rows") or [])
            self._store_said[pid] = "" if here else self._add_store(pid, name, jid, hooks, "")
        else:
            hooks.wait_for(lambda: self._store_said.get(pid) is not None or None, scout.STORE_WAIT_S)
        return self._store_said.get(pid) == ""

    def _store_allowed(self) -> set:
        """D181: the store apps this build may raise a card for: each one a job's plan offered (the plan's store
        suggestions are judged before they reach her card), and those the shortlist judge says fit her goal and one of
        its jobs, in ONE ask over the store's apps, made once. No usable answer: those the strict word rule matches to a
        job (D154: a build works with no model). A judge's no is never one."""
        with self._store_lock:
            if self.__dict__.get("_allowed") is not None:
                return self._allowed
            ok = {str((j.get("plan") or {}).get("store", {}).get("package") or "").split(":", 1)[-1]
                  for j in self.b.get("jobs") or [] if isinstance((j.get("plan") or {}).get("store"), dict)} - {""}
            shop = [r for r in self.link.registry().get("store") or [] if isinstance(r, dict) and r.get("id")][:find.JUDGE_SHELF]
            if shop:
                finder = find.Finder(self.link, Path(self.cache or tempfile.mkdtemp(prefix="toolsmith-judge-")))
                finder.goal_text = str(self.b.get("goal") or "")
                jobs = "; ".join(str(j.get("name") or "") for j in self.b.get("jobs") or [])
                verdict = finder.judge(f"one of: {jobs}"[:200], [dict(r, does=r.get("description")) for r in shop])
                ok |= {str(shop[n]["id"]) for n in (verdict or {}).get("yes") or []}
                if verdict is None:                # no judge answer: the store's listing on the strict word rule (D154)
                    js = [j for j in self.b.get("jobs") or [] if isinstance(j, dict)]
                    terms = find.build_subject(next((j["subject"] for j in self.b.get("jobs_in") or [] if j.get("subject")), []),
                                               finder.goal_text)
                    other = find.other_words(finder.goal_text, js, terms)
                    ok |= {str(find.store_by_words(j, shop, terms, other).get("package") or "") for j in js} - {""}
            self._allowed = ok
            return ok

    def _add_store(self, pid: str, name: str, jid: str, hooks: "_Hooks", why: str) -> str:
        """A store app's normal add, through its normal Yes card. "" when it is on her bot now, else why not."""
        if pid not in self._store_allowed():       # D181: the one decision which store apps a build may raise
            return (f"{name} was not on the plan you said Yes to, and your bot's brain did not say it fits your goal, "
                    "so Toolsmith does not ask to add it.")
        try:
            cid = str(self.link.store_add(jid, pid)["consent_id"])
        except Refused as exc:
            return str(exc)
        hooks.status("waiting_yes", f"Your Yes to add {name}"[:120], trying=None)
        hooks.say(cut_text(f"Toolsmith wants to add {name} from the PuffPAI store" + (f": {why}" if why else ".")
                           + " It waits for your Yes on its card.", 300))

        def answered() -> dict | None:
            got = self.link.store_add_state(cid)
            return None if got.get("waiting") else got
        got = hooks.wait_for(answered, scout.STORE_WAIT_S) or {"ok": False, "said": "Stopped before her answer."}
        hooks.status("building", scout.LOOKING, trying=None)
        if not got.get("ok"):
            said = str(got.get("said") or f"{name} was not added.")
            hooks.say(said[:300])
            return said
        hooks.say(cut_text(str(got.get("said") or f"You said Yes. {name} is added."), 300))
        return ""

    def _make_app(self, job: dict, hooks: "_Hooks", current: dict, tried: list[dict]) -> bool:
        """An app made for this job (D177, ``make``): the template, the agreed list, tests first on a cloud build, small
        pieces, and done only when it runs (its tests, ``puffpai check``, each sample ask). Drawbridge's check, then its own
        Yes card, as any app Toolsmith builds. True when the job has its answer; else the reason is the last of *tried*."""
        return make.make_app(self, job, hooks, current, tried)

    def _write_skill(self, job: dict, cand: dict, text: str, hooks: "_Hooks", current: dict, tried: list[dict],
                     source: str = "") -> str:
        """A skill Toolsmith writes for the goal (D152): the try's own empty folder, Drawbridge's check, its one SKILL.md,
        and its own Yes card, as any app it builds. Its package id, or "" with the reason on the job."""
        jid = job["id"]
        hooks.label = str(cand["name"])
        self._status(jid, "building", cand["name"], trying=cand["name"])
        t = tries.Try(job, cand, link=self.link, settings=self.settings, hooks=hooks, shell=self.shell, os_name=self.os_name)
        current["try"] = t
        t.built_with = hooks.models.used(False)
        said = t.write_skill(text, source)
        got = adopt.install(t, self.link) if t.result else {"ok": False, "said": said}
        if not got["ok"]:
            why = why_of(cand["name"], got["said"])
            tried.append({"name": cand["name"], "ref": cand["ref"], "why": why})
            self.link.job_status(jid, tried={"name": cand["name"], "ref": cand["ref"], "why": why})
            t.close()
            current["try"] = None
            return ""
        current["try"] = None
        return str(got["id"])

    def _ask_holds(self, job: dict, set_aside: list[dict], hooks: "_Hooks", tried: list[dict]) -> list[dict]:
        """No fully checked candidate worked: ONE card for the job lists those set aside, and the job waits
        for her answer (stepping aside like a "Your turn" step). The candidates she ticked, in plan order."""
        jid = job["id"]
        holds_ask = getattr(self.link, "holds_ask", None)
        got = holds_ask(jid) if callable(holds_ask) else {}
        if not got.get("consent_id"):
            for c in set_aside:
                why = got.get("said") or "Drawbridge set it aside, and no card could be shown"
                tried.append({"name": c["name"], "why": why_of(c["name"], why)})
            return []
        names = ", ".join(c["name"] for c in set_aside)
        hooks.label = ""
        hooks.status("waiting_you", str(got.get("title") or "Your Yes for apps Drawbridge set aside")[:120],
                     trying=None)
        tunnel = str(got.get("tunnel") or "")          # D117: the Core's words, only when an app on the card has one
        if tunnel:                                     # first, so a long list of names is what the 300 characters cut
            hooks.say(f"{tunnel} One card asks you about {names}. Nothing from it runs before you answer." if got.get("alone")
                      else f"{tunnel} No other app worked, so one card asks you about the ones set aside: {names}. "
                           "Nothing from them runs before you answer.")
        else:
            hooks.say(f"Drawbridge couldn't check some of the files of {names}, so one card asks you. Nothing from it "
                      "runs before you answer."[:300] if got.get("alone") else
                      f"No other app worked, so one card asks you about the ones set aside: "
                      f"{names}. Nothing from them runs before you answer."[:300])

        def answered() -> dict | None:
            st = self.link.holds_state(jid)
            return st if st.get("state") != "pending" else None
        st = hooks.wait_for(answered, 7 * 24 * 3600) or {"try": [], "skipped": [
            {"name": c["name"], "ref": c["ref"], "why": "stopped before your answer"} for c in set_aside]}
        for x in st.get("skipped") or []:
            name = str(x.get("name") or x.get("ref") or "")
            why = str(x.get("why") or "skipped")
            tried.append({"name": name, "why": why})
            self.link.job_status(jid, tried={"name": name, "ref": str(x.get("ref") or ""), "why": why})
        refs = set(st.get("try") or [])
        return [c for c in set_aside if c["ref"] in refs]

    def _prove_service(self, job: dict, pkg_id: str, manifest: dict, hooks: "_Hooks", chosen: bool = False,
                       made: dict | None = None) -> None:
        """D124: a service with no page works only when the brain can reach it. Caretaker reads its tools and checks its
        health just after it starts, so this waits for that, then asks the brain as for any package with tools."""
        def seen() -> dict | None:
            row = next((r for r in self.link.registry().get("rows") or [] if r.get("id") == pkg_id), None)
            ready = row is not None and row.get("abilities") and (row.get("health") or {}).get("checked_at")
            return row if ready or (row is not None and row.get("status") not in ("running", "installing")) else None
        got = hooks.wait_for(seen, SERVICE_WAIT_S)
        name = str(manifest.get("name") or pkg_id)
        if not got or not got.get("abilities"):
            self._status(job["id"], "not_yet", f"{name} was added, but your bot's brain can't reach its tools yet, so it is "
                                               "not counted as working.", trying=None)
            return
        self._prove_tools(job, got, new=True, chosen=chosen, made=made)

    def _prove_tools(self, job: dict, row: dict, new: bool = False, chosen: bool = False, made: dict | None = None) -> None:
        """A package already on the bot: it works for this job only when the brain, given the job's own words,
        picks one of its tools (``puffpai check`` item 12's test) AND Caretaker's health check passes. *chosen*: the
        company's model chose it (D152), so the small brain is not asked to agree: its tools listed and its health are the proof."""
        name = str(row.get("name") or row["id"])
        health = row.get("health") or {}
        result = {"package": row["id"], "url": "", "proof": {"result": "", "health": health}, "notes": [],
                  **({"made": made} if made else {})}     # D177: a made app's agreed list and its proof
        tools = [str(a.get("tool") or "") for a in row.get("abilities") or []]
        got = {"ok": True, "called": tools} if chosen else find.picks(self.link, row["id"], find.job_ask(job))
        result["proof"]["ask"] = {"ask": find.job_ask(job), "called": list(got.get("called") or [])[:5]}
        if not got.get("ok"):
            # Her line in plain words; the brain's own reason (tool names) stays in the result's detail (lane I8a).
            how = "could not be asked" if got.get("asked") is False else "did not pick it"
            why = f"{name} is on your bot, but your bot's brain {how} for this job, so it is not counted as working."
            result["proof"]["detail"] = str(got.get("reason") or "no reason given")[:300]
            result["proof"]["result"] = "not_yet"
            self._status(job["id"], "not_yet", why, trying=None, result=result)
            return
        if row.get("status") == "running" and health.get("ok"):
            asks = {tool: str(v[0]) for tool, v in (row.get("examples") or {}).items() if isinstance(v, list) and v}
            # The sample ask of the tool the brain picked for this job ("Weekly meal planner" -> list_meal_plan's),
            # else the one most about this job's words; none of them is about it: no example.
            picked = [c.split(".", 1)[1] for c in got.get("called") or [] if c.startswith(f"{row['id']}.")]
            want = find.stems(f"{job.get('name') or ''} {job.get('does') or ''}")
            near = max(asks.items(), key=lambda a: len(want & find.stems(f"{a[0]} {a[1]}")), default=("", ""))
            example = next((asks[t] for t in picked if t in asks), "") or (
                near[1] if want & find.stems(f"{near[0]} {near[1]}") else "")
            by = (job.get("plan") or {}).get("reuse_by")
            ticked = by == "tick"
            # What its tool does, in its own words, never the tool's name (lane I8a); the name is in proof.ask.
            mine = [c for c in got.get("called") or [] if c.startswith(f"{row['id']}.")]
            does = find.tools_said(mine, [row], "can")
            flags = find.tool_flags(mine, [row])
            if flags:
                result["proof"]["detail"] = "; ".join(flags)[:300]     # kept off her line: said in the log
            line = (f"{name} is already on your bot" + (", you ticked it for this job" if ticked else "")
                    + f": {does}, and its health check passes.")
            if new:                                # D124, D152: what Toolsmith built may have a page too
                line = (f"{name} is added, with its own page: {does}, and its health check passes." if (row.get("ui") or {}).get("pages")
                        else f"{name} runs as a service your bot can use, with no page: {does}, and its health check passes.")
            if by == "store":                      # her tick added it with this plan: the add-card's words (D104)
                line = f"You said Yes. {name} is added: {does}, and its health check passes."
            line += f" Ask the chat, for example: \"{example}\"." if example else " Ask the chat to use it."
            result["proof"]["result"] = "working"
            self._status(job["id"], "working", line, trying=None, result=result)
            return
        if row.get("status") != "running":
            why = f"{name} is on your bot but is {row.get('status') or 'not running'}. Start it from the Desktop."
        else:
            why = (f"{name} is on your bot, but its health check did not pass: "
                   f"{health.get('reason') or 'not checked yet'}.")
        result["proof"]["result"] = "not_yet"
        self._status(job["id"], "not_yet", why, trying=None, result=result)

    @contextlib.contextmanager
    def _proving(self, hooks: Any):
        """D206: the job's hooks for :meth:`_prove`'s page wait (its line, and the stop every wait of a build honours),
        on this thread only, so one job's wait never speaks for another."""
        here = self.__dict__.setdefault("_here", threading.local())
        here.hooks = hooks
        try:
            yield
        finally:
            here.hooks = None

    def _prove(self, job: dict, pkg_id: str, manifest: dict | None, notes: list[str] | None = None) -> dict | None:
        rows = self.link.registry().get("rows") or []
        row = next((r for r in rows if r.get("id") == pkg_id), None)
        name = str((row or {}).get("name") or (manifest or {}).get("name") or pkg_id)
        url = ""
        pages = ((manifest or {}).get("ui") or (row or {}).get("ui") or {}).get("pages") or []
        if pages:
            url = str(pages[0].get("url") or "")
        port = (row or {}).get("port")
        if "{port}" in url:
            url = url.replace("{port}", str(port)) if port else ""
        if not url:
            self._status(job["id"], "not_yet", f"{name} has no page address Toolsmith can check.", trying=None)
            return None
        timing = (getattr(self, "settings", None) or {}).get("timing") or {}
        hooks = getattr(self.__dict__.get("_here"), "hooks", None)
        # D206: its page gets as long as its try could wait for it, and the job line says it is waiting.
        got = prove.prove(self.link, row, pkg_id, name, job, url, {
            "wait_s": float(timing.get("page_wait_s") or prove.PAGE_WAIT_S),
            "poll_s": float(timing.get("poll_s") or prove.PAGE_POLL_S), "sleep": getattr(self, "sleep", time.sleep),
            "now": getattr(hooks, "now", None), "stopped": getattr(hooks, "stopped", None)})
        result = {"package": pkg_id, "url": url, "proof": got, "notes": (notes or [])[:20]}
        if got["result"] == "working":
            # The Prove step and chat say "<job>: works." first, so this line never says "works" again.
            line = f"The brain read {name}: {got['answer'][:200]}"
            if adopt.made(getattr(self, "_built", {}).get(pkg_id)):
                line = f"Toolsmith built {name} itself for this job. {line}"
            self._status(job["id"], "working", line, trying=None, result=result)
        else:
            self._status(job["id"], "not_yet", got["why"], trying=None, result=result)
        return got


def build(link: Any, cache: Path | None = None) -> None:
    Builder(link, cache=cache).run()


def run(msg: dict, link: Any) -> int:
    """The process's one task. 0 when it ran to its end (jobs may still be held)."""
    do = str(msg.get("do") or "")
    if do == "plan":
        plan(link, Path(str(msg.get("cache") or ".")))
        return 0
    if do == "build":
        log(BUILD_STARTED)
        build(link, Path(str(msg["cache"])) if msg.get("cache") else None)
        return 0
    return 2


__all__ = ["ACTIVE", "BUILD_STARTED", "Builder", "LEFT_MARK", "NOTHING_LINE", "UNEXPECTED_LINE", "VAULT_HELD_LINE",
           "build", "log", "log_error", "plan", "run"]
