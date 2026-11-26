"""D241: the two planning asks her company model answers: the search words and the knowledge topics. D251: and a third,
each turn of Toolsmith's ask loop.

Toolsmith's process asks the Core's ``/brain/json`` route exactly as before. The Core (``ToolsmithHost.agent_brain_json``,
the one place that decides) sends an ask to her company only when :func:`ask_of` finds it is one of these asks, for
this build, word for word: the system text must be the Core's own text for that ask (``find.QUERIES_SYSTEM``,
``knowledge.system_for``, ``knowledge.LOOP_SYSTEM``), and the user text must be the very ask Toolsmith makes for one of
this build's own jobs (:func:`expected`: the goal, the job's name and what it does). A loop turn's text is never taken
from the process: the Core writes it (:func:`loop_text`) from her ask and its own record of what her company called and
what the Core's own searches returned. Nothing a process, a model reply or a package says widens it; any other ask goes
to the model on this computer, as before. The company's reply is cut to the one list or the one tool call Toolsmith
reads (:func:`answer_of`), and then goes through the same parsing and screens the local brain's answer does.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from ..toolsmith import find
from ..toolsmith import knowledge as topics_mod
from . import knowledge as knowledge_mod

QUERIES = "search_queries"
TOPICS = "knowledge_topics"
LOOP = "agent_loop"                                   # D251: one turn of Toolsmith's ask loop
LOOP_TOOLS = ("search_materials", "find_apps", "done")
#: The longest list kept from a company reply, and the longest item (Toolsmith keeps far fewer: 8 queries, 15 topics).
MAX_ITEMS = 30
MAX_ITEM_CHARS = 200
#: A planning ask is short: past this the company counts as not reached, and this computer answers. D251: a loop turn
#: too (one short JSON call, a few seconds as a rule): 20 calls at this worst case is 400 seconds, inside the plan's own
#: time (``plan_wait_s`` 600 times ``plan_share`` 0.75 = 450), and each is far inside the link's 120 second wait.
TIMEOUT_S = 20.0
#: D245 round 2: Toolsmith waits ``find.ASK_S`` (20 s) for a search word answer, then goes on without it. So a company
#: answer to that ask counts only when it came this soon after the ask reached the Core, which leaves the model on this
#: computer :data:`LOCAL_ROOM_S` to answer instead. A later one is not used, and the card says so: one decision, one
#: record. The topic ask is waited for whole, so it keeps :data:`TIMEOUT_S`.
LOCAL_ROOM_S = 8.0


def answer_by(kind: str) -> float:
    """D245 round 2: how many seconds after the ask reached the Core her company's answer still counts."""
    return min(TIMEOUT_S, find.ASK_S - LOCAL_ROOM_S) if kind == QUERIES else TIMEOUT_S


#: Who chose the words, for the plan card and the chat reply (one line, D241).
CHOSE = "the model on this computer chose the search words and topics"
CLOUD_LINE = ("{company} chose the search words and topics for this plan, from your goal and each job's name and what it "
              "does. Everything else of this plan ran on this computer.")
#: D245 round 3: her company answered only one of the two kinds of ask (a chat or page plan asks no topics).
CLOUD_ONE = ("{company} chose {what} for this plan, from your goal and each job's name and what it does. Everything "
             "else of this plan ran on this computer.")
#: D251: her company answered every turn of the ask loop; or only its first turns, then this computer (with its why).
LOOP_LINE = "{company} chose the searches and picks for this card, from your ask and what the public catalogs returned."
LOOP_SOME = "{company} chose the first searches for this card."
LOOP_REST = "the model on this computer chose the rest"
WHY_LINES = {
    "locked": ("Your vault is locked, so your cloud model was not used for {plan}. {Chose}. Unlock your vault and ask "
               "again to use your cloud model."),
    "no_key": ("You picked {company} for Toolsmith, but its key isn't saved yet, so {chose} for this plan. Open Settings "
               "to add it."),
    "key": "Toolsmith's {company} key was not accepted, so {chose} for this plan. Check it in Settings.",
    "offline": "Toolsmith could not reach {company}, so {chose} for this plan.",
    "slow": "{company} did not answer in time, so {chose} for this plan.",
    "unusable": "{company}'s answer could not be used, so {chose} for this plan.",
    "picked": "You picked this computer's model for this plan, so {company} was sent nothing and {chose}.",
    "busy": "{company} was busy, so {chose} for this plan.",
    "cap": "This build reached its ${cap} limit, so {chose} for this plan.",
    "consent": "{change} Toolsmith sends it nothing until you say yes to that in Settings, so {chose} for this plan.",
    "no_yes": ("BuildBot has no Yes from you on record for {company}, so {chose} for this plan. Pick {company} again in "
               "Settings and say yes."),
    "not_hers": "This was not asked in your own chat, so your cloud model was not used, and {chose}.",
    # D245 round 4: a page re-plan of a build Toolsmith can't find (or of one that was not hers, outside chat)
    "not_seen": ("Toolsmith could not tell that you asked for this plan yourself on your own device, so {company} was "
                 "sent nothing and {chose}."),
    "other": "{company} could not be used just now, so {chose} for this plan.",
}
#: D245 round 3: who answered each ask of a plan run, as the Core records it (``ToolsmithHost`` ``_words``): her company
#: (its answer was used), this computer's model (its answer was usable), or neither (the job's own words are used).
BY_CLOUD, BY_LOCAL, BY_OWN = "cloud", "local", "own"


def usable(kind: str, got: Any) -> bool:
    """D245 round 3: does this answer hold at least one search word or topic Toolsmith could use? D248 (item 6): one the
    Core's screen can keep by its shape (at most ``knowledge.TOPIC_MAX_WORDS`` words and ``TOPIC_MAX_CHARS`` characters):
    an answer of only long phrases is not used, and this computer's model answers the same ask instead. D251: a loop
    turn's answer is usable when it calls one of the loop's own tools."""
    if kind == LOOP:
        return topics_mod._tool_of(got)[0] in LOOP_TOOLS
    key = "queries" if kind == QUERIES else "topics"
    raw = got.get(key) if isinstance(got, dict) else got if isinstance(got, list) else None
    return isinstance(raw, list) and any(isinstance(x, str) and x.strip() and len(x.split()) <= knowledge_mod.TOPIC_MAX_WORDS
                                         and len(x.strip()) <= knowledge_mod.TOPIC_MAX_CHARS for x in raw)


def hers(b: dict) -> bool:
    """Did the owner type this build's goal herself (X31)? A chat build only from her own device (``chat.hers``); a
    build marked ``not_hers`` (a re-plan of one that was not, D241) never. Any other build came from her owner routes."""
    chat = b.get("chat")
    if isinstance(chat, dict) and chat.get("hers") is not True:
        return False
    return b.get("not_hers") is not True


def _jobs(b: dict) -> list[dict]:
    return find.jobs_for(str(b.get("goal") or ""), b.get("jobs_in"))


def topics_asked(b: dict) -> bool:
    """Does Toolsmith's plan ask a model for this build's knowledge topics (``agent.plan`` and ``agent._plan_books``,
    from the fields ``agent_build`` gives)? A setup re-plan keeps its old topics, her subjects are the topics, books only
    uses her words, and a reading ask with a phrase the screen dropped asks no model (D239): no."""
    if isinstance(b.get("replan_topics"), list):
        return False
    if b.get("read_ask"):
        return bool(b.get("books_only")) and not knowledge_mod.fixed_subjects(b) and not b.get("read_dropped") \
            and not b.get("read_listed")              # D248: her own list is the topics
    if b.get("books_only"):
        return False
    return knowledge_mod.fixed_subjects(b) is None


def expected(b: dict, kind: str) -> list[dict]:
    """The asks Toolsmith makes for this build's jobs, built here from the build's own record (``find.search_words``,
    ``knowledge.topics``)."""
    goal = str(b.get("goal") or "")
    if kind == QUERIES:
        return [{"goal": find.split_camel(goal)[:300], "job": j["name"], "does": j["does"][:200]} for j in _jobs(b)]
    return [{"goal": goal[:600], "job": str(j.get("name") or "")[:80], "does": str(j.get("does") or "")[:200]}
            for j in _jobs(b) if not j.get("pasted")]


def raw_fields(b: dict, kind: str, ask: dict) -> dict:
    """The build record's own text for *ask* (one of :func:`expected`): the whole goal, and that job's name and what it
    does as kept on the build, before any split or cut. The company's ask is written from these, screened first
    (:func:`shape` runs only on screened text)."""
    goal = str(b.get("goal") or "")
    jobs_in = b.get("jobs_in") if isinstance(b.get("jobs_in"), list) else []
    for want, j in zip(expected(b, kind), [j for j in _jobs(b) if kind == QUERIES or not j.get("pasted")]):
        if want == ask:
            row = jobs_in[j["n"]] if j["n"] < len(jobs_in) and isinstance(jobs_in[j["n"]], dict) else {}
            if not row:                                # no jobs given: the one job is named for the goal (find.jobs_for)
                return {"goal": goal, "job": goal, "does": goal}
            return {"goal": goal, "job": str(row.get("name") or ""), "does": str(row.get("does") or "")}
    raise ValueError("not an ask of this build")


def _cut(text: str, n: int) -> str:
    """*text* at most *n* characters, ended at a space, never inside a word."""
    if len(text) <= n:
        return text
    at = text.rfind(" ", 0, n + 1)
    return text[:at].rstrip() if at > 0 else ""


def shape(kind: str, field: str, text: str) -> str:
    """What Toolsmith's own ask does to a field (``find.search_words``, ``knowledge.topics``), run on SCREENED text: the
    search ask splits run-together words in the goal; whitespace is made single; each field is cut to its length, at a
    space."""
    if field == "goal":
        return _cut(find.split_camel(text), 300) if kind == QUERIES else _cut(text, 600)
    if field == "job":
        return _cut(" ".join(text.split()), 80)
    return _cut(text, 200)


def ask_of(b: dict, system: str, user: str) -> tuple[str, dict] | None:
    """``(kind, ask)`` when this ask is one of the three, for this build while its plan is made; else None. D251: a
    turn of the ask loop of a build marked for it is ``(LOOP, {})``: its user text is never used (the Core writes her
    company's turn itself, :func:`loop_text`)."""
    if not b.get("planning") or b.get("plan_sha") or b.get("yes"):
        return None                                    # only while its plan is made, before any plan or Yes is kept
    if system == topics_mod.LOOP_SYSTEM:
        # her words held a phrase the Core's screen dropped (``agent_held``): her company is sent none of this ask
        return (LOOP, {}) if b.get("agent_ask") and not b.get("books_only") and not b.get("agent_held") else None
    if system == find.QUERIES_SYSTEM:
        if b.get("books_only"):
            return None
        kind = QUERIES
    else:
        n = sum(1 for j in _jobs(b) if not j.get("pasted"))
        if n < 1 or system != topics_mod.system_for(n) or not topics_asked(b):
            return None
        kind = TOPICS
    try:
        ask = json.loads(user)
    except (TypeError, ValueError):
        return None
    if not isinstance(ask, dict) or ask not in expected(b, kind):
        return None
    return kind, ask


def answer_of(kind: str, reply: Any) -> dict | None:
    """The company's reply as the one list Toolsmith reads (``{"queries": [...]}`` or ``{"topics": [...]}``), strings
    only, cut short; None when it holds no such list. Toolsmith then parses and the Core screens it as it does the local
    brain's answer, so a reply can never add a tool, a host, an address or a command."""
    from ...zone2.brain import read_json
    blocks = reply.get("content") if isinstance(reply, dict) else None
    text = "".join(str(c.get("text") or "") for c in blocks or [] if isinstance(c, dict) and c.get("type") == "text")
    got = read_json(text[:20_000]) if text.strip() else None
    if kind == LOOP:
        return loop_call(got)
    key = "queries" if kind == QUERIES else "topics"
    raw = got.get(key) if isinstance(got, dict) else got if isinstance(got, list) else None
    if not isinstance(raw, list):
        return None
    return {key: [x[:MAX_ITEM_CHARS] for x in raw if isinstance(x, str)][:MAX_ITEMS]}


def _one_line(x: Any, n: int) -> str:
    return " ".join(str(x).split())[:n] if isinstance(x, (str, int)) and not isinstance(x, bool) else ""


def loop_call(got: Any) -> dict | None:
    """D251: her company's loop reply as the one tool call Toolsmith reads, ``{"tool", "args"}``, with only that tool's
    own arguments, each one plain line cut short (a query as the loop cuts it); None for any other tool or shape."""
    name, args = topics_mod._tool_of(got)
    if name == "search_materials":
        return {"tool": name, "args": {"query": _one_line(args.get("query"), 100)}}
    if name == "find_apps":
        return {"tool": name, "args": {"what": _one_line(args.get("what"), 300)}}
    if name == "done":
        picks = args.get("picks") if isinstance(args.get("picks"), list) else []
        return {"tool": name, "args": {"picks": [p for p in (_one_line(p, MAX_ITEM_CHARS) for p in picks) if p][:MAX_ITEMS],
                                       "say": _one_line(args.get("say"), 300)}}
    return None


def loop_text(ask: str, calls: list[dict], searched: dict, left: int) -> str:
    """D251: one turn of the ask loop as the Core writes it for her company, never the process's text: her ask, then each
    search her company called in this plan with what the Core's own search gave for it (``searched``: by the query as
    the loop cuts it, in lower case; none kept: not sent), numbered as the loop numbers its finds
    (``knowledge.search_line``), and the calls left."""
    so_far: list[str] = []
    found: dict[str, str] = {}
    seen: set[str] = set()
    for c in calls:
        if c.get("tool") != "search_materials":
            continue                                   # find_apps and done end the loop: nothing follows them
        query = _one_line((c.get("args") or {}).get("query"), 100)
        if query.casefold() in seen:
            so_far.append(f'search_materials "{query}": already searched, same results.')
            continue
        seen.add(query.casefold())
        so_far.append(topics_mod.search_line(query, copy.deepcopy(searched.get(query.casefold()) or {}), found, {}))
    tail = f"Your next call? ({left} calls left)" if left > 1 else "This is your last call: call done with your picks."
    return f"Her ask: {ask}\n\nWhat you did so far:\n" + ("\n".join(so_far) or "nothing yet") + f"\n\n{tail}"


NAMES = {QUERIES: "search words", TOPICS: "topics"}
WHO = (BY_CLOUD, BY_LOCAL, BY_OWN)


def used(raw: Any, kept: Any) -> dict | None:
    """D245 round 4: whose words this plan really used, from the one place that decided it (Toolsmith's Finder: each
    job's searches are its screened answer's words or the job name's own; each topic ask's topics), with only the topics
    the Core's own screens kept. ``{kind: [who, ...]}`` (one per job for search words, one per topic ask that still has a
    topic), or None when the plan said nothing (an older Toolsmith)."""
    if not isinstance(raw, dict):
        return None
    queries = raw.get("queries") if isinstance(raw.get("queries"), list) else []
    keep = {str(x).casefold() for x in kept or [] if isinstance(x, str)}
    topics = [r["by"] for r in (raw.get("topics") if isinstance(raw.get("topics"), list) else [])
              if isinstance(r, dict) and r.get("by") in WHO and isinstance(r.get("topics"), list)
              and any(isinstance(x, str) and x.casefold() in keep for x in r["topics"])]
    return {QUERIES: [w for w in queries if w in WHO][:50], TOPICS: topics[:50]}


def _part(out: dict, who: str) -> str:
    """"the search words", "some of the topics", "the search words and some of the topics": what *who* supplied."""
    got = [("the " if set(out.get(k) or []) == {who} else "some of the ", NAMES[k])
           for k in (QUERIES, TOPICS) if who in (out.get(k) or [])]
    if len({lead for lead, _ in got}) == 1:            # one "the" for both: "the search words and topics"
        return got[0][0] + " and ".join(name for _, name in got)
    return " and ".join(lead + name for lead, name in got)


def _why_line(rec: dict, why: str, company: str, chose: str, plan: str) -> str:
    from .sender import _usd
    try:
        cap = _usd(float(rec.get("cap")))
    except (TypeError, ValueError):
        cap = "?"
    return WHY_LINES.get(why, WHY_LINES["other"]).format(company=company, cap=cap, change=str(rec.get("change") or ""),
                                                         chose=chose, Chose=chose[:1].upper() + chose[1:], plan=plan)


def _loop_said(rec: dict, company: str, why: str, loop: list[str], out: dict) -> dict | None:
    """D251: who chose an ask loop's searches and picks, from the Core's own record of who answered each turn (never the
    process's word). The loop's searches are its topics, so only the app finder's search words (after a loop that chose
    the app path) are said on top, as D241 says them."""
    rest = {**rec, "out": {QUERIES: list(out.get(QUERIES) or []), TOPICS: []}}
    calls = [c for c in rec.get("loop") or [] if isinstance(c, dict)]
    if all(w == BY_CLOUD for w in loop) and not any(c.get("tool") in ("search_materials", "done") for c in calls):
        return said(rest)                              # it only chose the app path: the app finder's words say the rest
    if all(w == BY_CLOUD for w in loop):              # her company answered every turn
        more = said({**rest, "why": why}, after_loop=True)
        line = LOOP_LINE.format(company=company)
        return {"by": "local" if (more or {}).get("why") else "cloud", "company": company, "asks": len(loop) + int((more or {}).get("asks") or 0),
                "why": str((more or {}).get("why") or ""), "who": f"the model on this computer, and {company} for the "
                "searches and picks", "line": f"{line} {more['line']}" if more else line}
    if BY_CLOUD in loop:                               # its first turns, then this computer (one why for the rest)
        return {"by": "local", "company": company, "asks": loop.count(BY_CLOUD), "why": why or "other",
                "who": f"the model on this computer, and {company} for the first searches",
                "line": f"{LOOP_SOME.format(company=company)} "
                        f"{_why_line(rec, why or 'other', company, LOOP_REST, 'the rest of this plan')}"}
    return said(rest)                                  # this computer answered every turn: D241's line, as before


def said(rec: dict | None, after_loop: bool = False) -> dict | None:
    """What a plan says about who chose its words, from the Core's record (``{cloud, why, company, cap, change, out}``;
    *out*: per kind, who supplied the words that were used, D245 round 4): ``{by, company, asks, why, who, line}``, or
    None when no such ask went either way for her company. Her company is named only for words that were used, per kind,
    and "some" only when it truly was some. D251: a plan run whose ask loop asked with her company in play says who
    chose its searches and picks (:func:`_loop_said`); *after_loop*: her company chose them, so a why is for the rest."""
    if not isinstance(rec, dict) or (not rec.get("cloud") and not rec.get("why")):
        return None
    company, why = str(rec.get("company") or "your company"), str(rec.get("why") or "")
    out = rec.get("out") if isinstance(rec.get("out"), dict) else {}
    loop = [w for w in out.get(LOOP) or [] if w in WHO]
    if loop:
        return _loop_said(rec, company, why, loop, out)
    asks = sum(1 for k in (QUERIES, TOPICS) for w in out.get(k) or [] if w == BY_CLOUD)
    has = lambda who: any(who in (out.get(k) or []) for k in (QUERIES, TOPICS))      # noqa: E731
    if not why and any(w != BY_CLOUD for k in (QUERIES, TOPICS) for w in out.get(k) or []):
        why = "unusable"                                # her company answered, but not all its words were used
    if not why:
        if not asks:
            return None
        whole = all(set(out.get(k) or []) == {BY_CLOUD} for k in (QUERIES, TOPICS))
        return {"by": "cloud", "company": company, "asks": asks, "why": "",
                "who": f"the model on this computer, and {company} for {_part(out, BY_CLOUD)}",
                "line": CLOUD_LINE.format(company=company) if whole
                else CLOUD_ONE.format(company=company, what=_part(out, BY_CLOUD))}
    if not has(BY_CLOUD) and not has(BY_OWN):
        chose = CHOSE                                   # only this computer answered: said as D241 says it
    else:
        chose = ", and ".join(([f"the model on this computer chose {_part(out, BY_LOCAL)}"] if has(BY_LOCAL) else []) +
                              ([f"the job's own words were used for {_part(out, BY_OWN)}"] if has(BY_OWN) else [])) \
            or CHOSE
    line = _why_line(rec, why, company, chose, "the rest of this plan" if asks or after_loop else "this plan")
    if asks:
        line = f"{company} chose {_part(out, BY_CLOUD)}. {line}"
    return {"by": "local", "company": company, "asks": asks, "why": why,
            "who": f"the model on this computer, and {company} for {_part(out, BY_CLOUD)}" if asks else "",
            "line": line}


__all__ = ["BY_CLOUD", "BY_LOCAL", "BY_OWN", "CLOUD_LINE", "CLOUD_ONE", "LOOP", "LOOP_LINE", "LOOP_REST", "LOOP_SOME",
           "LOOP_TOOLS", "QUERIES", "TIMEOUT_S", "TOPICS", "WHY_LINES", "answer_by", "answer_of", "ask_of", "expected",
           "hers", "loop_call", "loop_text", "raw_fields", "said", "shape", "topics_asked", "usable", "used"]
