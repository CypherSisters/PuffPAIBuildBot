"""D231 (address check): which GitHub address in her words is HER project, and what each route then does.

An address counts only on github.com itself (``https://`` or ``http://`` and ``www.`` allowed), not run on from another
host ("notgithub.com", "gist.github.com", "github.com.evil.io", "github.com@evil.io", "user@github.com", a port). What is
added is always built from her own text, in her casing; in chat the model's address is only compared. Two projects in her
words: none is added, one plain line on every route. Her leftover words are never said back.

Every test that takes a name from her runs with the working folder set to a temp folder holding decoy folders named like
the repo, the owner and ``ComfyUI`` (each a real BuildBot package, so a slip would raise an Add card). The clone is a
stand-in that copies a fixture folder: nothing reaches GitHub, no port is contacted.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from conftest import HELLO
from puffpai_core import termchat, wiring
from puffpai_core.packages import fsutil
from puffpai_core.packages.manager import PackageManager
from puffpai_core.zone3.toolsmith import recommend
from test_d231_her_repo import HELLO_URL, PLAIN_URL, Ports
from toolsmith_fakes import World

TWO = "One project at a time. Say which one to add first."
MORE = "I only added the project. If you wanted more done with it, ask once it is added."
CARD = recommend.REPO_CARD_LINE.format(name="hello-tool")
H = [HELLO_URL]

# -- the table: (her words, what repo_in reads) ------------------------------------------------------------------------

TABLE = [
    # her project, in its common forms
    ("github.com/example/hello-tool", H),
    ("https://github.com/example/hello-tool", H),
    ("http://github.com/example/hello-tool", H),
    ("https://www.github.com/example/hello-tool", H),
    ("www.github.com/example/hello-tool", H),
    ("HTTPS://WWW.GITHUB.COM/example/hello-tool", H),
    ("https://github.com/Example/Hello-Tool", ["https://github.com/Example/Hello-Tool"]),      # her casing kept
    ("https://github.com/example/hello-tool.git", H),
    ("https://github.com/example/hello-tool.GIT", H),
    ("https://github.com/example/hello-tool/", H),
    ("https://github.com/example/hello-tool.git/", H),
    ("https://github.com/example/hello-tool.git.git", []),   # D233 (reading form, address minors): refused, never cut
    ("github.com/example/hello_tool.v2", ["https://github.com/example/hello_tool.v2"]),
    # deeper paths, queries and fragments: the project is owner/repo
    ("https://github.com/example/hello-tool/tree/main/src", H),
    ("https://github.com/example/hello-tool/blob/main/README.md.", H),
    ("https://github.com/example/hello-tool?tab=readme-ov-file", H),
    ("https://github.com/example/hello-tool#install", H),
    ("https://github.com/example/hello-tool?u=https://github.com/other/thing", H),
    # in a sentence, in brackets, in quotes
    ("please add https://github.com/example/hello-tool.", H),
    ("add github.com/example/hello-tool.git.", H),
    ("is it https://github.com/example/hello-tool?", H),
    ("https://github.com/example/hello-tool, please", H),
    ("it is here: github.com/example/hello-tool!", H),
    ("(https://github.com/example/hello-tool)", H),
    ("[hello](https://github.com/example/hello-tool)", H),
    ("<https://github.com/example/hello-tool>", H),
    ('"https://github.com/example/hello-tool"', H),
    ("'github.com/example/hello-tool'", H),
    ("`github.com/example/hello-tool`", H),
    ("**github.com/example/hello-tool**", H),
    ("\u201cgithub.com/example/hello-tool\u201d", H),                       # curly quotes
    ("\uff08github.com/example/hello-tool\uff09", H),                       # full-width brackets
    ("add github.com/example/hello-tool\nthanks", H),
    # another host, read as github.com before this fix
    ("notgithub.com/example/hello-tool", []),
    ("https://evilgithub.com/example/hello-tool", []),
    ("gist.github.com/a/1234abcd", []),
    ("https://gist.github.com/a/1234abcd", []),
    ("https://raw.github.com/example/hello-tool/main/x.py", []),
    ("https://api.github.com/repos/example/hello-tool", []),
    ("https://www.www.github.com/example/hello-tool", []),
    ("wwwgithub.com/example/hello-tool", []),
    ("-github.com/example/hello-tool", []),
    ("_github.com/example/hello-tool", []),
    ("1github.com/example/hello-tool", []),
    ("https://github.com.evil.io/example/hello-tool", []),
    ("https://github.com@evil.io/example/hello-tool", []),
    ("https://user@github.com/example/hello-tool", []),
    ("https://user:pw@github.com/example/hello-tool", []),
    ("https://github.com:443/example/hello-tool", []),
    ("github.com:8080/example/hello-tool", []),
    ("git@github.com:example/hello-tool.git", []),
    ("ssh://git@github.com/example/hello-tool", []),
    ("git://github.com/example/hello-tool", []),
    ("ftp://github.com/example/hello-tool", []),
    ("https:/github.com/example/hello-tool", []),
    ("xhttps://github.com/example/hello-tool", []),
    ("https://evil.io/github.com/example/hello-tool", []),
    ("https://evil.io/?u=github.com/example/hello-tool", []),
    ("https://gitlab.com/example/hello-tool", []),
    # look-alike letters in or next to the host
    ("g\u0456thub.com/example/hello-tool", []),                             # Cyrillic i
    ("g\u0131thub.com/example/hello-tool", []),                             # dotless i (case-blind matches "i")
    ("gith\u0443b.com/example/hello-tool", []),                             # Cyrillic u
    ("\uff47ithub.com/example/hello-tool", []),                             # full-width g
    ("github.\u0441om/example/hello-tool", []),                             # Cyrillic c
    ("\u0430github.com/example/hello-tool", []),                            # a Cyrillic letter before it
    ("\u00e9github.com/example/hello-tool", []),                            # a Latin letter before it
    ("github.com/example/hello-to\u043el", []),                             # a Cyrillic o in the repo
    # an owner or repo that is no project
    ("https://github.com/./hello-tool", []),
    ("https://github.com/../hello-tool", []),
    ("https://github.com/example/..", []),
    ("https://github.com/example/.", []),
    ("https://github.com/example/.git", []),
    ("github.com/settings/tokens", []),
    ("github.com/orgs/example", []),
    ("github.com/example/hello-tool@evil", []),
    ("github.com/example/hello-tool%2F..", []),
    ("github.com/" + "a" * 101 + "/hello-tool", []),
    ("github.com/example/" + "r" * 101, []),
    # no host: never a project, and never a folder
    ("github.com/hello-tool", []),
    ("example/hello-tool", []),
    ("hello-tool", []),
    ("ComfyUI", []),
    ("connect my ComfyUI", []),
    (r"C:\Users\x\hello-tool", []),
    ("./hello-tool", []),
    ("the hello tool on github", []),
    # more than one, and the same one twice
    ("github.com/example/hello-tool and github.com/example/plain-code", [HELLO_URL, PLAIN_URL]),
    ("github.com/Example/Hello-Tool and https://github.com/example/hello-tool.git", ["https://github.com/Example/Hello-Tool"]),
]


def test_the_table_is_big_enough():
    assert len(TABLE) >= 40 and len({t for t, _ in TABLE}) == len(TABLE)


@pytest.mark.parametrize("words,expected", TABLE)
def test_repo_in_reads_only_github_com_itself(words, expected):
    assert recommend.repo_in(words) == expected


@pytest.mark.parametrize("words", [t for t, e in TABLE if not e])
def test_no_other_host_is_ever_rewritten_to_github(words):
    """The faults the check found: a wrong host came back as https://github.com/... ."""
    assert recommend.repo_in(f"please add {words} for me") == []
    assert recommend.repo_in(f"add {words} now.") == []


# -- the leftover words ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words", [
    f"Install {HELLO_URL} on this computer.",
    f"Can you add {HELLO_URL} please? Thanks!",
    f"I'd like you to add {HELLO_URL}",
    f"I\u2019d like you to add {HELLO_URL}",
    f"please add this project: {HELLO_URL}",
    f"could you put {HELLO_URL} on my bot",
    f"get the app from github {HELLO_URL} here",
    f"{HELLO_URL}",
    f"I want this repo {HELLO_URL} for me",
])
def test_words_that_only_ask_for_the_add_add_nothing_more(words):
    assert recommend.asked_more(words) is False


@pytest.mark.parametrize("words", [
    f"add {HELLO_URL} and make it dark",
    f"add {HELLO_URL} and set it up to run every morning",
    f"install {HELLO_URL}, then connect it to my calendar",
])
def test_words_that_ask_for_more_say_the_fixed_line(words):
    assert recommend.asked_more(words) is True


# -- the routes -------------------------------------------------------------------------------------------------------

@pytest.fixture
def w(tmp_path, state, drawbridge, monkeypatch):
    plain = tmp_path / "plain-code"
    plain.mkdir()
    (plain / "main.py").write_text("print('hi')\n", encoding="utf-8")
    cloned, copied = [], []

    def fake_clone(self, url):                      # a git clone's stand-in, case-blind, so a wrong casing is SEEN
        cloned.append(url)
        src = {HELLO_URL.lower(): HELLO, PLAIN_URL.lower(): plain}.get(url.lower())
        if src is None:
            raise AssertionError(f"no clone expected of {url}")
        dst = self._new_staging()
        shutil.copytree(src, dst)
        return dst
    monkeypatch.setattr(PackageManager, "_clone", fake_clone)
    real_copy = fsutil.copy_package
    monkeypatch.setattr(fsutil, "copy_package", lambda src, dst: copied.append(Path(src)) or real_copy(src, dst))
    # her home folder as the working folder, with decoys named like the repo, the owner and ComfyUI (D232)
    here = tmp_path / "home"
    here.mkdir()
    for name in ("hello-tool", "Hello-Tool", "example", "ComfyUI", "plain-code"):
        if not (here / name).exists():              # Windows ignores case: one folder for both spellings
            shutil.copytree(HELLO, here / name)
    monkeypatch.chdir(here)
    ports = Ports(tmp_path)
    world = World(tmp_path, state, ports)
    ports.core = world.core
    world.cloned, world.copied, world.home, world.planned = cloned, copied, here, []
    monkeypatch.setattr(world.host, "plan_build", lambda bid: world.planned.append(bid) or world.host.view(bid))
    yield world
    world.host.stop(timeout=10)


def _owner(w):
    return w.app.test_client(), {"Authorization": "Bearer " + w.core.tokens.issue_owner_key()}


def _staged(w):
    st = w.core.packages.staging
    return sorted(p.name for p in st.iterdir()) if st.is_dir() else []


def _pending(w):
    return w.core.consent.list("pending")


def _chat(w, job, words):
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    # D233 (reading form): her own chat turn is marked by her paired device, as Brain.turn marks it
    return ask(job, {"notify": lambda c: None, "her_words": words, "her_device": True})


def _no(w, cid):
    w.core.consent.answer(cid, "no", "tap", None, by="test", card_sha=w.core.consent.get(cid)["card_sha"])
    w.core.packages.wait(cid, timeout_s=20)


def _nothing_added(w):
    assert w.cloned == [] and _pending(w) == [] and _staged(w) == []
    assert not any(str(p).startswith(str(w.home)) for p in w.copied)        # no decoy was read as a folder


BAD = ["notgithub.com/example/hello-tool", "https://evilgithub.com/example/hello-tool", "gist.github.com/a/1234abcd",
       "https://github.com.evil.io/example/hello-tool", "https://github.com@evil.io/example/hello-tool",
       "https://user@github.com/example/hello-tool", "https://github.com:443/example/hello-tool",
       "g\u0456thub.com/example/hello-tool", "git@github.com:example/hello-tool.git"]


@pytest.mark.parametrize("bad", BAD)
def test_another_host_is_added_on_no_route(w, bad):
    c, o = _owner(w)
    r = c.post("/v1/github/code", json={"address": bad}, headers=o)
    assert r.status_code == 400 and "not a GitHub project address" in r.json["error"], r.json
    for body in ({"goal": f"add {bad}"},
                 {"goal": "Add hello-tool from GitHub", "words": f"add {bad}",       # a page that rewrote it: her words win
                  "jobs": [{"name": "hello-tool", "does": "Run hello-tool", "pasted": [HELLO_URL]}]},
                 dict(termchat._plan_body(f"add {bad}"), words=f"add {bad}")):     # the terminal's /build body
        r = c.post("/v1/toolsmith/plan", json=body, headers=o)
        assert r.status_code == 201 and "repo_add" not in r.json, (body, r.json)
    assert "pasted" not in str(termchat._plan_body(f"add {bad}"))
    assert "pasted" not in wiring.chat_job(f"add {bad}")
    got = _chat(w, f"add {bad}", f"add {bad}")
    assert "said" not in got or got["said"] != CARD
    assert w.host.her_repo_in(f"add {HELLO_URL}", f"add {bad}") is None     # the model's good address, her bad one
    _nothing_added(w)


def test_the_added_address_is_built_from_her_text_in_her_casing(w):
    # the model wrote other casing, a .git and a slash: hers is what is fetched
    got = _chat(w, "add https://github.com/EXAMPLE/HELLO-TOOL.git/", "add github.com/example/hello-tool")
    assert got.get("said") == CARD and w.cloned == [HELLO_URL]
    _no(w, _pending(w)[0]["consent_id"])
    # she wrote other casing: her casing is fetched, never the model's
    got = _chat(w, f"add {HELLO_URL}", "please add https://github.com/Example/Hello-Tool.")
    assert got.get("said") == CARD.replace("hello-tool", "Hello-Tool")
    assert w.cloned == [HELLO_URL, "https://github.com/Example/Hello-Tool"]
    _no(w, _pending(w)[0]["consent_id"])
    assert _staged(w) == []


def test_chat_adds_nothing_the_model_named_that_she_did_not_type(w):
    for job, words in [(f"add {HELLO_URL}", "yes, do that one"),                       # an earlier turn's address
                       ("add https://github.com/example/hello-tool-pro", f"add {HELLO_URL}"),
                       (f"add {HELLO_URL}", "add the hello tool from github"),
                       ("add notgithub.com/example/hello-tool", f"add {HELLO_URL}")]:
        got = _chat(w, job, words)
        assert got.get("said") != CARD, (job, words, got)
    assert w.cloned == [] and _pending(w) == []


def test_two_projects_add_none_and_say_one_line_on_every_route(w):
    c, o = _owner(w)
    two = f"add {HELLO_URL} and https://github.com/example/plain-code"
    r = c.post("/v1/github/code", json={"address": f"{HELLO_URL} {PLAIN_URL}"}, headers=o)
    assert r.status_code == 202 and r.json == {"repo_add": True, "ok": False, "line": TWO}
    for body in ({"goal": two, "words": two}, {"goal": "Add hello-tool from GitHub", "words": two,
                                 "jobs": [{"name": "hello-tool", "does": "Run it", "pasted": [HELLO_URL]}]},
                 {"goal": "Add both", "jobs": [{"name": "a", "pasted": [HELLO_URL]}, {"name": "b", "pasted": [PLAIN_URL]}]},
                 dict(termchat._plan_body(two), words=two)):
        r = c.post("/v1/toolsmith/plan", json=body, headers=o)
        assert r.status_code == 202 and r.json == {"repo_add": True, "ok": False, "line": TWO}, (body, r.json)
    assert _chat(w, f"add {HELLO_URL}", two) == {"ok": False, "error": TWO}
    assert _chat(w, "add those two", two) == {"ok": False, "error": TWO}
    # the same project twice is one project
    r = c.post("/v1/toolsmith/plan", json={"goal": f"add {HELLO_URL} (https://github.com/Example/Hello-Tool.git)", "words": f"add {HELLO_URL} (https://github.com/Example/Hello-Tool.git)"},
               headers=o)
    assert r.status_code == 202 and r.json["ok"] is True and w.cloned == [HELLO_URL]
    _no(w, r.json["consent_id"])
    assert w.planned == [] and _staged(w) == []


@pytest.mark.parametrize("words,more", [
    (f"Install {HELLO_URL} on this computer.", False), (f"Can you add {HELLO_URL} please? Thanks!", False),
    (f"I'd like you to add {HELLO_URL}", False), (f"add {HELLO_URL} and make it dark", True)])
def test_her_leftover_words_are_never_said_back(w, words, more):
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": words, "words": words}, headers=o)
    assert r.status_code == 202 and r.json["ok"] is True
    assert r.json["line"] == (f"{CARD} {MORE}" if more else CARD)
    for junk in ("computer", "Thanks", "like", "dark", "rest of what you asked"):
        assert junk not in r.json["line"]
    _no(w, r.json["consent_id"])
    got = _chat(w, f"add {HELLO_URL}", words)                                    # the same line in chat
    assert got["said"] == (f"{CARD} {MORE}" if more else CARD)
    _no(w, _pending(w)[0]["consent_id"])


def test_a_refusal_says_no_more_line_and_leaves_staging_empty(w):
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": f"add {PLAIN_URL} and make it dark", "words": f"add {PLAIN_URL} and make it dark"}, headers=o)
    assert r.status_code == 202 and r.json["ok"] is False
    assert r.json["line"] == recommend.NOT_A_PACKAGE_LINE.format(name="plain-code")
    assert _pending(w) == [] and _staged(w) == []
    r = c.post("/v1/github/code", json={"address": HELLO_URL}, headers=o)       # a No on the card: nothing stays
    assert r.status_code == 202 and r.json["ok"] is True
    _no(w, r.json["consent_id"])
    assert _staged(w) == [] and not (w.core.packages.packages / "hello-tool").exists()


def test_a_bare_word_or_owner_repo_is_never_a_folder(w):
    c, o = _owner(w)
    for words in ("add hello-tool", "connect my ComfyUI", "add example/hello-tool", "add github.com/hello-tool",
                  "add Hello-Tool", "add ./hello-tool"):
        got = _chat(w, words, words)
        assert got.get("said") != CARD, (words, got)
    for goal in ("hello-tool", "ComfyUI", "example/hello-tool", "example"):
        r = c.post("/v1/toolsmith/plan", json={"goal": goal, "words": goal}, headers=o)
        assert r.status_code == 201 and "repo_add" not in r.json, (goal, r.json)
    for address in ("hello-tool", "example/hello-tool", "ComfyUI"):
        r = c.post("/v1/github/code", json={"address": address}, headers=o)
        assert r.status_code == 400, (address, r.json)
    _nothing_added(w)


def test_gitlab_and_local_paths_do_not_use_this_route(w):
    c, o = _owner(w)
    for words in ("add https://gitlab.com/example/hello-tool", r"add C:\Users\x\hello-tool", f"add {w.home / 'hello-tool'}"):
        r = c.post("/v1/toolsmith/plan", json={"goal": words, "words": words}, headers=o)
        assert r.status_code == 201 and "repo_add" not in r.json, (words, r.json)
        assert w.host.her_repo_in(words, words) is None
    _nothing_added(w)
