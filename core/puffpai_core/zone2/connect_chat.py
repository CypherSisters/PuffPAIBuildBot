"""D229 (chat side, round two): is this about something she already has? Decided in code, from her words, with the
connect flow's own name matcher (``connect.integrate.names_match``), never by the model.

The owner's test 13: "connect my ComfyUI" failed, and the model then started a find-and-try build. The verifier then
showed the first fix knew only seven words: "hook up my ComfyUI", "set up my ComfyUI", "conect my ComfyUI" and the like
still offered the old build tool, and a later "ok try another way" could start a build for the same thing. So:

- :func:`about_connecting` reads her words (or a job's): the connect words in any form, the phrases that say "use what I
  have" ("hook up", "wire up", "tie in", and "link", "set up", "add", "use", "sync", "pair", "attach", "talk to", "work
  with" followed by "my"), words that say it is already hers ("my local image program", "already running"), one-letter
  misspellings of connect and integrate, and the thing-name route: her words name a
  thing the connect flow would find by itself (a package's ``reach.what``, an app's or tool's product words as
  ``integrate._in_store`` reads them, a program she added, a flow under way), together with "my", "the" or one of those
  verbs. Whether she asks for reading is never guessed here: D233 (reading in a connect turn) reads it with the build's
  own form (``toolsmith_host.knowledge``). A message whose every clause is a reading ask in that form ("add books about
  ComfyUI") is not about connecting, whatever it names.
- :class:`Memory` keeps, per conversation, each thing ``connect_thing`` was called for and the line the flow last said,
  so a later build job that names it is refused (:func:`named_in`, with the obvious variants: "comfy", "comfy-mcp"); and
  the flows she set aside in chat ("cancel connecting ComfyUI"), which chat then does not take on. It is one small JSON
  file in the bot's folder, ``connect-chat.json``: names and the flow's own lines, never a key or a value.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from .. import jsonfile

FILE = "connect-chat.json"
#: At most this many remembered things per conversation, and conversations (the oldest go first).
KEEP_THINGS = 40
KEEP_CHATS = 50
_LOCK = threading.Lock()
_WORD = re.compile(r"[a-z0-9]+")

#: Words that on their own say "connect what I have", in any form.
STRONG = re.compile(
    r"\b(?:re)?connect(?:s|ed|ing|ion|ions|or|ors)?\b|\bintegrat(?:e|es|ed|ing|ion|ions)\b|\bplug(?:s|ged|ging)?\b"
    r"|\bhook(?:s|ed|ing)?\b|\bwir(?:e|es|ed|ing)\s+(?:\w+\s+)?up\b|\bti(?:e|es|ed)\s+(?:\w+\s+)?in(?:to)?\b"
    r"|\btying\s+(?:\w+\s+)?in(?:to)?\b")
#: Words that say it when "my" follows: "link my", "set up my", "use my", "add my".
WEAK = re.compile(
    r"\b(?:link(?:s|ed|ing)?(?:\s+up)?|set(?:s|ting)?[\s-]*up|setup|attach(?:es|ed|ing)?(?:\s+to)?"
    r"|pair(?:s|ed|ing)?(?:\s+with)?|sync(?:s|ed|ing)?(?:\s+with)?|talk(?:s|ing)?\s+to|work(?:s|ing)?\s+with"
    r"|use|using|add|adding)\s+my\b")
#: Words that say the thing is already hers: "my local image program", "already running".
OWN = re.compile(r"\bmy\s+(?:[a-z0-9]+\s+){0,3}(?:programs?|software|application|server|install)\b"
                 r"|\balready\s+(?:have|has|got|running|installed|use|using|on)\b")
#: Verbs that, with a thing she has named, make it about that thing.
VERB = re.compile(
    r"\b(?:link|links|linked|linking|set\s*up|sets\s+up|setup|attach\w*|pair\w*|sync\w*|talk\s+to|work\s+with|use|using"
    r"|add|adding|install\w*|get|run|running|wire|hook\w*|plug\w*|tie|connect\w*|integrat\w*)\b")
#: Her words to stop a connection in chat ("cancel connecting ComfyUI", "never mind the ComfyUI connection").
CANCEL = re.compile(r"\b(?:cancel\w*|stop|stopping|never\s*mind|forget|drop|abort|quit|end|don'?t)\b")
#: Words one letter away from these are read as them (conect, connct, conncet, intergrate).
_SPELLED = ("connect", "connected", "connecting", "connection", "integrate", "integrated", "integrating", "integration")
#: What a name may end in that people leave off ("ComfyUI" is also "comfy").
_TAILS = ("ui", "app", "ai", "desktop", "studio", "mcp", "server", "api", "web")


def _low(text: Any) -> str:
    return " ".join(str(text or "").lower().replace("-", " ").replace("_", " ").split())


def _one_edit(a: str, b: str) -> bool:
    """At most one letter added, dropped, changed, or two side by side swapped."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = [i for i in range(la) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    if la > lb:
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def misspelled(text: Any) -> bool:
    return any(len(w) >= 5 and any(_one_edit(w, t) for t in _SPELLED) for w in _WORD.findall(_low(text)))


def _match(text: str, name: str) -> bool:
    from ..connect.integrate import names_match       # the connect flow's own matcher: one rule
    return names_match(text, name)


def thing_named(text: Any, things: Iterable[str]) -> Optional[str]:
    """The first of *things* her words name, by the connect flow's own matcher, or None."""
    low = _low(text)
    return next((n for n in things if n and _match(low, n)), None)


def reads_like_reading(text: Any) -> bool:
    """D233: her words start (after please, can you, could you, I want to, I'd like to) with "read about", "read up
    on", "learn about" or "teach me about" (``knowledge.starts_reading``). Such words are never a connect turn."""
    from ..zone3.toolsmith_host.knowledge import starts_reading
    return starts_reading(text)


def about_connecting(text: Any, things: Iterable[str] = (), products: Iterable[str] = (), *,
                     reading_wins: bool = True) -> bool:
    """Is *text* (her words, or a build job's) about connecting something she already has? See the module's words.
    *things*: names of things she has (a package's ``reach.what``, her programs, flows). *products*: an app's product
    words ("word", "excel"): plain words, so they count only right after "my" ("my Excel"). *reading_wins* False (a
    build job's words): words that start like reading (:func:`reads_like_reading`) are judged by the connect words."""
    low = _low(text)
    if not low:
        return False
    from ..zone3.toolsmith_host.knowledge import only_reading
    if only_reading(text):                      # D233: every clause asks for reading, in the build's own form
        return False
    if reading_wins and reads_like_reading(text):
        return False                            # D233: "read about ...", "learn about ..."

    named = thing_named(low, things) or next(
        (p for p in products if p and re.search(r"\bmy\s+" + re.escape(_low(p)) + r"\b", low)), None)
    if STRONG.search(low) or WEAK.search(low) or OWN.search(low) or misspelled(low):
        return True
    return bool(named) and bool(re.search(r"\b(?:my|the)\b", low) or VERB.search(low))


def cancels(text: Any) -> bool:
    """"cancel connecting ComfyUI", "stop connecting it", "never mind the ComfyUI connection": a stop word and a
    connect word, and no word about a build (that is stop_build's)."""
    low = _low(text)
    return bool(CANCEL.search(low)) and bool(re.search(r"\b(?:re)?connect\w*|\bintegrat\w*", low) or misspelled(low)) \
        and not re.search(r"\bbuilds?\b", low)


def _flat(name: Any) -> str:
    return "".join(_WORD.findall(_low(name)))


def variants(name: Any) -> set:
    """A name put together, and without a tail people leave off ("comfyui" and "comfy")."""
    flat = _flat(name)
    out = {flat} if flat else set()
    for tail in _TAILS:
        if flat.endswith(tail) and len(flat) - len(tail) >= 4:
            out.add(flat[:-len(tail)])
    return out


def named_in(job: Any, names: Iterable[str]) -> Optional[str]:
    """The first of *names* that *job* names: by the connect flow's matcher, or a run of its words that is a variant,
    or a word that starts with a variant of five letters or more ("comfy-mcp", "comfyanonymous")."""
    low = _low(job)
    words = _WORD.findall(low)
    runs = {"".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, min(len(words), i + 4) + 1)}
    for n in names:
        if not n:
            continue
        if _match(low, n):
            return n
        for v in variants(n):
            if v in runs or (len(v) >= 5 and any(w.startswith(v) for w in words)):
                return n
    return None


class Memory:
    """What chat remembers of connecting, in ``<state>/connect-chat.json``: per conversation, each thing ``connect_thing``
    was called for and the flow's last line; and the flows she set aside in chat. A file that can't be read is empty."""

    def __init__(self, state: Path | str) -> None:
        self.path = Path(state) / FILE

    def _read(self) -> dict:
        got = jsonfile.read(self.path, {})
        got = got if isinstance(got, dict) else {}
        said = got.get("said") if isinstance(got.get("said"), dict) else {}
        aside = got.get("aside") if isinstance(got.get("aside"), dict) else {}
        return {"said": said, "aside": aside}

    def _write(self, data: dict) -> None:
        try:
            jsonfile.write(self.path, data)
        except OSError:
            pass                                       # a memory that can't be written: the turn's own guards still hold

    def said(self, conversation: str, name: str, line: str = "") -> None:
        """Remember that chat tried to connect *name* in *conversation*, with what the flow said (its newest line)."""
        name = " ".join(str(name or "").split())[:60]
        if not _flat(name):
            return
        with _LOCK:
            data = self._read()
            chat = data["said"].setdefault(str(conversation or ""), {})
            old = chat.get(_flat(name)) if isinstance(chat.get(_flat(name)), dict) else {}
            chat[_flat(name)] = {"name": name, "line": " ".join(str(line or old.get("line") or "").split())[:400],
                                 "at": int(time.time())}
            for key in sorted(chat, key=lambda k: chat[k].get("at", 0) if isinstance(chat[k], dict) else 0)[:-KEEP_THINGS]:
                chat.pop(key, None)
            for key in sorted(data["said"], key=lambda k: max([v.get("at", 0) for v in data["said"][k].values()
                                                              if isinstance(v, dict)] or [0]))[:-KEEP_CHATS]:
                data["said"].pop(key, None)
            self._write(data)

    def things(self, conversation: Optional[str] = None) -> dict:
        """``{name: last line}`` for one conversation, or for all of them (None)."""
        said = self._read()["said"]
        chats = [said.get(str(conversation or ""))] if conversation is not None else list(said.values())
        out: dict = {}
        for chat in chats:
            for v in (chat or {}).values() if isinstance(chat, dict) else []:
                if isinstance(v, dict) and v.get("name"):
                    out[str(v["name"])] = str(v.get("line") or "")
        return out

    def set_aside(self, flow_id: str, name: str) -> None:
        with _LOCK:
            data = self._read()
            data["aside"][str(flow_id)] = {"name": str(name or "")[:60], "at": int(time.time())}
            self._write(data)

    def take_back(self, flow_id: str) -> None:
        with _LOCK:
            data = self._read()
            if data["aside"].pop(str(flow_id), None) is not None:
                self._write(data)

    def aside(self) -> set:
        return set(self._read()["aside"])


__all__ = ["CANCEL", "FILE", "Memory", "OWN", "STRONG", "VERB", "WEAK", "about_connecting", "cancels",
           "misspelled", "named_in", "reads_like_reading", "thing_named", "variants"]
