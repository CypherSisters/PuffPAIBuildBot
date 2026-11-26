"""The knowledge leg of a build, on the Core's side (lane I11): what the plan card says, and the fetch itself.

Toolsmith's process only proposes **topics** (one small JSON ask of the local brain, ``toolsmith.knowledge``).
Everything else is the Core's own, from ``toolsmith/data/sources.json``:

- :func:`plan_of`: the topics checked again (short plain words, nothing aimed at an AI, no personal detail
  sent out), the sources fetched with their hosts and caps, the best downloads found (D99: at most 5, tickable,
  over 2 GB starts unticked), what is only to look at, and what could not be searched ("Big download, add later").
  It goes in the plan's envelope, so her ONE plan Yes covers exactly these topics and hosts
  (``covers.knowledge_hosts``).
- :class:`Fetcher`: after her Yes, while Toolsmith's build process runs, one step per call: one search or
  one article or book. Every call is the Core's own send (``Ports.http_send``) under the build's own Bridge
  subject ``pkg:toolsmith-build-<id>`` in the ``build`` phase: the Bridge grants those hosts only from her
  plan Yes and only while this build runs (``Bridge.open_build`` / ``end_build``), and writes each decision
  to ``outside.jsonl``. Addresses are built here from fixed templates; Toolsmith never names one.
- Outside text is untrusted: Drawbridge's text rules (``Ports.screen_knowledge``) stop clearly hostile text
  and hide lines aimed at an AI; the text is kept as a plain file in the data folder (``zone1.fetched``) and
  indexed through the Library's own gate (held values to the vault). It is data for ``search_knowledge``,
  never a prompt.
- Each source has its own small reader (``knowledge_readers``), named by its row in ``sources.json`` (D99).
- Caps: about 40 Wikipedia articles in all (a few per topic) and at most 2 books per topic, 10 in all, each
  read with a size cap. The build's progress lines and its last line say what was read and why a source
  failed, in plain words.
- About the goal, not just the topic word (lane I18d): a page is kept only when its title, Wikipedia's short
  description and its start (a book's first pages) show one of the goal's own words or another topic's
  (:func:`fit_words`); the words only its own topic has never count, since every page it found has them.
  "sky clarity" finds albums called Clarity; they show no other word of a space goal, so they are left out.
  These words never leave this computer. A page left out is replaced by the next one its search found, and
  the done line says how many were left out. Gutenberg (``word_retry``) is asked again with one of a topic's
  own words when the whole phrase finds no book (its search reads a book's title, author and subjects, not
  its text, so a modern two-word phrase rarely finds an old book). Nothing but the topics' own words is sent.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_all
from pathlib import Path
from typing import Any

from ...zone1 import books, fetched
from ..toolsmith import find
from ..toolsmith.shelves import says
from ..policy import KNOWLEDGE_HOSTS, knowledge_host_ok
from ..toolsmith.errors import NotBuilt, Refused
from . import knowledge_downloads as downloads
from . import knowledge_readers as readers
from . import settings as settings_mod

logger = logging.getLogger(__name__)
MAX_TOPICS = 15
TOPIC_MAX_CHARS = 60
TOPIC_MAX_WORDS = 5
#: One topic word: letters only, or letter groups joined by hyphens ("self-care"). No digits, no other marks.
_WORD = re.compile(r"^[^\W\d_]+(?:-[^\W\d_]+)*$")
#: The allow-list for a word the owner's words make (a search, a topic): plain ASCII letters, joined by single
#: hyphens, after NFKC (lane I15). Any other letter (a dotless i, a small capital, Cherokee, Armenian, Cyrillic or
#: Greek, an accent) is refused; this is stricter than folding lookalikes first.
_ASCII_WORD = re.compile(r"[A-Za-z]+(?:-[A-Za-z]+)*")
#: Words that end a spelled-out address: "jane at example com", "jane at example dot com".
_TLDS = frozenset("""
com net org edu gov mil int info biz name pro io co me us uk ca au nz de fr es it nl be ch at se no dk fi pl cz
ie pt ru cn jp kr in br mx ar za eu app dev ai xyz online site tech store email mail
""".split())
#: Words that start common key shapes ("sk live ...", "ghp ...", "xoxb ...").
_KEY_WORDS = frozenset("sk pk rk ghp gho ghs ghu xoxb xoxp xoxa xoxr akia asia aiza glpat hf".split())
_VOWELS = frozenset("aeiouy")
#: Said on the plan card right under the topics, so her Yes knows exactly what leaves.
SENT_LINE = ("These words are sent to Wikipedia and Gutenberg as searches (Gutenberg may get a topic one word at a "
             "time).")
#: A download over this size starts unticked (03 "The third leg"), and how many go on the card.
UNTICKED_OVER = 2_000_000_000
BEST_DOWNLOADS = 5
BEST_PER_SOURCE = 5                     # D237: was 4, so a fifth fitting library was never offered
#: The small words of English and the words that say what a bot should do, never what it is about. They never
#: decide whether a page fits the goal (lane I18d). One list for every goal.
_COMMON = frozenset("""
a about above after again all also am an and any are as at be been before being below between both but by can
could did do does doing down during each else every few for from further get gets give gives go goes going got
had has have having he her here hers him his how i id if in into is it its just keep keeps know knows let lets
like likes make makes many me mine more most much my near new next no nor not now of off often on once one only
or other our ours out over own same she should show shows so some such than that the their theirs them then there
these they this those through to too under until up us very want wants was way we well were what when where which
while who whom why will with would you your yours
anything app apps assistant bot bots build cool everything find finds good great help helps learn lets need needs
please something stuff tell tells thing things track tracks use uses see sees outside inside able best
""".split())
#: How much of a page the goal check reads: an article's start, a book's first pages (its title page, contents
#: and preface).
FIT_CHARS = {"wikipedia": 3000, "gutenberg": 20000}
_WIKI_LIST_MAX = 20                            # the longest search answer asked of Wikipedia
_BIG_STEP_GUARD = 3000                         # more steps than any plan can need: the queue is broken
NO_TOPICS_LINE = "Your bot's brain picked no knowledge topics, so no knowledge is read for this build."
#: D233: a build that is not about knowledge adds none by itself, and its card says so.
#: D239: both doors in plain words: her library named as where it goes, or Find books on the Knowledge page.
KNOWLEDGE_OFF_LINE = ("This build adds no reading. To add some, say where it goes, like: find articles about first aid for "
                      "my knowledge library. Or use Find books on the Knowledge page.")
#: D233 (fourth round): her words asked for reading, but every subject was dropped (a screen or a limit).
KNOWLEDGE_DROPPED_LINE = ("This build adds no reading. I could not use that subject. Use plain words and say where it "
                          "goes, like: find articles about first aid for my knowledge library.")
#: D233 (reading form): at most this many subjects of hers are read for one build.
MAX_SUBJECTS = 3
#: Her text is split into clauses here: sentence marks, commas, new lines, and the words "and" and "then".
_CLAUSES = re.compile(r"[.!?;,\n]+|\s+(?:and|then)\s+", re.IGNORECASE)
#: Polite starts taken off a clause before the form is matched (repeatedly: "please can you ...").
_LEADS = ("please", "can you", "could you", "i'd like you to", "i would like you to")
#: A clause made only of these is no ask at all ("..., please", "thanks!"): :func:`only_reading` skips it.
_POLITE = frozenset("please thanks thank you ok okay".split())
_ASK = (r"(?:add|find me|find|get me|get|download|fetch|give me|search for|search|serch for|serch|look for|look up|grab"
        r"|pull down|pull|put|i want|i need|need|want|i'd like|id like|i would like)")
_DET_WORDS = ("a", "an", "the", "some", "any", "more", "few", "good", "free", "offline", "wikipedia", "how-to")
_DET = "(?:" + "|".join(re.escape(d) for d in _DET_WORDS) + ")"
_NOUNS = ("book", "ebook", "e-book", "cookbook", "textbook", "handbook", "guidebook", "booklet", "article", "manual",
          "guide", "tutorial", "encyclopedia", "encyclopaedia", "paper", "pdf", "document", "doc", "documentation",
          "reference", "reading material", "reading", "literature", "text", "knowledge", "wikipedia article")
_NOUN = "(?:" + "|".join(re.escape(n) for n in sorted(_NOUNS, key=len, reverse=True)) + ")s?"
#: The two forms (D233, reading form): "add books about first aid" and "add first aid manuals".
_FORM_ABOUT = re.compile(rf"^{_ASK}\s+(?:{_DET}\s+){{0,3}}(?P<n>{_NOUN})\s+(?P<p>about|on|for|of)\s+(?P<s>.+)$")
_FORM_BEFORE = re.compile(rf"^{_ASK}\s+(?:{_DET}\s+){{0,3}}(?P<s>.+?)\s+{_NOUN}$")
#: D248: the third form, her own kind of ask for public reading with no reading noun: "search for publicly available info on
#: canning", "find stuff about solar power", "get some information on water purification".
_INFO = (r"(?:(?:publicly\s+available|public|free|open|some|any|more|good)\s+){0,2}"
         r"(?:info|information|stuff|material|materials|resources)")
_FORM_INFO = re.compile(rf"^{_ASK}\s+{_INFO}\s+(?:about|on|for|of|regarding)\s+(?P<s>.+)$")
#: D248: taken off the end of a clause before a form is matched: words that only say she wants to keep what is found ("...
#: that I can download", "... to download", "... and save it").
#: D248: a subject of the third form that asks for something live ("information about the weather tomorrow") is no reading.
_LIVE_WORDS = frozenset("today tomorrow tonight yesterday now current currently latest live week weekend".split())
#: D248: a live ask said another way: "this week", "this year's tax deadline", "next month".
_LIVE_PHRASE = re.compile(r"(?<![\w'-])(?:this|next|last)\s+(?:week|weekend|month|year|morning|afternoon|evening|season)(?![\w-])",
                          re.IGNORECASE)


def _plain_words(text: Any) -> set[str]:
    """D248: the words of *text*, lower case, with a possessive "'s" taken off ("tonight's" is "tonight")."""
    return {re.sub(r"'s$", "", w) for w in re.findall(r"[^\W_][\w'-]*", str(text or "").lower())}


def live(text: Any) -> bool:
    """D248: does *text* ask for something live or time-bound (today's, tonight's, this weekend's, this year's)?"""
    return bool(_plain_words(text) & _LIVE_WORDS or _LIVE_PHRASE.search(str(text or "")))
_KEEP_TAIL = re.compile(r"\s+(?:(?:that|which)\s+(?:i|we)\s+can|for\s+me\s+to|i\s+can|to|and)?\s*(?:download|pull|keep|save)"
                        r"(?:\s+(?:it|them|later|offline))*$", re.IGNORECASE)
#: Taken off the end of a clause before either form is matched ("add first aid manuals to my bot", "... please").
_SUBJECT_TAILS = ("to my bot", "to the bot", "to it", "please", "for my bot")
#: A first-form subject made only of these words is no subject ("add docs for my app").
_NOT_SUBJECT = frozenset("app tool tracker timer scheduler reader club server search list sync my the it this that bot"
                         " me us you".split())
#: The topic screen's limit: a subject longer than this reads nothing (D233, fourth round).
MAX_SUBJECT_WORDS = 5
#: What :func:`_subject` gives for a subject refused by a limit (its words or its length), told apart from no subject.
LIMITED = "\x00limited"
#: A second-form subject holding any of these names a thing she has or wants made, not reading ("add my ebook library",
#: "add a book club app", "add a reading list app"). "wikipedia search" is two words, matched as a pair.
_NOT_BEFORE = frozenset("my your our app tool tracker timer scheduler reader club list style sync connect reading to".split())
#: One subject word: letters (any language), digits, hyphens and apostrophes only, with at least one letter or digit.
_SUBJECT_WORD = re.compile(r"(?:[^\W_]|['-])*[^\W_](?:[^\W_]|['-])*")


def _subject(raw: str, *, before: bool) -> str:
    """The clause's subject as kept, or "" when it is not one (D233, reading form)."""
    words = raw.split()
    if not words:
        return ""
    if len(words) > (4 if before else MAX_SUBJECT_WORDS) or not all(_SUBJECT_WORD.fullmatch(w) for w in words):
        return LIMITED
    if before:
        if any(w in _NOT_BEFORE for w in words) or "wikipedia search" in " ".join(words):
            return ""
        if all(w in _DET_WORDS for w in words):
            return ""                                  # "add some good books": the small words are no subject
    if all(w in _NOT_SUBJECT or w in _DET_WORDS for w in words):
        return ""                                      # "add that book", "find me guides", "get server documentation"
    return " ".join(words)


def _without_tails(c: str) -> str:
    """The clause with "to my bot", "to the bot", "to it", "for my bot" and "please" taken off its end (repeatedly)."""
    cut = True
    while cut:
        cut = False
        for tail in _SUBJECT_TAILS:
            if c.endswith(" " + tail):
                c, cut = c[:-len(tail) - 1].rstrip(), True
    return c


def _clause_subject(clause: str) -> str:
    c = " ".join(clause.lower().replace("\u2019", "'").split()).strip(" \"'")
    led = True
    while led:
        led = False
        for lead in _LEADS:
            if c.startswith(lead + " "):
                c, led = c[len(lead) + 1:].lstrip(), True
    c = _without_tails(_KEEP_TAIL.sub("", _without_tails(c)))
    m = _FORM_ABOUT.match(c)
    if m and m.group("n").startswith("article") and m.group("p") == "of":
        return ""                                      # "add articles of incorporation" is no reading ask
    got = _subject(m.group("s"), before=False) if m else ""
    if not got or got == LIMITED:
        m2 = _FORM_BEFORE.match(c)
        other = _subject(m2.group("s"), before=True) if m2 else ""
        got = other if other and other != LIMITED else (got or other)
    if not got or got == LIMITED:
        m3 = _FORM_INFO.match(c)                       # D248: "search for publicly available info on canning"
        info = _subject(m3.group("s"), before=False) if m3 else ""
        if info and info != LIMITED and _plain_words(info) & (_PERSONAL | THING_WORDS | _LIVE_WORDS):
            info = ""                                  # "info about my neighbor", "... the weather tomorrow": not reading
        got = info if info and info != LIMITED else (got or info)
    if got and got != LIMITED and live(got):
        return ""                                      # D248: "info on tonight's game" is live, not reading
    return got


def reading_subjects(text: Any) -> list[str]:
    """D233 (reading form): the subjects HER words ask to read, lower case, once each, at most :data:`MAX_SUBJECTS`.

    Her text is split into clauses (sentence marks, commas, new lines, "and", "then"). A clause asks for reading only in
    one of two strict forms, after a polite start ("please", "can you", ...) is taken off: an asking word (add, find,
    find me, get, get me, download, fetch, give me, I want, I need, I'd like, I would like), up to three small words (a,
    the, some, free, offline, wikipedia, how-to, ...), a reading noun (book, manual, guide, article, pdf, docs,
    knowledge, ...), then about / on / for / of and a subject of 1 to 5 words ("add books about first aid"); or the
    asking word, the small words, a subject of 1 to 4 words and the reading noun last ("add first aid manuals"). Only
    the subject is kept. Anything else reads nothing: the safe side is not reading. Used in memory only: her message
    itself is never kept."""
    return reading_form(text)[0]


def reading_form(text: Any, screen: Any = None) -> tuple[list[str], bool]:
    """``(subjects, dropped)``: :func:`reading_subjects`, and whether a clause asked for reading in the form but its
    subject was dropped (a limit: its words or more than :data:`MAX_SUBJECT_WORDS`; the topic screen; or *screen*, the
    Core's household and privacy screen run BEFORE a subject is stored: ``screen(subject)`` is False to drop it)."""
    out: list[str] = []
    dropped = False
    for clause in _CLAUSES.split(str(text or "")[:4000]):
        got = _clause_subject(clause)
        if got == LIMITED or (got and topic_problem(got)):
            got, dropped = "", True                    # never a topic (a digit, a key shape, an address): not even kept
        if got and screen is not None and not screen(got):
            got, dropped = "", True                    # a household name or a private detail: never stored
        if got and got not in out:
            out.append(got)
        if len(out) >= MAX_SUBJECTS:
            break
    return out, dropped and not out


def only_reading(text: Any) -> bool:
    """D233 (reading in a connect turn): is EVERY clause of *text* (split as :func:`reading_subjects` splits it, empty
    ones skipped) a reading ask in the form, with a subject :func:`reading_subjects` would keep? "add books about
    ComfyUI" is; "connect my ComfyUI and add books about first aid" is not. A clause of only "please", "thanks" and the
    like is skipped. Chat uses it: such a message is never a connect turn, whatever it names."""
    clauses = [c for c in _CLAUSES.split(str(text or "")[:4000])
               if not set(c.lower().strip(" \t\"'").split()) <= _POLITE]
    return bool(clauses) and all(reading_subjects(c) for c in clauses)


#: D233 (reading-ish words): polite starts taken off before :func:`starts_reading` looks, and the starts it looks for.
_READ_LEADS = ("please", "can you", "could you", "i want to", "i'd like to")
_READ_START = re.compile(r"(?:read about|read up on|learn about|teach me about)\b")
_W = r"(?<![\w-])"
_E = r"(?![\w-])"
#: A reading noun of the form as a whole word, not right before a word that makes it a thing ("a book club app").
_NOUN_WORD = re.compile(rf"{_W}{_NOUN}{_E}(?!\s+(?:app|apps|tool|tools|tracker|timer|scheduler|reader|club|server|search"
                        rf"|list|style|sync){_E})")
#: An asking word, then a reading noun, with no my, your or our between: "add my Kindle books" names a thing she has.
_ASK_NOUN = re.compile(rf"{_W}{_ASK}{_E}(?:(?!\b(?:my|your|our)\b).)*?{_NOUN_WORD.pattern}")


def _lead_off(text: Any) -> str:
    c = " ".join(str(text or "").lower().replace("\u2019", "'").split()).strip(" \"'")
    led = True
    while led:
        led = False
        for lead in _READ_LEADS:
            if c.startswith(lead + " "):
                c, led = c[len(lead) + 1:].lstrip(), True
    return c


def starts_reading(text: Any) -> bool:
    """D233: does *text* start (after please, can you, could you, I want to, I'd like to) with "read about", "read up
    on", "learn about" or "teach me about"?"""
    return bool(_READ_START.match(_lead_off(text)))


def asks_reading(text: Any) -> bool:
    """D233 (reading in a connect turn): does any clause of *text* (the form's split) ASK for reading, in the form or
    not: an asking word with a reading noun after it ("add books about world war 2", "add a knowledge base about
    canning", "find me guides"), or a start of :func:`starts_reading` ("I want to read about first aid")?"""
    return any(starts_reading(c) or _ASK_NOUN.search(_lead_off(c)) for c in _CLAUSES.split(str(text or "")[:4000]))


#: D239, the one list: her bot's library named as WHERE reading goes. A message naming one of these (whole words) may be
#: a reading ask of its own (:func:`library_ask`); nothing else in her words is guessed.
DESTINATIONS = ("knowledge library", "knowledge base", "my library", "my bot's library", "the bot's library",
                "my bots library", "bot's knowledge", "my bot's knowledge", "my knowledge library", "my knowledge base",
                "the knowledge library", "the knowledge base", "my bot's knowledge library", "my bot's knowledge base")
_DEST = re.compile(r"(?<![\w'-])(?:(?:to|for|in|into|on)\s+)?(?:" + "|".join(
    re.escape(d).replace(r"\ ", r"\s+") for d in sorted(DESTINATIONS, key=len, reverse=True)) + r")(?![\w'-])",
    re.IGNORECASE)
#: D239, the one list of thing words: a message that says any of these (whole words, anywhere) asks for a thing to get or
#: make, never for reading ("search for a pdf editor for my library", "a book tracking app for my knowledge base").
THING_WORDS = frozenset("""app apps application applications tool tools software program programs plugin plugins extension
extensions system server servers service wiki editor editors reader readers viewer viewers scanner scanners tracker trackers
manager managers merger converter converters player players catalog timer timers scheduler club list lists sync style
""".split())
#: D239: thing phrases: "text to speech", and a library or knowledge base made of code ("an open source knowledge base",
#: "a python library for pdf").
_THING_PHRASE = re.compile(r"\btext[\s-]+to[\s-]+speech\b|\b(?:open[\s-]source|self[\s-]hosted|python|javascript|code)\b",
                           re.IGNORECASE)
#: D239: a personal thing is never a search topic ("information about my neighbor ... for my knowledge library").
_PERSONAL = frozenset("my our your his her their me us we i mine".split())
#: D239: URLs and email addresses, taken out of her words before they are read for topics.
_ADDRESS = re.compile(r"https?://\S+|www\.\S+|\S+@\S+|\S+\.(?:com|org|net|io|gov|edu)\b\S*", re.IGNORECASE)


#: D239: polite starts taken off before a library ask is read.
_LIB_LEADS = ("please", "can you", "could you", "i want to", "i'd like to", "i would like you to")
#: D248: "need books on X", "i'd like some documents on X": a want is a getting word, and its "i" no personal subject.
_WANT = r"(?:i\s+need|need|i\s+want|want|i'?d\s+like|i\s+would\s+like)"
#: D248: where reading goes, said at the end of her ask: taken off before her subject is read ("for my bot to read").
_READ_TAIL = re.compile(r"\s+(?:for|to|into|in|on)\s+(?:the\s+|my\s+|our\s+)?(?:bot'?s?\s+)?(?:rag(?:\s+brain)?|knowledge"
                        r"\s+(?:library|base)|library|bot)(?:\s+to\s+read)?(?=\s*(?:[,.!:]|$))|\s+to\s+read(?=\s*(?:[,.!:]|$))"
                        r"|\s+for\s+it(?=\s*(?:[,.!]|$))", re.IGNORECASE)
#: D248: a learning start is a reading ask ("I want to learn about blacksmithing, can you find reading for it").
_LEARN = re.compile(r"(?:learn\s+about|read\s+up\s+on|teach\s+me\s+about)(?![\w'-])")
#: D248: "to read" names reading as where it goes ("for my bot to read: beekeeping, composting").
_TO_READ = re.compile(r"(?<![\w'-])to\s+read(?![\w'-])", re.IGNORECASE)
#: D239: a library ask starts (after the polite starts) with one of these getting words.
_GETTING = re.compile(r"(?:find|search\s+for|search|serch\s+for|serch|look\s+for|look\s+up|get|download|fetch|add|grab"
                      r"|pull\s+down|pull|put|fill|" + _WANT + r")(?![\w'-])")
#: D239: a negative is never a wish ("never add articles about guns to the knowledge base").
_NEGATIVE = re.compile(r"(?<![\w'-])(?:don't|do\s+not|dont|never|no\s+more|not|stop|without)(?![\w'-])")
#: D239: a question is never a library ask ("is canning in the knowledge base").
_QUESTION = re.compile(r"(?:what|how|is|are|does|do|can\s+i|where|why|when|which|who)(?![\w'-])")
#: D248: a request asked politely ends with "?" too ("can you get me articles on canning?"): it is no question.
_POLITE_ASK = re.compile(r"(?:please\s+)?(?:can|could|would|will)\s+you(?![\w'-])")


def library_ask(text: Any) -> tuple[bool, str]:
    """D239: ``(True, her words with the destination taken out)`` when her message names her bot's library as where it
    goes (:data:`DESTINATIONS`), or (D248) every clause of it asks for reading in a form (:func:`only_reading`: "get me
    articles on X", "search for publicly available info on X that I can download"), and: is no question (it starts with
    what, how, is, are, does, do, can i, where, why, when, which or who, or ends with "?" unless it starts "can you",
    "could you", "would you" or "will you"); starts, after "please", "can you", "could you", "i want to", "i'd like to" or "i
    would like you to", with a getting word (find, search for, search, look for, get, download, fetch, add, grab, fill);
    says no negative (don't, do not, dont, never, no more, not, stop, without); says no thing word (:data:`THING_WORDS`,
    "open source", "python", ...); is no connect ask (``connect_chat.about_connecting``, the connect rules' own check);
    and, the destination taken out, says no personal word (my, our, your, his, her, their, me, us, we, i, mine). Else
    ``(False, "")``: the message plans exactly as before."""
    raw = " ".join(str(text or "")[:4000].replace("\u2019", "'").split())
    low = raw.lower()
    if _QUESTION.match(low) or (low.endswith("?") and not _POLITE_ASK.match(low)):
        return False, ""
    # D248: "<ask>: a, b, c" (her list): the words before the first ":" are the ask, the list is only what to read about
    head, items = listed(raw)
    hl = head.lower()
    led = True
    while led:
        led = False
        for lead in _LIB_LEADS:
            if hl.startswith(lead + " "):
                hl, led = hl[len(lead) + 1:].lstrip(), True
    # D248: the library named, the RAG named, a reading noun she asks about ("find materials on ...", "search ... for
    # materials on: ..."), or every clause a reading ask in a form ("get me articles on X")
    # D248: reading only when it says where reading goes (the library, the RAG, "to read") or asks for a reading noun
    # about something ("find materials on ...", "need books on X", "search ... for materials on: ...", "learn about X")
    to_read = bool(_TO_READ.search(head))
    named = bool(_DEST.search(head) or _RAG.search(hl)) or to_read
    asked = _GETTING.match(hl) and _NOUN_ON.search(hl + (":" if items else ""))
    learn = bool(_LEARN.match(hl))                 # "learn about X" ("read about X" alone stays D233's how-to)
    if not (named or asked or learn):
        return False, ""
    if not (_GETTING.match(hl) or learn or to_read) or _NEGATIVE.search(hl):
        return False, ""                           # "show my library", "back up my knowledge base": no
    rest = _READ_TAIL.sub(" ", " " + _DEST.sub(" , ", head[len(head) - len(hl):])).strip()
    # D248: "... that I can download" says only that she keeps it: its "I" is no personal subject
    kept = " , ".join(_KEEP_TAIL.sub("", c.strip()) for c in _CLAUSES.split(rest))
    kept = re.sub(r"^\s*(?:(?:find|get|give)\s+me|" + _WANT + r")(?![\w'-])", "", kept, flags=re.IGNORECASE)
    words = _plain_words(kept)
    if words & THING_WORDS or words & _PERSONAL or _THING_PHRASE.search(rest) or (not named and live(kept)):
        return False, ""                           # D248: "information about the weather tomorrow" is live, not reading
    from ...zone2 import connect_chat
    if connect_chat.about_connecting(raw):
        return False, ""
    return True, (items or rest)


#: D248: her list: an ask of 3 to 300 characters, ":", then subjects with at least one comma or "and" between them. Read
#: only when the part before ":" is itself a reading ask by the rule ("shopping list: milk, eggs" and "remind me: ..." are not).
_LIST = re.compile(r"^(?P<head>[^:]{3,300}?):\s*(?P<items>\S.*)$", re.DOTALL)
#: D248: a reading noun she asks about: the noun, then (after "for my knowledge library" or the like) about, on,
#: regarding, covering or ":". "a tour guide for Rome trips" and "a manual override" are not.
_NOUN_ON = re.compile(rf"{_W}(?:materials?|stuff|resources?|info|information|reading|docs?|documents?|papers?|articles?"
                      rf"|e?books?|guides?|manuals?|pdfs?|literature|tutorials?){_E}"
                      rf"(?:\s+for\s+(?:the\s+|my\s+)?(?:bot'?s?\s+)?(?:knowledge\s+(?:library|base)|library|rag))?"
                      rf"\s*(?:on|about|regarding|covering|:)(?![\w'-])")
#: D248: her bot's RAG named as where it goes.
_RAG = re.compile(rf"{_W}rag{_E}")


def listed(text: Any) -> tuple[str, str]:
    """D248: ``(the ask, her list)`` when her words are an ask, ":" and a list of subjects ("Search ... for materials on:
    Security, Cybersecurity, threat hunting"); else ``(her words, "")``."""
    raw = " ".join(str(text or "")[:4000].split())
    m = _LIST.match(raw)
    if m and ("," in m.group("items") or re.search(r"\s(?:and|or)\s", m.group("items"))):
        return m.group("head").strip(), m.group("items").strip()
    return raw, ""


#: D239: where her words are cut into phrases for :func:`fallback_topics`: sentence marks, commas, dashes between words,
#: new lines, and the words "and", "or" and "then".
_PIECES = re.compile(r"[.!?;:,()\n\u2013\u2014]+|\s+-+\s+|\s+(?:and|or|then)\s+", re.IGNORECASE)
#: D239: words that say where to look or with what, never what about ("cloud model", "open access sources").
TOOL_WORDS = frozenset("cloud model models ai llm source sources open access online internet web website websites site "
                       "sites free offline public domain wikipedia".split())
#: D239: the reading nouns (and their library) as words, so a phrase stops there ("off-grid living documents").
_NOUN_WORDS = frozenset(w for n in _NOUNS + ("library", "libraries", "base", "bases") for w in n.split()) \
    | frozenset(n + "s" for n in _NOUNS)
#: D239: asking words and words that say only "some reading", as words: never a topic ("fill", "information").
_ASK_WORDS = frozenset("add find get download downloads fetch give search serch look want need i i'd id would like more read "
                       "pull down put something anything resources resource "
                       "learn teach please can could fill put grab information info guidance material materials".split())
MAX_FALLBACK = 6
#: D248: her own list is read as it is, up to this many subjects.
MAX_LISTED = 10


#: D239: the linking words taken off a piece's ends (never "one", "four": a phrase is screened at its full length).
_EDGE_SMALL = frozenset("a an the about on of for from to in into at by with some any stuff things".split())
#: D239: what an address (a URL or an email) becomes before her words are split: a phrase holding it is no topic.
_POISON = "\x00address"


def listed_topics(items: Any) -> list[str]:
    """D248: her list's subjects (the part after the ":"), each phrase as she wrote it: only small linking words, asking
    words and reading nouns come off its ends (never "online" or "open": "online security" stays), at most
    :data:`MAX_LISTED`, once each. A piece holding a URL or an email gives none."""
    out: list[str] = []
    edge = _EDGE_SMALL | _NOUN_WORDS | _ASK_WORDS
    text = _ADDRESS.sub(" " + _POISON + " ", str(items or "")[:4000])
    for piece in _PIECES.split(" ".join(text.lower().replace("\u2019", "'").split())):
        words = piece.split()
        if _POISON in words:
            continue
        while words and words[0].strip("\"'") in edge:
            words = words[1:]
        while words and words[-1].strip("\"'") in edge:
            words = words[:-1]
        phrase = " ".join(words).strip("\"'")
        if phrase and not all(len(x) < 3 for x in phrase.split()) and phrase not in out:
            out.append(phrase)
        if len(out) >= MAX_LISTED:
            break
    return out


#: D248: the document asks Apps > Add answers with one plain sentence ("pull up the lease").
_PULL_UP = re.compile(r"^(?:please\s+)?(?:pull\s+up|bring\s+up|dig\s+up|where\s+is|where's)(?![\w'-])", re.IGNORECASE)
#: D248: a greeting or a short reply is no ask of Toolsmith ("hello", "thanks", "good night").
_GREETING = frozenset("""hi hello hey thanks thank you ok okay yes no yeah nope sure cool nice great good morning evening
night afternoon bye goodbye lol please sorry hmm wow fine done""".split())


def chat_reading(text: Any) -> bool:
    """D248: chat's own hand-off to Toolsmith (``Brain.turn``, when the model did not ask it): her message is a reading ask
    by the rule (:func:`library_ask`), or asks for a reading noun in a form ("i want guides for chicken keeping", which
    then plans both ways), never a personal or live one. A bare subject, a greeting or a list like "shopping list: milk,
    eggs" never is."""
    if library_ask(text)[0]:
        return True
    raw = " ".join(str(text or "")[:4000].replace("\u2019", "'").split())
    if listed(raw)[1] or not reading_subjects(raw) or live(raw) or "?" in raw:
        return False
    rest = re.sub(r"^\s*(?:(?:find|get|give)\s+me|" + _WANT + r")(?![\w'-])", "", _READ_TAIL.sub(" ", " " + raw).strip(),
                  flags=re.IGNORECASE)
    return not _plain_words(rest) & _PERSONAL


def not_an_ask(text: Any) -> bool:
    """D248: her words to Toolsmith are only a greeting or a short reply ("hello", "thanks", "good night")."""
    words = [w.strip(".,!?") for w in str(text or "").lower().split()]
    return bool(words) and len(words) <= 4 and all(w in _GREETING for w in words if w)


#: D248: her words to Toolsmith are a greeting or a short reply: nothing is planned, and this says what to ask.
NOT_AN_ASK_LINE = ("What should Toolsmith look for? Say what it is about, like: find articles about first aid, or a recipe "
                   "box app.")
#: D248: her words ask for one of her own documents ("pull up the lease"): nothing is planned, and this says where to look.
HER_OWN_LINE = ("That sounds like one of your own documents. Toolsmith finds public things to download; to look in your own "
                "files, ask in chat or open the Knowledge page.")


def not_toolsmith_line(text: Any) -> str:
    """D248: the one plain sentence for words to Toolsmith that ask it for nothing it does (a greeting, her own
    document), or "" (plan as usual)."""
    if not_an_ask(text):
        return NOT_AN_ASK_LINE
    low = " ".join(str(text or "").lower().split())
    if _PULL_UP.match(low) and not (_plain_words(low) & THING_WORDS or _NOUN_ON.search(low) or library_ask(low)[0]):
        return HER_OWN_LINE
    return ""


def fallback_topics(text: Any) -> list[str]:
    """D239: her library ask's candidate phrases with no model (*text*: her words with the destination taken out,
    :func:`library_ask`), lower case: the words cut at sentence marks, commas, dashes, "and", "or" and "then" only; from
    each piece's two ends only the asking words, reading nouns, source words, thing words and a few linking words
    (:data:`_EDGE_SMALL`: "about", "for", a leading "the", ...) are taken off, and what is left is the phrase AS IT IS,
    at its full length: nothing inside it is changed or cut. A piece holding a URL or an email address gives none (the
    Core counts it as dropped). At most :data:`MAX_FALLBACK`, once each. The Core screens each phrase whole
    (``ToolsmithHost.her_reading``: a phrase that fails is dropped whole, never repaired)."""
    out: list[str] = []
    edge = _EDGE_SMALL | _NOUN_WORDS | _ASK_WORDS | THING_WORDS | TOOL_WORDS
    text = _ADDRESS.sub(" " + _POISON + " ", str(text or "")[:4000])
    for piece in _PIECES.split(" ".join(text.lower().replace("\u2019", "'").split())):
        for lead in _LIB_LEADS + ("you", "can", "could"):           # D248: "can you find reading for it"
            if piece.strip().startswith(lead + " "):
                piece = piece.strip()[len(lead) + 1:]
        words = piece.split()
        if _POISON in words:
            continue
        while words and words[0].strip("\"'") in edge:
            words = words[1:]
        while words and words[-1].strip("\"'") in edge:
            words = words[:-1]
        phrase = " ".join(words).strip("\"'")
        if phrase and not all(len(x) < 3 for x in phrase.split()) and phrase not in out:
            out.append(phrase)
        if len(out) >= MAX_FALLBACK:
            break
    return out


def no_article(topic: Any) -> str:
    """D239: *topic* without a leading "the", "a" or "an" ("the history of libraries" is "history of libraries")."""
    return re.sub(r"^(?:the|a|an)\s+", "", " ".join(str(topic or "").split()), flags=re.IGNORECASE)


def reading_tags(clauses: Any, topics: Any) -> tuple[list[str], bool]:
    """D239 (D237 for a reading ask), never broader than D237's rules: whether her words say a prep subject
    (:func:`goal_says_prep`, the rule setup's build uses on her goal), which brings ``near_words.tags``; and the
    ``subject_tags`` of each topic that EQUALS a key (the rule a chat build uses on her subjects): "medical billing" and
    "medicine cabinets" bring none. Tags come from ``sources.json`` only, never from her words."""
    cfg = _near()
    prep = goal_says_prep(clauses)
    out = _strs(cfg.get("tags")) if prep else []
    table = cfg.get("subject_tags") if isinstance(cfg.get("subject_tags"), dict) else {}
    keys = {" ".join(_letters(_fold(k))): k for k in table if isinstance(k, str)}
    for t in topics if isinstance(topics, list) else []:
        key = keys.get(" ".join(_letters(_fold(t))))
        if key:
            out += _strs(table[key])
    return list(dict.fromkeys(out)), prep


def left_out_line(n: int) -> str:
    """D239: some subjects of her library ask were dropped by the screen and others are read: said once, never the
    dropped words."""
    return "I left out one subject I could not use." if n == 1 else f"I left out {n} subjects I could not use."


#: D239: a reading ask with no subject Toolsmith could use (none in her words, the brain gave none, or all were screened).
NOTHING_TO_READ_LINE = ("Nothing was looked for to read: no subject to look for could be taken from your words. Try "
                        "other words, like: find articles about first aid for my knowledge library.")
#: D239: a reading ask whose sources could not be asked at all (the Bridge closed, or no place to search).
READ_OFFLINE_LINE = ("Nothing was looked for to download, because your bot was offline when Toolsmith looked. Ask again "
                     "when it is online.")


def nothing_found_line(topics: list[str], searches: bool) -> str:
    """D239: a reading ask whose topics found no download while planning. *searches*: the card has places it reads
    from after her Yes (Wikipedia, Gutenberg, ...)."""
    return (f"Nothing found to download about: {', '.join(topics)}."
            + (" After your Yes, Toolsmith still searches the places above for reading about them." if searches else "")
            + " Try other words, like: find articles about first aid for my knowledge library.")


def merged_subjects(*groups: Any) -> list[str]:
    """Subjects from more than one message of hers (a waiting chat plan replaced by a newer one): once each, at most
    :data:`MAX_SUBJECTS`, the earlier ones first."""
    out: list[str] = []
    for g in groups:
        for s in g if isinstance(g, list) else []:
            if isinstance(s, str) and s and s not in out and len(out) < MAX_SUBJECTS:
                out.append(s)
    return out


def fixed_subjects(b: dict) -> list[str] | None:
    """D233 (reading form): the subjects this build reads, as decided from HER words when they were first read
    (``read_subjects`` on the build), or None for the two builds whose topics come another way: books only (D136: her
    words are the topic) and the setup wizard's own build (her bot's subject: a draft with no ``chat`` and no
    ``asked_as`` mark, whose topics the brain picks). Any other build with nothing kept: [] (no reading). D239: a reading
    ask (``read_ask``): her subjects in the form when she gave some, else None (the brain picks, else her words split)."""
    if b.get("read_ask"):
        return merged_subjects(b.get("read_subjects")) or None
    if b.get("books_only"):
        return None
    if not b.get("chat") and b.get("asked_as") != "app":
        return None
    return merged_subjects(b.get("read_subjects"))


def wanted(b: dict) -> bool:
    """D233, the one rule: does this build read knowledge? A books-only build and the setup wizard's own build do. Any
    other build (chat, Builder, Apps > Add, the terminal's /build) reads only the subjects kept from her own words
    (:func:`fixed_subjects`); none kept: no reading."""
    fixed = fixed_subjects(b)
    return fixed is None or bool(fixed)


def _cfg() -> dict:
    return find.sources()


def _letters(text: Any) -> list[str]:
    return [w.lower() for w in re.findall(r"[^\W\d_]+", str(text or ""))]


def _fold(text: Any) -> str:
    """*text* as the name check reads it: every hidden or format character dropped (``text_rules.hidden_char``:
    zero-width space, soft hyphen, joiners and the rest), accents and other combining marks dropped after NFKD,
    Cyrillic and Greek letters that look Latin read as Latin (``text_rules.LOOKALIKE``), then NFKC and
    case-folded."""
    from ..text_rules import LOOKALIKE, hidden_char
    text = " ".join(str(text or "").split())
    text = "".join(ch for ch in text if not hidden_char(ch))
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    return unicodedata.normalize("NFKC", text.translate(LOOKALIKE)).casefold()


#: A folded word and its hyphen-joined parts ("mari-sol").
_JOINED = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)+")


def _compare_words(text: Any) -> set[str]:
    """What a name is compared with: each folded word and hyphen part, and each run of two or more side-by-side
    hyphen parts with the hyphens removed ("Mari-sol" is compared as "marisol" too, "mari-sol-dog" as "marisol",
    "soldog" and "marisoldog"; "rose-garden" as "rose", "garden" and "rosegarden"). Whole parts only, never
    letters inside a part."""
    folded = _fold(text)
    out = set(_letters(folded))
    for joined in _JOINED.findall(folded):
        parts = joined.split("-")[:12]
        out |= {"".join(parts[i:j]) for i in range(len(parts)) for j in range(i + 2, len(parts) + 1)}
    return out


def name_words(household: Any) -> set[str]:
    """The household's names as folded letter words (2 letters or more), a hyphenated name also joined."""
    return {w for n in (household or []) for w in _compare_words(n) if len(w) >= 2}


def names_a_household_name(text: Any, names: set[str]) -> bool:
    """True when *text*, folded (:func:`_fold`), holds one of *names* (:func:`name_words`) as a whole word or a
    hyphen part ("mark notes", "mark-notes", "mark notes" written with a Cyrillic "a"), or as a hyphen-joined
    word with its hyphens removed ("Mari-sol dog" holds "marisol"). Never inside a longer word:
    "markdown editor" and "bookmark manager" are kept for a household with a Mark. Known limit: a name run into
    another word ("marisolpuppy") is not caught; the plan card lists every search word before the owner's Yes,
    so the owner sees it."""
    return bool(names) and bool(_compare_words(text) & names)


#: Scripts whose letters look alike: a word that mixes two of them is a disguise, never a plain word.
_LOOKALIKE_SCRIPTS = ("LATIN", "CYRILLIC", "GREEK")


def mixed_scripts(word: str) -> bool:
    """True when one word mixes Latin, Cyrillic or Greek letters ("mark" written with a Cyrillic "a")."""
    seen = set()
    for ch in unicodedata.normalize("NFKC", word):
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            seen |= {s for s in _LOOKALIKE_SCRIPTS if name.startswith(s + " ")}
    return len(seen) > 1


def _spelled_address(words: list[str]) -> bool:
    """A word, "at", a word, then "dot" or a top-level-domain word: an email address said in words."""
    low = [w.lower() for w in words]
    return any(low[i] == "at" and i >= 1 and i + 2 < len(low) and (low[i + 2] == "dot" or low[i + 2] in _TLDS)
               for i in range(len(low)))


def _key_shaped(word: str) -> bool:
    """A word that looks like part of a key: a known key prefix, a very long run, mixed case inside a long
    run, or a long run of consonants (random letters)."""
    w = word.replace("-", "")
    if w.lower() in _KEY_WORDS or len(w) >= 20:
        return True
    if len(w) >= 8 and any(c.isupper() for c in w[1:]) and any(c.islower() for c in w):
        return True
    run = 0
    for c in w.lower():
        run = run + 1 if c.isascii() and c.isalpha() and c not in _VOWELS else 0
        if run >= 6:
            return True
    return False


def _style(topics: list[str]) -> str:
    """How the model wrote its topics: ``lower`` (all lower case, as asked), ``sentence`` (first word
    capitalised) or ``title`` (every word capitalised). Capitals mean a name only where the style says so."""
    words = [t.split() for t in topics if t.split()]
    if not words:
        return "lower"
    title = sum(1 for ws in words if len(ws) > 1 and all(w[:1].isupper() for w in ws))
    first = sum(1 for ws in words if ws[0][:1].isupper())
    multi = sum(1 for ws in words if len(ws) > 1) or 1
    if title * 2 > multi:
        return "title"
    if first * 2 > len(words):
        return "sentence"
    return "lower"


def topic_problem(t: str, *, household: set[str] | None = None, context: set[str] | None = None,
                  style: str = "lower", mixed: bool = False) -> str:
    """Why a topic may not be sent out as search words ("" when it may). Shape: letters, spaces and hyphens
    only, 1 to :data:`TOPIC_MAX_WORDS` words, at most :data:`TOPIC_MAX_CHARS` characters. Never: a spelled-out
    email address, a key shape, a name from the household (*household*: lower-case name words), or (with
    *context*, the goal's own words) a word written with a capital that the goal never used, where the model's
    *style* makes a capital mean a name. *mixed* (app search words only, D177): a short word with a digit passes the
    shape when ``names.mixed_word_ok`` says so ("3d", "4k", "mp3"); every other rule stands."""
    from ..text_rules import owner_text_flag
    from ..text_rules import has_hidden
    if has_hidden(t):
        return "a hidden character"
    words = t.split()
    if any(mixed_scripts(w) for w in words):
        return "mixed letters"
    if not (2 <= len(t) <= TOPIC_MAX_CHARS) or not 1 <= len(words) <= TOPIC_MAX_WORDS:
        return "shape"
    from ..toolsmith.names import mixed_word_ok
    short = [mixed and mixed_word_ok(w) for w in words]
    if not all(ok or _WORD.match(w) for ok, w in zip(short, words)):
        return "not only letters"
    if not all(ok or _ASCII_WORD.fullmatch(unicodedata.normalize("NFKC", w)) for ok, w in zip(short, words)):
        return "not plain letters"
    if owner_text_flag(t):
        return "flagged"
    if _spelled_address(words):
        return "an address"
    if any(_key_shaped(w) for w in words):
        return "a key shape"
    if household and names_a_household_name(t, household):
        return "a household name"
    if context is not None and style != "title":
        for n, w in enumerate(words):
            if w[:1].isupper() and (n > 0 or style == "lower") and w.lower() not in context:
                return "a name"
    return ""


def clean_topics(raw: Any, screen: Any = None, *, household: Any = None, context: Any = None,
                 held: list | None = None, mixed: bool = False) -> list[str]:
    """The topics as the Core keeps them, each once, at most :data:`MAX_TOPICS`; any that
    :func:`topic_problem` names is dropped whole (never sent in part). *household*: names (the people list,
    the owner's own name and what she is called); *context*: the goal and the jobs, her own words. With
    *screen* (the outbound privacy screen) a topic it would change is dropped too; a screen that breaks drops
    them all, since topics are sent to Wikipedia and Gutenberg as search words. *held*: each topic dropped
    because it used a household or You name is added to it, for the owner's own plan card only."""
    names = name_words(household)
    ctx = set(_letters(context)) if context is not None else None
    given = [" ".join(t.split()).strip(" .,:;'-") for t in (raw if isinstance(raw, list) else [])
             if isinstance(t, str)]
    style = _style(given)
    out: list[str] = []
    for t in given:
        why = topic_problem(t, household=names, context=ctx, style=style, mixed=mixed)
        if why:
            if why == "a household name" and held is not None and t.lower() not in {x.lower() for x in held}:
                held.append(t)
            continue
        if screen is not None:
            try:
                if screen(t) != t:
                    continue                   # a personal detail or a key would be sent: never
            except Exception:  # noqa: BLE001 - no privacy check: nothing is sent
                return []
        if t.lower() not in {x.lower() for x in out}:
            out.append(t)
        if len(out) >= MAX_TOPICS:
            break
    return out


# -- does a page fit the goal? (lane I18d) ---------------------------------------------------------------------

def _stem(word: str) -> str:
    """A plain word as the goal check compares it: plural, "-ing" and "-er" endings off, then its first 7
    letters ("telescopes" and "telescope", "planning" and "planner", "astronomy" and "astronomers")."""
    if len(word) > 4 and word.endswith("ies"):
        word = word[:-3] + "y"
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for end in ("ing", "er"):
        if word.endswith(end) and len(word) - len(end) >= 4:
            word = word[:-len(end)]
            break
    return word[:7]


def subject_words(text: Any) -> set[str]:
    """The words of *text* that can say what it is about: 3 letters or more, not in :data:`_COMMON`, as stems."""
    return {_stem(w) for w in _letters(_fold(text)) if len(w) >= 3 and w not in _COMMON}


def fit_words(goal: Any, topics: list[str]) -> dict[str, frozenset[str]]:
    """Per topic, the words a page it finds must show at least one of: the goal's own words and the other
    topics' words, never the words only this topic has (every page found by "sky clarity" has "sky" or
    "clarity"; an album called Clarity has neither "space" nor "astronomy"). A word the goal shares with the
    topic counts ("chess" in "chess openings" for a chess goal). An empty set means nothing to judge by: every
    page is kept. These words never leave this computer."""
    goal_w = subject_words(goal)
    per = {t: subject_words(t) for t in topics}
    out = {}
    for t in per:
        others = set(goal_w)
        for u, words in per.items():
            if u != t:
                others |= words
        out[t] = frozenset(others)              # this topic's words count only where the goal or another has them
    return out


#: A goal with this many words of its own (with its topics') is told apart by two of them on a page, not one:
#: one word alone ("space" in "open space") is often another meaning.
RICH_GOAL = 6


def fits_goal(text: Any, need: frozenset[str] | set[str]) -> bool:
    """True when *text* (a page's title, description and start) shows one of *need* (two different ones when
    *need* has :data:`RICH_GOAL` words or more), or *need* is empty."""
    if not need:
        return True
    return len(subject_words(text) & set(need)) >= (2 if len(need) >= RICH_GOAL else 1)


def whole_words(text: Any, words: list[str]) -> bool:
    """D186: *text* holds one of *words* as a whole word or phrase, any case ("sun" in "the sun", never in "Sunday";
    "space" never in "spaces"). For a row with ``whole_words`` in ``sources.json``."""
    low = str(text or "").lower()
    return any(re.search(rf"\b{re.escape(str(w).lower())}\b", low) for w in words)


def topic_in_title(title: Any, topic: Any) -> bool:
    """D186, NASA only: the title holds one of the topic's own words (3 letters or more, not a small word) as a whole
    word, any case ("saturn" in "Saturn's Rings")."""
    words = [w for w in _letters(topic) if len(w) >= 3 and w not in _COMMON]
    return bool(words) and whole_words(title, words)


#: Words a title uses for a book on any subject (its kind, or a time it covers), so they never show what it is
#: about: "space history" finds "A general history of animalcules", "seasons of the night sky" finds "The season,
#: an annual record in New York". A topic made only of these keeps them.
_ANY_SUBJECT = frozenset({_stem(w) for w in """
account accounts age ages annual book books century collection complete day days general guide handbook
history histories introduction journal life manual notes part parts record records report season seasons story
studies study time times treatise volume works world year years
""".split()})
#: Where a title's main part ends: a colon, a semicolon, or a full stop after a word or number ("for 1869. Astronomical,
#: historical, ..."), never after a short abbreviation ("St. Louis").
_SUBTITLE = re.compile(r"\s*(?:[:;]|(?<=\w{4})\.\s)")


def main_title(title: Any) -> str:
    """A title without its subtitle, the long list of what a book covers that old titles carry."""
    return _SUBTITLE.split(str(title or ""), maxsplit=1)[0]


def on_topic(found: list[tuple], topic: str) -> list[tuple]:
    """D186: the found rows that show a word of *topic* in their main title (:func:`main_title`) or summary (a row with
    ``on_topic`` in ``sources.json``, or a list read whole with no words sent), the most such words in the title first,
    then in both. A word any title may use (:data:`_ANY_SUBJECT`) does not count unless the topic has no other.
    The Internet Archive's rows have no summary: its "subjects" on many scans are words a machine pulled from the text
    (a list of fungi books carries "solar eclipse"), so only a title is evidence there. Nothing here is sent."""
    want = subject_words(topic)
    want = (want - _ANY_SUBJECT) or want
    scored = []
    for n, (key, title, *more) in enumerate(found):
        summary = (more[0] if more and isinstance(more[0], dict) else {}).get("summary") or ""
        if subject_words(f"{main_title(title)}\n{summary}") & want:
            hits = len(subject_words(f"{title}\n{summary}") & want)
            scored.append((-len(subject_words(title) & want), -hits, n, (key, title, *more)))
    return [row for *_rank, row in sorted(scored, key=lambda s: s[:3])]


def per_topic(src: dict, n_topics: int) -> int:
    """How many items one topic may bring: the source's cap shared over the topics, within its limits."""
    share = math.ceil(int(src["max_items"]) / max(1, n_topics))
    return max(int(src["per_topic_min"]), min(int(src["per_topic_max"]), share))


def _hosts_of(row: dict, item: dict) -> list[str]:
    """The hosts one download reads: Kiwix's .meta4 host and its one mirror, or a dataset's own file host."""
    if row.get("reader") == "kiwix":
        return [row["meta_host"], *row["download_hosts"]]
    return [urllib.parse.urlsplit(str(item.get("file") or "")).hostname or ""]


def safe_license(value: Any, own: str = "") -> str:
    """A license a place's answer names, as her card may show it: a plain http(s) address, or a short string the owner
    screen does not flag. Anything else: *own*, the row's own words."""
    text = " ".join(str(value or "").split())
    if _LICENSE_URL.fullmatch(text):
        return text
    return text if text and len(text) <= LICENSE_MAX and _safe_title(text, "") == text else own


def _offer(sid: str, row: dict, item: dict) -> dict | None:
    hosts = _hosts_of(row, item)
    if not all(h and knowledge_host_ok(h) for h in hosts):
        return None                            # only hosts the Bridge may grant from a plan Yes
    size = int(item.get("bytes") or 0)
    title = _safe_title(item.get("title"), f"A download from {row['short']}")
    licence = safe_license(item.get("license"), row["license"])
    said = downloads.size_said(size) if size else f"size not known, cut at {int(row.get('download_max_mb') or 0)} MB"
    library = row.get("reader") == "kiwix"
    # D237: every offline library starts unticked, whatever its size: nothing large unless she ticks it.
    ticked = not library and (not size or size <= UNTICKED_OVER)
    more = int(item.get("editions") or 1) - 1 if library else 0
    bigger = f" Kiwix also has {more} larger edition{'s' if more != 1 else ''}." if more > 0 else ""
    line = (f"Download {title} ({said}) from {row['short']}, reading {' and '.join(hosts)}. License: {licence}. "
            f"{row['credit']}{bigger}" + (" Tick it if you want it." if library else "" if ticked
                                         else " Over 2 GB, so it starts unticked."))
    return {"value": f"knowledge:{sid}:{item['id']}", "source": sid, "id": item["id"], "title": title, "hosts": hosts,
            "bytes": size, "ticked": ticked, "license": licence, "line": line, "summary": str(item.get("summary") or ""),
            **({"unticked": "size"} if not ticked and not library else {}),     # D237: why, for the Build page
            "articles": int(item.get("articles") or 0), "publisher": str(item.get("publisher") or ""),
            **{k: str(item[k]) for k in ("meta", "file", "format", "page") if item.get(k)}}


#: D181: at most this many datasets from a data catalog (Data.gov) on one plan.
DATASETS_MAX = 2


def _about(item: dict, subject: Any, other: Any) -> bool:
    """D181: a catalog's find is about the build's subject by its own words (``find.subject_evidence``): its title or the
    first sentence of its description names the subject, and with another word of the goal or its jobs. No subject: True."""
    from ..toolsmith import find
    lead = re.split(r"(?<=[.!?])\s", " ".join(str(item.get("summary") or "").split()), maxsplit=1)[0]
    return find.subject_evidence({"description": f"{item.get('title') or ''} {lead}"}, subject, other)


# -- D237: which big offline libraries fit the build -----------------------------------------------------------------
# Whole words and whole phrases only, any case; word forms are listed in ``near_words`` in ``sources.json``, never made
# by code (the second round: stems and a spell fix offered a "Survivor TV show wiki" and turned "coffee" into "toffee").
#: Words a topic or near word may leave out on a library's title ("maps of the world" needs "maps" and "world").
_SMALL = frozenset("a an and the of for to in on with or".split())


def _words(text: Any) -> set[str]:
    return set(_letters(_fold(text)))


def says_phrase(words: set[str], phrase: Any) -> bool:
    """D237: every word of *phrase* (but :data:`_SMALL`) is a whole word among *words*."""
    want = [w for w in _letters(_fold(phrase)) if w not in _SMALL]
    return bool(want) and all(w in words for w in want)


def _near() -> dict:
    got = _cfg().get("near_words")
    return got if isinstance(got, dict) else {}


def _strs(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def prep_subject(subject: Any) -> bool:
    """D237: the build's subject (``find.build_subject``) is a prep subject: one of its terms, with the ``filler`` words of
    ``near_words`` taken out, EQUALS one of its ``subjects`` ("an emergency prep bot", "a prepper bot"). Equality, never
    containment: "meal prep", "disaster movie" and "survival horror game guide" are not."""
    cfg = _near()
    filler = {w.lower() for w in _strs(cfg.get("filler"))}
    keys = {" ".join(_letters(_fold(k))) for k in _strs(cfg.get("subjects"))}
    for term in _strs(subject if isinstance(subject, list) else []):
        if " ".join(w for w in _letters(_fold(term)) if w not in filler) in keys:
            return True
    return False


def goal_says_prep(goal: Any) -> bool:
    """D237: her own goal text says a prep subject (``near_words.subjects``) as whole words ("a hurricane prep bot",
    "an off-grid living bot"), never inside another word or phrase ("meal prep", "prepaid"). A one-word subject
    ("survival") counts only when the goal says no ``off_kind`` or ``goal_off_kind`` word ("survival horror game")."""
    cfg = _near()
    words = _letters(_fold(str(goal or "").replace("-", " ")))
    said = f" {' '.join(words)} "
    off = {w.lower() for w in _strs(cfg.get("off_kind")) + _strs(cfg.get("goal_off_kind"))}
    for key in {" ".join(_letters(_fold(k))) for k in _strs(cfg.get("subjects"))}:
        if key and f" {key} " in said and (" " in key or not off & set(words)):
            return True
    return False


def prep_on(b: dict, subject: Any) -> bool:
    """D237: a setup build (or a books build) with a prep subject: by its subject terms (:func:`prep_subject`) or by her
    own goal text (:func:`goal_says_prep`), so a model that words the subject otherwise never turns it off. A build
    reading her own subjects (chat, Builder, the terminal) never: it reads only what she named. D239: a reading ask, by
    her own typed words only (``read_prep``, kept when she asked)."""
    if b.get("read_ask"):
        return b.get("read_prep") is True
    return fixed_subjects(b) is None and (prep_subject(subject) or goal_says_prep(b.get("goal")))


def near_words(subject: Any) -> list[str]:
    """D237: the near words (``near_words.words`` in ``sources.json``) when the build's *subject* is a prep subject
    (:func:`prep_subject`); else []."""
    return _strs(_near().get("words")) if prep_subject(subject) else []


def near_for(b: dict, subject: Any) -> list[str]:
    """D237: the near words a build's library offers may use: only a prep build's (:func:`prep_on`); [] for any other,
    and always [] for a build reading her own subjects."""
    return _strs(_near().get("words")) if prep_on(b, subject) else []


def off_kind(item: dict) -> bool:
    """D237: a library never offered, whatever matched: its title or tags say an ``off_kind`` word ("tv", "game", ...), or
    it carries a ``video_marks`` tag ("ted", "youtube") or an author they name ("Youtube Channel ...")."""
    cfg = _near()
    tags = [str(t) for t in item.get("tags") or []] if isinstance(item.get("tags"), list) else []
    words = _words(f"{item.get('title') or ''} {' '.join(tags)}")
    if words & {w.lower() for w in _strs(cfg.get("off_kind"))}:
        return True
    marks = cfg.get("video_marks") if isinstance(cfg.get("video_marks"), dict) else {}
    if {t.lower() for t in tags} & {t.lower() for t in _strs(marks.get("tags"))}:
        return True
    author = str(item.get("author") or "").lower()
    return any(author.startswith(a.lower()) for a in _strs(marks.get("author_starts")) if a)


def _tag_rank(item: dict, tags: Any) -> int | None:
    """Where the first of the build's trusted catalog *tags* the library carries stands in that list; None: none."""
    own = {str(t).lower() for t in item.get("tags") or []} if isinstance(item.get("tags"), list) else set()
    return next((i for i, t in enumerate(tags or []) if str(t).lower() in own), None)


def library_fits(item: dict, topics: list[str], near: list[str], tags: Any = ()) -> bool:
    """D237 (replacing D181's subject check for offline libraries): never one :func:`off_kind` says; else one the catalog
    itself tags with one of the build's *tags* (:func:`offer_rules`), or whose TITLE or own tags say one of the build's
    *topics* or one of the *near* words as whole words. Its description is never read for this."""
    if off_kind(item):
        return False
    if _tag_rank(item, tags) is not None:
        return True
    own = item.get("tags") if isinstance(item.get("tags"), list) else []
    words = _words(f"{item.get('title') or ''} {' '.join(str(t) for t in own)}")
    return any(says_phrase(words, p) for p in [*topics, *near])


def offer_rules(b: dict, subject: Any) -> tuple[list[str], int | None]:
    """D237: the catalog tags a build asks for and trusts, and its own cap on library offers. Setup's build (and a books
    build) with a prep subject: ``near_words.tags`` and ``prep_cap``. A build reading her own subjects (chat, Builder):
    the ``subject_tags`` of each subject that EQUALS one of its keys, with the usual cap. Else none. D239: a reading ask:
    the tags her typed words brought (``read_tags``, :func:`reading_tags`), with ``prep_cap`` when they said prep."""
    cfg = _near()
    if b.get("read_ask"):
        cap = cfg.get("prep_cap")
        return _strs(b.get("read_tags")), int(cap) if prep_on(b, subject) and isinstance(cap, int) and cap > 0 else None
    fixed = fixed_subjects(b)
    if fixed is None:
        if not prep_on(b, subject):
            return [], None
        cap = cfg.get("prep_cap")
        return _strs(cfg.get("tags")), int(cap) if isinstance(cap, int) and cap > 0 else None
    table = cfg.get("subject_tags") if isinstance(cfg.get("subject_tags"), dict) else {}
    keys = {" ".join(_letters(_fold(k))): k for k in table if isinstance(k, str)}
    out: list[str] = []
    for said in fixed:
        key = keys.get(" ".join(_letters(_fold(said))))
        if key:
            out += _strs(table[key])
    return list(dict.fromkeys(out)), None


def tag_host_ok(sid: str, row: dict) -> bool:
    """D237: a catalog row's ``tag_search`` (if any) is an https address on the row's own ``host``; else the row is
    refused, with a plain log line, and nothing is asked of it."""
    url = row.get("tag_search")
    if url is None:
        return True
    parts = urllib.parse.urlsplit(str(url))
    if parts.scheme == "https" and parts.hostname == row.get("host") and parts.netloc == row.get("host"):
        return True
    logger.warning("knowledge: the %s row's tag search is not on its own host, so the row is not used", sid)
    return False


def plain_dataset(item: dict) -> dict:
    """D181: a dataset is named on her card by the first sentence of its record's own description when it has one
    (screened like a title), not by its catalogue title."""
    said = _safe_title(re.split(r"(?<=[.!?])\s", str(item.get("summary") or "").strip(), maxsplit=1)[0], "")
    return dict(item, title=said.rstrip(".")[:160]) if len(said) >= 12 else item


def best_offers(finds: dict, topics: list[str], goal: Any, subject: Any = None, other: Any = (), tags: Any = (),
                cap: int | None = None, near: Any = None, picked: bool = False) -> list[dict]:
    """The best downloads found: about the goal or the topics (:func:`fits_goal`), most of those words first, the
    smaller first, at most :data:`BEST_DOWNLOADS`, at most :data:`BEST_PER_SOURCE` from one place. D181: with the build's
    *subject*, only finds about it, and at most :data:`DATASETS_MAX` datasets, each said in its own plain words. D237: an
    offline library (Kiwix) fits by :func:`library_fits` instead; with trusted catalog *tags* the libraries so tagged
    come first (for a prep subject those named in ``near_words.first`` before them, in its order), the first tag's
    first, each smallest first (one row per library: the reader keeps its smallest issue);
    *cap* (a prep subject's
    ``prep_cap``) is how many libraries, and how many downloads in all, in place of the usual caps."""
    cfg = _cfg().get("catalogs") or {}
    need = subject_words(goal) | {w for t in topics for w in subject_words(t)}
    # D237: *near* as the build allows (:func:`near_for`); not given, by the subject alone.
    near = near_words(subject) if near is None else _strs(list(near))
    # D237: for a prep subject (*cap* set), the libraries named in ``near_words.first`` lead, in that order.
    first = {" ".join(_letters(_fold(t))): i for i, t in enumerate(_strs(_near().get("first")))} if cap else {}
    if picked:                                     # D249: the ask loop's model judged these: each one, as it is
        out = [_offer(sid, cfg[sid], i) for sid, items in finds.items() if isinstance(cfg.get(sid), dict)
               and not cfg[sid].get("look_only") for i in items if isinstance(i, dict) and i.get("id")]
        out = [dict(o, ticked=not o["bytes"] or o["bytes"] <= UNTICKED_OVER) for o in out if o][:BEST_DOWNLOADS * 2]
        for o in out:                              # its line says how it starts, as for any other download
            o.update({} if o["ticked"] else {"unticked": "size"})
            o["line"] = o["line"].replace(" Tick it if you want it.", "" if o["ticked"] else " Over 2 GB, so it starts "
                                          "unticked.")
        return out
    rows = []
    for sid, items in (finds or {}).items():
        row = cfg.get(sid)
        if not isinstance(row, dict) or row.get("look_only") or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            text = f"{item.get('title') or ''}\n{item.get('summary') or ''}"
            library = row.get("reader") == "kiwix"
            if library:                                # D237: an offline library says a topic or a near word, or is tagged
                fits = library_fits(item, topics, near, tags)
            else:
                fits = fits_goal(text, need) and (not subject or _about(item, subject, other))
            if fits:
                rank = _tag_rank(item, tags) if library else None
                named = first.get(" ".join(_letters(_fold(item.get("title"))))) if library and rank is not None else None
                lead = (0, named, 0) if named is not None else (1, rank, 0) if rank is not None                     else (2, 0, -len(subject_words(text) & need))
                rows.append((lead, int(item.get("bytes") or 0), len(rows), sid, row, item))
    out: list[dict] = []
    per: dict[str, int] = {}
    for _w, _b, _n, sid, row, item in sorted(rows, key=lambda r: r[:3]):
        library = row.get("reader") == "kiwix"
        most = DATASETS_MAX if subject and row.get("reader") == "datagov" else cap if cap and library else BEST_PER_SOURCE
        if subject and row.get("reader") == "datagov":
            item = plain_dataset(item)
        offer = _offer(sid, row, item) if per.get(sid, 0) < most else None
        if offer and offer["value"] not in {o["value"] for o in out}:
            per[sid] = per.get(sid, 0) + 1
            out.append(offer)
        if len(out) >= (cap or BEST_DOWNLOADS):
            break
    return out


def found_list(finds: Any, most: int = 8) -> list[dict]:
    """D249: what one search found, as Toolsmith's ask loop shows it to its model: an id, the title, the place, the size,
    the license and the first words of its own description. Never an address."""
    cfg = _cfg().get("catalogs") or {}
    out = []
    for sid, items in (finds or {}).items():
        row = cfg.get(sid) if isinstance(cfg.get(sid), dict) else {}
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("id") and len(out) < most:
                size = int(item.get("bytes") or 0)
                out.append({"id": f"{sid}:{item['id']}", "title": _safe_title(item.get("title"), "untitled"),
                            "source": str(row.get("short") or sid), "size": downloads.size_said(size) if size else "",
                            "license": safe_license(item.get("license"), str(row.get("license") or "open")),
                            "about": _safe_title(" ".join(str(item.get("summary") or "").split())[:120], ""),
                            **({"look_only": True} if row.get("look_only") else {})})
    return out


def picked_finds(finds: Any, picks: Any) -> Any:
    """D249: the finds the ask loop's model picked (ids from :func:`found_list`); none picked or none known: all of them."""
    want = {str(p) for p in picks if isinstance(p, str)} if isinstance(picks, list) else set()
    if not isinstance(finds, dict) or not want:
        return finds
    kept = {sid: [i for i in items if isinstance(i, dict) and f"{sid}:{i.get('id')}" in want]
            for sid, items in finds.items() if isinstance(items, list)}
    return kept if any(kept.values()) else finds


def look_rows(finds: dict, topics: list[str], goal: Any, subject: Any = None, other: Any = ()) -> list[dict]:
    """What a look-only catalog found: named on the card, never ticked, never fetched. D181: about the *subject*."""
    from ..text_rules import url_is_plain
    cfg = _cfg().get("catalogs") or {}
    need = subject_words(goal) | {w for t in topics for w in subject_words(t)}
    out = []
    for sid, items in (finds or {}).items():
        row = cfg.get(sid) if isinstance(cfg.get(sid), dict) else {}
        for item in (items if row.get("look_only") and isinstance(items, list) else [])[:40]:
            text = f"{item.get('title') or ''}\n{item.get('summary') or ''}"
            title = _safe_title(item.get("title"), "")
            if title and url_is_plain(item.get("page")) and fits_goal(text, need) and len(out) < BEST_DOWNLOADS \
                    and (not subject or _about(item, subject, other)):
                out.append({"source": sid, "title": title, "url": str(item["page"]), "short": row["short"],
                            "license": safe_license(item.get("license"), str(row.get("license") or ""))})
    return out


def plan_of(topics: list[str], finds: dict | None = None, context: Any = "", goal: Any = "", subject: Any = None,
            other: Any = (), tags: Any = (), cap: int | None = None, near: Any = None, picked: bool = False) -> dict:
    """The knowledge part of a plan (what her Yes covers): topics, sources fetched, sources offered, hosts. *finds*:
    what the catalogs found while planning (:meth:`Fetcher.find`); *context*: the goal and the jobs, for a source
    that fits only some goals (``only_when``); these words never leave this computer. *subject*, *other*: the build's
    subject and its other words (D181): a download or a row to look at is about it, or it is not offered."""
    cfg = _cfg()
    if not topics:
        return {"topics": [], "fetch": [], "offered": [], "hosts": []}
    said = " ".join([str(context or "")] + list(topics))
    fetch = []
    for sid, s in cfg["fetch"].items():
        if sid not in fetched.SOURCES or s.get("reader") not in READERS or s.get("host") not in KNOWLEDGE_HOSTS \
                or not all(h in KNOWLEDGE_HOSTS for h in s.get("file_hosts") or []):
            continue                           # only the sources this code knows how to read, at their hosts
        if s.get("only_when") and not (whole_words(said, s["only_when"]) if s.get("whole_words") else says(said, s["only_when"])):
            continue                           # a source for some goals only: this goal's words never reach it
        fetch.append({"source": sid, "name": s["name"], "host": s["host"], "kind": s["kind"],
                      "per_topic": per_topic(s, len(topics)), "max_items": int(s["max_items"]),
                      "max_kb": int(s["max_bytes"]) // 1000, "about_mb": _about_mb(s, len(topics)),
                      "license": s["license"], **({"file_hosts": list(s["file_hosts"])} if s.get("file_hosts") else {})})
    q = urllib.parse.quote(topics[0])
    finds = finds if isinstance(finds, dict) else {}
    offered = [{"source": oid, "title": o["title"], "host": o["host"], "size": o["size"], "kind": o["kind"],
                "look": o["look"].format(q=q)} for oid, o in cfg["offered"].items() if oid not in finds]
    offers = best_offers(finds, topics, goal or context, subject, other, tags, cap, near, picked)   # D237; D249: picked
    looks = look_rows(finds, topics, goal or context, subject, other)
    hosts = {f["host"] for f in fetch} | {h for f in fetch for h in f.get("file_hosts", [])} \
        | {h for o in offers for h in o["hosts"]}
    out = {"topics": list(topics), "fetch": fetch, "offered": offered, "hosts": sorted(hosts)}
    if offers:
        out["offers"] = offers
    if looks:
        out["look"] = looks
    return out


def approved(kp: dict, sid: Any) -> dict | None:
    """A source as her Yes approved it: today's addresses from ``sources.json``, but never more than the plan
    card said (its host, its caps per topic and in all, its size cap). None: not on her plan."""
    on_plan = next((f for f in (kp or {}).get("fetch") or [] if f.get("source") == sid), None)
    src = _cfg()["fetch"].get(sid) if on_plan else None
    if src is None or src.get("host") != on_plan.get("host"):
        return None
    src = dict(src)
    src["max_items"] = min(int(src["max_items"]), int(on_plan["max_items"]))
    src["per_topic_max"] = min(int(src["per_topic_max"]), int(on_plan["per_topic"]))
    src["per_topic_min"] = min(int(src["per_topic_min"]), src["per_topic_max"])
    src["max_bytes"] = min(int(src["max_bytes"]), int(on_plan["max_kb"]) * 1000)
    return src


def _about_mb(s: dict, n_topics: int) -> float:
    items = min(int(s["max_items"]), per_topic(s, n_topics) * n_topics)
    return round(items * int(s["about_each_kb"]) / 1000, 1)


def sent_line(kp: dict) -> str:
    """Her line under the topics: every place the topics go after her Yes, by name."""
    cfg = _cfg()["fetch"]
    names = [str((cfg.get(f["source"]) or {}).get("short") or f["name"]) for f in kp.get("fetch") or []
             if (cfg.get(f["source"]) or {}).get("words_sent") is not False]
    if not names and kp.get("fetch"):
        return "These words are not sent anywhere: each place here is read from its own list."
    if names in ([], ["Wikipedia", "Gutenberg"]):
        return SENT_LINE
    said = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"These words are sent to {said} as searches" + \
        (" (Gutenberg may get a topic one word at a time)." if "Gutenberg" in names else ".")


def card_lines(kp: dict) -> list[str]:
    """The plan card's Knowledge section: what is fetched, from where, roughly how big; what is only offered."""
    if not kp or not kp.get("topics"):
        return []
    # D249: the downloads first (the ask loop's picks), then what is read and from where
    lines = [o["line"] for o in kp.get("offers") or []]
    lines += ["Knowledge: Toolsmith reads about " + ", ".join(kp["topics"]) + ".", sent_line(kp)]
    for f in kp["fetch"]:
        if f["source"] not in ("wikipedia", "gutenberg"):
            row = _cfg()["fetch"].get(f["source"]) or {}
            lines.append(f"Knowledge from {f['name']} ({', '.join([f['host']] + f.get('file_hosts', []))}): up to "
                         f"{_plural(f['per_topic'], _one_kind(f['source']), f['kind'])} per topic, {f['max_items']} in all"
                         + (f" (about {f['about_mb']:g} MB). " if f["about_mb"] >= 0.1 else " (under 0.1 MB). ") +
                         f"License: {f['license']}. {row.get('credit') or ''}".strip()
                         + (f" No words are sent to {row.get('short') or f['name']}: the Core reads its own list of pages "
                            "and picks the ones about your topics on this computer." if row.get("words_sent") is False else ""))
        elif f["source"] == "wikipedia":
            lines.append(f"Knowledge from {f['name']} ({f['host']}): up to {_plural(f['per_topic'], 'article', 'articles')} per topic, "
                         f"{f['max_items']} in all, as plain text (about {f['about_mb']:g} MB). "
                         f"License: {f['license']}, credited to its authors.")
        else:
            lines.append(f"Knowledge from {f['name']} ({f['host']}): up to "
                         f"{_plural(f['per_topic'], 'public domain book', 'public domain books')} per topic, {f['max_items']} in all, each cut at {f['max_kb'] / 1000:g} MB "
                         f"(about {f['about_mb']:g} MB in all).")
    for o in kp.get("look") or []:
        lines.append(f"To look at, Toolsmith does not download it: {o['title']}, on {o['short']} ({o['url']})"
                     + (f". License: {o['license']}." if o["license"] else "."))
    for o in kp["offered"]:
        lines.append(f"Big download, add later: {o['title']}, from {o['host']}. Size: {o['size']}. "
                     "Nothing is fetched from it now.")
    lines.append("What it reads is kept on this computer as your bot's knowledge, for its chat to search.")
    return lines


def rows(kp: dict, run: dict | None = None) -> list[dict]:
    """``build.knowledge``: one row per source, for the Build page (``{source, title, kind, look, status}``)."""
    out = []
    run = run or {}
    for f in (kp or {}).get("fetch") or []:
        n = int((run.get("counts") or {}).get(f["source"]) or 0)
        failed = (run.get("failed") or {}).get(f["source"])
        if run.get("state") == "done":
            status = failed or f"read {n} {f['kind'] if n != 1 else f['kind'][:-1]}"
            if not failed and any(u.get("source") == f["source"] for u in run.get("retry") or []):
                status += ", more to read"         # D160: Check again reads the rest
        elif run.get("state") == "fetching":
            status = f"reading ({n} so far)"
        else:
            status = f"read after your Yes: up to {f['max_items']} {f['kind']}"
        out.append({"job": 0, "source": f["source"], "title": f"{f['name']} ({f['host']})", "kind": f["kind"],
                    "look": "", "status": status})
    done = (run.get("downloads") or {})
    for o in (kp or {}).get("offers") or []:
        state = done.get(o["value"]) if isinstance(done.get(o["value"]), dict) else {}
        out.append({"job": 0, "source": o["source"], "title": o["title"], "kind": "download", "look": o.get("page", ""),
                    "status": str(state.get("line") or ("ticked, downloads after your Yes" if o["ticked"]
                                                        else "not ticked, over 2 GB" if o.get("unticked") == "size"
                                                        else "not ticked"))})
    for o in (kp or {}).get("look") or []:
        out.append({"job": 0, "source": o["source"], "title": o["title"], "kind": "look", "look": o["url"],
                    "status": "only to look at, not downloaded"})
    for o in (kp or {}).get("offered") or []:
        out.append({"job": 0, "source": o["source"], "title": o["title"], "kind": o["kind"], "look": o["look"],
                    "status": f"offered, big download, add later ({o['size']})"})
    return out


def progress(b: dict) -> dict | None:
    """The build's library fetch for Home, Building and Knowledge (``GET /v1/toolsmith``, lane I19b), or None
    when its plan reads nothing: ``{state: waiting|fetching|short|done, done, of, up_to, sources, now, line}``. ``short``
    (D160): it ended without all it planned, and its line says what is missing and why.
    *done* is what is in the library now; *of* is what the searches found to read, or (``up_to``) the plan's
    cap while a search is still to run. Counts and names only."""
    kp = b.get("knowledge_plan") or {}
    fetch = [f for f in kp.get("fetch") or [] if isinstance(f, dict) and f.get("source")]
    if not kp.get("topics") or not fetch:
        return None
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
    counts, planned = run.get("counts") or {}, run.get("planned") or {}
    done = sum(int(counts.get(f["source"]) or 0) for f in fetch)
    found = sum(int(planned.get(f["source"]) or 0) for f in fetch)
    cap = sum(int(f.get("max_items") or 0) for f in fetch)
    state = {"fetching": "fetching", "done": "done"}.get(str(run.get("state") or ""), "waiting")
    searching = state == "waiting" or any(isinstance(u, dict) and u.get("do") == "search" for u in run.get("queue") or [])
    retry = (run.get("retry") or []) if state == "done" else []
    up_to = (state != "done" and searching) or any(u.get("do") == "search" for u in retry)
    return {"state": "short" if retry else state, "done": done, "of": cap if up_to else max(found, done), "up_to": up_to,
            "sources": [str(f.get("name") or f["source"]) for f in fetch], "now": str(run.get("now") or ""),
            "line": str(run.get("line") or "")}

# -- the fetch, one step at a time ---------------------------------------------------------------------------

def ticked_of(b: dict) -> list[str] | None:
    """The downloads she left ticked when she said Yes (``use_fixed``), or None when no ticks were sent: then the
    card's own ticks stand."""
    fixed = b.get("use_fixed") if isinstance(b.get("use_fixed"), dict) else {}
    got = fixed.get("knowledge")
    return [str(v) for v in got] if isinstance(got, list) else None


def start_run(kp: dict, ticked: list[str] | None = None) -> dict:
    """A new fetch for this plan: one search per source and topic, in order, then the ticked downloads, one at a
    time."""
    queue = [{"do": "search", "source": f["source"], "topic": t, "n": i + 1}
             for f in kp["fetch"] for i, t in enumerate(kp["topics"])]
    queue += [{"do": "download", "value": o["value"], "source": o["source"], "stage": "start", "title": o["title"]}
              for o in kp.get("offers") or [] if (o["ticked"] if ticked is None else o["value"] in ticked)]
    return {"state": "fetching", "queue": queue, "counts": {f["source"]: 0 for f in kp["fetch"]},
            "planned": {f["source"]: 0 for f in kp["fetch"]}, "seen": [], "failed": {}, "nothing": {},
            "kept_out": {}, "notes": [], "lines": [], "now": "", "bytes": 0, "steps": 0, "items": [],
            "started_at": settings_mod.now(), "line": ""}


def _one_kind(sid: str) -> str:
    return str((_cfg()["fetch"].get(sid) or {}).get("kind") or "items").rstrip("s")


def finish(run: dict, stopped: bool = False) -> None:
    """End a fetch: its notes (why a source gave nothing), its last line."""
    notes = []
    for line in (run.get("failed") or {}).values():
        notes.append(line.rstrip(".") + ".")
    for sid, topics in (run.get("nothing") or {}).items():
        if topics and sid not in (run.get("failed") or {}):
            notes.append(f"{_cfg()['fetch'][sid]['short']} had nothing on {_or_list(topics)}.")
    for sid, topics in (run.get("unfit") or {}).items():
        if topics and sid not in (run.get("failed") or {}):
            notes.append(f"{_cfg()['fetch'][sid]['short']} had nothing about your goal on {_or_list(topics)}.")
    for sid, n in (run.get("off_goal") or {}).items():
        if n:
            short = _cfg()["fetch"][sid]["short"]
            kind = _one_kind(sid)
            notes.append(f"Left out {_plural(n, short + ' ' + kind, short + ' ' + kind + 's')} that "
                         f"{'was' if n == 1 else 'were'} not about your goal.")
    for sid, n in (run.get("kept_out") or {}).items():
        if n:
            short = _cfg()["fetch"][sid]["short"]
            kind = _one_kind(sid)
            why = str((run.get("kept_why") or {}).get(sid) or "its text could not be checked").rstrip(".")
            notes.append(f"Drawbridge kept {_plural(n, short + ' ' + kind, short + ' ' + kind + 's')} out: {why}.")
    for d in (run.get("downloads") or {}).values():
        if isinstance(d, dict) and d.get("failed"):
            notes.append(str(d["line"]).rstrip(".") + ".")
    if stopped:
        notes.append("Toolsmith stopped before it read everything planned.")
    run["retry"] = list(run.get("retry") or []) + list(run.get("queue") or [])   # D160: Check again reads these
    run["notes"] = notes + ([missing_line(run)] if run["retry"] else [])
    run["state"] = "done"
    run["queue"] = []
    run["now"] = ""
    run["line"] = summary(run)
    run["lines"] = (run["lines"] + [run["line"]])[-40:]
    run["ended_at"] = settings_mod.now()


def missing_line(run: dict) -> str:
    """D160: what a fetch that ended did not read, in plain words, or "". Why is in its notes. Counts, topics and titles."""
    retry = [u for u in run.get("retry") or [] if isinstance(u, dict)]
    bits = []
    for sid in dict.fromkeys(str(u.get("source")) for u in retry if u.get("do") != "download"):
        row = _cfg()["fetch"].get(sid) or {}
        short = str(row.get("short") or sid)
        gets = sum(1 for u in retry if u.get("do") == "get" and u.get("source") == sid)
        topics = list(dict.fromkeys(str(u.get("topic")) for u in retry if u.get("do") == "search" and u.get("source") == sid))
        if gets:
            bits.append(_plural(gets, f"{short} {_one_kind(sid)}", f"{short} {_one_kind(sid)}s"))
        if topics:
            bits.append(f"{short} on {', '.join(topics)}")
    for u in retry:
        if u.get("do") == "download":
            bits.append(str(u.get("title") or ((run.get("downloads") or {}).get(u.get("value")) or {}).get("title") or "a download"))
    return f"Still missing: {', '.join(bits)}. Check again reads what is missing." if bits else ""


def missing(b: dict) -> str:
    """D160: :func:`missing_line` for a build whose fetch has ended, "" for any other."""
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
    return missing_line(run) if run.get("state") == "done" else ""


def read_again(b: dict) -> bool:
    """D160, Check again: what the fetch did not read goes back in its queue. What it read stays, and a source that failed
    is asked again. True when there is something to read."""
    kp = b.get("knowledge_plan") or {}
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
    retry = run.get("retry") or []
    if not retry or run.get("state") != "done":
        return False
    for u in retry:
        run.get("failed", {}).pop(u.get("source"), None)
        run.get("detail", {}).pop(u.get("source"), None)
        d = (run.get("downloads") or {}).get(u.get("value"))
        if isinstance(d, dict):
            d.pop("failed", None)
            d["line"] = ""
        others = [m for m in u.get("mirrors") or [] if m != u.get("url")] if u.get("stage") == "bytes" else []
        if others:                                 # every mirror on her card gets another turn, the last one to fail last
            u.update(url=others[0], spare=others[1:] + [u["url"]])
    run.update(state="fetching", queue=list(retry), retry=[], notes=[], line="", now="", steps=0)
    b["knowledge_run"] = run
    b["knowledge"] = rows(kp, run)
    return True


def end_unfinished(b: dict) -> bool:
    """Toolsmith's build process ended: a fetch it did not finish (or never began) ends with a plain line.
    True when it changed *b*."""
    kp = b.get("knowledge_plan") or {}
    if not kp.get("topics") or not b.get("yes"):
        return False
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else start_run(kp, ticked_of(b))
    if run.get("state") != "fetching":
        return False
    finish(run, stopped=True)
    b["knowledge_run"] = run
    b["knowledge"] = rows(kp, run)
    return True


class SourceDown(Exception):
    """A source could not be reached (the Bridge, the network, its own answer): its line, in plain words.
    ``detail``: what the network said, for the build log only."""
    detail = ""


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _or_list(items: list[str]) -> str:
    quoted = list(dict.fromkeys(items))
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + " or " + quoted[-1]


def shown_title(title: str, what: str) -> str:
    """A title as she may read it in a progress line, or a neutral word when the screen flags it."""
    from ..text_rules import owner_text_flag
    t = " ".join(str(title or "").split())[:120]
    return f"\"{t}\"" if t and not owner_text_flag(t) else what


#: A license named by a place's answer: an address with nothing that could start a new sentence on her card.
_LICENSE_URL = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&'()*+,;=%\[\]-]{1,190}")
LICENSE_MAX = 60


def _safe_title(title: Any, neutral: str) -> str:
    """A title kept in ``meta.json`` and shown on the Knowledge page: its own words, or *neutral* when the screen
    for owner text flags them (words aimed at an AI, a link, markup, hidden characters)."""
    from ..text_rules import owner_text_flag
    t = " ".join(str(title or "").split())[:200]
    return t if t and not owner_text_flag(t) else neutral


def shown_look(name: Any) -> str:
    """A row-to-look-at's name as the plan card may show it: its own words, or "" when the owner screen flags them
    (words aimed at an AI, a link, markup, hidden characters)."""
    return _safe_title(name, "")[:100]


def summary(run: dict) -> str:
    """The last line: what was read, then why a source gave nothing (lane I11, honest lines)."""
    counts = run.get("counts") or {}
    parts = []
    if counts.get("wikipedia"):
        parts.append(_plural(counts["wikipedia"], "Wikipedia article", "Wikipedia articles"))
    if counts.get("gutenberg"):
        parts.append(_plural(counts["gutenberg"], "public domain book", "public domain books"))
    for sid, n in counts.items():
        row = _cfg()["fetch"].get(sid)
        if n and row and sid not in ("wikipedia", "gutenberg"):
            parts.append(_plural(n, f"{row['short']} {_one_kind(sid)}", f"{row['short']} {row['kind']}"))
    done = [d for d in (run.get("downloads") or {}).values() if isinstance(d, dict) and d.get("done")]
    if done:
        parts.append(_plural(len(done), "download", "downloads"))
    line = ("Read " + " and ".join(parts) + " into your bot's knowledge." if parts
            else "No knowledge was read into your bot.")
    return " ".join([line] + list(run.get("notes") or []))


class Fetcher:
    """The Core's knowledge fetch for builds, one step per call from Toolsmith's build process."""

    def __init__(self, host: Any) -> None:
        self.host = host
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, build_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(build_id, threading.Lock())

    # -- the state, in build.json -------------------------------------------------------------------------
    def _save(self, build_id: str, run: dict, kp: dict) -> None:
        def fn(b: dict) -> None:
            b["knowledge_run"] = run
            b["knowledge"] = rows(kp, run)
        self.host.store.change(build_id, fn)

    def _index_all(self) -> None:
        """D227: the fetch ended: one index pass in the background, so what it kept that is not searchable yet is read
        without her searching. Never waits on it."""
        index_all = getattr(self.host.ports, "knowledge_index_all", None)
        if callable(index_all):
            try:
                index_all()
            except Exception:  # noqa: BLE001 - the next search's scan reads them
                logger.exception("the index pass after a fetch could not start")

    def step(self, build_id: str) -> dict:
        """One unit of work: ``{done, now, line, stop?}``. Once done, every call says done with its last line."""
        with self._lock(build_id):
            b = self.host.store.read(build_id)
            if b is None:
                raise KeyError(build_id)
            kp = b.get("knowledge_plan") or {}
            if not kp.get("topics"):
                return {"done": True, "line": ""}
            run = b.get("knowledge_run") or start_run(kp, ticked_of(b))
            if run.get("state") != "fetching":
                return {"done": True, "line": run.get("line") or ""}
            if getattr(self.host, "_stopping", False):
                finish(run, stopped=True)
                self._save(build_id, run, kp)
                self._index_all()
                return {"done": True, "stop": True, "line": run["line"]}
            run["steps"] = int(run.get("steps") or 0) + 1
            if not run["queue"] or run["steps"] > _BIG_STEP_GUARD:
                finish(run)
                self._save(build_id, run, kp)
                self._index_all()
                return {"done": True, "line": run["line"]}
            unit = run["queue"].pop(0)
            if unit.get("do") == "download":
                self._download(build_id, b, run, kp, unit)
                self._save(build_id, run, kp)
                return {"done": False, "now": run.get("now") or ""}
            src = approved(kp, unit.get("source"))
            if src is None or unit["source"] in run["failed"]:
                self._save(build_id, run, kp)
                return {"done": False, "now": run.get("now") or ""}
            try:
                if unit["do"] == "search":
                    self._search(build_id, run, kp, src, unit)
                else:
                    need = fit_words(b.get("goal"), list(kp["topics"])).get(unit.get("topic"), frozenset())
                    self._get(build_id, run, src, unit, need)
            except Exception as exc:  # noqa: BLE001 - one source's problem never ends the others
                line = str(exc) if isinstance(exc, (SourceDown, fetched.StoreAway)) else \
                    f"{src['short']} could not be read (the Core hit {type(exc).__name__})"
                run["failed"][unit["source"]] = line
                run.setdefault("retry", []).extend([unit] + [u for u in run["queue"] if u.get("source") == unit["source"]])
                detail = getattr(exc, "detail", "") or ("" if isinstance(exc, SourceDown) else repr(exc)[:200])
                if detail:                         # the build log's detail, never her line
                    run.setdefault("detail", {})[unit["source"]] = detail
                run["queue"] = [u for u in run["queue"] if u.get("source") != unit["source"]]
                run["lines"] = (run["lines"] + [line])[-40:]
            self._save(build_id, run, kp)
            return {"done": False, "now": run.get("now") or ""}

    # -- the network: the Core's own send, under this build's Bridge subject ------------------------------
    def _fetch(self, build_id: str, src: dict, url: str, *, accept: str, max_bytes: int, headers: dict | None = None,
               timeout: float = 30.0) -> tuple[int, bytes]:
        from .ports import KNOWLEDGE_USER_AGENT
        from .store import bridge_target
        try:
            status, _h, body = self.host.ports.http_send(
                "GET", url, subject=f"pkg:{bridge_target(build_id)}",
                headers={"Accept": accept, "User-Agent": KNOWLEDGE_USER_AGENT, **(headers or {})},
                max_bytes=max_bytes, timeout=timeout, phase="build")
        except Refused as exc:
            said = " ".join(str(exc).split()).lower()
            if "bridge is closed" in said:
                raise SourceDown(f"{src['short']} could not be reached: the Bridge is closed, so nothing was sent")
            if "needs your yes" in said:
                raise SourceDown(f"{src['short']} could not be reached: the Bridge needs your Yes first, so "
                                 "nothing was sent")
            if "redirect" in said:
                raise SourceDown(f"{src['short']} could not be reached: it answered with a redirect, so nothing "
                                 "more was sent")
            raise SourceDown(f"{src['short']} could not be reached") from None
        except OSError as exc:
            down = SourceDown(f"{src['short']} could not be reached")
            reason = getattr(exc, "reason", None) or exc
            down.detail = f"{type(exc).__name__}: {type(reason).__name__} {str(reason)[:120]}".strip()
            raise down from None
        status = int(status or 0)
        if status == 403:
            raise SourceDown(f"{src['short']} refused the request (it answered 403), so nothing was read from it")
        if status == 429 or status >= 500:
            raise SourceDown(f"{src['short']} could not be reached (it answered {status})")
        return status, bytes(body or b"")

    # -- one search ---------------------------------------------------------------------------------------
    def _room(self, run: dict, sid: str, src: dict) -> int:
        return int(src["max_items"]) - int(run["planned"].get(sid) or 0)

    def _search(self, build_id: str, run: dict, kp: dict, src: dict, unit: dict) -> None:
        sid, topic = unit["source"], unit["topic"]
        query = str(unit.get("q") or topic)        # the topic, or one of its own words (never another word)
        n_topics = len(kp["topics"])
        take = min(per_topic(src, n_topics), self._room(run, sid, src))
        if take <= 0:
            return
        run.setdefault("asked", []).append(f"{sid}:{query.lower()}")
        q = urllib.parse.quote(query, safe="")
        said = f"\"{topic}\" (topic {unit['n']} of {n_topics})" if query == topic else \
            f"\"{query}\" (one word of \"{topic}\", topic {unit['n']} of {n_topics})"
        run["now"] = f"Looking in {src['name']} for {said}"
        self._now(build_id, run)
        n = min(_WIKI_LIST_MAX, take * 2 + 3)           # a few more than it reads: spares for pages left out
        reader = READERS[src["reader"]]
        status, body = self._fetch(build_id, src, src["search"].format(q=q, n=n, pd_year=readers.public_domain_year()),
                                   accept=reader["accept"], max_bytes=500_000)
        found = reader["found"](body, src) if status == 200 else []
        if src.get("words_sent") is False or src.get("on_topic"):
            found = on_topic(found, query)         # D186: a row shows the topic's own words, judged here, or it is not read
        seen = set(run["seen"])
        picked, spare = [], []
        for key, title, *more in found:
            mark = f"{sid}:{str(key).lower()}"
            if mark in seen or any(s["key"] == key for s in spare):
                continue
            item = {"do": "get", "source": sid, "key": key, "title": title, "topic": topic, "n": unit["n"],
                    **({"more": more[0]} if more else {})}
            if len(picked) < take:
                seen.add(mark)
                picked.append(item)
            elif len(spare) < take + 2:
                spare.append(item)                 # read in place of one that is not about the goal
            else:
                break
        run["seen"] = sorted(seen)[-2000:]
        spares = run.setdefault("spare", {})
        spares[f"{sid}|{topic}"] = spare + list(spares.get(f"{sid}|{topic}") or [])
        if not picked:
            if not self._one_word(run, src, sid, topic, unit["n"]):
                run["nothing"].setdefault(sid, []).append(topic)
            return
        run["planned"][sid] = int(run["planned"].get(sid) or 0) + len(picked)
        run["queue"] = picked + run["queue"]

    def _one_word(self, run: dict, src: dict, sid: str, topic: str, n: int) -> bool:
        """A source that finds nothing for a topic's whole phrase (``word_retry`` in ``sources.json``: old books
        rarely carry a modern phrase) is asked again with one of the topic's own words, longest first, at most
        ``word_retry`` times. Only words of the topic, as the plan card listed them. True when a search was
        queued."""
        tries = int(src.get("word_retry") or 0)
        if tries <= 0 or int((run.get("off_goal") or {}).get(sid) or 0) >= int(src["max_items"]):
            return False
        left = run.setdefault("words", {})
        key = f"{sid}|{topic}"
        if key not in left:
            words = [w for w in dict.fromkeys(topic.lower().split()) if len(w) >= 3 and w not in _COMMON]
            left[key] = sorted(words, key=len, reverse=True)[:tries] if len(words) > 1 else []
        asked = set(run.get("asked") or [])
        while left[key]:
            word = left[key].pop(0)
            if f"{sid}:{word}" not in asked:
                run["queue"].insert(0, {"do": "search", "source": sid, "topic": topic, "n": n, "q": word})
                return True
        return False

    def _not_kept(self, run: dict, src: dict, unit: dict, *, off_goal: bool) -> None:
        """One found page gave nothing (not about the goal, missing, a page of meanings, read already): the next
        one that search found is read in its place. With none left and nothing kept for its topic, a source with
        ``word_retry`` asks again with one word of the topic, else her done line says so."""
        sid, topic = unit["source"], unit.get("topic") or ""
        key = f"{sid}|{topic}"
        if off_goal:
            run.setdefault("off_goal", {})[sid] = int(run.get("off_goal", {}).get(sid) or 0) + 1
        spares = run.setdefault("spare", {}).get(key) or []
        if int(run.get("off_goal", {}).get(sid) or 0) >= int(src["max_items"]):
            spares.clear()                         # never more pages read and left out than the source's cap
        while spares:
            nxt = spares.pop(0)
            mark = f"{sid}:{str(nxt['key']).lower()}"
            if mark not in run["seen"]:
                run["seen"] = (run["seen"] + [mark])[-2000:]
                run["queue"].insert(0, nxt)
                return
        run["planned"][sid] = max(0, int(run["planned"].get(sid) or 0) - 1)
        pending = any(u.get("source") == sid and u.get("topic") == topic for u in run["queue"])
        if pending or int(run.setdefault("got", {}).get(key) or 0):
            return
        if not self._one_word(run, src, sid, topic, int(unit.get("n") or 0)) and off_goal:
            topics = run.setdefault("unfit", {}).setdefault(sid, [])
            if topic not in topics:
                topics.append(topic)

    # -- one article or book ------------------------------------------------------------------------------
    def _get(self, build_id: str, run: dict, src: dict, unit: dict, need: frozenset[str] = frozenset()) -> None:
        sid = unit["source"]
        k = int(run["counts"].get(sid) or 0) + 1
        cap = int(src["max_bytes"])
        keep_file: tuple[str, bytes] | None = None
        # A place that answers any word with a page on something else is read closer to its title (live, 10-30: iFixit
        # answered "invoice" with iMac repair guides).
        fit = int(src.get("fit_chars") or FIT_CHARS.get(sid, 3000))
        if src["reader"] == "wiki":
            run["now"] = (f"Reading the {src['short']} article {shown_title(unit['title'], 'an article')} "
                          f"({k} of at most {src['max_items']})")
            self._now(build_id, run)
            status, body = self._fetch(build_id, src, src["text"].format(title=urllib.parse.quote(
                str(unit["key"]), safe="")), accept="application/json", max_bytes=cap * 4)
            page = _wiki_page(body, src["base"]) if status == 200 else None
            if page is None:
                return self._not_kept(run, src, unit, off_goal=False)   # missing, a page of meanings, or empty
            title, text, url, revision, pageid, about = page
            mark = f"{sid}:page:{pageid}"
            if mark in run["seen"] and unit.get("mark") != mark:        # its own mark: a retry after the store went away
                return self._not_kept(run, src, unit, off_goal=False)   # two search titles for one article
            unit["mark"] = mark
            run["seen"] = (run["seen"] + [mark])[-2000:]
            if not fits_goal(f"{title}\n{about}\n{text[:fit]}", need):
                return self._not_kept(run, src, unit, off_goal=True)
            title = _safe_title(title, f"A {src['short']} article")
            name = f"{fetched.slug(title)[:80]}-{pageid}"
            meta = {"url": url, "revision": revision, "license": src["license"], "license_url": src["license_url"],
                    "credit": src["credit"]}
            head = f"{title}\n\nFrom {src['short']}, {url} (revision {revision}). {src['credit']}\n\n"
        elif src["reader"] == "ifixit":
            run["now"] = f"Reading the iFixit guide {shown_title(unit['title'], 'a guide')} ({k} of at most {src['max_items']})"
            self._now(build_id, run)
            status, body = self._fetch(build_id, src, src["text"].format(id=int(unit["key"])), accept="application/json",
                                       max_bytes=cap * 4)
            text = readers.ifixit_guide(body) if status == 200 else None
            if not text:
                return self._not_kept(run, src, unit, off_goal=False)
            if not fits_goal(f"{unit['title']}\n{text[:fit]}", need):
                return self._not_kept(run, src, unit, off_goal=True)
            title = _safe_title(unit["title"], "An iFixit guide")
            url = str((unit.get("more") or {}).get("url") or src["base"])
            name = f"{fetched.slug(title)[:80]}-{int(unit['key'])}"
            meta = {"url": url, "revision": None, "license": src["license"], "license_url": src["license_url"],
                    "credit": src["credit"]}
            head = f"{title}\n\nFrom iFixit, {url}. {src['credit']}\n\n"
        elif src["reader"] in ("commons", "nasa"):
            more = unit.get("more") or {}
            file_url = readers.https_on(more.get("file"), src.get("file_hosts"))
            if not file_url:
                return self._not_kept(run, src, unit, off_goal=False)
            # NASA's library is one subject, so a title naming the topic's own word fits too (D186). Commons is not.
            if not fits_goal(f"{unit['title']}\n{more.get('description') or ''}", need) \
                    and not (src["reader"] == "nasa" and topic_in_title(unit["title"], unit.get("topic"))):
                return self._not_kept(run, src, unit, off_goal=True)
            run["now"] = f"Getting the picture {shown_title(unit['title'], 'a picture')} ({k} of at most {src['max_items']})"
            self._now(build_id, run)
            status, body = self._fetch(build_id, src, file_url, accept="image/*", max_bytes=cap + 1)
            kind = readers.picture_kind(body) if status == 200 and len(body) <= cap else ""
            if not kind:                               # the file's own first bytes, never its address, say what it is
                return self._not_kept(run, src, unit, off_goal=False)
            title = _safe_title(unit["title"], "A picture")
            key = fetched.slug(str(unit["key"]))[:30]
            name = f"{fetched.slug(title)[:min(80, 98 - len(key))]}-{key}"
            keep_file = (f"{name}.{kind}", bytes(body))
            url = readers.https_on(more.get("url"), {urllib.parse.urlsplit(src["base"]).hostname}) or src["base"]
            licence, who = str(more.get("license") or "")[:100], str(more.get("who") or "")[:120]
            meta = {"url": url, "revision": None, "license": licence, "license_url": src["license_url"],
                    "credit": f"{src['credit']} By {who}."}
            text = (f"Picture file: {name}.{kind}\nBy: {who}\nLicense: {licence}\n"
                    f"{more.get('description') or ''}\n")
            head = f"{title}\n\nFrom {src['name']}, {url}.\n\n"
        elif src["reader"] == "swpc":
            slug = str(unit["key"])
            if not re.fullmatch(r"[a-z0-9-]{1,80}", slug):
                return self._not_kept(run, src, unit, off_goal=False)
            run["now"] = f"Reading the {src['short']} page {shown_title(unit['title'], 'a page')} ({k} of at most {src['max_items']})"
            self._now(build_id, run)
            status, body = self._fetch(build_id, src, src["text"].format(id=slug), accept="text/html", max_bytes=cap * 4)
            page = readers.swpc_page(body) if status == 200 else None
            if page is None:
                return self._not_kept(run, src, unit, off_goal=False)
            title, text = page
            if not fits_goal(f"{title}\n{text[:fit]}", need):
                return self._not_kept(run, src, unit, off_goal=True)
            title = _safe_title(title, f"A {src['short']} page")
            url = src["text"].format(id=slug)
            name = f"{fetched.slug(title)[:80]}-{slug[:17]}".strip("-")
            meta = {"url": url, "revision": None, "license": src["license"], "license_url": src["license_url"],
                    "credit": src["credit"]}
            head = f"{title}\n\nFrom {src['name']}, {url}. {src['credit']}\n\n"
        elif src["reader"] == "archive":
            ident = str(unit["key"])
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", ident):
                return self._not_kept(run, src, unit, off_goal=False)
            more = unit.get("more") or {}
            run["now"] = (f"Reading the book {shown_title(unit['title'], 'a book')} from the Internet Archive "
                          f"({k} of at most {src['max_items']})")
            self._now(build_id, run)
            # Its stream page: the text in a <pre> after about 140 KB of page; the read is cut past the book's own cap.
            status, body = self._fetch(build_id, src, src["text"].format(id=ident), accept="text/html",
                                       max_bytes=cap + 300_000)
            text = readers.archive_text(body) if status == 200 else ""
            if len(text) < 200:
                return self._not_kept(run, src, unit, off_goal=False)   # no text made from its scan
            subjects = "; ".join(str(s) for s in more.get("subjects") or [])
            if not fits_goal(f"{unit['title']}\n{subjects}\n{text[:fit]}", need):
                return self._not_kept(run, src, unit, off_goal=True)
            title = _safe_title(unit["title"], f"Internet Archive book {ident}")
            url = src["page"].format(id=ident)
            year = more.get("year") if isinstance(more.get("year"), int) else None
            licence = f"Public domain in the USA (published in {year})" if year else src["license"]
            name = fetched.slug(title, prefix=f"ia-{fetched.slug(ident)[:20]}")
            meta = {"url": url, "revision": None, "license": licence, "license_url": src["license_url"],
                    "credit": src["credit"]}
            head = f"{title}\n\nFrom the Internet Archive, {url}. {licence}. {src['credit']}\n\n"
        elif src["reader"] == "gutenberg":
            book = int(unit["key"])
            run["now"] = (f"Reading the book {shown_title(unit['title'], 'a book')} from Project Gutenberg "
                          f"({k} of at most {src['max_items']})")
            self._now(build_id, run)
            status, body = self._fetch(build_id, src, src["text"].format(id=book), accept="text/plain",
                                       max_bytes=cap + 1)
            if status != 200 or not body:
                return self._not_kept(run, src, unit, off_goal=False)
            title = _safe_title(unit["title"], f"Project Gutenberg ebook {book}")
            text = _gutenberg_body(body.decode("utf-8", errors="replace"))
            if not fits_goal(f"{unit['title']}\n{text[:fit]}", need):
                return self._not_kept(run, src, unit, off_goal=True)
            url = src["page"].format(id=book)
            name = fetched.slug(title, prefix=f"pg{book}")
            meta = {"url": url, "revision": None, "license": src["license"], "license_url": src["license_url"],
                    "credit": src["credit"], "cut": len(body) > cap}
            head = f"{title}\n\nFrom Project Gutenberg, {url}. {src['credit']}\n\n"
        else:                                      # a reader with no way to read its items here: nothing is read
            return self._not_kept(run, src, unit, off_goal=False)
        raw = head + text
        cut = len(raw.encode("utf-8")) > cap
        if cut:
            raw = raw.encode("utf-8")[:cap].decode("utf-8", errors="ignore")
            meta["cut"] = True
        screen = getattr(self.host.ports, "screen_knowledge", None)
        try:
            if not callable(screen):
                raise NotBuilt("Drawbridge's text screen", "L4")
            kept, why = screen(raw)
        except Exception:  # noqa: BLE001 - no screen, or one that breaks: nothing is kept (fail closed)
            kept, why = None, "Drawbridge's text screen could not run, so nothing of it was kept"
        if kept is None:
            run["kept_out"][sid] = int(run["kept_out"].get(sid) or 0) + 1
            run.setdefault("kept_why", {}).setdefault(sid, str(why or "it could not be checked")[:200])
            run["lines"] = (run["lines"] + [f"Drawbridge kept {shown_title(title, 'one item')} out: {why}."])[-40:]
            return
        meta.update(source=sid, title=title, topic=unit.get("topic"), fetched_at=settings_mod.now())
        path = fetched.save(self.host.state, sid, name, kept, meta)
        if keep_file is not None:
            fetched.save_file(self.host.state, sid, keep_file[0], keep_file[1])
        index = getattr(self.host.ports, "knowledge_index", None)
        said = ""
        if callable(index):
            try:
                said = index(path)
            except Exception as exc:  # noqa: BLE001 - kept; the pass when the fetch ends reads it
                said = f"it is indexed when this fetch ends ({type(exc).__name__})"
        run["counts"][sid] = k
        got = run.setdefault("got", {})
        got[f"{sid}|{unit.get('topic') or ''}"] = int(got.get(f"{sid}|{unit.get('topic') or ''}") or 0) + 1
        run["bytes"] = int(run.get("bytes") or 0) + path.stat().st_size
        run["items"] = (run["items"] + [{"source": sid, "title": title[:200], "file": path.name,
                                         "size": path.stat().st_size, "indexed": not said}])[-60:]
        if said:
            run["lines"] = (run["lines"] + [f"{shown_title(title, 'One item')} is kept but not searchable yet: "
                                            f"{said}."])[-40:]

    # -- while planning: what could be downloaded (D99) -----------------------------------------------------
    def find(self, build_id: str, topics: list[str], tags: Any = ()) -> dict:
        """The catalogs' answers for these screened topics, kept on the build for the plan card. Only places her
        search Yes names, under Toolsmith's search subject. Each place has its own timeout and the round its own
        time (``budget.catalogs_s_per_plan``); a place that fails is out of this plan and the rest go on. D237: *tags*
        (from ``sources.json`` only, :func:`offer_rules`) are asked first, one ask each, of a row with ``tag_search``."""
        from .ports import KNOWLEDGE_USER_AGENT
        cfg = _cfg()
        places = getattr(self.host.ports, "search_places", None)
        allowed = set(places()) if callable(places) else set()
        ends = time.monotonic() + float(cfg["budget"]["catalogs_s_per_plan"])
        finds: dict[str, list] = {}
        sent: dict[str, list[str]] = {}
        tag_asks: dict[str, list[str]] = {}
        down: dict[str, str] = {}

        def ask(sid: str, row: dict) -> None:
            got: dict[str, dict] = {}
            finds[sid] = []
            todo = list(topics[:max(1, int(row.get("per_plan") or 1))])      # in her topics' order, first first
            keep = len(todo) * int(row.get("n") or 5)
            by_tag = [t for t in tags or [] if isinstance(t, str) and t] if row.get("tag_search") else []
            keep += len(by_tag) * int(row.get("tag_n") or 40)
            todo = [("tag", t) for t in by_tag] + todo                       # D237: the tag asks first
            retries = int(row.get("word_retry") or 0)     # extra one-word asks this place gets in this plan, at most
            spare: dict[str, list[str]] = {}               # D248: a word asked for a phrase -> the phrase's next words
            while todo:
                topic = todo.pop(0)
                left = ends - time.monotonic()
                if left < 1:
                    break                          # the round's time is up: the topics still to go are not asked
                own = float(row.get("timeout_s") or 8)
                wait_s = min(own, left)            # D237: one ask never runs past the round's time
                if isinstance(topic, tuple):
                    url = row["tag_search"].format(tag=urllib.parse.quote(topic[1], safe=""), n=int(row.get("tag_n") or 40))
                else:
                    url = row["search"].format(q=urllib.parse.quote(topic, safe=""), n=int(row.get("n") or 5))
                try:
                    status, _h, body = self.host.ports.http_send(
                        "GET", url, subject="toolsmith:search", headers={"Accept": "*/*", "User-Agent": KNOWLEDGE_USER_AGENT},
                        max_bytes=int(row.get("max_bytes") or 500_000), timeout=wait_s, phase="build")
                except (Refused, OSError, ValueError) as exc:
                    if not (wait_s < own and isinstance(exc, TimeoutError)):
                        down[sid] = type(exc).__name__     # cut short by the round's time is not a place down
                    break
                if isinstance(topic, tuple):
                    tag_asks.setdefault(sid, []).append(topic[1])
                else:
                    sent.setdefault(sid, []).append(topic)
                if int(status) != 200:
                    down[sid] = str(status)
                    break
                items = CATALOGS[row["reader"]](bytes(body), row)
                for item in items:
                    got.setdefault(str(item["id"]), item)
                finds[sid] = list(got.values())[:max(40, keep)]    # D237: room for every topic's answers
                words = [] if isinstance(topic, tuple) else [w for w in topic.lower().split() if len(w) >= 3 and w not in _COMMON]
                if not items and retries > 0 and not isinstance(topic, tuple):
                    # A catalog reads a modern phrase as all-or-nothing: again with the topic's own longest word, then
                    # (D248) its next one, each only when the one before found nothing, within the place's budget.
                    nxt = spare.pop(topic, None)
                    if nxt is None and len(words) > 1:
                        nxt = sorted(dict.fromkeys(words), key=len, reverse=True)
                    if nxt:
                        retries -= 1
                        todo.insert(0, nxt[0])
                        spare[nxt[0]] = nxt[1:]

        rows = {sid: row for sid, row in (cfg.get("catalogs") or {}).items()
                if row.get("host") in allowed and row.get("reader") in CATALOGS and tag_host_ok(sid, row)}
        if rows:
            pool = ThreadPoolExecutor(max_workers=len(rows), thread_name_prefix="catalog")
            jobs = {pool.submit(ask, sid, row): sid for sid, row in rows.items()}
            _done, late = wait_all(jobs, timeout=float(cfg["budget"]["catalogs_s_per_plan"]) + 10)
            pool.shutdown(wait=False, cancel_futures=True)
            for f in late:
                down.setdefault(jobs[f], "time")
            finds = {sid: list(v) for sid, v in finds.items()}

        def fn(b: dict) -> None:
            if not b.get("planning"):
                return
            had = b.get("knowledge_finds") if isinstance(b.get("knowledge_finds"), dict) else {}
            for sid, items in finds.items():           # D249: each search of Toolsmith's ask loop adds to what is found
                ids = {str(i.get("id")) for i in had.get(sid) or [] if isinstance(i, dict)}
                had[sid] = list(had.get(sid) or []) + [i for i in items if str(i.get("id")) not in ids]
            b["knowledge_finds"] = had
            place = b.setdefault("searches_by_place", {})
            for sid, words in sent.items():
                place[sid] = list(dict.fromkeys(list(place.get(sid) or []) + words))[:40]
            if tag_asks:
                b["tag_asks"] = {sid: list(v) for sid, v in tag_asks.items()}   # D237: the catalog tags asked
            if down:
                b["knowledge_down"] = {sid: _cfg()["catalogs"][sid]["short"] for sid in down}
        self.host.store.change(build_id, fn)
        return {"ok": True, "found": {sid: len(v) for sid, v in finds.items()}, "items": finds}

    # -- one big download, one step at a time (D99, ``knowledge_downloads``) -----------------------------------
    def _send_for(self, build_id: str, src: dict):
        def send(url: str, headers: dict, max_bytes: int, timeout: float) -> tuple[int, bytes]:
            return self._fetch(build_id, src, url, accept=headers.get("Accept", "*/*"), max_bytes=max_bytes,
                               headers={k: v for k, v in headers.items() if k != "Accept"}, timeout=timeout)
        return send

    def _download(self, build_id: str, b: dict, run: dict, kp: dict, unit: dict) -> None:
        offer = next((o for o in kp.get("offers") or [] if o.get("value") == unit.get("value")), None)
        row = (_cfg().get("catalogs") or {}).get(str(unit.get("source")))
        if offer is None or not isinstance(row, dict):
            return                                 # not on her plan: nothing is read
        state = run.setdefault("downloads", {}).setdefault(offer["value"], {"title": offer["title"], "line": ""})
        try:
            if row["reader"] == "kiwix":
                more = self._kiwix(build_id, b, run, kp, offer, row, unit, state)
            else:
                more = self._file(build_id, run, kp, offer, row, unit, state)
        except Exception as exc:  # noqa: BLE001 - one download's problem ends that download, never the fetch
            # Only our own failures have words for her; any other error's text (an address, a path) stays out.
            ours = isinstance(exc, (downloads.DownloadFailed, SourceDown, fetched.StoreAway))
            why = str(exc).strip().rstrip(".") if ours else f"the Core hit {type(exc).__name__}"
            if isinstance(exc, OSError) and not ours:      # the drive went away or filled up during this step
                why = fetched.away_line(self.host.state, 1).rstrip(".") or why
            state.update(failed=True, line=f"{offer['title']} was not downloaded: {why or type(exc).__name__}")
            run.setdefault("retry", []).append(unit)
            run["lines"] = (run["lines"] + [state["line"]])[-40:]
            books.track(self.host.state, downloads.package_id(offer["source"], offer["id"]), "failed",
                        line=f"Not downloaded: {why or type(exc).__name__}.")     # D250: said on its Knowledge row
            if isinstance(exc, downloads.DownloadFailed):
                # A bad file. A drive or a network that went away keeps what it has (a big download is not lost).
                downloads.remove_part(fetched.root(self.host.state) / downloads.package_id(offer["source"], offer["id"])
                                      / f".{fetched.slug(offer['id'])}.part")
            return
        if more:
            run["queue"].insert(0, unit)           # the same download's next step, before anything else

    def _folder(self, offer: dict) -> tuple[Path, Path]:
        pid = downloads.package_id(offer["source"], offer["id"])
        folder = fetched.package_folder(self.host.state, pid)
        return folder, folder / f".{fetched.slug(offer['id'])}.part"

    def _kiwix(self, build_id: str, b: dict, run: dict, kp: dict, offer: dict, row: dict, unit: dict, state: dict) -> bool:
        folder, part = self._folder(offer)
        pid = folder.name
        src = {"short": row["short"]}
        stage = unit.get("stage")
        if stage == "start":
            run["now"] = f"Checking the download {offer['title']}"
            status, body = self._fetch(build_id, src, offer["meta"], accept="*/*", max_bytes=2_000_000)
            meta = readers.meta4_of(body) if status == 200 else None
            if meta is None:
                raise downloads.DownloadFailed("its size and hash could not be read")
            if offer["bytes"] and meta["size"] > offer["bytes"] * 1.5:
                raise downloads.DownloadFailed("it has grown a lot since the plan was made")
            urls = [u for h in row["download_hosts"] for u in meta["urls"] if readers.https_on(u, {h})]
            if not urls:
                raise downloads.DownloadFailed("no mirror your plan names lists it")
            fetched.folder_for(self.host.state, pid, need=meta["size"])    # room first, on the drive she chose
            books.track(self.host.state, pid, "downloading", 0, meta["size"])   # D250: said before the first byte
            unit.update(stage="bytes", url=urls[0], spare=urls[1:], mirrors=urls, sha=meta["sha256"], size=meta["size"], file=meta["file"])
            return True
        if stage == "bytes":
            size = int(unit["size"])
            run["now"] = f"Downloading {offer['title']}"
            try:
                at = downloads.fetch_range(self._send_for(build_id, src), unit["url"], part, size)
            except (SourceDown, OSError):
                if not unit.get("spare"):
                    raise
                unit["url"] = unit["spare"].pop(0)   # the next mirror on her card; what is here so far stays
                return True
            state["line"] = f"downloading ({downloads.size_said(at)} of {downloads.size_said(size)})"
            run["now"] = f"Downloading {offer['title']} ({downloads.size_said(at)} of {downloads.size_said(size)})"
            books.track(self.host.state, pid, "downloading", at, size)     # D250: the Knowledge page's figure
            if at < size:
                return True
            if at != size or downloads.sha256_of(part) != unit["sha"]:
                raise downloads.DownloadFailed("the file did not match its hash, so it was not kept")
            target = folder / str(unit["file"])
            os.replace(part, target)
            downloads.write_manifest(folder, pid, offer, unit["url"], unit["sha"], size)
            self._register(pid, offer, unit["url"])
        # D250: every article and PDF in it is learned now, in the background, with no click (``zone1.books``). An older
        # BuildBot's "scan" or "read" step lands here too: its file is whole.
        books.learn_download(self.host.state, pid, str(unit["file"]), _safe_title(offer.get("title"), pid)[:80],
                             credit=f"{row['credit']} License: {offer['license']}.", license=str(offer["license"]),
                             url=unit["url"], registry=getattr(self.host, "registry", None),
                             screen=getattr(self.host.ports, "screen_knowledge", None))
        state.update(done=True, line="downloaded; it is being indexed now, and the Knowledge page shows how far "
                                     "and the time left. The whole file is kept in your knowledge folder")
        return False

    def _file(self, build_id: str, run: dict, kp: dict, offer: dict, row: dict, unit: dict, state: dict) -> bool:
        folder, _part = self._folder(offer)
        pid = folder.name
        url = readers.https_on(offer.get("file"), set(offer.get("hosts") or []))
        if not url:
            raise downloads.DownloadFailed("its address is not the one on your plan")
        run["now"] = f"Downloading {offer['title']}"
        most = int(row.get("download_max_mb") or 50) * 1_000_000
        fetched.folder_for(self.host.state, pid, need=most)
        status, body = self._fetch(build_id, {"short": row["short"]}, url, accept="*/*", max_bytes=most + 1,
                                   timeout=downloads.STEP_TIMEOUT_S)
        if status != 200 or not body:
            raise downloads.DownloadFailed(f"it answered {status}")
        sha = hashlib.sha256(body).hexdigest()
        target = None
        try:
            if offer.get("format") == "pdf":
                if not bytes(body).startswith(b"%PDF-"):
                    raise downloads.DownloadFailed("it is not the PDF its record says")
                target = folder / f"{fetched.slug(offer['id'])}.pdf"
                target.write_bytes(body)
                text = downloads.pdf_text(target)
            else:
                text = bytes(body).decode("utf-8", errors="replace")
                if "\x00" in text[:4000]:
                    raise downloads.DownloadFailed("it is not text PuffPAI can read")
            if not text.strip():
                raise downloads.DownloadFailed("it has no text PuffPAI can read")
            self._keep_text(run, pid, offer, row, offer["title"], text[:downloads.TEXT_MAX], url, state)
        finally:
            if target is not None and not state.get("kept"):
                target.unlink(missing_ok=True)     # a held or unread text leaves nothing behind
        if state.get("kept"):                      # only a text Drawbridge passed gets a manifest and a Registry row
            downloads.write_manifest(folder, pid, offer, url, sha, len(body))
            self._register(pid, offer, url)
        cut = len(body) > most or len(text) > downloads.TEXT_MAX
        state.update(done=bool(state.get("kept")), failed=not state.get("kept"),
                     line=("downloaded and kept as text" + (", cut at its size cap" if cut else "")) if state.get("kept")
                     else f"{offer['title']} was not kept: Drawbridge held its text")
        return False

    def _keep_text(self, run: dict, pid: str, offer: dict, row: dict, title: str, text: str, url: str, state: dict) -> int:
        """One text through Drawbridge's rules, kept in the package's folder for the Library. Bytes kept."""
        safe = _safe_title(title, offer["title"])
        credit = f"{row['credit']} License: {offer['license']}."
        raw = f"{safe}\n\nFrom {offer['title']} ({row['short']}), {url}. {credit}\n\n{text}"
        screen = getattr(self.host.ports, "screen_knowledge", None)
        try:
            if not callable(screen):
                raise NotBuilt("Drawbridge's text screen", "L4")
            kept, _why = screen(raw)
        except Exception:  # noqa: BLE001 - no screen, or one that breaks: nothing is kept (fail closed)
            kept = None
        if kept is None:
            return 0
        n = int(state.get("kept") or 0) + 1
        name = f"{fetched.slug(safe)[:80]}-{n}"
        meta = {"url": url, "revision": None, "license": offer["license"], "license_url": row.get("license_url"),
                "credit": credit, "source": pid, "title": safe, "topic": None, "fetched_at": settings_mod.now()}
        path = fetched.save(self.host.state, pid, name, kept, meta)
        size = path.stat().st_size
        index = getattr(self.host.ports, "knowledge_index", None)
        said = ""
        if callable(index):
            try:
                said = index(path)
            except Exception as exc:  # noqa: BLE001 - kept; the pass when the fetch ends reads it
                said = f"it is indexed when this fetch ends ({type(exc).__name__})"
        state.update(kept=n, kept_bytes=int(state.get("kept_bytes") or 0) + size)
        run["bytes"] = int(run.get("bytes") or 0) + size
        run["items"] = (run["items"] + [{"source": pid, "title": safe[:200], "file": path.name, "size": size,
                                         "indexed": not said}])[-60:]   # D227: never said searchable when it is not
        return size

    def _register(self, pid: str, offer: dict, url: str) -> None:
        """Its Registry row, so the brain sees it among what is installed. A row that can't be added loses nothing:
        the text is in the Library either way."""
        registry = getattr(self.host, "registry", None)
        if registry is None:
            return
        try:
            if registry.get(pid) is None:
                registry.add({"id": pid, "kind": "knowledge", "name": offer["title"][:80], "origin": f"adopted:{url}",
                              "status": "stopped"})
        except Exception:  # noqa: BLE001
            logger.exception("knowledge package %s not listed", pid)

    def _now(self, build_id: str, run: dict) -> None:
        def fn(b: dict) -> None:
            if isinstance(b.get("knowledge_run"), dict):
                b["knowledge_run"]["now"] = run["now"]
        try:
            self.host.store.change(build_id, fn)
        except Exception:  # noqa: BLE001 - a progress line never stops the fetch
            pass


def _wiki_titles(body: bytes) -> list[tuple[str, str]]:
    try:
        got = json.loads(body.decode("utf-8", errors="replace"))
        rows = (got.get("query") or {}).get("search") or []
    except (ValueError, AttributeError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        t = r.get("title") if isinstance(r, dict) else None
        if isinstance(t, str) and 0 < len(t) <= 250:
            out.append((t, t))
    return out


def _wiki_page(body: bytes, base: str = "https://en.wikipedia.org/wiki/") -> tuple[str, str, str, int, int, str] | None:
    """``(title, text, url, revision, page id, short description)`` of one article, or None (missing, a page of
    meanings, no text). The short description ("2012 studio album by ...") is read only by the goal check."""
    try:
        got = json.loads(body.decode("utf-8", errors="replace"))
        pages = (got.get("query") or {}).get("pages") or []
        page = pages[0] if isinstance(pages, list) and pages else None
    except (ValueError, AttributeError, KeyError):
        return None
    if not isinstance(page, dict) or page.get("missing") or page.get("invalid"):
        return None
    props = page.get("pageprops") if isinstance(page.get("pageprops"), dict) else {}
    if "disambiguation" in props:
        return None
    about = props.get("wikibase-shortdesc")
    about = " ".join(about.split())[:200] if isinstance(about, str) else ""
    title, text = page.get("title"), page.get("extract")
    if not isinstance(title, str) or not isinstance(text, str) or len(text.strip()) < 200:
        return None
    pageid = page.get("pageid")
    revs = page.get("revisions") or []
    revision = revs[0].get("revid") if revs and isinstance(revs[0], dict) else None
    url = page.get("canonicalurl") or page.get("fullurl") or ""
    if not (isinstance(url, str) and url.startswith(base) and url.isascii()):
        url = base + urllib.parse.quote(title.replace(" ", "_"))
    return (title[:200], text, url, revision if isinstance(revision, int) else 0,
            pageid if isinstance(pageid, int) and pageid > 0 else 0, about)


_ENTRY = re.compile(r"<entry\b.*?</entry>", re.S | re.I)
_BOOK = re.compile(r"/ebooks/(\d{1,7})(?:\.opds)?[\"'</]", re.I)
_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.S | re.I)


def _opds_books(body: bytes) -> list[tuple[int, str]]:
    """``(ebook number, title)`` per book in a Gutenberg OPDS search answer (read with patterns, no XML
    parser, so no entity tricks)."""
    text = body.decode("utf-8", errors="replace")
    out = []
    for m in _ENTRY.finditer(text):
        entry = m.group(0)
        num = _BOOK.search(entry)
        title = _TITLE.search(entry)
        if not num or not title:
            continue
        t = html.unescape(re.sub(r"<[^>]+>", " ", title.group(1)))
        t = " ".join(t.split())[:200]
        if t:
            out.append((int(num.group(1)), t))
    return out


#: One reader per kind of fetched source (a row's ``reader``): how it is asked and what its answer finds.
READERS: dict[str, dict] = {
    "wiki": {"accept": "application/json", "found": lambda body, src: _wiki_titles(body)},
    "gutenberg": {"accept": "application/atom+xml", "found": lambda body, src: _opds_books(body)},
    "ifixit": {"accept": "application/json", "found": lambda body, src: readers.ifixit_found(body)},
    "commons": {"accept": "application/json", "found": lambda body, src: readers.commons_found(body, src["file_hosts"])},
    "nasa": {"accept": "application/json", "found": lambda body, src: readers.nasa_found(body, src["file_hosts"])},
    "swpc": {"accept": "text/html", "found": lambda body, src: readers.swpc_list(body)},
    "archive": {"accept": "application/json", "found": lambda body, src: readers.archive_found(body)},
}
#: What each catalog's answer offers (a row's ``reader``).
CATALOGS = {"kiwix": lambda body, row: readers.kiwix_found(body, row["meta_host"]), "datagov": readers.datagov_found,
            "huggingface": readers.hf_found}

_START = re.compile(r"^\s*\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$", re.I | re.M)
_END = re.compile(r"^\s*\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*$", re.I | re.M)


# -- a job proved by the library (lane I19e, D71) --------------------------------------------------------------

#: Words that say what kind of want a job is (a guide, a book, step by step), never what it is about.
KIND_WORDS = frozenset("""
guide guides guidance manual manuals howto howtos tos tutorial tutorials step steps instruction instructions book
books article articles tip tips diagram diagrams picture pictures info information reference references
detailed specific practice practices first question questions answer answers explain explains provide provides
give gives show shows help helps tool tools add bot
""".split())
#: The job states a library proof may end: no app works for the job.
PROVABLE = ("nothing_found", "not_yet")
PROVE_WORDS = 6                                 # at most this many of the job's words are searched
PROVE_QUERIES = 60                              # at most this many searches per job
PROVE_PAIRS = 12                                # at most this many side by side word pairs are sure of a search
#: A job is working from the library only with at least this many passages, from at least this many fetched items
#: (one passage, or one page alone, is too thin: a glossary page would pass).
MIN_PASSAGES = 3
MIN_ITEMS = 2
PROVE_HITS = 200                                # hits read per search (other builds' files are left out after)


def _singular(word: str) -> str:
    """The index has no stemming, so a plural is searched as its singular ("recipes" finds "recipe")."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "is", "us")):
        return word[:-1]
    return word


def _prove_tokens(text: Any) -> list[str]:
    """One text's searchable words, in order: 3 letters or more, not a small word, not a kind-of-want word."""
    return [w for w in re.findall(r"[a-z]+", _fold(re.sub(r"https?://\S+", " ", str(text or ""))))   # no web address
            if len(w) >= 3 and w not in _COMMON and w not in KIND_WORDS and _singular(w) not in KIND_WORDS]


def prove_words(*texts: Any) -> list[str]:
    """The words a job is searched with, in order: each of :func:`_prove_tokens` once (a plural and its singular
    count once), at most :data:`PROVE_WORDS`."""
    out: list[str] = []
    for text in texts:
        for w in _prove_tokens(text):
            if _singular(w) not in {_singular(x) for x in out}:
                out.append(w)
    return out[:PROVE_WORDS]


def prove_pairs(*texts: Any) -> list[list[str]]:
    """The word pairs that stand side by side in each text, most telling text first, each once, at most
    :data:`PROVE_PAIRS`. These are the job's real phrases, so each one is sure of a search."""
    out: list[list[str]] = []
    seen: set[frozenset[str]] = set()
    for text in texts:
        tokens = _prove_tokens(text)
        for a, b in zip(tokens, tokens[1:]):
            key = frozenset((_singular(a), _singular(b)))
            if len(key) == 2 and key not in seen:
                seen.add(key)
                out.append([a, b])
    return out[:PROVE_PAIRS]


def prove_queries(words: list[str], pairs: list[list[str]] | None = None) -> list[str]:
    """The searches, most words first: every word, then fewer, down to two (one when there is only one), at
    most :data:`PROVE_QUERIES`. The index finds a passage only when it has every word of a search, and it has
    no stemming, so a search with a plural is also asked with its singulars ("recipes" finds "recipe"). The cap
    is spent fairly, so no size is starved: every word together first, then *pairs* and the side by side pairs
    of *words*, then each size takes a turn."""
    from itertools import combinations
    chosen: dict[str, int] = {}                    # a search -> how many words it has

    def ask(combo: Any) -> None:
        for q in dict.fromkeys((" ".join(combo), " ".join(_singular(w) for w in combo))):
            if len(chosen) < PROVE_QUERIES:
                chosen.setdefault(q, len(combo))

    sizes = [list(combinations(words, n)) for n in range(len(words), min(2, len(words)) - 1, -1)] if words else []
    if sizes:
        ask(sizes[0][0])
    for pair in list(pairs or []) + [list(p) for p in zip(words, words[1:])]:
        ask(pair)
    for turn in range(max((len(s) for s in sizes), default=0)):
        for combos in sizes:
            if turn < len(combos):
                ask(combos[turn])
    return sorted(chosen, key=lambda q: -chosen[q])


def provable(job: dict) -> bool:
    """A job a library proof may end: no app works for it, she pasted no app for it and ticked none."""
    plan = job.get("plan") or {}
    return ((job.get("run") or {}).get("state") in PROVABLE and not job.get("pasted")
            and plan.get("reuse_by") not in ("tick", "store"))


def library_proof(b: dict, job: dict, search: Any, root: Any) -> dict | None:
    """Search ONLY this build's fetched items (``knowledge_run.items``, under *root*, the knowledge folder) with
    the job's own words (its sample ask, what it does, its name; the goal's words only when the job has none).
    *search* is the brain's own ``search_knowledge`` search (``Library.search``). ``{count, items, sources,
    titles, query}``: the first search that is :func:`enough`, else the one with the most passages; None when no
    passage came back."""
    from pathlib import Path
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
    if run.get("state") != "done":
        return None
    mine = {(str(i.get("source")), str(i.get("file"))): i for i in run.get("items") or []
            if isinstance(i, dict) and i.get("file")}
    if not mine:
        return None
    root = Path(root).resolve()
    name = " ".join(str(job.get("name") or "").split())
    ask = " ".join(str(job.get("sample_ask") or "").split())
    if ask == f"What does {name} show right now?":
        ask = ""                                   # the made-up ask fits apps, not a want for knowledge
    words = prove_words(ask, job.get("does"), name) or prove_words(b.get("goal"))
    best: dict | None = None
    for query in prove_queries(words, prove_pairs(name, ask, job.get("does"))):
        hits = []
        for h in search(query, PROVE_HITS) or []:
            p = Path(str(h.get("path") or ""))
            if p.parent.parent.resolve() == root and (p.parent.name, p.name) in mine:
                hits.append(mine[(p.parent.name, p.name)])
        if not hits:
            continue
        items = list({id(i): i for i in hits}.values())
        sources: dict[str, int] = {}
        for i in items:
            sources[str(i["source"])] = sources.get(str(i["source"]), 0) + 1
        titles = [t for t in (_safe_title(i.get("title"), "") for i in items) if t]
        got = {"count": len(hits), "items": len(items), "sources": sources, "titles": titles[:10], "query": query}
        if enough(got):
            return got                              # the search with the most of the job's words that is enough
        if best is None or (got["count"], got["items"]) > (best["count"], best["items"]):
            best = got
    return best


def enough(got: dict | None) -> bool:
    """Enough to call a job working: at least :data:`MIN_PASSAGES` passages from :data:`MIN_ITEMS` items."""
    return bool(got) and int(got["count"]) >= MIN_PASSAGES and int(got["items"]) >= MIN_ITEMS


def thin_line(got: dict) -> str:
    """Her line when the library has a little on a job, but not enough to call it done."""
    n = int(got["count"])
    titles = ", ".join(f"\"{t}\"" for t in got.get("titles", [])[:3])
    return (f"Your library has {_plural(n, 'passage', 'passages')} on this so far" + (f": {titles}" if titles else "")
            + ". Not enough to call this job done.")


def proof_line(job: dict, got: dict) -> str:
    """Her line for a job the library proves: how many passages, from which sources, a few titles. It never says
    the library does the job (D123): a match can be weak."""
    kinds = {"wikipedia": ("Wikipedia article", "Wikipedia articles"),
             "gutenberg": ("public domain book", "public domain books")}
    for sid, row in _cfg()["fetch"].items():
        kinds.setdefault(sid, (f"{row['short']} {_one_kind(sid)}", f"{row['short']} {row['kind']}"))
    parts = [_plural(n, *kinds.get(sid, ("item", "items"))) for sid, n in got["sources"].items()]
    n = int(got["count"])
    line = (f"No app does this yet, but your library has some reading on this: {_plural(n, 'passage', 'passages')} from "
            f"{' and '.join(parts)}")
    if got.get("titles"):
        line += ", such as " + ", ".join(f"\"{t}\"" for t in got["titles"][:3])
    name = " ".join(str(job.get("name") or "").split())
    ask = " ".join(str(job.get("sample_ask") or "").split())
    if ask and ask != f"What does {name} show right now?":
        return line + f". Ask the chat, for example: \"{ask[:200]}\"."
    return line + ". Ask the chat about it."


def _gutenberg_body(text: str) -> str:
    """The book itself, without Project Gutenberg's long header and license footer (its address and license
    stay in ``meta.json`` and at the top of the file)."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    start, end = _START.search(text), _END.search(text)
    if start and end and end.start() > start.end():
        return text[start.end():end.start()].strip() + "\n"
    if start:
        return text[start.end():].strip() + "\n"
    return text.strip() + "\n"


__all__ = ["BEST_DOWNLOADS", "READERS", "UNTICKED_OVER", "best_offers", "look_rows", "sent_line", "ticked_of",
           "Fetcher", "end_unfinished", "finish", "start_run", "MAX_TOPICS", "NO_TOPICS_LINE", "SourceDown", "card_lines", "clean_topics", "per_topic",
           "MIN_ITEMS", "MIN_PASSAGES", "enough", "library_proof", "proof_line", "thin_line", "provable", "prove_pairs", "prove_queries", "prove_words",
           "plan_of", "progress", "rows", "summary"]
