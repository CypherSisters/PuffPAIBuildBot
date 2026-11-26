# Harvested from PuffPAIBuildBot@63c8a037:src/puffpai/build/prove.py (rewritten-from)
"""PROVE: "working" is seen, never declared (03 Part 4, v1 ``build/prove.py``).

For an adopted app (no MCP) after Steward restarted it from its manifest:
1. its health, as Caretaker probed it (a probe that failed is "not yet"; one
   not made yet is said so, never counted as a pass);
2. its main page loads with real content, and is not a metrics, health, JSON
   or error page (run note 6);
3. the brain's ``read_app`` returns its visible text;
4. the job's sample ask goes to the brain with that text, and the answer uses
   words from the page.

The result is ``working`` or ``not_yet`` with one plain reason that names the
app. A part another lane builds that is missing gives ``not_yet`` with that
line: nothing is claimed. It runs in Toolsmith's process; every read goes
through the Core (``link``: the page reader, ``read_app``, the brain).

v1 source: ``build/prove.py`` (``prove`` :137, ``_prove_app`` :174, ``_read_answer`` :249).
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

from . import runbook
from .errors import NotBuilt
from .tries import error_page, words


#: What Caretaker writes the moment an app starts, before its first real check (D132). It is no failed check: the page
#: read below is the proof.
STARTING = "Starting."
#: D206: after Steward started it again from its puffpai.json, its page gets as long as its try was allowed to wait for
#: it (``timing.page_wait_s``), read every ``timing.poll_s``: an app with a database or a first-run migration needs that.
#: These are the waits when no setting is given. It ends as soon as the page shows real content.
PAGE_WAIT_S, PAGE_POLL_S = 240.0, 5.0
WAITING = "waiting for {name}'s page after it started again (up to {minutes})"


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]{4,}", str(text or ""))}


def _not_running(link: Any, pkg_id: str) -> str:
    """Steward's word for the app when it is no longer running (``stopped``, ``broken``), else "": waiting for its page
    would not help then."""
    try:
        rows = (link.registry() or {}).get("rows") or []
    except Exception:  # noqa: BLE001 - no answer: keep waiting, bounded by the wait
        return ""
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == pkg_id), None) or {}
    status = str(row.get("status") or "")
    return status if status in ("stopped", "broken") else ""


def _minutes(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} minute" + ("" if m == 1 else "s")


def prove(link: Any, row: dict | None, pkg_id: str, name: str, job: dict, page_url: str, waits: dict | None = None, *,
          wait_s: float = PAGE_WAIT_S, poll_s: float = PAGE_POLL_S, now: Callable[[str], None] | None = None,
          stopped: Callable[[], bool] | None = None, sleep: Callable[[float], None] = time.sleep,
          clock: Callable[[], float] = time.monotonic) -> dict:
    """``row`` is the package's Registry row (or None); ``link`` reaches the Core. *wait_s* and *poll_s*: how long its
    page may take after the start, and how often it is read (D206); *now* gets the job's line while it waits; *stopped*
    ends the wait when the owner stopped the build. *waits*: the same, as one dict (how the Builder passes them)."""
    w = waits or {}
    wait_s, poll_s = float(w.get("wait_s", wait_s)), float(w.get("poll_s", poll_s))
    now, stopped, sleep = w.get("now", now), w.get("stopped", stopped), w.get("sleep", sleep)
    # ``answered``: it started and its page answered with real content once (D183: a found app is done only then).
    out = {"result": "not_yet", "why": "", "read": "", "answer": "", "health": None, "answered": False}
    if row is not None:
        health = row.get("health") or {}
        out["health"] = health
        if health.get("checked_at") and not health.get("ok") and health.get("reason") != STARTING:
            out["why"] = f"{name} did not pass its health check: {health.get('reason') or 'no reason given'}"
            return out
    try:
        page = link.read_page(page_url)
        end = clock() + max(0.0, float(wait_s))
        said = False
        gone = ""
        # It started again just now (D132): a slow computer, a database or a first-run migration needs a while (D206).
        while not (page.get("ok") and words(str(page.get("text") or "")) >= 3) and clock() < end:
            if stopped is not None and stopped():
                break
            gone = _not_running(link, pkg_id)
            if gone:
                break
            if now is not None and not said:
                now(WAITING.format(name=name, minutes=_minutes(wait_s)))
                said = True
            sleep(max(0.5, float(poll_s)))
            page = link.read_page(page_url)
    except NotBuilt as exc:
        out["why"] = f"{name}: its page could not be read ({exc})"
        return out
    text = str(page.get("text") or "")
    if not page.get("ok") or words(text) < 3 or error_page(page):
        out["why"] = (f"{name} is {gone} after it started again from its puffpai.json, so its page never answered."
                      if gone else f"{name}'s page shows no real content after it started again from its puffpai.json.")
        return out
    out["answered"] = True
    other = runbook.not_main_page(page, page_url, name)
    if other:
        out["why"] = f"{name}: that is not its main page ({other})."
        return out
    try:
        read = link.read_app(pkg_id)
        seen = str(read.get("text") or read.get("said") or "") if isinstance(read, dict) else str(read or "")
        if isinstance(read, dict) and read.get("ok") is False:
            out["why"] = f"The brain could not read {name}: {read.get('said') or 'no answer'}"
            return out
        out["read"] = seen[:2000]
        answer = link.brain_answer(job.get("sample_ask") or f"What does {name} show?", seen[:6000])
    except NotBuilt as exc:
        out["why"] = f"{name} runs, but the brain could not check what it shows yet ({exc})."
        return out
    out["answer"] = answer[:1000]
    if not answer.strip() or not (_words(answer) & _words(seen)):
        out["why"] = f"{name} runs, but the brain's answer to the sample ask did not use what its page shows."
        return out
    out["result"] = "working"
    if not (out["health"] or {}).get("checked_at"):
        out["note"] = "Caretaker has not checked its health yet."
    return out


__all__ = ["prove"]
