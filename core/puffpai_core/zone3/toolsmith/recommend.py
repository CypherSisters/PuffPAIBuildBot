"""D231: find-and-try is frozen. A build recommends what it finds; it does not try it.

The owner's direction (11-16): Toolsmith is the integrator. It connects what she already has; for something new it finds
and RECOMMENDS (name, one line, link). It does not download, clone, install, box, start or "try" an outside app, and it
writes no app of its own (a make is a try with no download). The PuffPAI store is the place for new apps.

The freeze is one setting, ``budgets.tries`` in ``settings\\toolsmith.json`` (0, the default: frozen; 1: tries and makes
run as they did before D231). :func:`tries_on` is the one place it is read; Toolsmith's process and the Core both ask it
before any try or make starts. Removing the try code is a later decision.

What a frozen plan keeps for a job with nothing on her bot or in the store: at most :data:`MAX` projects "worth a look",
each ``{name, does, url, found}``, kept by the Core (``toolsmith_host.store``, screened there). The lines here are the
only words said about them, on the plan card, on the job when the build ends, and in chat.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

#: At most this many outside projects are recommended for one job.
MAX = 3
#: Said with every list of recommendations: what her bot did not do.
NOT_RUN_LINE = "Your bot did not download or run them."
#: Said on the plan card (her Yes covers it): what this build will not do.
CARD_LINE = ("Toolsmith does not download, install or run outside apps. What it finds for a job that nothing on your bot "
             "or in the PuffPAI store does is listed as worth a look, with its link, for you to open.")
#: D243: said once per card and once per chat reply that lists anything worth a look: the next step is hers, then a
#: connect (the owner's words for the direction: "It doesn't need to actually download and install, the user can do that.").
CONNECT_NEXT = ("Toolsmith does not install outside apps. Install one yourself, then say: connect <its name>. Toolsmith "
                "writes the link to it.")
#: D243: what a worth-a-look item is, worked out by the Core from where it was found (never a model): ``mcp`` (a tool
#: server: from the MCP server list, or an npm or PyPI package that says it is one), ``program`` (a project found as an
#: app), ``skill`` or ``unknown``. It picks the first question a connect asks (its command, or its port).
KINDS = ("mcp", "program", "skill", "unknown")
_MCP_SAYS = re.compile(r"(?i)(?<![a-z0-9])mcp(?![a-z0-9])|model context protocol")


def kind_of(source: Any, name: Any = "", does: Any = "", skill: bool = False) -> str:
    """D243: the kind of a worth-a-look item, from the place it was found (*source*, a row id) and, for npm and PyPI
    only, whether its own name or line says MCP. *skill*: it came from a skill shelf."""
    if skill:
        return "skill"
    if source == "mcp_registry":
        return "mcp"
    if source in ("npm", "pypi"):
        return "mcp" if _MCP_SAYS.search(f"{name or ''} {does or ''}") else "unknown"
    if source in ("github", "codeberg", "awesome-selfhosted"):
        return "program"
    return "unknown"


def says_mcp(text: Any) -> bool:
    """D248: do these words (a job's name and what it does) ask for an MCP server?"""
    return bool(_MCP_SAYS.search(str(text or "")))


#: D248: a plan with things worth a look but nothing to say Yes to, said instead of "found nothing".
LOOKS_ONLY_LINE = ("There is nothing to say Yes to, so there is no card: Toolsmith found only things worth a look, listed "
                   "with their links here and on Builder.")


def any_items(jobs: Any) -> bool:
    """D243: does any job of a plan list something worth a look? (The next step is said once, then.)"""
    return any(items((j or {}).get("plan")) for j in (jobs if isinstance(jobs, list) else []) if isinstance(j, dict))


#: Why the Core refused a try or a make while tries are frozen (a backstop: no frozen plan asks for one).
FROZEN_LINE = "Toolsmith does not try or write apps now, so nothing was downloaded or run. Its finds are listed as worth a look."


#: Her own project, named by her (an add, never a try): the lines said after `packages.add`, the same add as
#: ``puffpai add <git url>``.
REPO_CARD_LINE = "{name}: its own card asks your Yes to add it, after BuildBot fetched and checked it."
NOT_A_PACKAGE_LINE = ("{name} is not a BuildBot package (it has no puffpai.json), so it was not added. You can download it "
                      "yourself and add its folder as A folder of your code, or ask Toolsmith to look at it later.")
NOT_ADDED_LINE = "{name} was not added: {why}"
#: The same project asked for again (D231, fourth round): nothing fetched again, no second card.
ALREADY_ASKED_LINE = "Your bot already asked to add {name}. Say Yes or No on that card."
ALREADY_ON_BOT_LINE = "{name} is already on your bot."
#: More than one GitHub project in her words: none is added (every route says this same line).
TWO_REPOS_LINE = "One project at a time. Say which one to add first."
#: Said after the card line when her words asked for more than the add. Her own words are never quoted back.
ONLY_ADDED_LINE = "I only added the project. If you wanted more done with it, ask once it is added."
#: D233 (reading form): a GitHub project is added only when the owner types its address herself in her own chat (or on
#: her own pages). Said when the address came from anyone or anything else (the model, a program key, an outside AI, a
#: routine): nothing is fetched and nothing is planned.
NOT_HERS_LINE = ("A GitHub project is added only when you type its address yourself, so nothing was added or looked up. "
                 "Type the address in chat yourself, or paste it in the GitHub block on Developer.")
#: An address: host exactly github.com (``https://`` or ``http://`` and ``www.`` allowed, nothing else), then owner/repo
#: in ASCII, then any deeper path, query or fragment (kept out: the project is owner/repo). ASCII only, so no look-alike
#: letter (a Cyrillic "i", a dotless i, the Kelvin sign) can match "github" under the case-blind match.
_REPO = re.compile(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]{1,100})/([A-Za-z0-9_.-]{1,100})"
                   r"((?:[/?#][^\s<>\"'`()\[\]{}]*)?)", re.ASCII | re.IGNORECASE)
#: What may stand right before an address: the start, a space, or an opening bracket or quote. A letter, digit, dot, hyphen,
#: ``@``, ``/``, ``:`` or ``=`` there means another host ("notgithub.com", "gist.github.com", "user@github.com") or an
#: address inside another address, and so it is not hers.
_BEFORE_OK = set("\"'`([{<*,;")
#: What may stand right after one (its owner/repo, or its path, ends there): the end, a space, or sentence punctuation.
_AFTER_OK = set("\"'`)]}>*,;:!?")
#: Words that only say "add it" (and so are not more asked of the project).
_FILLER = frozenset("""
add install get put please thanks thank can could would you i i'd like want to this that it on my the bot computer here from
github project repo repository app a an me for
""".split())


def _edge_ok(ch: str, before: bool) -> bool:
    """*ch* (one character, or "" for the start or end of her words) may stand *before* (or after) an address."""
    if not ch or ch.isspace() or ch in (_BEFORE_OK if before else _AFTER_OK):
        return True
    # an opening (before) or closing (after) bracket or quote in another script: curly quotes, full-width brackets
    return not ch.isascii() and unicodedata.category(ch) in (("Ps", "Pi") if before else ("Pe", "Pf"))


def _cut_inside(text: str, end: int) -> bool:
    """D233 (address minors): does the address stop at *end* only because a tab, another space-like character or a
    control character sits inside a longer word ("github.com/example/hel<TAB>lo-tool")? A plain space or a line end
    after a whole address is the usual end; any other such character followed by more text is not, so the address is
    refused rather than cut short."""
    ch = text[end:end + 1]
    if not ch or ch in " \n" or ch == "\r" and text[end + 1:end + 2] in ("\n", ""):
        return False
    if not (ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf")):
        return False
    after = text[end + 1:end + 2]
    return bool(after) and not after.isspace()


def _repos(text: str, *, every: bool = False) -> list[tuple[str, int, int]]:
    """``(url, start, end)`` for every address in *text* that is hers to add (see ``_REPO``), in order, once each
    (case-blind). *every*: each place one is written, the same project again included (to take them all out)."""
    from .find import _NOT_OWNERS               # GitHub's own pages ("settings", "orgs", "topics"), never an owner
    out: list[tuple[str, int, int]] = []
    seen: set[str] = set()
    for m in _REPO.finditer(text):
        start, end = m.start(), m.end()
        if not _edge_ok(text[start - 1] if start else "", True) or not _edge_ok(text[end:end + 1], False) \
                or _cut_inside(text, end):
            continue
        owner, repo = m.group(1), m.group(2).rstrip(".")      # a full stop ends her sentence
        if repo.lower().endswith(".git"):
            repo = repo[:-4]
        if repo.lower().endswith(".git"):
            continue                                          # ".git.git": not a project address
        if owner in (".", "..") or repo in ("", ".", "..") or owner.lower() in _NOT_OWNERS:
            continue
        key = f"{owner}/{repo}".lower()
        if every or key not in seen:
            seen.add(key)
            out.append((f"https://github.com/{owner}/{repo}", start, end))
    return out


def repo_in(text: Any) -> list[str]:
    """Every GitHub project address written in *text*, as ``https://github.com/owner/repo`` with her own casing (one
    trailing ``.git``, the slash, sentence punctuation and any deeper path taken off), in order, once each (case-blind).
    Only what is literally there, on github.com itself: nothing is guessed, and no other host is read as github.com."""
    return [u for u, _s, _e in _repos(str(text or ""))]


def asked_more(words: Any) -> bool:
    """Did her words ask for more than adding the project? Yes when three or more words are left once her addresses
    and words that only say "add it" are taken out. Only a yes or no: her words are never said back."""
    text = str(words or "")[:2000]
    for _u, start, end in reversed(_repos(text, every=True)):     # the same project typed twice is one project
        text = text[:start] + " " + text[end:]
    tokens = [t.lower().replace("\u2019", "'") for t in re.findall(r"[^\W_]+(?:['\u2019][^\W_]+)*", text)]
    return sum(1 for t in tokens if t not in _FILLER) >= 3


def tries_on(settings: Any) -> bool:
    """Is find-and-try on? Only when ``budgets.tries`` is a number of 1 or more. Missing, junk or 0: off (D231)."""
    budgets = settings.get("budgets") if isinstance(settings, dict) else None
    value = budgets.get("tries") if isinstance(budgets, dict) else None
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 1


def items(plan: Any) -> list[dict]:
    """The job's recommendations as the Core kept them (``plan.recommend``), each with a name and an https address."""
    raw = plan.get("recommend") if isinstance(plan, dict) else None
    return [r for r in (raw if isinstance(raw, list) else [])[:MAX]
            if isinstance(r, dict) and r.get("name") and str(r.get("url") or "").startswith("https://")]


def _one(r: dict) -> str:
    does = str(r.get("does") or "").strip().rstrip(".")
    found = str(r.get("found") or "").strip()
    return f"{r['name']}" + (f": {does}" if does else "") + f" ({r['url']}" + (f", found on {found})" if found else ")")


def said(plan: Any) -> str:
    """"A: what it is (address, found on GitHub); B (...)": the recommendations as one piece of a line, or ""."""
    return "; ".join(_one(r) for r in items(plan))


def card_line(plan: Any, store_read: bool = True) -> str:
    """The plan card's words for a job's recommendations (after the job's name), or "". *store_read* False (D242): the
    store's list was not read, so the line never says nothing in the store does it."""
    got = said(plan)
    where = "on your bot or in the PuffPAI store" if store_read else "on your bot"
    return f"nothing {where} does this yet. Worth a look: {got}. " \
           "Toolsmith does not download or run them." if got else ""


def job_line(plan: Any) -> str:
    """The job's line when the build ends with only recommendations for it, or ""."""
    got = said(plan)
    return f"No app does this yet. Worth a look: {got}. {NOT_RUN_LINE}"[:600] if got else ""


def short_line(plan: Any) -> str:
    """One short sentence that names them, to add to another line (a library proof's), or ""."""
    got = [f"{r['name']} ({r['url']})" for r in items(plan)]
    return f"Worth a look: {'; '.join(got)}. {NOT_RUN_LINE}" if got else ""


__all__ = ["CARD_LINE", "CONNECT_NEXT", "FROZEN_LINE", "KINDS", "LOOKS_ONLY_LINE", "MAX", "NOT_RUN_LINE", "ONLY_ADDED_LINE", "TWO_REPOS_LINE",
           "any_items", "asked_more", "card_line", "items", "job_line", "kind_of", "repo_in", "said", "says_mcp", "short_line",
           "tries_on"]
