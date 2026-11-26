"""Lane I14: a build started from chat whose plan has only knowledge topics (lane I11) keeps its Yes card open,
as the wizard's path does, so the knowledge is read after her Yes. An installed app's offer alone is still
closed (chat has no tick for it). No real network: GitHub finds nothing, the knowledge pair is recorded."""

import threading
import time
import types

import pytest

from test_i3a_proof_fixes import ChatConsent, Notices
from test_i11_knowledge import Web, _fake_world
from puffpai_core import wiring
from puffpai_core.zone2 import loop
from puffpai_core.zone2.tools import ToolTable, make


class LaterConsent(ChatConsent):
    """D250: no answer while the chat turn waits; *answer* when the wait after it asks."""

    def __init__(self, ports, answer):
        super().__init__(ports, answer)
        self.waits = []

    def wait(self, cid, timeout_s=None):
        self.waits.append(timeout_s)
        return self.get(cid) if len(self.waits) == 1 else super().wait(cid, timeout_s)


@pytest.mark.parametrize("answer,line", [("no", wiring.CHAT_SAID_NO), ("none", wiring.CHAT_EXPIRED)])
def test_a_chat_turn_ends_with_its_card_up_and_her_answer_is_said_later(tmp_path, state, answer, line):
    """D250: a chat turn never sits on her plan card: it ends with one sentence, and her answer is said in chat later."""
    w = _fake_world(tmp_path, state, Web(), topics=["sailing knots"])
    try:
        consent = LaterConsent(w.ports, answer)
        core = types.SimpleNamespace(consent=consent, notices=Notices())
        cards, said, told = [], [], threading.Event()
        words = "find books about sailing knots"
        began = time.monotonic()
        got = wiring.chat_toolsmith(core, w.app, wait_s=60, turn_s=0.01)(
            words, {"notify": cards.append, "her_words": words, "her_device": True,
                    "say_later": lambda text: (said.append(text), told.set())})
        assert time.monotonic() - began < 30 and cards                 # back at once, with her card shown
        assert got["ok"] is True and got["card_up"] is True and got["end_turn"] is True
        assert got["said"] == wiring.CHAT_CARD_UP and consent.waits[0] == 0.01
        assert told.wait(20) and said == [line]                        # her answer, said in chat when it comes
        assert consent.waits[1] == pytest.approx(60 - 0.01)            # the card keeps the rest of its life
        assert core.notices.posted[-1][1]["text"] == line              # and as a notice
        assert (answer == "none") == bool(consent.expired)             # no answer at all: the card is closed
    finally:
        w.host.stop(timeout=10)


def test_a_card_up_ends_the_turn_with_the_tools_own_sentence():
    """D250: the loop ends the turn on ask_toolsmith's card-up result: the model is not asked again."""
    asked = []

    def model(messages, specs, on_token):
        asked.append(messages)
        return {"text": "Please say Yes", "tool_calls": [{"name": "ask_toolsmith", "arguments": {"job": "books"}}]}
    tool = make("ask_toolsmith", "Ask Toolsmith.", {"properties": {"job": {"type": "string"}}},
                lambda a, c: {"ok": True, "said": wiring.CHAT_CARD_UP, "end_turn": True})
    got = loop.run([{"role": "user", "content": "find books"}], table=ToolTable([tool]), ask_model=model,
                   to_model=lambda v: str(v), ctx={})
    assert got["text"] == wiring.CHAT_CARD_UP and len(asked) == 1 and got["used"] == ["ask_toolsmith"]


def test_a_chat_plan_with_only_knowledge_keeps_its_card(tmp_path, state):
    w = _fake_world(tmp_path, state, Web(), topics=["knot tying", "sailing knots"])
    try:
        consent = ChatConsent(w.ports, "no")
        core = types.SimpleNamespace(consent=consent, notices=Notices())
        cards = []
        # D233 (reading form): her own chat turn (her device) in the reading form; the topic is her subject, never the
        # model's topics ("knot tying" is the fake brain's and is not read)
        got = wiring.chat_toolsmith(core, w.app, wait_s=1)("find books about sailing knots", {"notify": cards.append, "her_words": "find books about sailing knots", "her_device": True})
        b = w.host.store.all()[-1]
        assert b["knowledge_plan"]["topics"] == ["sailing knots"]
        assert not any(j["plan"].get("candidates") for j in b["jobs"])        # nothing to install
        assert cards, got                                                     # her card was shown in chat
        assert any(ln.startswith("Knowledge: Toolsmith reads about") for ln in cards[0]["card"]["lines"])
        assert got["error"] == wiring.CHAT_SAID_NO                            # her answer, not "found nothing"
        assert not any("found nothing" in str(x) for x in consent.expired)
    finally:
        w.host.stop(timeout=10)


def test_a_chat_plan_with_nothing_at_all_is_still_closed(tmp_path, state):
    w = _fake_world(tmp_path, state, Web(), topics=[])
    try:
        core = types.SimpleNamespace(consent=ChatConsent(w.ports, "no"), notices=Notices())
        cards = []
        # D233 (reading form): her own chat turn whose words ask for no reading, so the plan has nothing at all
        got = wiring.chat_toolsmith(core, w.app, wait_s=1)("add a sailing knots app", {"notify": cards.append, "her_words": "add a sailing knots app", "her_device": True})
        assert not cards and got["ok"] is False and got["error"].startswith(wiring.CHAT_NOTHING)
    finally:
        w.host.stop(timeout=10)


def test_a_chat_plan_with_only_a_store_app_keeps_its_card(tmp_path, state):
    from toolsmith_fakes import World
    w = World(tmp_path, state)                                   # FreshTable is in the store, not installed

    def picks(package, ask, store=None):
        hit = store is not None and any(x in ask.lower() for x in ("shopping", "milk"))
        return {"ok": hit, "asked": True, "package": "freshtable" if hit else "",
                "called": ["freshtable.add_shopping"] if hit else [], "reason": "" if hit else "none"}
    w.ports.brain_picks = picks
    try:
        core = types.SimpleNamespace(consent=ChatConsent(w.ports, "no"), notices=Notices())
        cards = []
        got = wiring.chat_toolsmith(core, w.app, wait_s=1)("keep a shopping list, put milk on it",
                                                          {"notify": cards.append})
        b = w.host.store.all()[-1]
        assert any(j["plan"].get("store") for j in b["jobs"]), b["jobs"]
        assert not any(j["plan"].get("candidates") or j["plan"].get("reuse") for j in b["jobs"])   # store only
        assert cards and got["error"] == wiring.CHAT_SAID_NO
    finally:
        w.host.stop(timeout=10)
