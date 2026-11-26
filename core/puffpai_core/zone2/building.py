"""What the chat knows of builds (D213, D215): the Builder page's own status, said truly, with no new access.

The owner's live test: Builder showed a build with four jobs "Still working", and the chat said it saw no active builds
and that it is "not able to build or install new apps". The brain had no word of builds at all. Now, while a build is
open, its prompt holds one short line of Core facts and her own goal (how many jobs, how many finished, that Toolsmith is
trying an app, minutes), and ``list_installed`` a build row with the same words. The brain is given NO text that came from
the internet about a build (the verifier, round two): never a found app's name, description, address or repository, and
never a job's name. ``/builds`` (terminal and window, no model, her eyes) also shows each app being tried, by name, on a
line of its own after "App being tried:".

D215: the loop's claim guard takes these exact sentences (:func:`known`) as the Core's own words, and when it fires while
a build is unfinished it answers with :func:`status_line`.

D216: the chat can stop a build, with her Yes. ``stop_build`` (``Concierge``) never stops anything by itself: for one
build it raises ONE Yes card written here by the Core (:func:`stop_question`, :func:`stop_card`), and only her Yes on
that card stops exactly the build the card names (``wiring.stop_build``, D212's ``stop_by_owner``). What the brain gets
back is Core facts only (:func:`stop_result`, :func:`stop_list`): never the goal, an app's name or a job's name. The
three ways to stop one are said in one place: :data:`STOP_WHERE`; a turn with no ``stop_build`` (a routine's, an outside
AI's) is told only the two by hand (:data:`STOP_BY_HAND`), never "call stop_build" or "tell me to stop it".

D230 (chat side): her own words pick the build. "stop the comfyui build" names the build whose goal is "Connect my
ComfyUI" (:func:`named_by`, words of the goal as Builder shows it, in code, never the model's choice), and that build's
ONE card is raised; she is never asked for a code. Only when her words fit none or more than one is she asked, by each
build's goal in her words (:func:`stop_which`), never by a code alone. Her Yes on the card is still the only stop.
"""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import datetime
from typing import Any, Optional

#: The ways she stops a build by hand (D212's Builder control and /stop-build): all a turn with no stop_build may say.
STOP_BY_HAND = "press Stop this build on Builder, or type /stop-build."
#: The three ways she stops a build (D212's two, and D216's ask in chat). One constant (``logic.js`` holds the same).
STOP_WHERE = "tell me to stop it and I will ask your Yes, or " + STOP_BY_HAND
#: The one true line about who builds apps (D213 (4)).
WHO_BUILDS = ("Toolsmith finds and builds apps for her goal after her Yes on its plan card; this chat does not install "
              "apps itself (ask_toolsmith asks Toolsmith).")
NONE_NOW = "No build is running now."
#: Said to the brain where an app's name would be: it never gets the name (it came from the internet).
SEE_WHICH = "Type /builds or open Builder to see which app."
#: Her eyes only (``/builds``): each app being tried, on a line of its own.
APP_LINE = "App being tried: {name}"
#: Job states that are still under way (``zone3.toolsmith_host.store``), and the ones that ended.
_WAITS = {"waiting_you": "waiting for you on Your turn", "waiting_vault": "waiting for your vault to be unlocked",
          "waiting_yes": "waiting for your Yes on its plan card"}
BUILDS_SAID = 3


def _clean(text: Any, most: int) -> str:
    s = "".join(c for c in str(text or "") if not unicodedata.category(c).startswith("C"))
    s = " ".join(s.split())
    return s if len(s) <= most else s[:most - 3].rstrip() + "..."


def _open(job_status: str) -> bool:
    s = str(job_status or "")
    return s.startswith("building") or s in _WAITS


def _minutes(created: Any, now: float) -> Optional[int]:
    try:
        at = datetime.fromisoformat(str(created).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None
    n = int((now - at) // 60)
    return n if n >= 0 else None


def open_builds(status: Any, now: Optional[float] = None) -> list[dict]:
    """The builds still under way, newest first, as plain facts: ``{"goal", "jobs", "finished", "building", "trying",
    "waiting", "minutes"}``. Read only from the summary rows Builder shows (``goal``, ``created_at``, each job's
    ``status``); any other field is never read, job names included. ``trying`` (the names of apps being tried, from the
    internet) is for her eyes only: :func:`said` alone uses it."""
    now = time.time() if now is None else now
    rows_ = status.get("builds") if isinstance(status, dict) else None
    out = []
    for b in rows_ if isinstance(rows_, list) else []:
        if not isinstance(b, dict):
            continue
        jobs = [j for j in b.get("jobs") or [] if isinstance(j, dict)]
        states = [str(j.get("status") or "") for j in jobs]
        if not any(_open(s) for s in states):
            continue
        trying: list[str] = []
        for s in states:
            if s.startswith("building: "):
                app = _clean(s[len("building: "):], 60)
                if app and app not in trying:
                    trying.append(app)
        goal = _clean(b.get("goal"), 80)
        out.append({"goal": goal, "brain_goal": _brain_goal(goal, b.get("goal_by")), "jobs": len(jobs),
                    "finished": sum(1 for s in states if not _open(s) and s != "planned"),
                    "building": sum(1 for s in states if s.startswith("building")),
                    "trying": trying[:3], "waiting": [_WAITS[s] for s in dict.fromkeys(states) if s in _WAITS],
                    "minutes": _minutes(b.get("created_at"), now), "created_at": str(b.get("created_at") or ""),
                    # D216, for the stop card only (never a brain input): its id, whether her plan Yes started it,
                    # and the goal whole, as Builder shows it.
                    "id": str(b.get("id") or ""), "started": b.get("started") is True,
                    "goal_whole": str(b.get("goal") or "")})
    out.sort(key=lambda x: x["created_at"], reverse=True)
    return out


#: An address or a repository-shaped word in a goal: never given to the brain, even in her own words.
_LINKISH = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://|\b(?:mailto|javascript|data|file|vbscript):|www\.|"
                      r"\b[\w-]+\.(?:com|org|net|io|dev|app|ai|co|gg|xyz|info|me|sh|ly)\b|[\w.-]+/[\w.-]+")


def _brain_goal(goal: str, goal_by: Any) -> str:
    """The goal as the brain may be given it (round three): only her own typed words (``goal_by == "owner"``, set where
    the build was made; a goal the Core made from a repository, a store row or a job name, or an older record with no
    such field, is not hers), and only with no address and no ``owner/repo`` word in it. Else ""."""
    if goal_by != "owner" or not goal or _LINKISH.search(goal):
        return ""
    return goal


def _sentences(b: dict, *, for_brain: bool = False) -> list[str]:
    """One build as the Core's own sentences: Core facts, never an app's name. Her goal's words for her eyes; for the
    brain only :func:`_brain_goal`'s, else "a goal you gave"."""
    done = "none finished" if not b["finished"] else f"{b['finished']} finished"
    goal = b["brain_goal"] if for_brain else b["goal"]
    whose = f'your goal "{goal}"' if goal else "a goal you gave"
    out = [f'A build is running now for {whose}: {b["jobs"]} job{"" if b["jobs"] == 1 else "s"}, {done}.']
    if b["trying"]:
        out.append("Toolsmith is trying an app.")
    elif b["building"]:
        out.append("Its jobs are under way.")
    out += [f"A job is {w}." for w in b["waiting"]]
    if b["minutes"] is not None:
        out.append(f"It started {b['minutes']} minute{'' if b['minutes'] == 1 else 's'} ago.")
    return out


def _brain_one(b: dict) -> str:
    return " ".join(_sentences(b, for_brain=True) + ([SEE_WHICH] if b["trying"] else []))


def said(status: Any, now: Optional[float] = None) -> str:
    """What ``/builds`` says to her, with no model: each open build (3 at most), each app being tried on a line of its
    own (so a name can't read as the bot's words), then where to stop one."""
    found = open_builds(status, now)
    if not found:
        return NONE_NOW
    lines: list[str] = []
    for b in found[:BUILDS_SAID]:
        lines.append(" ".join(_sentences(b)))
        lines += [APP_LINE.format(name=n) for n in b["trying"]]
    if len(found) > BUILDS_SAID:
        lines.append(f"And {len(found) - BUILDS_SAID} more on Builder.")
    return "\n".join(lines + ["To stop one: " + STOP_WHERE])


def status_line(status: Any, now: Optional[float] = None) -> str:
    """The Core's build status as the brain may be given it ("" when no build is unfinished): for D215's truth line."""
    found = open_builds(status, now)
    return " ".join(_brain_one(b) for b in found[:BUILDS_SAID]) + (
        f" And {len(found) - BUILDS_SAID} more on Builder." if len(found) > BUILDS_SAID else "")


def rows(status: Any, now: Optional[float] = None, can_stop: bool = True) -> list[dict]:
    """The open builds as rows of ``list_installed``'s answer, so "what is installed" says a build is under way. Core
    facts and her goal only."""
    return [{"id": "build", "name": b["brain_goal"] or "a build", "kind": "build", "status": "building", "has_tools": False,
             "description": _brain_one(b) + " To stop one: " + (STOP_WHERE if can_stop else STOP_BY_HAND)}
            for b in open_builds(status, now)[:BUILDS_SAID]]


#: D216: what the brain is told about stopping, while a build is open (small-model care: when, and what not to claim).
STOP_NOTE = ("When she asks to stop, cancel or end a build, call stop_build: it asks her Yes on a card. Never say a "
             "build stopped until the result of stop_build says so.")


def brain_line(status: Any, now: Optional[float] = None, can_stop: bool = True) -> str:
    """The one prompt line while a build is open, "" when none is (the prompt stays small). *can_stop*: this turn has
    ``stop_build`` (D216); a turn without it (a routine's, an outside AI's) is told only the ways by hand."""
    found = open_builds(status, now)
    if not found:
        return ""
    return ("Builds now, as the Builder page shows the owner: " + status_line(status, now)
            + " When she asks about builds, installs, apps being added, Toolsmith or what you are doing, tell her "
              "this, and say it is Toolsmith's work, not yours. " + WHO_BUILDS
            + (" " + STOP_NOTE + " If she asks how to stop one, tell her: " + STOP_WHERE if can_stop else
               " You can't stop a build here; if she asks how to stop one, tell her: " + STOP_BY_HAND))


def known(status: Any, now: Optional[float] = None) -> list[str]:
    """D215: the Core's own status words the brain was given this turn, each a whole string the claim guard takes as
    true when an answer repeats it character for character: the status, each build's line, each of its sentences."""
    found = open_builds(status, now)[:BUILDS_SAID]
    out = [status_line(status, now)] if found else []
    for b in found:
        out.append(_brain_one(b))
        out += _sentences(b, for_brain=True) + ([SEE_WHICH] if b["trying"] else [])
    return [k for k in dict.fromkeys(out) if k]


# -- D216: the chat stops a build, with her Yes --------------------------------------------------------------------------
STOP_TOOL = "stop_build"
#: The question's kind: ``wiring.core_question`` raises its ONE card.
STOP_KIND = "stop_build"
STOP_WORDS = ("Stop one of the owner's builds, after her Yes on a card.")
STOP_SCHEMA = {"type": "object", "properties": {"build": {
    "description": "The build's code from this tool's own list, like a1b2c3. Leave it out when one build is running "
                   "or when her words name the build."}},
    "required": [], "additionalProperties": False}
#: Words in her message that offer the tool on a turn with no build open (so "stop the build" is answered truly).
STOP_ASKED = frozenset({"stop", "stopping", "cancel", "halt", "end", "abort", "kill", "build"})
#: The card (her eyes). The two "what" lines are D212's, word for word (``logic.js`` ``STOP_STARTED``/``STOP_NOT_STARTED``).
STOP_TITLE = "Stop this build?"
STOP_STARTED = ("Toolsmith stops working on this build now. Apps it already added stay. Check again can start its "
                "unfinished jobs later.")
STOP_NOT_STARTED = ("Toolsmith stops this build before it starts, and its cards close. Apps it already added stay. To "
                    "build it later, start a new build.")
#: One fixed line on every stop card (the lead's decision): the Core can't tell where an ask came from, so it says both.
STOP_WHY = ("The chat asked to stop this build. It may be asking because of your words, or because of words it read in an "
            "app, a page or a document. Say Yes only if you want this one stopped.")
#: What the brain hears back (Core facts only). The ended line is D212's (``toolsmith_host`` ``OWNER_STOPPED_ENDED_LINE``).
STOP_DONE = "Stopped by you. It was the build for a goal you gave: {jobs}, {done}. {what}"
STOP_NONE = "No build is running now, so there is nothing to stop."
#: D230: her words keep the build they name ("don't stop the comfyui build", "not the comfyui one").
#: A negation counts against a build only when the build's name words follow it within :data:`_KEEP_REACH` words.
_KEEP = re.compile(r"\b(?:don'?t\s+stop|dont\s+stop|do\s+not\s+stop|not|keep|leave)\b")
_KEEP_REACH = 4
#: What follows a negation that is about the other builds, never the named one ("not the other one", "keep the rest").
_THE_OTHERS = ("the other", "the rest", "everything else", "anything else", "all the other", "all the rest")
#: Her words that ask to stop the others ("stop the other one", "stop the rest", "stop everything else").
_STOP_OTHERS = re.compile(r"\bstop\s+(?:the\s+other|the\s+rest|everything\s+else|all\s+the\s+other|all\s+the\s+rest)")
_NOT_BEFORE_STOP = re.compile(r"\b(?:don'?t|dont|do\s+not)\s*$")
STOP_KEPT = "The only build running is the one you said to keep, so nothing was stopped."
STOP_SPARED = "Nothing was stopped."
STOP_WHICH = ("More than one build is going. Ask the owner the question in ask, as it is. When she answers, call "
              "stop_build again with that build's code. Each stop needs her own Yes.")
STOP_ENDED = "This build had already ended, so nothing was stopped."
STOP_GONE = "That build is not there any more, so nothing was stopped."
STOP_NO_TOOLSMITH = "Toolsmith is not part of this Core, so nothing was stopped."
STOP_SAID_NO = "You said No, so nothing was stopped."
STOP_NO_YES = "No Yes came on the stop card, so the chat stopped nothing."
#: No card could be raised at all (no way to ask here, or the consent store would not take it).
STOP_NO_CARD = "The chat could not ask you, so nothing was stopped."
STOP_NOT_APPROVED = "this stop was not approved"
STOP_ONLY_CHAT = "a build is stopped from chat only in a chat turn"
STOP_BAD_CODE = ("build is a code from stop_build's own list, like a1b2c3, and no unfinished build has that code now. "
                 "Leave build out when one build is running")
STOP_LISTED = 9
_CODE = re.compile(r"^[0-9a-f]{4,12}$")


def code_of(build_id: str) -> str:
    """A build's short code for the brain: the random end of its id (``20261113-101500-a1b2c3`` -> ``a1b2c3``), made by
    the Core, never from a name. An id of another shape is its own code."""
    tail = str(build_id or "").rsplit("-", 1)[-1].lower()
    return tail if _CODE.match(tail) else str(build_id or "")


def _jobs(b: dict) -> tuple[str, str]:
    return (f"{b['jobs']} job{'' if b['jobs'] == 1 else 's'}",
            "none finished" if not b["finished"] else f"{b['finished']} finished")


#: D230: words in her message that say "stop" or "a build" but name no build, so they never pick one.
_NOT_A_NAME = STOP_ASKED | frozenset(
    "a an and are as at be builds by can could do for from go going have i in is it its job jobs just me my now of on "
    "one ones or our please right running started still that the them these thing this those to toolsmith up us want "
    "we what which will with would you your all both current".split())
_WORD = re.compile(r"[a-z0-9]+")


def _name_words(text: Any) -> set[str]:
    """Her words, or a goal's, as the words that can name a build: lower case, each plural also without its s, and each
    pair of neighbours joined ("Comfy UI" is also "comfyui"). Never the words of :data:`_NOT_A_NAME`. A set of words
    (no order) is taken word by word, with no pairs."""
    if isinstance(text, (set, frozenset, list, tuple)):
        out = {w for t in text for w in _WORD.findall(str(t).lower())}
    else:
        found = _WORD.findall(str(text or "").lower())
        out = set(found) | {a + b for a, b in zip(found, found[1:])}
    out |= {w[:-1] for w in out if w.endswith("s") and len(w) > 3}
    return {w for w in out if len(w) > 1 and w not in _NOT_A_NAME}


def named_by(found: list, said: Any) -> list:
    """D230: the open builds her own words name, by the words of each build's goal as Builder shows it ("stop the comfyui
    build" names the build whose goal is "Connect my ComfyUI"). Only the builds with the most words in common, and none
    when no word is shared. *said*: her message, or its words. Code only: no model picks the build, and nothing here is
    given to the brain."""
    mine = _name_words(said)
    if not mine:
        return []
    scored = [(len(mine & _name_words(b.get("goal_whole") or b.get("goal"))), b) for b in found]
    best = max((s for s, _b in scored), default=0)
    return [b for s, b in scored if best and s == best]


def _kept_and_others(said: str, build: dict) -> tuple[bool, bool]:
    """D230: ``(kept, stop_others)``. *kept*: a negation ("don't stop", "do not stop", "not", "keep", "leave") is followed
    within :data:`_KEEP_REACH` words by *build*'s name words (:func:`named_by`), and not by "the other", "the rest" and
    the like. *stop_others*: her words also ask to stop the others ("stop the other one"), not after "don't"."""
    low = " ".join(said.lower().replace("’", "'").split())
    kept = False
    for m in _KEEP.finditer(low):
        after = _WORD.findall(low[m.end():])[:_KEEP_REACH]
        window = " ".join(after)
        if any(window.startswith(o) for o in _THE_OTHERS):
            continue
        if after and named_by([build], window):
            kept = True
    stop_others = any(not _NOT_BEFORE_STOP.search(low[:m.start()]) for m in _STOP_OTHERS.finditer(low))
    return kept, stop_others


def stop_pick(status: Any, build: Any = None, now: Optional[float] = None, said: Any = None) -> tuple[str, Any]:
    """Which build a call means: ``("none", None)``, ``("which", [builds])`` or ``("one", build)``. *build*: a code from
    :func:`stop_list` or a whole build id, matched exactly (never against a goal or a name). A code that fits no
    unfinished build, or more than one, raises ``ValueError`` (the tool's :class:`~.tools.BadArgs`).

    D230: *said* is HER message (or its words), never the model's. When it names exactly one open build by its goal
    (:func:`named_by`), that build is the one, whatever code the model gave. When it names more than one, and the model
    gave no code, the question lists only those."""
    found = open_builds(status, now)
    if isinstance(build, bool) or not isinstance(build, (str, int, type(None))):
        raise ValueError(STOP_BAD_CODE)
    want = " ".join(str(build if build is not None else "").split()).lower()
    if not found:
        return "none", None
    named = named_by(found, said) if said is not None else []
    if isinstance(said, str):
        # D230: a negation counts only against the build whose name it governs ("don't stop the comfyui build", "keep
        # the recipe box going"); "not the other one" and "keep the rest" keep the others, never the named build
        mentioned = [b for b in found if named_by([b], said)]
        kept = [b for b in mentioned if _kept_and_others(said, b)[0]]
        if kept:
            left = [b for b in mentioned if b not in kept]
            if len(left) == 1:
                return "one", left[0]                      # "keep the recipe box going but stop the comfyui build"
            if left:
                return "which", left
            if _kept_and_others(said, kept[0])[1]:         # "don't stop the comfyui build, stop the other one"
                others = [b for b in found if b not in kept]
                return ("one", others[0]) if len(others) == 1 else ("which", others) if others else ("kept", kept[0])
            return "spared", kept[0]                       # "don't stop the comfyui build": nothing is stopped
    if len(named) == 1:
        return "one", named[0]
    if not want:
        return ("one", found[0]) if len(found) == 1 else ("which", named or found)
    hits = [b for b in found if want in (code_of(b["id"]), b["id"].lower())]
    if len(hits) != 1:
        raise ValueError(STOP_BAD_CODE)
    return "one", hits[0]


def stop_list(found: list) -> dict:
    """The Core's own list, goal-free: each build by its code, jobs, finished and minutes."""
    rows_ = [{"build": code_of(b["id"]), "jobs": b["jobs"], "finished": b["finished"],
              **({"started_minutes_ago": b["minutes"]} if b["minutes"] is not None else {})} for b in found[:STOP_LISTED]]
    return {"stopped": False, "changed": False, "builds": rows_, "said": STOP_WHICH}


def _goal_said(b: dict) -> str:
    """One build as the question names it: her own typed goal (the brain may have it, D213 round three), else when it
    started and its jobs. Never a code alone, and never a goal the Core or the internet wrote."""
    if b.get("brain_goal"):
        return f'the build for "{b["brain_goal"]}"'
    jobs, _done = _jobs(b)
    if b.get("minutes") is not None:
        return f"the build that started {b['minutes']} minute{'' if b['minutes'] == 1 else 's'} ago ({jobs})"
    return f"the build with {jobs} that started at a time not known"


def stop_which(found: list) -> dict:
    """D230: the list when her words fit none or more than one: :func:`stop_list`, each row with its goal as
    :func:`_goal_said` says it, and ``ask``, the one finished question for her."""
    out = stop_list(found)
    shown = found[:STOP_LISTED]
    for row, b in zip(out["builds"], shown):
        row["goal"] = _goal_said(b)
    names = [row["goal"] for row in out["builds"]]
    out["ask"] = ("Which build should I stop: " + ", ".join(names[:-1]) + (", or " if len(names) > 2 else " or ")
                  + names[-1] + "?") if len(names) > 1 else f"Should I stop {names[0]}?" if names else STOP_NONE
    return out


def _when(created: Any, started: bool) -> str:
    """"Started on <date> at <time>." for a build her plan Yes started, "Planned on ..." for one not started."""
    word = "Started" if started else "Planned"
    try:
        at = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return f"{word} at a time not known."
    return f"{word} on " + at.astimezone().strftime("%Y-%m-%d at %H:%M") + "."


def stop_question(b: dict) -> dict:
    """The question for ONE build: everything its card shows, made by the Core (the brain gives only which build).
    ``end_turn``: her No, a card with no answer, or no card at all ends the turn with one plain line, as
    ``run_command``'s does."""
    jobs, done = _jobs(b)
    started = b.get("started") is True
    return {"kind": STOP_KIND, "tool": STOP_TOOL, "build": b["id"], "title": STOP_TITLE,
            "what": STOP_STARTED if started else STOP_NOT_STARTED,
            "goal": str(b.get("goal_whole") or ""), "when": _when(b.get("created_at"), started),
            "jobs": f"{jobs}, {done}", "why": STOP_WHY,
            "facts": {"jobs": int(b["jobs"]), "finished": int(b["finished"]), "started": started},
            "end_turn": True, "said_no": STOP_SAID_NO, "no_card": STOP_NO_YES, "no_ask": STOP_NO_CARD}


def stop_card(q: dict) -> Optional[dict]:
    """The stored card for one stop question: only what her Yes covers (``card_sha``), each text as it shows (nothing
    hidden: ``commands.visible``). ``for_build``: D212's own stop of this build closes it too."""
    from .commands import visible
    build = str(q.get("build") or "")
    if q.get("kind") != STOP_KIND or not build:
        return None
    return {"title": STOP_TITLE, "what": str(q.get("what") or ""), "tool": STOP_TOOL, "build": build,
            "for_build": build, "goal": visible(str(q.get("goal") or ""))[:600],
            "when": visible(str(q.get("when") or "")), "jobs": visible(str(q.get("jobs") or "")),
            "why": str(q.get("why") or "")}


def stop_result(q: dict, stopped: Any) -> dict:
    """What the brain hears after her Yes: Core facts (the question's own numbers) and D212's words, never the goal, an
    app's or a job's name."""
    if stopped == "stopped":
        facts = q.get("facts") if isinstance(q.get("facts"), dict) else {}
        jobs, done = _jobs({"jobs": int(facts.get("jobs") or 0), "finished": int(facts.get("finished") or 0)})
        what = STOP_STARTED if facts.get("started") is True else STOP_NOT_STARTED
        return {"stopped": True, "changed": True, "said": STOP_DONE.format(jobs=jobs, done=done, what=what)}
    said = {"ended": STOP_ENDED, "gone": STOP_GONE}.get(str(stopped), STOP_NO_TOOLSMITH)
    return {"stopped": False, "changed": False, "said": said}


#: The Core's own words this tool gives the brain: the claim guard takes them out whole before it judges (as D215's).
STOP_SAID = (STOP_NONE, STOP_WHICH, STOP_ENDED, STOP_GONE, STOP_NO_TOOLSMITH, STOP_SAID_NO, STOP_NO_YES, STOP_NO_CARD,
             STOP_STARTED, STOP_NOT_STARTED, "Stopped by you. It was the build for a goal you gave:")


__all__ = ["APP_LINE", "NONE_NOW", "SEE_WHICH", "STOP_BY_HAND", "STOP_KIND", "STOP_NOTE", "STOP_SAID", "STOP_TOOL",
           "STOP_WHERE", "WHO_BUILDS",
           "brain_line", "code_of", "known", "named_by", "open_builds", "rows", "said", "status_line", "stop_card",
           "stop_list", "stop_pick", "stop_question", "stop_result", "stop_which"]
