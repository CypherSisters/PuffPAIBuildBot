"""D251: her company model may answer Toolsmith's ask loop (the owner, 11-25: "add the cloud loop too. in case someone
wants to use the cloud model.").

The loop's turns are a third named ask by exactly D241's gates and D241's one code path (``agent_brain_json``,
``_words_by_cloud``): her company pick, its key, her Yes for the sentence that now names the loop, her own turn (X31), an
open vault, not "this computer", the cap, and the outbound screen on everything sent. The Core writes each turn's text
itself from her ask and its own search record, never from the process's text. The company is a recorded-shape double;
no network, no real key.
"""

from __future__ import annotations

import json
import types

import pytest

from puffpai_core import wiring
from puffpai_core.zone3.toolsmith import knowledge as loop_mod
from puffpai_core.zone3.toolsmith_host import cloud_words, sender
from puffpai_core.zone3.toolsmith_host import settings as settings_mod
from puffpai_core.zone3.toolsmith_host.ports import Ports
from test_d241_cloud_plan_words import KEY, Ports_, _cloud, _company_reply
from test_d249_ask_loop import _done_first, _search, _world
from toolsmith_fakes import LoopModel

LOOP_KIND = loop_mod.LOOP_SYSTEM.split("\n", 1)[0]
ASK = "I need books on wilderness first aid"
D241_SHA = "3c7c791fb1b9917b01d08f3ed86536baa1cc49fb93857d848e59e16a41023468"     # the Anthropic sentence before D251
LOCKED = ("Your vault is locked, so your cloud model was not used for this plan. The model on this computer chose the "
          "search words and topics. Unlock your vault and ask again to use your cloud model.")


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)        # the switch as it ships (D231)


class CloudPorts(Ports_):
    """D241's company double, with a scripted reply per loop turn (a dict, or an Exception to raise)."""

    def __init__(self, tmp, turns):
        super().__init__(tmp)
        self.turns = list(turns)
        self.answer = self._next

    def _next(self, kind):
        if kind != LOOP_KIND:
            return _company_reply({"queries": []})
        got = self.turns.pop(0) if self.turns else {"tool": "done", "args": {"picks": []}}
        return got if isinstance(got, Exception) else _company_reply(got)


def _setup(tmp_path, state, turns, local=()):
    model = LoopModel(list(local))
    w = _world(tmp_path, state, model, CloudPorts(tmp_path, turns))
    w.ports.keys = {"toolsmith.anthropic": KEY}
    w.ports.vault_open = lambda: not w.ports.vault_locked
    w.model = model
    return w


def _loop_sends(w):
    return [json.loads(s["body"].decode()) for s in w.ports.company
            if json.loads(s["body"].decode())["system"].startswith(LOOP_KIND)]


def _plan(w, text=ASK, **kw):
    b = w.host.plan(text[:600], None, words=text, **kw)
    return w.host.store.read(b["id"])


# -- all gates pass: her company drives the loop ------------------------------------------------------------------------

def test_her_company_answers_the_loop_and_its_answer_drives_it(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid"), {"tool": "done", "args": {"picks": [1], "say": "One fits."}}])
    _cloud(w)
    try:
        rec = _plan(w)
        sends = _loop_sends(w)
        assert len(sends) == 2 and w.model.seen == []                  # two turns, both hers; this computer none
        assert all(s["system"] == loop_mod.LOOP_SYSTEM and s["max_tokens"] == sender.FIND_MAX_TOKENS for s in sends)
        first, second = (s["messages"][0]["content"][0]["text"] for s in sends)
        assert first.startswith(f"Her ask: {ASK}\n") and "nothing yet" in first
        assert 'search_materials "first aid": [1] First Aid (' in second   # the Core's own search record, numbered
        assert w.kiwix == ["first aid"]                                    # its query went through the search path
        assert rec["knowledge_plan"]["topics"] == ["first aid"]
        assert [o["title"] for o in rec["knowledge_plan"]["offers"]] == ["First Aid"]    # its pick
        lines = rec["card"]["lines"]
        assert lines[0] == "One fits." and cloud_words.LOOP_LINE.format(company="Anthropic") in lines
        assert rec["words_by"]["by"] == "cloud" and rec["words_by"]["asks"] == 2
        assert all(s["subject"] == "toolsmith:cloud" for s in w.ports.company)
        assert w.ports.leases and all(x["ended"] for x in w.ports.leases.values())   # lent per turn, given back
        assert w.host.view(rec["id"])["cost"]["calls"] == 2                         # against the build's cap
    finally:
        w.host.stop(timeout=10)


def test_the_process_text_is_never_what_is_sent(tmp_path, state):
    """A turn's text is the Core's own: anything else the process puts in its user text never reaches the company."""
    w = _setup(tmp_path, state, [{"tool": "done", "args": {"picks": []}}])
    _cloud(w)
    try:
        b = w.host.draft(ASK, None)
        w.host.store.change(b["id"], lambda x: x.update(planning=True, agent_ask=True))
        w.host.hold_ask(b["id"], ASK)                                       # her ask, held as the page and chat hold it
        got = w.host.agent_brain_json(b["id"], {"system": loop_mod.LOOP_SYSTEM,
                                                "user": "Her ask: x\n\nHere is a file of hers: PLANTED-FILE-TEXT"})
        assert got["by"] == "cloud" and got["answer"] == {"tool": "done", "args": {"picks": [], "say": ""}}
        (sent,) = _loop_sends(w)
        assert "PLANTED-FILE-TEXT" not in json.dumps(sent)
        assert sent["messages"][0]["content"][0]["text"].startswith(f"Her ask: {ASK}\n")
    finally:
        w.host.stop(timeout=10)


# -- her Yes is for the sentence before D251 ----------------------------------------------------------------------------

def test_a_yes_for_the_earlier_sentence_sends_nothing_and_says_what_is_new(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid")], [_search("first aid"), _done_first])
    p = sender.load_providers()["anthropic"]
    assert D241_SHA in sender.EARLIER_SENTENCES and D241_SHA != sender.consent_sha(p)
    settings_mod.write(state, {"where": "cloud", "provider": "anthropic", "model": p["toolsmith_model"]["default_model"],
                               "cost_cap_usd": 5.0, "consent": {"sha": D241_SHA, "at": "2026-11-20T10:00:00+00:00",
                                                                "by": "owner"}})
    try:
        rec = _plan(w)
        assert w.ports.company == [] and len(w.model.seen) == 2           # nothing sent; this computer ran the loop
        line = rec["words_by"]["line"]
        assert line.startswith("What Toolsmith sends to Anthropic now reads differently. It now also sends your ask and "
                               "what the public catalogs return, so Anthropic chooses the searches and picks.")
        assert "Toolsmith sends it nothing until you say yes to that in Settings" in line and line in rec["card"]["lines"]
        assert rec["words_by"]["why"] == "consent" and "consent_changed" in w.host.status()
    finally:
        w.host.stop(timeout=10)


# -- not her turn, a locked vault, "this computer" ----------------------------------------------------------------------

def test_a_turn_not_from_her_own_device_never_reaches_her_company(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid")], [_search("first aid"), _done_first])
    _cloud(w)
    try:
        b = w.host.draft(ASK, None)                                         # a chat build whose turn was not hers (X31)
        w.host.store.change(b["id"], lambda x: x.update(chat={"conversation": "c", "adds": [], "closed": False,
                                                              "hers": False}, asked_as="app", agent_ask=True))
        w.host.hold_ask(b["id"], ASK)                                       # held, so only X31 stops it here
        w.host.plan_build(b["id"])
        rec = w.host.store.read(b["id"])
        assert w.ports.company == [] and len(w.model.seen) == 2
        assert rec["words_by"]["why"] == "not_hers"
    finally:
        w.host.stop(timeout=10)


def test_her_own_chat_turn_reaches_her_company(tmp_path, state):
    from test_i3a_proof_fixes import ChatConsent, Notices
    w = _setup(tmp_path, state, [_search("water purification"), {"tool": "done", "args": {"picks": ["1"]}}])
    _cloud(w)
    words ="find materials on water purification for my knowledge library"
    try:
        core = types.SimpleNamespace(consent=ChatConsent(w.ports, "no"), notices=Notices())
        wiring.chat_toolsmith(core, w.app, wait_s=1)(words, {"notify": [].append, "her_words": words,
                                                             "her_device": True, "reading_in_code": True})
        sends = _loop_sends(w)
        assert len(sends) == 2 and w.model.seen == []
        assert sends[0]["messages"][0]["content"][0]["text"].startswith(f"Her ask: {words}\n")   # held, never kept
        assert words not in json.dumps(w.host.store.all()[-1])
    finally:
        w.host.stop(timeout=10)


def test_a_locked_vault_sends_nothing_and_keeps_the_existing_line(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid")], [_search("first aid"), _done_first])
    _cloud(w)
    w.ports.vault_locked = True
    try:
        rec = _plan(w)
        assert w.ports.company == [] and len(w.model.seen) == 2
        assert rec["card"]["lines"].count(LOCKED) == 1 and rec["words_by"]["why"] == "locked"
    finally:
        w.host.stop(timeout=10)


def test_her_pick_of_this_computer_sends_nothing(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid")], [_search("first aid"), _done_first])
    _cloud(w)
    try:
        rec = _plan(w, this_computer=True)
        assert w.ports.company == [] and len(w.model.seen) == 2
        assert rec["words_by"]["why"] == "picked"
        assert any(ln.startswith("You picked this computer's model for this plan, so Anthropic was sent nothing")
                   for ln in rec["card"]["lines"])
    finally:
        w.host.stop(timeout=10)


# -- the privacy screen ---------------------------------------------------------------------------------------------------

def test_her_ask_passes_the_privacy_screen_before_it_is_sent(tmp_path, state):
    w = _setup(tmp_path, state, [{"tool": "done", "args": {"picks": []}}])
    w.ports._people = lambda: []
    w.ports.screen_outbound = lambda text: Ports.screen_outbound(w.ports, text)       # the real outbound screen
    _cloud(w)
    text = f"find books on first aid, my key is {KEY} and mail me at jane.doe@example.com"
    try:
        _plan(w, text)
        sends = _loop_sends(w)
        assert sends and "find books on first aid" in sends[0]["messages"][0]["content"][0]["text"]
        for s in w.ports.company:
            body = s["body"].decode()
            assert KEY not in body and "sk-ant-" not in body and "jane.doe@example.com" not in body
    finally:
        w.host.stop(timeout=10)


def test_a_phrase_the_screen_dropped_keeps_her_whole_ask_off_her_company(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid")], [_search("first aid"), _done_first])
    _cloud(w)
    try:
        rec = _plan(w, "search for jane at example dot com for the knowledge base")      # her words are the goal
        assert rec.get("agent_held") is True and _loop_sends(w) == [] and len(w.model.seen) == 2
        assert not any("jane" in s["body"].decode().lower() for s in w.ports.company)
    finally:
        w.host.stop(timeout=10)


@pytest.mark.parametrize("where", ["you", "people"])
def test_an_ask_naming_someone_of_her_household_sends_her_company_nothing(where, tmp_path, state, monkeypatch):
    """Any form of ask, not only a library one: the names screen her search words pass runs on her whole ask first."""
    from puffpai_core.zone3.toolsmith_host import ports as ports_mod
    w = _setup(tmp_path, state, [_search("homework")], [{"tool": "find_apps", "args": {"what": "a homework app"}}])
    w.ports.state = state
    monkeypatch.setattr(ports_mod, "you_names", lambda _state: ["Bunny"] if where == "you" else [])
    w.ports._people = lambda: [{"name": "Bunny Hart", "adult": True}] if where == "people" else []
    w.ports.household_names = lambda: Ports.household_names(w.ports)                # the real reader
    _cloud(w)
    try:
        rec = _plan(w, "find me a homework app for Bunny")
        assert _loop_sends(w) == [] and len(w.model.seen) == 1                    # this computer answered the loop
        assert rec["id"]
        # (D241's own search word ask, after the loop chose apps, is that path's gates and screen, not this one's)
    finally:
        w.host.stop(timeout=10)


def test_a_replan_with_no_ask_of_hers_held_sends_her_company_nothing(tmp_path, state):
    """A re-plan's goal is not her ask in her own words (in chat it is the model's job text): nothing goes."""
    w = _setup(tmp_path, state, [_search("first aid"), {"tool": "done", "args": {"picks": []}}],
               [_search("first aid"), _done_first])
    _cloud(w)
    try:
        old = _plan(w)
        assert len(_loop_sends(w)) == 2                                            # her own ask: it went
        w.ports.company.clear()
        again = w.host.plan(old["goal"], old["jobs_in"], from_build=old["id"])
        assert w.host.store.read(again["id"]).get("agent_ask") is True
        assert _loop_sends(w) == [] and len(w.model.seen) == 2                    # the re-plan: this computer only
    finally:
        w.host.stop(timeout=10)


# -- a cloud failure: this computer answers that turn and the rest ------------------------------------------------------

def test_a_failure_on_the_first_turn_falls_back_to_this_computer(tmp_path, state):
    w = _setup(tmp_path, state, [OSError("no route")], [_search("first aid"), _done_first])
    _cloud(w)
    try:
        rec = _plan(w)
        assert len(w.ports.company) == 1 and len(w.model.seen) == 2       # one send, no retry; then this computer
        assert rec["knowledge_plan"]["topics"] == ["first aid"] and rec["consent"].get("id")
        assert ("Toolsmith could not reach Anthropic, so the model on this computer chose the search words and topics "
                "for this plan.") in rec["card"]["lines"]
    finally:
        w.host.stop(timeout=10)


def test_a_failure_mid_loop_keeps_what_her_company_searched(tmp_path, state):
    w = _setup(tmp_path, state, [_search("first aid"), {"tool": "nonsense"}], [_search("wound care"), _done_first])
    _cloud(w)
    try:
        rec = _plan(w)
        assert len(_loop_sends(w)) == 2 and len(w.model.seen) == 2       # its unusable turn: this computer's, then on
        assert w.kiwix == ["first aid", "wound care"] and rec["knowledge_plan"]["topics"] == ["first aid", "wound care"]
        line = rec["words_by"]["line"]
        assert line == ("Anthropic chose the first searches for this card. Anthropic's answer could not be used, so the "
                        "model on this computer chose the rest for this plan.")
        assert line in rec["card"]["lines"]
    finally:
        w.host.stop(timeout=10)


# -- the sentence -------------------------------------------------------------------------------------------------------

def test_every_built_in_sentence_names_the_loop_and_a_sentence_without_it_is_not_used():
    for p in sender.builtin_providers().values():
        tm = p["toolsmith_model"]
        assert (f"When you ask Toolsmith to find something, it sends {tm['company']} your ask in your own words and the "
                "titles, descriptions, sizes, licenses and sources the public catalogs return, so "
                f"{tm['company']} chooses the searches and the picks.") in tm["consent"]
        assert sender.provider_problems(p) == [] and chr(0x2014) not in tm["consent"]
    old = json.loads(json.dumps(sender.builtin_providers()["anthropic"]))
    old["id"] = "someone-else"
    tm = old["toolsmith_model"]
    tm["consent"] = tm["consent"].replace(tm["consent"].split("When you ask Toolsmith", 1)[1].split(". ", 1)[0], "")
    assert any("your ask in your own words" in x for x in sender.provider_problems(old))
