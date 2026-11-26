"""D238: a build plan's Yes cards wait 12 hours for her; a chat plan card 30 minutes; every other card 10 minutes.

The owner: "I timed out the first build". The setup plan card listed about 23 libraries to tick, and it closed after
10 minutes while she was still reading. Only the Core code that raises a plan's cards gives them a longer life, never
over the store's cap (CARD_LIFE_MAX); the life is kept in the row under its seal, so a restart neither stretches nor
loses it. A fake clock throughout: nothing sleeps, nothing reaches the internet.
"""

from __future__ import annotations

import inspect
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from puffpai_core import wiring
from puffpai_core.consent import store as consent_mod
from puffpai_core.consent.store import CARD_LIFE_MAX, CARD_TTL, CHAT_PLAN_LIFE, ConsentError, ConsentStore
from puffpai_core.zone3.toolsmith_host import store as build_store
from puffpai_core.zone3.toolsmith_host.ports import Ports
from toolsmith_fakes import World

START = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone.utc)
PLAN = {"plan_sha": "ab" * 16}


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


@pytest.fixture
def clock(monkeypatch):
    """The consent store's clock, moved by hand."""
    now = {"t": START}
    monkeypatch.setattr(consent_mod, "_now", lambda: now["t"])

    def at(**kw) -> None:
        now["t"] = START + timedelta(**kw)
    return at


def _plan_card(s: ConsentStore, life=CARD_LIFE_MAX) -> dict:
    return s.ask("package", "toolsmith:b_1", {"build": "b_1", **PLAN}, bound=PLAN, life=life)


def _status(s: ConsentStore, cid: str) -> str:
    return s.get(cid)["status"]


# -- the consent store ---------------------------------------------------------------------------------------------

def test_a_plan_card_from_setup_waits_12_hours(tmp_path, clock):
    s = ConsentStore(tmp_path / "consent.db")
    heard = []
    s.on_answer(heard.append)
    card = _plan_card(s)
    for kw in ({"minutes": 11}, {"hours": 11, "minutes": 59}, {"hours": 12}):
        clock(**kw)
        assert _status(s, card["consent_id"]) == "pending", kw
    assert heard == []
    clock(hours=12, seconds=1)
    assert _status(s, card["consent_id"]) == "expired"
    assert [r["status"] for r in heard] == ["expired"]          # the Toolsmith listener hears it like a No
    with pytest.raises(ConsentError) as e:
        s.answer(card["consent_id"], "yes", card_sha=card["card_sha"])
    assert e.value.code == "expired"


def test_a_plan_card_answered_late_is_still_her_yes(tmp_path, clock):
    s = ConsentStore(tmp_path / "consent.db")
    card = _plan_card(s)
    clock(hours=3)
    rec = s.answer(card["consent_id"], "yes", card_sha=card["card_sha"])
    assert rec["status"] == "granted" and s.granted(card["consent_id"])


def test_every_other_card_still_ends_at_10_minutes(tmp_path, clock):
    s = ConsentStore(tmp_path / "consent.db")
    tool = s.request({"kind": "tool_call", "target": "notes.write"}, {"title": "Let Notes write?"}, False)
    pull = s.request({"kind": "model_pull", "target": "model:qwen3.5:9b"}, {"title": "Download qwen3.5:9b?"}, False)
    host = s.ask("host", "toolsmith:search", {"hosts": ["api.github.com"]})["consent_id"]
    again = s.ask("package", "toolsmith:b_1", {"build": "b_1", **PLAN}, bound=PLAN)["consent_id"]   # no life given
    # a card's own words can't stretch it: only the Core's life= does
    shown = s.request({"kind": "host", "target": "x"}, {"title": "Send?", "life": 43200, "life_s": 43200}, False)
    ids = [tool, pull, host, again, shown]
    clock(minutes=10)
    assert [_status(s, c) for c in ids] == ["pending"] * 5
    clock(minutes=10, seconds=1)
    assert [_status(s, c) for c in ids] == ["expired"] * 5
    assert CARD_TTL == timedelta(minutes=10)


@pytest.mark.parametrize("life", [CARD_LIFE_MAX + timedelta(seconds=1), timedelta(days=7), timedelta(0),
                                  timedelta(seconds=-5), 43200, 43200.0, "12h", True])
def test_no_card_can_ask_for_more_than_the_cap_or_a_life_that_is_not_a_time(tmp_path, life):
    s = ConsentStore(tmp_path / "consent.db")
    with pytest.raises(ValueError):
        _plan_card(s, life=life)
    assert s.list() == []                                       # nothing was raised


def test_the_l1_form_takes_no_life(tmp_path):
    s = ConsentStore(tmp_path / "consent.db")
    with pytest.raises(TypeError):
        s.request({"kind": "host", "target": "x"}, {"title": "Send?"}, False, life=CARD_LIFE_MAX)


def test_the_life_survives_a_reopen_and_never_grows(tmp_path, clock):
    path = tmp_path / "consent.db"
    card = _plan_card(ConsentStore(path))
    short = ConsentStore(path).ask("host", "toolsmith:search", {"hosts": ["api.github.com"]})["consent_id"]
    clock(hours=11)
    again = ConsentStore(path)                                  # the Core started again
    assert _status(again, card["consent_id"]) == "pending"      # its 12 hours kept, not cut to 10 minutes
    assert _status(again, short) == "expired"                   # a 10-minute card is not stretched by the restart
    clock(hours=12, seconds=1)
    assert _status(ConsentStore(path), card["consent_id"]) == "expired"   # counted from when it was raised


@pytest.mark.parametrize("value", [10 ** 9, 600, None])
def test_an_edited_life_voids_the_card(tmp_path, clock, value):
    path = tmp_path / "consent.db"
    s = ConsentStore(path)
    card = _plan_card(s)
    with sqlite3.connect(path) as db:                           # a same-user edit of the file
        db.execute("UPDATE cards SET life_s = ? WHERE id = ?", (value, card["consent_id"]))
    again = ConsentStore(path)
    assert _status(again, card["consent_id"]) == "void"
    with pytest.raises(ConsentError) as e:
        again.answer(card["consent_id"], "yes", card_sha=card["card_sha"])
    assert e.value.code == "void"


def test_a_life_added_to_a_10_minute_card_voids_it_and_is_capped(tmp_path, clock):
    path = tmp_path / "consent.db"
    cid = ConsentStore(path).ask("host", "toolsmith:search", {"hosts": ["api.github.com"]})["consent_id"]
    with sqlite3.connect(path) as db:
        db.execute("UPDATE cards SET life_s = ? WHERE id = ?", (10 ** 9, cid))
    clock(hours=12, seconds=1)
    ConsentStore(path).list()                                   # one sweep
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT status FROM cards WHERE id = ?", (cid,)).fetchone()[0] == "expired"


def test_a_chat_plan_card_waits_30_minutes_and_chat_waits_as_long(tmp_path, clock):
    s = ConsentStore(tmp_path / "consent.db")
    card = _plan_card(s, life=CHAT_PLAN_LIFE)
    clock(minutes=29, seconds=59)
    assert _status(s, card["consent_id"]) == "pending"
    clock(minutes=30, seconds=1)
    assert _status(s, card["consent_id"]) == "expired"
    assert CHAT_PLAN_LIFE == timedelta(minutes=30)
    assert wiring.CHAT_PLAN_WAIT_S == 30 * 60 + 5                # never hours: a chat turn does not hang
    assert inspect.signature(wiring.chat_toolsmith).parameters["wait_s"].default == wiring.CHAT_PLAN_WAIT_S
    assert wiring.CARD_WAIT_S == 10 * 60 + 5                     # a tool's card in chat: as before
    assert "in time" in wiring.CHAT_EXPIRED and "in time" in build_store.NO_ANSWER_LINE


def test_the_ports_pass_the_life_through_to_the_store(tmp_path, clock):
    s = ConsentStore(tmp_path / "consent.db")
    ports = Ports(tmp_path / "state", consent=s)
    long = ports.consent_request("package", "toolsmith:b_1", {"build": "b_1", **PLAN}, False, bound=PLAN,
                                 life=CARD_LIFE_MAX)
    plain = ports.consent_request("host", "toolsmith:search", {"hosts": ["api.github.com"]})
    with pytest.raises(ValueError):
        ports.consent_request("package", "toolsmith:b_1", {"build": "b_1"}, False, life=timedelta(hours=13))
    clock(hours=1)
    assert (_status(s, long), _status(s, plain)) == ("pending", "expired")


# -- the Toolsmith host: which life each plan's cards get ---------------------------------------------------------

@pytest.fixture
def w(tmp_path, state):
    world = World(tmp_path, state)
    world.ports.local_goal = lambda: {"makes": True}            # a make card too (D154), as in test_d189_four_cards
    world.host._launch = lambda do, build_id: None
    yield world
    world.host.stop(timeout=10)


def _planned(w, chat: bool = False, extra: dict | None = None) -> dict:
    job = {"name": "Meal planner", "does": "plans the week's dinners", "sample_ask": "What is for dinner Friday?"}
    b = w.host.store.create("a meals bot", [job], w.host.settings())
    w.host.store.change(b["id"], lambda x: x.update(planning=True, **({"chat": {"conversation": "main", "adds": [],
                                                                               "closed": False}} if chat else {})))
    cands = [{"name": n, "full_name": f"example/{n}", "runtime": "node", "source": "github"}
             for n in ("m-one", "m-two")]
    got = w.host.agent_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": cands}}], **(extra or {})})
    assert got["consent"] and got["parts"]
    return got


@pytest.mark.tries_on                          # D231: its part cards exist only when found apps would be tried
def test_a_plan_from_setup_or_builder_gives_its_cards_12_hours(w):
    got = _planned(w)
    assert w.ports.lives[got["consent"]] == CARD_LIFE_MAX
    assert set(got["parts"]) >= {"tries"}
    assert all(w.ports.lives[cid] == CARD_LIFE_MAX for cid in got["parts"].values())   # the cards opened with it


@pytest.mark.tries_on
def test_a_plan_from_chat_gives_its_cards_30_minutes(w):
    got = _planned(w, chat=True)
    ids = [got["consent"], *got["parts"].values()]
    assert len(ids) > 1 and [w.ports.lives[c] for c in ids] == [CHAT_PLAN_LIFE] * len(ids)


@pytest.mark.tries_on
def test_what_toolsmiths_process_sends_never_picks_the_life(w):
    """The plan body comes from Toolsmith's process (its model's reply): a life or a chat mark in it changes nothing."""
    got = _planned(w, extra={"life": 10 ** 9, "life_s": 10 ** 9, "chat": {"conversation": "main"}})
    assert w.ports.lives[got["consent"]] == CARD_LIFE_MAX
    got = _planned(w, chat=True, extra={"life": 10 ** 9, "life_s": 10 ** 9})
    assert w.ports.lives[got["consent"]] == CHAT_PLAN_LIFE


def test_plan_life_is_the_cores_own_constants():
    from puffpai_core.zone3.toolsmith_host.service import ToolsmithHost
    assert ToolsmithHost.plan_life({}) == CARD_LIFE_MAX
    assert ToolsmithHost.plan_life({"chat": {"conversation": "main"}}) == CHAT_PLAN_LIFE
    assert CARD_LIFE_MAX == timedelta(hours=12)
