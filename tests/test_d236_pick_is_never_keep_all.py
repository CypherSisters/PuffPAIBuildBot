"""D236: the Core never reads "no list" as "keep all".

What a connect flow keeps is exactly what the abilities card she said Yes to names (its lines, and its ``keep``, both
inside what ``card_sha`` binds her Yes to), whatever any client sends or leaves out, in any order, from any number of
clients. A pick while the card waits closes it and raises one naming only those; a step with no pick goes on with what
the card says; an empty pick, a name not on the list, or a pick after her Yes changes nothing and says so.

Also (D236 part 3): a built-in app or tool is found by the plain names of what it handles, the capitalised words in the
first sentence of its own description ("Word", "Excel", "PowerPoint" find Office files), only when her name IS one of
them. Every name test runs with the working folder set to a temp folder holding decoy folders of those names.
"""

from __future__ import annotations

import json
import random
import secrets

import pytest

from test_d226_connect_flow import (Company, answer, chat_table, flows_for, good_answer, stand_in,  # noqa: F401
                                    to_abilities, toolsmith)
from puffpai_core.connect import integrate, look
from puffpai_core.consent import ConsentError
from puffpai_core.zone2.tools import call

TWO = ["list_items", "get_item"]


def _offer(core, stand_in, tmp_path, answer_obj=None):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    Company(ports, [answer_obj(s.port) if answer_obj else good_answer(s.port)])
    f = flows_for(core, host)
    offer = to_abilities(core, f, s.port)
    assert offer["outcome"] == "abilities", offer
    return f, offer, s


def _staged(core, got):
    assert got["outcome"] == "install", got
    return list(core.packages._pending[got["card"]["consent_id"]].manifest["abilities"]["tools"])


def _says(core, cid, names):
    """The names the card she saw lists, one line per ability ("<name>: ..."), and its bound ``keep``."""
    card = core.consent.get(cid)["card"]
    listed = [ln.split(":", 1)[0] for ln in card["lines"] if ln.split(":", 1)[0] in names]
    assert listed == card["keep"], (listed, card["keep"])
    return listed


# -- the rule, one case at a time -------------------------------------------------------------------------------------
def test_the_first_card_names_all_of_them_and_no_pick_keeps_exactly_those(core, drawbridge, no_brain, stand_in,
                                                                           tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    assert offer["picked"] == TWO and _says(core, offer["card"]["consent_id"], TWO) == TWO
    assert integrate.KEEPS_ALL.format(names="list_items, get_item") in offer["card"]["lines"]
    answer(core, offer)
    assert _staged(core, f.advance(offer["id"])) == TWO


@pytest.mark.parametrize("pick,said", [([], "named no ability"), (["delete_all"], "delete_all is not on the card"),
                                       (["list_items", "delete_all"], "delete_all is not on the card"),
                                       ("list_items", "named no ability"), ([3], "named no ability"),
                                       (["list_items", 3], "is not on the card")])
def test_an_empty_or_unknown_pick_changes_nothing_and_says_so(core, stand_in, tmp_path, pick, said):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    got = f.advance(offer["id"], pick=pick)
    assert got["outcome"] == "abilities" and said in got["line"] and "nothing changed" in got["line"]
    assert got["card"]["consent_id"] == offer["card"]["consent_id"] and got["picked"] == TWO
    assert core.consent.get(offer["card"]["consent_id"])["status"] == "pending"


def test_a_pick_after_her_yes_is_refused_and_the_card_she_said_yes_to_is_kept(core, drawbridge, no_brain, stand_in,
                                                                               tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    answer(core, offer)
    got = f.advance(offer["id"], pick=["get_item"])
    assert got["outcome"] == "abilities" and got["line"].startswith("You already said Yes to the card that keeps: ")
    assert [r for r in core.consent.list() if r["scope"]["kind"] == "connect" and r["status"] == "pending"] == []
    assert _staged(core, f.advance(offer["id"])) == TWO


def test_a_pick_naming_exactly_what_the_card_keeps_is_the_same_as_no_pick(core, drawbridge, no_brain, stand_in,
                                                                         tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    same = f.advance(offer["id"], pick=["GET_ITEM", "list_items", "get_item"])     # any order, any case
    assert same["card"]["consent_id"] == offer["card"]["consent_id"]
    answer(core, offer)
    assert _staged(core, f.advance(offer["id"], pick=["get_item", "list_items"])) == TWO


def test_her_yes_on_the_card_a_pick_replaced_is_refused_with_why(core, stand_in, tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    fewer = f.advance(offer["id"], pick=["get_item"])
    assert fewer["line"] == integrate.PICKED.format(names="get_item") and fewer["picked"] == ["get_item"]
    assert _says(core, fewer["card"]["consent_id"], TWO) == ["get_item"]
    assert integrate.KEEPS_SOME.format(names="get_item", left="list_items") in fewer["card"]["lines"]
    with pytest.raises(ConsentError) as err:
        answer(core, offer)                                           # the old card, still on some screen
    assert err.value.message == integrate.REPLACED


def test_she_can_pick_again_before_she_answers_and_only_the_newest_card_counts(core, drawbridge, no_brain, stand_in,
                                                                                tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    one = f.advance(offer["id"], pick=["get_item"])
    both = f.advance(offer["id"], pick=TWO)                           # back to both: a new card, a new Yes
    assert len({offer["card"]["consent_id"], one["card"]["consent_id"], both["card"]["consent_id"]}) == 3
    assert core.consent.get(one["card"]["consent_id"])["status"] == "expired"
    answer(core, both)
    assert _staged(core, f.advance(offer["id"])) == TWO


def test_an_answer_landing_while_a_pick_is_taken_counts_and_the_pick_does_not(core, drawbridge, no_brain, stand_in,
                                                                               tmp_path, monkeypatch):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    answer(core, offer)                                               # her Yes lands...
    real, told = f._answer, []

    def stale(cid):                                                   # ...after the step read the card as waiting
        if not told:
            told.append(cid)
            return "waiting"
        return real(cid)
    monkeypatch.setattr(f, "_answer", stale)
    got = f.advance(offer["id"], pick=["get_item"])
    assert got["line"].startswith("You already said Yes") and told
    assert _staged(core, f.advance(offer["id"])) == TWO


def test_an_abilities_card_from_before_d236_is_asked_again(core, stand_in, tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    rec = f.get(offer["id"])
    core.consent.expire(rec["card"])
    with integrate._LOCK:                                             # a card as the old code raised it: no keep
        rec["card"] = f._raise(rec, "Here is what your bot could do:", ["list_items: x", "get_item: y"])
        f._save(rec)
    old = core.consent.get(rec["card"])
    core.consent.answer(old["consent_id"], "yes", "tap", by="test", card_sha=old["card_sha"])
    again = f.advance(offer["id"])
    assert again["outcome"] == "abilities" and again["line"] == integrate.OLD_CARD
    assert again["card"]["consent_id"] != old["consent_id"] and again["card"]["card"]["keep"] == TWO
    assert not (core.state / "packages" / ".staging").exists() or not any(
        p.name.startswith("connect-") for p in (core.state / "packages" / ".staging").iterdir())


# -- the D228 verifier's three attack sequences, at the Core -----------------------------------------------------------
def test_attack_1_untick_then_go_on_then_yes(core, drawbridge, no_brain, stand_in, tmp_path):
    """A page unticked one and its Go on went with no pick (the slip): nothing is narrowed or widened by it. Her Yes on
    the card she sees keeps what that card names."""
    f, offer, _s = _offer(core, stand_in, tmp_path)
    go = f.advance(offer["id"])                                       # Go on, no pick, card still waiting
    assert go["card"]["consent_id"] == offer["card"]["consent_id"] and go["picked"] == TWO
    fewer = f.advance(offer["id"], pick=["list_items"])               # then "Keep only these"
    again = f.advance(offer["id"])                                    # and Go on again, no pick
    assert again["card"]["consent_id"] == fewer["card"]["consent_id"]
    answer(core, fewer)
    assert _staged(core, f.advance(offer["id"])) == ["list_items"] == _says(core, fewer["card"]["consent_id"], TWO)


def test_attack_2_out_of_order_replies(core, drawbridge, no_brain, stand_in, tmp_path):
    """Two picks; the page sees the older reply last and shows that card. Her Yes on it is refused; on the newest card
    it keeps exactly that card's names. And a Yes that lands before the second pick makes that pick refused."""
    f, offer, _s = _offer(core, stand_in, tmp_path)
    first = f.advance(offer["id"], pick=["list_items"])
    second = f.advance(offer["id"], pick=["get_item"])
    with pytest.raises(ConsentError):
        answer(core, first)                                           # the reply that arrived last, showing an old card
    answer(core, second)
    late = f.advance(offer["id"], pick=["list_items"])                # a client still showing the first card
    assert late["outcome"] == "abilities" and late["line"].startswith("You already said Yes")
    assert _staged(core, f.advance(offer["id"])) == ["get_item"]


def test_attack_2b_yes_before_the_second_pick(core, drawbridge, no_brain, stand_in, tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    first = f.advance(offer["id"], pick=["list_items"])
    answer(core, first)
    late = f.advance(offer["id"], pick=["get_item"])
    assert late["line"].startswith("You already said Yes to the card that keeps: list_items.")
    assert _staged(core, f.advance(offer["id"])) == ["list_items"]


def test_attack_3_two_clients_on_one_flow_one_sending_no_pick(core, drawbridge, no_brain, stand_in, tmp_path):
    """The page picks; chat (or a second page, or starting the same port again) goes on with no pick at any moment."""
    f, offer, s = _offer(core, stand_in, tmp_path)
    page = f.advance(offer["id"], pick=["get_item"])
    chat = f.advance(offer["id"])                                     # the second client, no pick, before her Yes
    assert chat["card"]["consent_id"] == page["card"]["consent_id"] and chat["picked"] == ["get_item"]
    answer(core, page)
    again = f.connect("Stand-in", port=s.port)                        # starting the same port again, after her Yes
    assert _staged(core, again) == ["get_item"]
    assert f.advance(offer["id"])["outcome"] == "install"             # the other client's go on: the same step


# -- randomized: two clients, lost replies, stale cards, her answers at any time ----------------------------------------
def four(port):
    """Four abilities, so a pick has many shapes."""
    got = good_answer(port)
    got["abilities"] += [
        {"name": "show_status", "does": "Says how the stand-in is.", "example": "how is it?", "changes": False,
         "method": "GET", "path": "/status"},
        {"name": "count_items", "does": "Counts the items.", "example": "how many items?", "changes": False,
         "method": "GET", "path": "/items"}]
    return got


def test_randomized_two_clients_never_keep_more_than_the_card_she_said_yes_to(core, stand_in, tmp_path, monkeypatch):
    f, offer, _s = _offer(core, stand_in, tmp_path, four)
    base = f.get(offer["id"])
    names = [a["name"] for a in base["proposal"]["abilities"]]
    assert len(names) == 4
    added: list[list[str]] = []

    class Report:
        items: list = []

        @staticmethod
        def passed():
            return 2

    def write(self, rec, proposal, dest, keep=None):   # what the flow hands the writer (the full-path tests above
        assert keep is not None                        # prove the real writer writes exactly this list)
        added.append([a["name"] for a in proposal["abilities"] if a["name"] in keep])
        return {}
    monkeypatch.setattr(integrate.Flows, "_write_package", write)
    monkeypatch.setattr(integrate, "template_problems", lambda folder: [])
    monkeypatch.setattr("puffpai_core.packages.check.check", lambda folder, start_timeout_s=60: Report())
    monkeypatch.setattr(core.packages, "add", lambda source, adopted=None: {"consent_id": "c_fake_install"})

    rnd = random.Random(236)
    runs, kept_runs, refused_yes = 3000, 0, 0
    for _ in range(runs):
        rec = {k: v for k, v in base.items() if k not in ("picked", "package")}
        rec.update(id=secrets.token_hex(6), card=None, status="active")
        with integrate._LOCK:
            f._abilities_card(rec, names)
        fid = rec["id"]
        seen = {"A": [rec["card"]], "B": [rec["card"]]}               # the cards each client was shown
        yes_cards: list[str] = []
        added.clear()
        for _step in range(rnd.randint(2, 14)):
            act = rnd.random()
            if act < 0.55:                                            # a client takes a step
                who = rnd.choice("AB")
                kind = rnd.random()
                if kind < 0.35:
                    pick = None
                elif kind < 0.75:
                    pick = rnd.sample(names, rnd.randint(1, 4))
                elif kind < 0.85:
                    pick = []
                else:
                    pick = rnd.sample(names, rnd.randint(0, 2)) + ["drop_everything"]
                try:
                    got = f.view(fid) if rnd.random() < 0.15 else f.advance(fid, pick)
                except look.Refused:                                  # her No ended it and its folder went
                    break
                if rnd.random() < 0.3:                                # the reply was lost
                    continue
                if got.get("card"):
                    seen[who].append(got["card"]["consent_id"])
                if got["outcome"] in ("install", "ended"):
                    break
            else:                                                     # she answers a card she can see
                now = f.get(fid)                                      # Your turn shows the card the flow waits on
                shown_cards = ([now["card"]] if now and now.get("card") else []) + seen["A"] + seen["B"]
                cid = rnd.choice(shown_cards)
                rec_card = core.consent.get(cid)
                if rec_card is None:                                  # the stand-in install card: not hers to see
                    continue
                word = "yes" if rnd.random() < 0.85 else "no"
                try:
                    core.consent.answer(cid, word, "tap", by="test",
                                        card_sha=rec_card["card_sha"] if word == "yes" else None)
                    if word == "yes":
                        yes_cards.append(cid)
                except ConsentError:
                    refused_yes += 1
        assert len(added) <= 1 and len(yes_cards) <= 1, (added, yes_cards)
        if added:
            kept_runs += 1
            assert len(yes_cards) == 1, yes_cards                     # at most one abilities card can take her Yes
            card = core.consent.get(yes_cards[0])["card"]
            listed = [ln.split(":", 1)[0] for ln in card["lines"] if ln.split(":", 1)[0] in names]
            assert added[0] == listed == card["keep"], (added[0], listed, card["keep"])
            now = f.get(fid)                                          # gone when a later step found no install card
            assert now is None or now["picked"] == added[0]
    assert kept_runs > 600 and refused_yes > 200, (kept_runs, refused_yes)


# -- chat: "go on" goes on with the card; names raise it again for only those -------------------------------------------
def test_chat_go_on_with_no_names_goes_on_with_the_card_and_names_raise_it_again(core, drawbridge, no_brain, stand_in,
                                                                                tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    ctx = {"ask": lambda q: pytest.fail("a flow under way asks nothing here")}
    only = call(chat_table(core, f), "connect_thing", {"what": "Stand-in", "pick": ["get_item"]}, ctx)
    assert only["ok"] and only["result"]["said"].startswith(integrate.PICKED.format(names="get_item"))
    assert "Yes: Toolsmith writes this connection with only these: get_item. Left out: list_items." in \
        only["result"]["card"]["lines"]
    go = call(chat_table(core, f), "connect_thing", {"what": "Stand-in"}, ctx)
    assert go["result"]["outcome"] == "abilities" and "That card keeps: get_item." in go["result"]["said"]
    answer(core, f.view(offer["id"]))
    done = call(chat_table(core, f), "connect_thing", {"what": "Stand-in", "pick": []}, ctx)   # "go on", no names
    assert done["result"]["outcome"] == "install", done
    assert list(core.packages._pending[f.get(offer["id"])["card"]].manifest["abilities"]["tools"]) == ["get_item"]


# -- the route: a pick of any shape goes to the flow; a read gives the list --------------------------------------------
def test_the_route_refuses_a_pick_that_is_not_a_list_and_a_read_carries_the_list(core, stand_in, tmp_path):
    f, offer, _s = _offer(core, stand_in, tmp_path)
    client = core.app.test_client()
    device = {"Authorization": f"Bearer {core.tokens.issue_device('her laptop')}"}
    bad = client.post("/v1/connect", json={"id": offer["id"], "pick": "list_items"}, headers=device)
    assert bad.status_code == 202 and "nothing changed" in bad.json["line"]
    assert bad.json["card"]["consent_id"] == offer["card"]["consent_id"]
    got = client.get(f"/v1/connect/{offer['id']}", headers=device)
    assert got.status_code == 202 and got.json["picked"] == TWO
    assert [a["name"] for a in got.json["abilities"]] == TWO


# -- part 3: the plain names of what a built-in handles ----------------------------------------------------------------
DECOYS = ("Word", "Excel", "PowerPoint", "office", "ComfyUI", "Settings", "Notes")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Her home folder as the working folder, with folders named like the programs (no puffpai.json in any)."""
    here = tmp_path / "home"
    for name in DECOYS:
        (here / name).mkdir(parents=True, exist_ok=True)
        (here / name / "DECOY.txt").write_text("decoy", encoding="utf-8")
    monkeypatch.chdir(here)
    return here


def test_product_words_are_the_capitalised_words_of_the_first_sentence_only():
    office = json.loads((integrate.TEMPLATE.parents[1] / "packages" / "office" / "puffpai.json").read_text("utf-8"))
    assert integrate.product_words(office["description"]) == {"word", "excel", "powerpoint"}
    assert integrate.product_words("Counts the words in your files. Open it in Settings.") == set()
    counter = {"kind": "tool", "description": "Counts the words in your Notes."}
    assert not integrate.product_named("Word", counter) and not integrate.product_named("words", counter)
    assert integrate.product_named("my Notes", counter)
    assert not integrate.product_named("Notes", {**counter, "kind": "ui"})       # only an app or a tool


@pytest.mark.parametrize("said", ["connect Word", "my Excel", "PowerPoint", "word", "Power Point", "the Word"])
def test_word_excel_and_powerpoint_reach_the_office_files_card(core, drawbridge, home, said):
    got = flows_for(core).connect(said)
    assert got["outcome"] == "in_store" and got["package"] == "office", got
    if got["card"] is not None:
        assert core.consent.get(got["card"]["consent_id"])["scope"] == {"kind": "package", "target": "office"}
        assert "DECOY" not in json.dumps(got["card"])
    assert all((home / n / "DECOY.txt").is_file() for n in DECOYS)


@pytest.mark.parametrize("said", ["word counter", "words", "my word list", "Wordle", "Excel sheets", "Settings",
                                  "Notes", "Home"])
def test_word_inside_other_words_does_not_take_the_ask(core, home, said):
    got = flows_for(core).connect(said)
    assert got["outcome"] == "need_port", (said, got)


@pytest.mark.parametrize("said", ["comfyui", "Comfy UI", "my ComfyUI"])
def test_comfyui_still_finds_comfyui(core, drawbridge, home, said):
    got = flows_for(core).connect(said)
    assert got["outcome"] == "in_store" and got["package"] == "comfyui", got
