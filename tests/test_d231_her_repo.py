"""D231 fix round: a project SHE names is her choice, so it is still addable while find-and-try is frozen (the default).

Each way she can name one (Developer's GitHub block, chat, Apps > Add and Builder's Ask for something new, and the terminal's
/build) does what ``puffpai add <git url>`` does, in the Core: the Package Manager fetches it, Drawbridge checks it, and its
own "Add <name>?" card asks her Yes. No plan, no try, no box, no company model. A project that is no BuildBot package is
refused with ``add``'s reason in plain words and what she can do. Only her own typed address counts in chat, never one the
model wrote. The clone is a stand-in that copies a fixture folder: nothing reaches GitHub.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from conftest import HELLO
from puffpai_core import wiring
from puffpai_core.packages.manager import PackageManager
from puffpai_core.zone3.toolsmith import recommend
from puffpai_core.zone3.toolsmith.errors import Refused
from toolsmith_fakes import FakePorts, World

HELLO_URL = "https://github.com/example/hello-tool"
PLAIN_URL = "https://github.com/example/plain-code"


class Ports(FakePorts):
    """The fake ports, with the Core's real Package Manager behind ``packages_add``, as the real ports have it."""

    core = None

    def packages_add(self, folder, plan=None, adopted=None, official_only=False, **kw):
        try:
            return self.core.packages.add(str(folder))
        except ValueError as exc:                    # AddError, as ToolsmithPorts.packages_add says it
            raise Refused(" ".join(getattr(exc, "problems", None) or [str(exc)])) from None

    def consent_state(self, cid):
        """A card of the Core's real store (a package's "Add <name>?") as the real ports read it; else the fake's."""
        return self.core.consent.get(cid) or super().consent_state(cid)


@pytest.fixture
def w(tmp_path, state, drawbridge, monkeypatch):
    plain = tmp_path / "plain-code"
    plain.mkdir()
    (plain / "main.py").write_text("print('hi')\n", encoding="utf-8")
    cloned = []

    def fake_clone(self, url):                      # a git clone's stand-in: the fixture folder, into staging
        cloned.append(url)
        src = {HELLO_URL: HELLO, PLAIN_URL: plain}.get(url)
        if src is None:
            raise AssertionError(f"no clone expected of {url}")
        dst = self._new_staging()
        shutil.copytree(src, dst)
        return dst
    monkeypatch.setattr(PackageManager, "_clone", fake_clone)
    ports = Ports(tmp_path)
    world = World(tmp_path, state, ports)
    ports.core = world.core
    world.cloned = cloned
    yield world
    world.host.stop(timeout=10)


def _owner(w):
    return w.app.test_client(), {"Authorization": "Bearer " + w.core.tokens.issue_owner_key()}


def _card(w, cid):
    rec = w.core.consent.get(cid)
    assert rec is not None and rec["status"] == "pending"
    return rec["card"]


def _nothing_else(w):
    assert w.runner.runs == [] and w.host.store.all() == [] and not w.host.trials._tries   # no plan, no build, no try


def test_developer_github_add_is_the_normal_add_with_its_own_card(w):
    c, owner = _owner(w)
    r = c.post("/v1/github/code", json={"address": "github.com/example/hello-tool"}, headers=owner)
    assert r.status_code == 202 and r.json["repo_add"] is True and r.json["ok"] is True, r.json
    assert w.cloned == [HELLO_URL]
    assert r.json["line"] == recommend.REPO_CARD_LINE.format(name="hello-tool")
    assert _card(w, r.json["consent_id"])["title"].startswith("Add ")
    _nothing_else(w)


def test_a_project_that_is_no_package_is_refused_plainly_with_what_she_can_do(w):
    c, owner = _owner(w)
    r = c.post("/v1/github/code", json={"address": PLAIN_URL}, headers=owner)
    assert r.status_code == 202 and r.json["ok"] is False and "consent_id" not in r.json
    assert r.json["line"] == recommend.NOT_A_PACKAGE_LINE.format(name="plain-code")
    assert "A folder of your code" in r.json["line"] and "staging" not in r.json["line"]
    assert w.core.consent.list("pending") == []
    _nothing_else(w)


def test_apps_add_and_ask_for_something_new_add_it_and_say_only_the_project_was_added(w):
    c, owner = _owner(w)
    words = f"add {HELLO_URL} and make it dark"
    body = {"goal": "Add hello-tool from GitHub", "words": words,          # L.addSource's body for her words
            "jobs": [{"name": "hello-tool", "does": f"Run hello-tool, the project at {HELLO_URL}", "pasted": [HELLO_URL]}]}
    r = c.post("/v1/toolsmith/plan", json=body, headers=owner)
    assert r.status_code == 202 and r.json["ok"] is True, r.json
    # her leftover words are never said back (D231 address check): one fixed line instead
    assert r.json["line"].endswith(recommend.ONLY_ADDED_LINE) and "dark" not in r.json["line"]
    assert _card(w, r.json["consent_id"])["title"].startswith("Add ")
    _nothing_else(w)
    # Apps > Add sends words with an address inside them as the goal (L.addSource "describe"): the same add
    w.core.consent.answer(r.json["consent_id"], "no", "tap", None, by="test", card_sha=w.core.consent.get(r.json["consent_id"])["card_sha"])
    r = c.post("/v1/toolsmith/plan", json={"goal": words, "words": words}, headers=owner)
    assert r.status_code == 202 and r.json["ok"] is True, r.json
    assert r.json["line"].endswith(recommend.ONLY_ADDED_LINE) and "dark" not in r.json["line"]
    _nothing_else(w)
    # only the add: words that ask for nothing else say nothing more
    assert recommend.asked_more(f"please add this project: {HELLO_URL}") is False


def test_words_with_no_address_still_plan_as_before(w):
    c, owner = _owner(w)
    w.host._launch = lambda do, build_id: None
    r = c.post("/v1/toolsmith/plan", json={"goal": "a recipe box for my family", "words": "a recipe box for my family"}, headers=owner)
    assert r.status_code == 201 and "repo_add" not in r.json and w.cloned == []


def test_chat_adds_only_the_address_she_typed(w):
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    cards = []
    # D233 (reading form): her own chat turn is marked by her paired device, as Brain.turn marks it
    got = ask(f"add {HELLO_URL}", {"notify": cards.append, "her_words": f"please add {HELLO_URL} for me", "her_device": True})
    assert got["ok"] is True and got["said"] == recommend.REPO_CARD_LINE.format(name="hello-tool")
    assert len(cards) == 1 and cards[0]["card"]["title"].startswith("Add ")
    assert w.cloned == [HELLO_URL]
    _nothing_else(w)


def test_chat_never_adds_an_address_the_model_made_up(w, monkeypatch):
    planned = []
    monkeypatch.setattr(w.host, "plan_build", lambda bid: planned.append(bid) or w.host.view(bid))
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    got = ask(f"add {HELLO_URL}", {"her_words": "add that hello tool from github", "her_device": True})  # no address typed
    # D233 (reading form, address minors): no add, and no plan either: one plain line
    assert w.cloned == [] and planned == [] and got == {"ok": False, "error": recommend.NOT_HERS_LINE}
    assert w.host.her_repo_in(f"add {HELLO_URL}", "add https://github.com/example/other", by="owner") is None


def test_with_tries_on_her_address_is_planned_as_before(w, monkeypatch):
    from puffpai_core.zone3.toolsmith_host import settings as settings_mod
    monkeypatch.setitem(settings_mod.DEFAULTS["budgets"], "tries", 1)
    assert w.host.her_repo_in(f"add {HELLO_URL}", f"add {HELLO_URL}") is None
    w.host._launch = lambda do, build_id: None
    c, owner = _owner(w)
    r = c.post("/v1/github/code", json={"address": HELLO_URL}, headers=owner)
    assert r.status_code == 201 and "repo_add" not in r.json and w.cloned == []


def test_repo_in_reads_only_what_is_written():
    assert recommend.repo_in("see github.com/Owner/Repo.git, and https://github.com/owner/repo/") == \
        ["https://github.com/Owner/Repo"]
    assert recommend.repo_in("the hello tool on github") == []
    assert Path(HELLO, "puffpai.json").is_file()


def test_setups_project_box_adds_her_project_with_its_own_card(w):
    """D231 (second round): Setup's "a project to use" box is HER naming a project: the same add, once per build."""
    from puffpai_core.wiring import WizardToolsmith
    from puffpai_core.wizard import engine, lines as WL
    ts = WizardToolsmith(w.app)
    ts.host = lambda: w.host
    got = ts.interpret("an emergency prep bot with offline maps", False)
    out = ts.plan(got["build"], f"please use {HELLO_URL}")
    assert out["items"] == [recommend.REPO_CARD_LINE.format(name="hello-tool")] and out.get("repo_add") is True
    assert _card(w, out["consent_id"])["title"].startswith("Add ")
    again = ts.plan(got["build"], HELLO_URL)                      # the step asked twice: still one card
    assert again["items"] == out["items"] and len(w.core.consent.list("pending")) == 1
    b = w.host.store.read(got["build"])
    assert not any(j["plan"].get("recommend") or j["plan"].get("candidates") for j in b.get("jobs") or [])
    assert w.cloned == [HELLO_URL] and not w.host.trials._tries
    # the box: only one project on github.com itself
    for bad in ("git@github.com:example/hello-tool.git", "git://github.com/example/hello-tool",
                "https://github.com:443/example/hello-tool", "https://gitlab.com/example/hello-tool"):
        assert engine.project_problem(bad) == wiring.NOT_GITHUB_LINE, bad
        assert ts.plan(got["build"], bad)["items"] != out["items"]
    assert engine.project_problem(f"{HELLO_URL} and {PLAIN_URL}") == recommend.TWO_REPOS_LINE
    assert engine.project_problem(HELLO_URL) == ""
    assert "tries" not in WL.PROJECT_ADDED and "Yes or No" in WL.PROJECT_ADDED


def test_chat_drops_an_address_only_the_model_wrote_before_any_plan(w, monkeypatch):
    """D231 (second round): the model's address never reaches the plan as her pasted project, so nothing looks it up.
    D233 (reading form, address minors): and no build is planned at all; chat says one plain line."""
    drafted = []
    real = w.host.draft
    monkeypatch.setattr(w.host, "draft", lambda goal, jobs=None, **k: drafted.append((goal, jobs)) or real(goal, jobs, **k))
    monkeypatch.setattr(w.host, "plan_build", lambda bid: w.host.view(bid))
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    said = [ask(f"add the hello tool {HELLO_URL}", {"her_words": "add that hello tool", "her_device": True}),
            ask(f"add the hello tool {HELLO_URL}", {})]                 # no message of hers at all: not her
    assert said == [{"ok": False, "error": recommend.NOT_HERS_LINE}] * 2
    assert drafted == [] and w.cloned == []


def test_her_project_is_asked_for_once_on_every_route(w, monkeypatch):
    """D231 (fourth round): Setup again, a new interpret, the GitHub block and chat: one fetch, one waiting card."""
    from puffpai_core.wiring import WizardToolsmith
    ts = WizardToolsmith(w.app)
    ts.host = lambda: w.host
    first = ts.interpret("an emergency prep bot with offline maps", False)["build"]
    out = ts.plan(first, HELLO_URL)
    asked = recommend.ALREADY_ASKED_LINE.format(name="hello-tool")
    assert ts.plan(ts.again(first), HELLO_URL)["items"] == [asked]
    assert ts.plan(ts.interpret("an emergency prep bot with offline maps", False)["build"], HELLO_URL)["items"] == [asked]
    c, owner = _owner(w)
    r = c.post("/v1/github/code", json={"address": HELLO_URL}, headers=owner)
    assert r.status_code == 202 and r.json["line"] == asked and r.json["consent_id"] == out["consent_id"]
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    assert ask(f"add {HELLO_URL}", {"her_device": True, "her_words": f"add {HELLO_URL}"})["said"] == asked
    assert w.cloned == [HELLO_URL] and len(w.core.consent.list("pending")) == 1
    # on her bot already: said, nothing fetched
    real = w.host.registry.list
    monkeypatch.setattr(w.host.registry, "list", lambda: real() + [{"id": "hello-tool", "origin": f"github:{HELLO_URL}",
                                                                    "status": "running"}])
    r = c.post("/v1/github/code", json={"address": HELLO_URL}, headers=owner)
    assert r.json["line"] == recommend.ALREADY_ON_BOT_LINE.format(name="hello-tool") and w.cloned == [HELLO_URL]
