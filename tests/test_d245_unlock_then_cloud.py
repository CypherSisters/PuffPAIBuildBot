"""D245: her vault is locked when she asks Toolsmith for a plan her company model would choose the words of (D241).

The owner's report of 11-22 (build test16): "there is still an issue with toolsmith using the cloud model and the vault
being locked and the timing and how I keep forgettig to unlock the vault before I ask toolsmith for something and then it
keeps defaulting to this computers model evn when the vault is open".

The owner's decision of 11-24 ("Yes, plan locally"): a locked vault never stops a plan. This computer's model chooses
the words, the card says why and how to use her company model, and nothing is sent to the company. After she unlocks, the
next plan uses her company model on every path (setup, Builder, a re-plan, chat). Pages offer unlock and plan again.
The company, the vault and the Bridge are the fakes the D241 tests use; nothing real is called.
"""

from __future__ import annotations

import io
import json
import logging

import pytest

from puffpai_core import termchat, wiring
from puffpai_core.zone3.toolsmith_host import cloud_words, sender, settings as settings_mod
from test_d241_cloud_plan_words import GOAL, JOBS, LOCKED, LOOP_KIND, _apps_first, _cloud, _kinds, _setup_plan, _world

PIN = "40718293"                                   # the PIN she types (never sent anywhere in these tests but unlock)
ASK = "add a bird sightings log"
#: a chat or page plan asks only search words (no topics): her company is named for those only (round 3)
WORDS_LINE = cloud_words.CLOUD_ONE.format(company="Anthropic", what="the search words")
PICKED = ("You picked this computer's model for this plan, so Anthropic was sent nothing and the model on this "
          "computer chose the search words and topics.")


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 0)        # the switch as it ships (D231)


def _locked_world(tmp_path, state):
    w = _world(tmp_path, state)
    _cloud(w)
    w.ports.vault_locked = True
    w.ports.vault_open = lambda: not w.ports.vault_locked           # the Core's read-only look (Ports.vault_open)
    return w


def _chat(w):
    return wiring.chat_toolsmith(w.core, w.app, wait_s=0.2, every_s=0.01)


def _ctx(words=ASK, conv="c", mine=True):
    return {**({"her_device": True} if mine else {}), "her_words": words, "conversation": conv, "notify": lambda c: None}


# -- the diagnosis: after she unlocks, the next plan uses her company model (each path) ---------------------------------

def test_setup_path_locked_then_unlocked_uses_the_company(tmp_path, state):
    w = _locked_world(tmp_path, state)
    first = _setup_plan(w)                          # the setup wizard's own build is not asked first (not a chat or page ask)
    assert first["words_by"]["why"] == "locked" and w.ports.company == []
    w.ports.vault_locked = False
    again = _setup_plan(w)
    assert again["words_by"]["by"] == "cloud" and sorted(set(_kinds(w))) == ["knowledge_topics", "search_queries"]
    assert w.host.view(first["id"])["words_by"]["why"] == "locked"      # the locked plan stays as it was (a true record)


def test_builder_path_plans_locally_with_the_line_then_after_unlock_uses_the_company(tmp_path, state):
    # D245, the owner 11-24 ("Yes, plan locally"): a locked vault never stops a plan
    w = _locked_world(tmp_path, state)
    b = w.host.plan(ASK, None, words=ASK)
    assert "vault_ask" not in b and w.ports.company == [] and "search_queries" in w.local
    assert b["words_by"]["why"] == "locked" and LOCKED in (b["consent"] or {}).get("said", "") + " ".join(b["card"]["lines"])
    w.ports.vault_locked = False
    _apps_first(w)                                   # D251: her company's loop turn chooses the app path
    b = w.host.plan(ASK, None, words=ASK)
    assert b["words_by"]["by"] == "cloud" and _kinds(w) == [LOOP_KIND, "search_queries"]
    assert WORDS_LINE in (b["consent"] or {}).get("said", "")


@pytest.mark.parametrize("open_by_then", [False, True])
def test_builder_path_this_computer_is_her_pick_kept_on_the_build(open_by_then, tmp_path, state):
    w = _locked_world(tmp_path, state)
    w.ports.vault_locked = not open_by_then
    b = w.host.plan(ASK, None, words=ASK, this_computer=True)
    assert w.ports.company == [] and "search_queries" in w.local and b["words_local"] is True
    assert b["words_by"]["why"] == "picked" and PICKED in (b["consent"] or {}).get("said", "")
    again = w.host.plan(b["goal"], b["jobs_in"], from_build=b["id"], this_computer=True)
    assert again["words_local"] is True and w.ports.company == []
    assert LOCKED not in json.dumps(b)                               # her pick is never said as a locked vault


def test_a_replan_while_locked_plans_locally_too(tmp_path, state):
    w = _locked_world(tmp_path, state)
    old = w.host.plan(ASK, None, words=ASK)
    got = w.host.plan(old["goal"], old["jobs_in"], from_build=old["id"])
    assert "vault_ask" not in got and got["words_by"]["why"] == "locked" and w.ports.company == []
    w.ports.vault_locked = False
    b = w.host.plan(old["goal"], old["jobs_in"], from_build=old["id"])
    # D251: a re-plan holds no ask of hers, so its loop turn stays here; the plan's own words ask goes, as before
    assert b["words_by"]["by"] == "cloud" and _kinds(w) == ["search_queries"]


def test_chat_while_locked_plans_locally_and_says_why(tmp_path, state):
    w = _locked_world(tmp_path, state)
    cards = []
    got = _chat(w)("a bird sightings log", dict(_ctx(), notify=cards.append))
    said = " ".join(cards[0]["card"]["lines"]) if cards else str(got.get("error") or "")
    assert LOCKED in said and w.ports.company == [] and "search_queries" in w.local
    assert len(w.host.store.all()) == 1
    w.ports.vault_locked = False
    _apps_first(w)                                   # D251: her company's loop turn chooses the app path
    got = _chat(w)("a bird sightings log", _ctx(conv="d"))
    assert _kinds(w) == [LOOP_KIND, "search_queries"]
    said = str(got.get("error") or got.get("said") or "")
    assert WORDS_LINE in said                                        # her company's part is said in chat too


def test_a_guest_turn_learns_nothing_new(tmp_path, state):
    w = _locked_world(tmp_path, state)
    got = _chat(w)("a bird sightings log", _ctx(mine=False))
    said = str(got.get("error") or "")
    assert "vault" not in said.lower() and "key" not in said.lower()
    assert "This was not asked in your own chat, so your cloud model was not used" in said
    assert w.ports.company == []


# -- the page path, through the Core's own route ---------------------------------------------------------------------

def test_the_route_answers_201_with_the_locked_line(tmp_path, state):
    from unittest import mock
    from puffpai_core.api.groups import toolsmith as route_mod
    w = _locked_world(tmp_path, state)
    body = {"goal": ASK, "jobs": [{"name": "Bird sightings", "does": ASK}], "words": ASK}
    fn = getattr(route_mod.toolsmith_plan, "__wrapped__", route_mod.toolsmith_plan)    # the route's own body, no auth
    with mock.patch.object(route_mod, "service", lambda: w.host):
        with w.app.test_request_context("/v1/toolsmith/plan", method="POST", json=body):
            resp, code = fn()
        data = resp.get_json()
        assert code == 201 and data["words_by"]["why"] == "locked" and w.ports.company == []
        with w.app.test_request_context("/v1/toolsmith/plan", method="POST", json=dict(body, this_computer=True)):
            resp, code = fn()
        assert code == 201 and resp.get_json()["words_by"]["why"] == "picked" and w.ports.company == []


# -- the terminal's /build: no question first, one plan ----------------------------------------------------------------

class _Api:
    def __init__(self):
        self.calls = []

    def call(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, json.loads(json.dumps(body)) if body is not None else None))
        if path == "/v1/toolsmith/plan":
            return 201, {"id": "b1", "said": LOCKED}
        return 200, []


def test_terminal_build_plans_at_once_while_locked():
    api = _Api()
    out = io.StringIO()
    chat = termchat.Chat(api, read_line=lambda p="": "", read_hidden=lambda p="": "",
                         open_url=lambda u: None, sleep=lambda s: None,
                         look=termchat.Look(out, env={}, tty=lambda s: False, vt_on=lambda s: False))
    chat.cmd_build(ASK)
    assert len([c for c in api.calls if c[1] == "/v1/toolsmith/plan"]) == 1
    assert not any(c[1] == "/v1/vault/unlock" for c in api.calls)
    assert LOCKED in out.getvalue()                                  # the locked line is shown in the terminal


# -- the PIN never reaches a record, a log or a model ----------------------------------------------------------------

def test_the_pin_is_in_no_log_record_or_model_input(tmp_path, state, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    w = _locked_world(tmp_path, state)
    inputs = []
    real_brain = w.ports.brain
    w.ports.brain = lambda system, user: inputs.append(system + user) or real_brain(system, user)
    ask = _chat(w)
    ask("a bird sightings log", _ctx())
    w.host.plan(ASK, None, words=ASK, this_computer=True)
    w.ports.vault_locked = False                     # she unlocks on her page: the PIN goes only to the unlock route
    ask("a bird sightings log", _ctx(conv="d"))
    w.host.plan(ASK, None, words=ASK)
    texts = [r.getMessage() for r in caplog.records] + [capsys.readouterr().err] + inputs
    texts += [s["body"].decode() for s in w.ports.company]
    texts += [p.read_text(encoding="utf-8", errors="replace") for p in state.rglob("*") if p.is_file()
              and p.suffix in (".json", ".log", ".jsonl", ".txt")]
    assert inputs and w.ports.company and not any(PIN in t for t in texts)


# -- round 2: the 20 second edge. One deadline decides whose words are used, and the record says that same one --------------

def _clocked(tmp_path, state, late_s):
    w = _world(tmp_path, state)
    _cloud(w)
    clock = [1000.0]
    w.host._now = lambda: clock[0]
    answer = w.ports.answer

    def slow(kind):                                  # her company answers *late_s* seconds after it was asked
        clock[0] += late_s
        return answer(kind)
    _apps_first(w, slow)                             # D251: its loop turn (at once) chooses the app path
    return w


def _searched(b):
    return " ".join(str(q) for q in b.get("github_searches") or []).lower()


def test_a_late_company_answer_is_not_used_and_the_card_says_so(tmp_path, state):
    late = cloud_words.answer_by(cloud_words.QUERIES) + 1          # past it: Toolsmith would have gone on without it
    w = _clocked(tmp_path, state, late)
    b = w.host.plan(ASK, None, words=ASK)
    assert _kinds(w) == [LOOP_KIND, "search_queries"]               # one send of the ask, no second try
    assert "search_queries" in w.local                              # this computer's model answered instead
    assert "owls" in _searched(b) and "birding" not in _searched(b)
    line = "Anthropic did not answer in time, so the model on this computer chose the search words and topics for this plan."
    assert b["words_by"]["by"] == "local" and b["words_by"]["why"] == "slow" and b["words_by"]["line"] == line
    assert line in (b["consent"] or {}).get("said", "")
    assert cloud_words.CLOUD_LINE.format(company="Anthropic") not in json.dumps(b)


def test_a_company_answer_in_time_is_used_and_the_card_says_the_company_chose(tmp_path, state):
    w = _clocked(tmp_path, state, cloud_words.answer_by(cloud_words.QUERIES) - 1)
    b = w.host.plan(ASK, None, words=ASK)
    assert _kinds(w) == [LOOP_KIND, "search_queries"] and "search_queries" not in w.local
    assert "birding" in _searched(b) and "owls" not in _searched(b)
    assert b["words_by"]["by"] == "cloud"
    assert WORDS_LINE in (b["consent"] or {}).get("said", "")


def test_the_deadline_leaves_this_computer_room_inside_toolsmiths_wait():
    from puffpai_core.zone3.toolsmith import find
    assert cloud_words.answer_by(cloud_words.QUERIES) + cloud_words.LOCAL_ROOM_S <= find.ASK_S
    assert cloud_words.answer_by(cloud_words.TOPICS) == cloud_words.TIMEOUT_S == 20.0   # waited for whole: as before


# -- round 3: her company is named only for answers that were used, and only for the kinds it answered ---------------------

@pytest.mark.parametrize("reply", ["Sure! Here are some words.", {"queries": []}, {"queries": [7, None, ""]},
                                   {"words": ["birding"]}])
def test_an_unusable_company_answer_is_not_credited(reply, tmp_path, state):
    from test_d241_cloud_plan_words import _company_reply
    w = _world(tmp_path, state)
    _cloud(w)
    w.ports.answer = lambda kind: _company_reply(reply)
    _apps_first(w)                                   # D251: its loop turn chooses the app path, so the words ask is hers
    b = w.host.plan(ASK, None, words=ASK)
    # D248 item 6: not used, and this computer's model answers the same ask (it used to be the job's own words)
    line = ("Anthropic's answer could not be used, so the model on this computer chose the search words and topics for "
            "this plan.")
    asked = [k for k in w.local if not k.startswith("You are Toolsmith")]   # D249: the ask loop's own asks, here
    assert _kinds(w) == [LOOP_KIND, "search_queries"] and asked == ["search_queries"]   # one send; then here, once
    assert b["words_by"] == {"by": "local", "company": "Anthropic", "asks": 0, "why": "unusable", "line": line}
    assert line in (b["consent"] or {}).get("said", "") and "Anthropic chose" not in json.dumps(b)


# -- round 4: credit comes from the words really used, after every screen (the Finder decides; the card reads it) ------



def _plan_with(w, answer, *, setup=False, two=False):
    from test_d241_cloud_plan_words import _company_reply
    w.ports.answer = lambda kind: _company_reply(answer(kind))
    _apps_first(w)                                   # D251: its loop turn chooses the app path; *answer* is the words'
    if setup:
        return _setup_plan(w)
    return w.host.plan(GOAL if two else ASK, [dict(j) for j in JOBS] if two else None, words=GOAL if two else ASK)


def test_P1c_words_the_screen_drops_are_not_credited(tmp_path, state):
    w = _world(tmp_path, state)
    _cloud(w)
    b = _plan_with(w, lambda kind: {"queries": ["12345", "@@@ ###", "555-0100"]})
    # D248 (item 6): nothing of it passes the Core's screen, so this computer's model answers that ask instead
    assert b["github_searches"][0] == "owls" and "search_queries" in w.local
    line = ("Anthropic's answer could not be used, so the model on this computer chose the search words and topics for "
            "this plan.")
    assert b["words_by"]["line"] == line and b["words_by"]["asks"] == 0 and "Anthropic chose" not in json.dumps(b)


def test_P1d_one_job_by_her_company_one_by_the_jobs_own_words(tmp_path, state):
    w = _world(tmp_path, state)
    _cloud(w)
    n = [0]

    def answer(kind):
        n[0] += 1
        return {"queries": ["birding", "bird log"]} if n[0] == 1 else "nope"
    b = _plan_with(w, answer, two=True)
    assert b["words_by"]["line"] == ("Anthropic chose some of the search words. Anthropic's answer could not be used, so "
                                     "the model on this computer chose some of the search words for this plan.")


def test_P1e_topics_this_computer_gave_are_said_as_its_own(tmp_path, state):
    w = _world(tmp_path, state)
    _cloud(w)
    b = _plan_with(w, lambda kind: {"queries": ["birding", "bird log"]} if kind == "search_queries" else "nope", setup=True)
    assert b["knowledge_plan"]["topics"] == ["owl calls"]                   # all of them from this computer's model
    assert b["words_by"]["line"] == ("Anthropic chose the search words. Anthropic's answer could not be used, so the "
                                     "model on this computer chose the topics for this plan.")
    assert b["words_by"]["asks"] == 2 and "Anthropic for the search words" in b["card"]["sentence"]


C, L_, O = cloud_words.BY_CLOUD, cloud_words.BY_LOCAL, cloud_words.BY_OWN


@pytest.mark.parametrize("kind, name", [(cloud_words.QUERIES, "search words"), (cloud_words.TOPICS, "topics")])
@pytest.mark.parametrize("whos, why, line", [
    ([C, C], "", "Anthropic chose the {n} for this plan, from your goal and each job's name and what it does. Everything "
                 "else of this plan ran on this computer."),
    ([C, L_], "busy", "Anthropic chose some of the {n}. Anthropic was busy, so the model on this computer chose some of "
                      "the {n} for this plan."),
    ([L_, L_], "busy", "Anthropic was busy, so the model on this computer chose the search words and topics for this "
                       "plan."),                                 # only this computer: D241's own words, as before
    ([O, O], "", "Anthropic's answer could not be used, so the job's own words were used for the {n} for this plan."),
    ([L_, O], "", "Anthropic's answer could not be used, so the model on this computer chose some of the {n}, and the "
                  "job's own words were used for some of the {n} for this plan."),
], ids=["company all", "company some, local some", "local all", "own words all", "local some, own words some"])
def test_each_combination_is_said_as_it_was_used(kind, name, whos, why, line):
    rec = {"cloud": whos.count(C) or 1, "why": why, "company": "Anthropic", "cap": 5, "out": {kind: whos}}
    assert cloud_words.said(rec)["line"] == line.format(n=name)


def test_a_page_replan_of_an_unknown_build_says_a_true_line(tmp_path, state):
    w = _world(tmp_path, state)
    _cloud(w)
    b = w.host.plan(ASK, [{"name": "Bird sightings", "does": ASK}], from_build="20991231-000000-abcdef")
    assert w.ports.company == []
    assert b["words_by"]["line"] == ("Toolsmith could not tell that you asked for this plan yourself on your own device, "
                                     "so Anthropic was sent nothing and the model on this computer chose the search "
                                     "words and topics.")
    assert "own chat" not in json.dumps(b)
