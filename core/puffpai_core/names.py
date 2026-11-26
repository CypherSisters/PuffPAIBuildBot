"""The name of a thing on this computer, as her cards show it (D223): ONE rule and ONE way to show it.

``name_problem(name)`` is the only check of such a name. A package's ``needs.local_services`` names and ``reach.what``
(``packages.manifest``), the look card (``connect.look.screen_name``), the connect flow and the chat tool that starts it
(``connect.integrate``, ``zone2.concierge``) all call it, so a name refused on one path is refused on every path.
``shown(name)`` is the only way such a name goes into a line she reads: in quotation marks, so words inside it can never
read as part of the sentence around it. A card that shows a name a PACKAGE chose says the fact first and the name as
the package's word (``consent.shown.LOCAL_LINE``, :func:`claimed`).

The rule: 1 to 40 characters, ASCII letters and digits in words joined by single spaces, ``-``, ``_`` or ``+``; at least
one letter. Then, with each digit also read as the letter it looks like (0 o, 1 l or i, 3 e, 4 a, 5 s, 6 b or g, 7 t,
8 b or o, 9 g, every way at once), and the name read both as written and with every capital I as a lower case l:

- none of BuildBot's distinctive names (:data:`DISTINCT`) anywhere inside it, once everything but letters is taken
  out ("Build-Bot", "BuildBotCore" and "0llama" are all refused);
- no word that names a part of BuildBot or its model server (:data:`OURS`), talks about ports (:data:`PORT_WORDS`,
  or a number of 3 digits or more) or reads as advice on her answer (:data:`ANSWER_WORDS`). Words are split at every
  character that is not a letter or digit, where letters meet digits, and where case turns (``CoreAPI`` is ``Core``
  and ``API``), so "Core2", "CoreAPI" and "C0re" are refused while "Vaultwarden", "Score Keeper" and "Cambridge" pass;
  each chunk between non-letters-or-digits is also read whole in lower case, so "oK" and "sAFE" are refused;
- not only general words (:data:`GENERIC`);
- and it passes the screen for any package's words on her cards (``text_rules.owner_text_flag``).

Plain ASCII on purpose: a look-alike letter from another alphabet can't pass.
"""

from __future__ import annotations

import re
from typing import Any

MAX = 40
SHAPE = re.compile(r"[A-Za-z0-9_+-]+(?: [A-Za-z0-9_+-]+)*")
#: BuildBot's own distinctive names: refused anywhere inside a name, whatever is put between their letters.
DISTINCT = frozenset({"buildbot", "puffpai", "ollama", "toolsmith", "drawbridge"})
#: Names of BuildBot's own parts and its model server: refused as a word. No thing she connects may borrow one.
OURS = frozenset({"buildbot", "puffpai", "puff", "puffs", "core", "cores", "bridge", "bridges", "vault", "vaults",
                  "brain", "brains", "drawbridge", "toolsmith", "steward", "concierge", "archivist", "majordomo",
                  "caretaker", "ollama"})
#: Words about ports and passing traffic on: a name is a program, never a port or a way through.
PORT_WORDS = frozenset({"port", "ports", "proxy", "proxies"})
#: Words that read as advice on her Yes, not as a program's name.
ANSWER_WORDS = frozenset({"safe", "trusted", "trust", "allow", "allowed", "approve", "approved", "yes", "ok", "okay",
                          "nothing", "harmless", "secure", "official", "verified", "only", "trustworthy", "safest",
                          "safely", "safety", "secured", "authorized", "permitted", "accepted", "legit", "benign",
                          "risk", "harm", "sure", "fine", "yep", "yeah", "approval", "officially"})
#: Words a name may not be made only of: together they read as a promise about her computer, not a program's name.
GENERIC = frozenset({"all", "any", "anything", "every", "everything", "else", "the", "this", "that",
                     "these", "those", "computer", "internet", "files", "file", "programs", "program", "system", "your",
                     "my", "local", "localhost", "here", "web", "on", "of", "in", "at", "to", "and", "or",
                     "it", "its", "more"})
#: A digit and the letters it is made to look like.
LOOKS_LIKE = {"0": "o", "1": "li", "3": "e", "4": "a", "5": "s", "6": "bg", "7": "t", "8": "bo", "9": "g"}


def _spelled(word: str) -> str:
    """*word* as a pattern that also matches it written with look-alike digits ("vault" matches "vau1t")."""
    back: dict[str, str] = {}
    for digit, letters in LOOKS_LIKE.items():
        for letter in letters:
            back[letter] = back.get(letter, letter) + digit
    return "".join(f"[{back[c]}]" if c in back else re.escape(c) for c in word)


def _any_of(words: frozenset) -> re.Pattern:
    return re.compile("|".join(_spelled(w) for w in sorted(words, key=len, reverse=True)))


_DISTINCT_RE = _any_of(DISTINCT)
_OURS_RE = _any_of(OURS)
_PORT_RE = _any_of(PORT_WORDS)
_ANSWER_RE = _any_of(ANSWER_WORDS)
_GENERIC_RE = _any_of(GENERIC)
#: A case turn: lower then Upper ("comfyUI"), or an Upper run then Upper and lower ("APIServer" is "API", "Server").
_CASE_TURN = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NOT_LOOKALIKE = re.compile("[^a-z" + "".join(LOOKS_LIKE) + "]")


def words_of(name: str) -> list[str]:
    """Every word the rule reads in *name*, lower case, in two splits: at every non-letter-or-digit, case turn AND
    letter/digit meeting ("Core2" is "core", "2"); and the same but keeping a look-alike digit inside its word
    ("C0re" is "c0re", which reads as "core")."""
    out: list[str] = []
    for part in re.split(r"[^A-Za-z0-9]+", name):
        for piece in _CASE_TURN.split(part):
            out += [w.lower() for w in re.findall(r"[A-Za-z]+|[0-9]+", piece)]
            out += [w.lower() for w in re.findall(r"[A-Za-z" + "".join(LOOKS_LIKE) + r"]+", piece)]
    return [w for w in dict.fromkeys(out) if w]


def _readings(name: str) -> list[str]:
    """*name* as written, and with every capital I read as a lower case l (they look the same on a card: "OIIama").
    The l takes the I's place before any split, so it never makes a case turn of its own ("BuiIdBot" is "BuildBot")."""
    return list(dict.fromkeys([name, name.replace("I", "l")]))


def _checked_words(name: str) -> list[str]:
    """The words the part, port and answer checks read: :func:`words_of` of each reading, plus each chunk between
    non-letters-or-digits whole in lower case, so one letter in another case splits nothing ("oK" is "ok")."""
    out: list[str] = []
    for reading in _readings(name):
        out += words_of(reading)
        out += [c.lower() for c in re.split(r"[^A-Za-z0-9]+", reading) if c]
    return list(dict.fromkeys(out))


def name_problem(name: Any) -> str:
    """"" when *name* may go on her card as a thing's name; else why not, in a few plain words."""
    if not isinstance(name, str) or not 0 < len(name) <= MAX or not SHAPE.fullmatch(name):
        return "use only letters, digits, single spaces, - _ or +, 1 to 40 of them"
    if not any(c.isalpha() for c in name):
        return "a name needs a letter"
    words = _checked_words(name)
    if any(_DISTINCT_RE.search(_NOT_LOOKALIKE.sub("", r.lower())) for r in _readings(name)) \
            or any(_OURS_RE.fullmatch(w) for w in words):
        return "it names a part of BuildBot"
    if any(_PORT_RE.fullmatch(w) or (w.isdigit() and len(w) >= 3) for w in words):
        return "it reads like a port, not a program's name"
    if any(_ANSWER_RE.fullmatch(w) for w in words):
        return "it reads like advice on your answer, not a program's name"
    # The split words only: a whole chunk ("TheFile" read as "thefile") would make "only general words" pass.
    if all(w.isdigit() or _GENERIC_RE.fullmatch(w) for w in words_of(name)):
        return "it is only general words, not a program's name"
    from .zone3.text_rules import owner_text_flag
    return owner_text_flag(name)


def shown(name: Any) -> str:
    """A thing's name as it goes into a line she reads: in quotation marks."""
    return f'"{name}"'


def claimed(name: Any, port: Any) -> str:
    """A program on this computer that a PACKAGE named, in a list on her card: the port first, the name as the
    package's word."""
    return f"port {port} (this package calls it {shown(name)})"


__all__ = ["ANSWER_WORDS", "DISTINCT", "GENERIC", "LOOKS_LIKE", "MAX", "OURS", "PORT_WORDS", "SHAPE", "claimed",
           "name_problem", "shown", "words_of"]
