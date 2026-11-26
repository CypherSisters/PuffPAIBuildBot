"""D229 (chat side, the owner's test 13): she typed "connect my ComfyUI"; connect_thing failed, and the model then called
the old ``ask_toolsmith``, which started a find-and-try build. Now a connect ask can never start a build:

- on a turn about connecting (a connect word in her words, or a connect flow under way) ``ask_toolsmith`` is not
  offered at all, decided in code from her words;
- each ``connect_thing`` result is a finished plain line to say as given;
- after ``connect_thing`` in a turn (even her No on its first card), and for a job about connecting, ``ask_toolsmith``
  refuses in one plain line and starts nothing;
- ``ask_toolsmith`` still takes books and new apps.

Scripted fake models, fake connect flows. Every test runs in a temp working folder holding a decoy ``ComfyUI`` folder
(the owner's bot runs in her home folder, which has one)."""

from __future__ import annotations

import json

import pytest

from zone2_doubles import ConsentDouble, FakeRuntime, call, make_brain
from puffpai_core.connect.look import Refused
from puffpai_core.zone2 import concierge as cg
from puffpai_core.zone2 import loop
from puffpai_core.zone2.tools import UNKNOWN_TOOL_LINE, ToolTable

NOT_YET = "Nothing answered on port 8188, so nothing was connected yet."


@pytest.fixture(autouse=True)
def decoy(tmp_path, monkeypatch):
    """Her home folder holds a real folder named like the program: it must be neither read nor changed."""
    home = tmp_path / "home"
    (home / "ComfyUI").mkdir(parents=True)
    (home / "ComfyUI" / "keep.txt").write_text("hers", encoding="utf-8")
    monkeypatch.chdir(home)
    yield home
    assert [p.name for p in (home / "ComfyUI").iterdir()] == ["keep.txt"]
    assert (home / "ComfyUI" / "keep.txt").read_text(encoding="utf-8") == "hers"


class Flows:
    """``connect.integrate.Flows``'s shape: each start or step answers *outcome* with *line*, or raises *boom*."""

    def __init__(self, outcome="not_yet", line=NOT_YET, card=None, boom=None, active=()):
        self.outcome, self.line, self.card, self.boom = outcome, line, card, boom
        self._active = list(active)
        self.calls: list = []

    def active(self):
        return list(self._active)

    def connect(self, what, port=None, wants="", way="port"):
        self.calls.append(("connect", what, port))
        if self.boom is not None:
            raise self.boom
        return {"id": "f" * 12, "outcome": self.outcome, "line": self.line, "card": self.card}

    def advance(self, fid, pick=None):
        self.calls.append(("advance", fid, pick))
        return {"id": fid, "outcome": self.outcome, "line": self.line, "card": self.card}


class Smith:
    """The Brain's ``toolsmith(job, ctx)``: records each ask. A build starts only if this is called."""

    def __init__(self):
        self.jobs: list = []

    def __call__(self, job, ctx):
        self.jobs.append(job)
        return {"ok": True, "changed": True, "said": "Toolsmith made a plan."}


def _brain(state, freshtable, script, flows, consent=None):
    rt = FakeRuntime(*script)
    brain, _items, _reg = make_brain(state, freshtable, rt, consent=consent or ConsentDouble(True))
    brain.connect, brain.toolsmith = (lambda: flows) if flows is not None else None, Smith()
    return brain, rt


def _offered(rt, n=0) -> list:
    return [t["function"]["name"] for t in rt.calls[n]["tools"] or []]


def _results(rt) -> list:
    return [m["content"] for c in rt.calls[-1:] for m in c["messages"] if m.get("role") == "tool"]


# -- not offered: decided from her words -----------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["connect my ComfyUI", "Connect my ComfyUI please", "can you integrate comfyui",
                                  "plug in my ComfyUI", "I want my comfyui connected", "connecting comfyui to my bot"])
def test_a_turn_about_connecting_never_offers_the_build_tool(state, freshtable, text):
    brain, rt = _brain(state, freshtable, [{"text": "ok"}], Flows())
    brain.turn(text, personal=True)
    names = _offered(rt)
    assert "connect_thing" in names and "ask_toolsmith" not in names


def test_while_a_flow_is_under_way_go_on_offers_connect_and_a_job_for_that_thing_is_refused(state, freshtable):
    """D229 round two (C): a flow under way no longer hides the build tool on every turn; a job naming its thing is
    refused by name instead."""
    script = [call("ask_toolsmith", job="set up ComfyUI on this computer"), {"text": "ok"}]
    brain, rt = _brain(state, freshtable, script, Flows(active=[{"id": "a" * 12, "what": "ComfyUI"}]))
    brain.turn("go on", personal=True)
    assert "connect_thing" in _offered(rt) and brain.toolsmith.jobs == []
    assert json.loads(_results(rt)[0])["said"].startswith('Nothing was started: a build was not started for "ComfyUI"')


def test_with_no_connect_seam_a_connect_turn_still_offers_no_build_tool(state, freshtable):
    brain, rt = _brain(state, freshtable, [{"text": "ok"}], None)
    brain.turn("connect my ComfyUI", personal=True)
    assert "ask_toolsmith" not in _offered(rt) and "connect_thing" not in _offered(rt)


@pytest.mark.parametrize("text", ["find books on gardening", "add an app for my plants",
                                  "add github.com/owner/repo", "shopping list"])
def test_books_and_new_apps_still_offer_it_and_it_still_works(state, freshtable, text):
    brain, rt = _brain(state, freshtable, [call("ask_toolsmith", job=text), {"text": "Toolsmith made a plan."}], Flows())
    brain.turn(text, personal=True)
    assert "ask_toolsmith" in _offered(rt) and brain.toolsmith.jobs == [text]


def test_its_description_no_longer_invites_a_connect_ask(state):
    c = cg.Concierge(None, state, keep=str, toolsmith=Smith())
    tool = next(t for t in c.core_tools(lambda: None, cg.words("find books on gardening")) if t.name == "ask_toolsmith")
    assert not (cg.words(tool.description) & cg.CONNECT_WORDS)
    assert "books" in tool.description and "new app" in tool.description
    assert "already has" in tool.description                     # it says what it is NOT for, with no tool to chase


# -- the test 13 run, replayed: connect fails, the model reaches for the build tool ------------------------------------
def test_her_test_13_turn_starts_no_build_and_the_line_is_the_flows_own(state, freshtable):
    flows = Flows("not_yet", NOT_YET)
    script = [call("connect_thing", what="ComfyUI"), call("ask_toolsmith", job="Connect my ComfyUI", first=True),
              {"text": NOT_YET}]
    brain, rt = _brain(state, freshtable, script, flows)
    out = brain.turn("connect my ComfyUI", personal=True)
    assert brain.toolsmith.jobs == []                                   # no build started
    told = [json.loads(r) for r in _results(rt)]
    assert told[0] == {"ok": False, "outcome": "not_yet", "said": NOT_YET, "next": cg.CONNECT_END}
    assert told[1] == {"error": UNKNOWN_TOOL_LINE.format(name="ask_toolsmith")}   # not in this turn's table at all
    assert out["text"] == NOT_YET and out["changed"] == []
    assert flows.calls == [("connect", "ComfyUI", None)]


def _table(state, flows, smith, asked=None) -> tuple[cg.Concierge, ToolTable]:
    """A model that somehow has both tools: every core tool, as for a caller with no words (asked None)."""
    c = cg.Concierge(None, state, keep=str, connect=(lambda: flows) if flows is not None else None, toolsmith=smith)
    table = ToolTable()
    for t in c.core_tools(lambda: table, asked):
        table.add(t)
    return c, table


def _run(table, script, answer=True):
    """loop.run with a scripted fake model: each item is the model's next reply."""
    replies = list(script)
    seen: list = []

    def ask_model(messages, specs, _on):
        seen.append([m for m in messages if m.get("role") == "tool"])
        return dict(replies.pop(0)) if replies else {"text": ""}
    got = loop.run([{"role": "user", "content": "x"}], table=table, ask_model=ask_model,
                   to_model=lambda v: json.dumps(v), ctx={"ask": lambda q: answer})
    return got, [json.loads(m["content"]) for m in seen[-1]] if seen else []


def _calls(*pairs) -> list:
    return [{"tool_calls": [{"name": n, "arguments": a}]} for n, a in pairs] + [{"text": "done"}]


@pytest.mark.parametrize("flows,said", [
    (Flows("not_yet", NOT_YET), NOT_YET),
    (Flows("stopped", "Toolsmith could not write a connection."), "Toolsmith could not write a connection."),
    (Flows("ended", "You said No, so nothing was done and nothing was kept."),
     "You said No, so nothing was done and nothing was kept."),
    (Flows(boom=Refused("Port 11434 is your bot's own model.")), "Port 11434 is your bot's own model."),
])
def test_with_both_tools_a_failed_connect_then_the_build_tool_is_refused(state, flows, said):
    smith = Smith()
    _c, table = _table(state, flows, smith)
    assert {"connect_thing", "ask_toolsmith"} <= set(table.names())
    got, told = _run(table, _calls(("connect_thing", {"what": "ComfyUI"}), ("ask_toolsmith", {"job": "ComfyUI"})))
    assert smith.jobs == []
    assert told[0]["said"] == said and told[0]["next"] == cg.CONNECT_END and told[0]["ok"] is False
    assert told[1] == {"ok": False, "started": False, "changed": False, "said": cg.CONNECT_NOT_A_BUILD}
    assert got["changed"] == []


def test_an_error_inside_the_flow_is_a_plain_line_with_none_of_its_words(state):
    smith = Smith()
    _c, table = _table(state, Flows(boom=OSError("C:\\Users\\her\\secret path broke")), smith)
    got, told = _run(table, _calls(("connect_thing", {"what": "ComfyUI"}), ("ask_toolsmith", {"job": "add comfy"})))
    assert told[0] == {"ok": False, "outcome": "error", "next": cg.CONNECT_END,
                       "said": cg.CONNECT_BROKE.format(what='"ComfyUI"')}
    assert "secret" not in json.dumps(told) and smith.jobs == []


def test_her_no_on_the_first_connect_card_still_blocks_the_build_tool(state):
    smith, flows = Smith(), Flows()
    _c, table = _table(state, flows, smith)
    got, told = _run(table, _calls(("connect_thing", {"what": "ComfyUI"}), ("ask_toolsmith", {"job": "anything"})),
                     answer=False)
    assert flows.calls == [] and smith.jobs == []                       # her No: no flow, and no build
    assert told[-1]["said"] == cg.CONNECT_NOT_A_BUILD


def test_a_waiting_step_says_go_on_and_still_blocks_the_build_tool(state):
    smith = Smith()
    flows = Flows("look", "Your Yes on the card in Your turn comes first.", card={"title": "Look?", "lines": ["x"]})
    _c, table = _table(state, flows, smith)
    got, told = _run(table, _calls(("connect_thing", {"what": "ComfyUI", "port": 8188}),
                                   ("ask_toolsmith", {"job": "books on art"})))
    assert told[0]["next"] == cg.CONNECT_WAIT and told[0]["said"].endswith("Then tell me to go on.")
    assert told[1]["said"] == cg.CONNECT_NOT_A_BUILD and smith.jobs == []


@pytest.mark.parametrize("job", ["Connect my ComfyUI", "integrate comfyui with my bot", "plug in my printer",
                                 "an app that connects to my calendar"])
def test_a_job_about_connecting_never_starts_a_build_on_any_turn(state, job):
    smith = Smith()
    _c, table = _table(state, None, smith, asked=cg.words("get comfyui working"))
    assert "ask_toolsmith" in table.names()
    got, told = _run(table, _calls(("ask_toolsmith", {"job": job})))
    assert told[0] == {"ok": False, "started": False, "changed": False, "said": cg.CONNECT_JOB} and smith.jobs == []


def test_the_refusal_lines_read_as_no_claim_so_a_claim_after_them_is_still_caught(state):
    for line in (cg.CONNECT_NOT_A_BUILD, cg.CONNECT_JOB, cg.CONNECT_BROKE.format(what='"x"')):
        assert not loop.claims_work(line) and line.isascii() and "\u2014" not in line
    smith = Smith()
    _c, table = _table(state, Flows(), smith)
    got, _told = _run(table, [{"tool_calls": [{"name": "connect_thing", "arguments": {"what": "ComfyUI"}}]},
                              {"tool_calls": [{"name": "ask_toolsmith", "arguments": {"job": "ComfyUI"}}]},
                              {"text": "I've added ComfyUI for you."}, {"text": "I've added ComfyUI for you."}])
    assert got["text"] == loop.NO_TOOL_LINE                             # the refusal excused no claim
