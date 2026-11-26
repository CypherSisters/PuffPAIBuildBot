"""D235 (the owner's words, 11-16: "everything in the developer page should be able to be done via chat. If I ask for
soemthing, the chat should either be able to do, or tell me exactly how to do it."): ONE table in code
(``zone2.howto.THINGS``), one entry per thing on the Developer page and its pages, and ``how_do_i``, which picks the
entry from HER words in code and answers with finished steps.

The walk of the table keeps the steps true to the screen: every word a step quotes is in the page files as written,
every Developer row has its entry, every named tool exists, and no entry ever tells her to put a key or PIN into chat."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from zone2_doubles import FakeRuntime, call, make_brain
from puffpai_core.zone2 import concierge as cg
from puffpai_core.zone2 import howto, loop

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "packages" / "desktop" / "web"
PAGES = "\n".join(p.read_text(encoding="utf-8") for p in sorted(WEB.rglob("*")) if p.suffix in (".js", ".html"))
QUOTED = re.compile(r'"([^"]+)"')


def _all_text(t: howto.Thing) -> list:
    return list(t.steps) + [t.chat, t.page_only, t.name] + list(t.asks)


# -- the walk of the table -------------------------------------------------------------------------------------------
def test_every_quoted_word_in_every_step_is_on_the_screen_as_written():
    for t in howto.THINGS:
        quoted = [q for s in t.steps for q in QUOTED.findall(s)]
        assert quoted, t.id                                              # each entry says where, in the screen's words
        for q in quoted:
            assert q in PAGES, f"{t.id}: {q!r} is not in the page files"


def test_every_entry_names_its_row_or_tile_as_the_screen_does_and_says_how_to_get_there():
    for t in howto.THINGS:
        assert t.name in PAGES, t.id
        assert t.steps[0] == howto.DEV and '"Developer"' in t.steps[0]       # every way in starts at Developer
        assert any(t.name in s for s in t.steps), t.id                     # the steps name it


def test_every_developer_row_and_page_has_its_entry():
    rows = re.search(r"const ROWS = \{(.*?)\n  \};", (WEB / "devzones.js").read_text(encoding="utf-8"), re.S).group(1)
    names = re.findall(r'name: "([^"]+)"', rows)
    assert len(names) == 11
    said = " ".join(q for t in howto.THINGS for s in t.steps for q in QUOTED.findall(s))
    for name in names + ["Vault", "Brain", "Bridge", "Models", "Add my own tool", "Addresses you allowed for packages",
                         "Drawbridge's checks", "Your folders", "What left your computer", "Link your GitHub",
                         "Add code from GitHub"]:
        assert name in said, f"no entry quotes the Developer row {name!r}"


def test_every_tool_an_entry_names_is_a_real_chat_tool(state):
    class Outside:
        def ready(self):
            return []
    c = cg.Concierge(None, state, keep=str, connect=lambda: None, outside=Outside(), toolsmith=lambda j, c: {},
                     stop_build=lambda b: "stopped")
    names = {t.name for t in c.core_tools(lambda: None, None)}
    for t in howto.THINGS:
        if t.tool:
            assert t.tool in names, t.id
            assert t.chat.startswith("I can do this here too"), t.id
        else:
            assert not t.chat, t.id


KEYISH = re.compile(r"(?i)\b(key|pin|password|token|secret)s?\b")
INTO_CHAT = re.compile(r"(?i)\b(paste|type|put|send|give|tell|say)\b[^.]*\b(chat|here|me)\b")


def test_no_entry_ever_asks_for_a_key_or_pin_in_chat_and_each_one_with_a_key_says_the_page():
    for t in howto.THINGS:
        for s in _all_text(t):
            for sentence in re.split(r"(?<=[.!?:])\s+", s):
                if KEYISH.search(sentence) and INTO_CHAT.search(sentence):
                    assert re.search(r"(?i)\bnever\b|\bdo not\b", sentence), f"{t.id}: {sentence!r}"
        steps = " ".join(t.steps)
        if re.search(r"(?i)\bpaste\b[^.]*\bkey\b|\byour PIN\b", steps):
            assert t.page_only and "Never" in t.page_only and not t.tool, t.id     # never "chat does it" for a key
        assert not KEYISH.search(t.chat), t.id


def test_the_words_are_plain_short_and_never_a_claim(state):
    for t in howto.THINGS:
        for s in _all_text(t):
            assert s.isascii() and "\u2014" not in s, (t.id, s)
        for s in t.steps:
            assert len(s) <= 200, (t.id, s)
        assert not loop.claims_work(howto.line(t, lambda _n: True)), t.id
    assert not loop.claims_work(howto.answer([], lambda _n: True)["said"])
    assert len({t.id for t in howto.THINGS}) == len(howto.THINGS)


# -- her words reach the right entry, in code ------------------------------------------------------------------------
PHRASES = [("where would I connect word?", "own-programs"), ("how do I add my github", "github-link"),
           ("how do I connect a program", "own-programs"), ("where do I put my search key", "search-keys"),
           ("how do I see what my bot sent out", "ledger"), ("how do I lock my vault", "vault"),
           ("how do I add an mcp server", "tool-servers"), ("how do I change the model", "models"),
           ("where is the audit log", "audit"), ("how do I let home assistant use my bot", "program-key"),
           ("how do I add code from github", "github-code"), ("where do I add my anthropic key", "toolsmith-model"),
           ("how do I connect my email", "connect"), ("how do I open a terminal", "terminal")]


@pytest.mark.parametrize("text,want", PHRASES)
def test_her_phrasings_reach_the_right_entry(text, want):
    assert [t.id for t in howto.match(text)][:1] == [want]


@pytest.mark.parametrize("text,want", PHRASES[:5])
def test_through_a_turn_with_a_fake_model_that_picks_nothing_itself(state, freshtable, text, want):
    rt = FakeRuntime(call("how_do_i"), {"text": "ok"})                  # the model gives no words: hers decide
    brain, _i, _r = make_brain(state, freshtable, rt)
    brain.connect = lambda: None
    brain.turn(text, personal=True)
    assert "how_do_i" in [s["function"]["name"] for s in rt.calls[0]["tools"]]
    told = json.loads([m for m in rt.calls[-1]["messages"] if m.get("role") == "tool"][-1]["content"])
    assert told["found"] is True and told["things"][0] == howto.find(want).name
    assert told["said"].startswith(howto.find(want).name + ", by hand:") and told["next"] == howto.NEXT


def test_the_models_words_are_used_only_when_hers_fit_nothing(state, freshtable):
    rt = FakeRuntime(call("how_do_i", what="lock the vault"), {"text": "ok"}, call("how_do_i", what="lock the vault"),
                     {"text": "ok"})
    brain, _i, _r = make_brain(state, freshtable, rt)
    brain.turn("and how do I do that on the page?", personal=True)
    told = json.loads([m for m in rt.calls[1]["messages"] if m.get("role") == "tool"][-1]["content"])
    assert told["things"] == ["Vault"]
    brain.turn("how do I see the audit log?", personal=True)                # hers fit: the model's are not read
    told = json.loads([m for m in rt.calls[3]["messages"] if m.get("role") == "tool"][-1]["content"])
    assert told["things"] == ["Audit log"]


def test_nothing_fits_gives_the_short_list_by_name(state):
    got = howto.answer(howto.match("how do I bake bread"), lambda _n: True)
    assert got["found"] is False and got["said"].startswith("I can tell you how to do these, from the Developer page:")
    for t in howto.THINGS:
        assert t.name in got["said"]


def test_chat_says_it_can_do_it_only_when_the_tool_is_here(state, freshtable):
    rt = FakeRuntime(call("how_do_i"), {"text": "ok"}, call("how_do_i"), {"text": "ok"})
    brain, _i, _r = make_brain(state, freshtable, rt)
    for wired, says in ((True, True), (False, False)):
        brain.connect = (lambda: None) if wired else None
        brain.turn("how do I connect comfyui?", personal=True)
        told = json.loads([m for m in rt.calls[-1]["messages"] if m.get("role") == "tool"][-1]["content"])
        assert (howto.find("connect").chat in told["said"]) is says
        assert (told.get("tool") == "connect_thing") is says


def test_it_is_offered_on_how_and_where_and_developer_words_only(state):
    c = cg.Concierge(None, state, keep=str)

    def offered(text):
        return "how_do_i" in [t.name for t in c.core_tools(lambda: None, cg.words(text), said=text)]
    assert offered("where would I connect word?") and offered("How do I add my github")
    assert offered("open the vault") and offered("is the bridge open")
    assert not offered("shopping list") and not offered("what time is it") and not offered("pin it to home")


def test_a_key_thing_answers_with_the_page_and_never_a_tool(state, freshtable):
    rt = FakeRuntime(call("how_do_i"), {"text": "ok"})
    brain, _i, _r = make_brain(state, freshtable, rt)
    brain.turn("where do I put my search key", personal=True)
    told = json.loads([m for m in rt.calls[-1]["messages"] if m.get("role") == "tool"][-1]["content"])
    assert howto.KEY_LINE in told["said"] and "tool" not in told


def test_no_entry_says_toolsmith_plans_tries_or_builds_under_the_freeze():
    """Fix round (D231 freeze, D233 reading form): her GitHub project is fetched, checked and asked on its own card."""
    gh = howto.find("github-code")
    text = " ".join(_all_text(gh))
    assert "plan" not in text.lower() and "Add <name>?" in text and "puffpai.json" in text
    assert "fetches and checks it" in gh.chat and "Yes on its own card" in gh.chat
    for t in howto.THINGS:
        words = " ".join(_all_text(t)).lower()
        assert "plan card" not in words and "shows you one plan" not in words, t.id
        assert not re.search(r"\b(?:tries|try) (?:it|apps?)\b", words), t.id
