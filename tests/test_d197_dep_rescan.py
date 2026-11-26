"""D197 (09 follow-up 9.2): what a try's install steps bring in is scanned by the Core before the try's own code first
runs. A finding sets the try aside through the job's ONE hold card, listing package, file, line and the plain
sentence; her Yes binds those files' bytes; nothing of the app's own code runs before her answer.

The "installed" package is inert text the test writes where pip would put it. It is never imported or run: the
command the try asks for only prints, and every hostile sample is refused before it starts.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from puffpai_core.consent import card_view
from puffpai_core.zone3.toolsmith_host import dep_scan
from puffpai_core.zone3.toolsmith_host.allowlist import Plan
from test_i3b_bridge_cards import held_core  # noqa: F401  (the real Core with Drawbridge holds)
from test_i4b_build_flow import _held_build, _held_try
from toolsmith_fakes import make_venv

B64 = "cHJpbnQoJ2hlbGxvJyk="
EVIL = f'import base64\nexec(base64.b64decode("{B64}"))\n'
EVIL2 = f'import base64\n\nexec(base64.b64decode("{B64}"))\n'
REF = "github:example/news-board"
OTHER = "github:example/hello-page"


def _not_run(got: dict) -> bool:
    return not got.get("ok") and "exit" not in got and "pid" not in got


def _install_then_run(world, link, jid: str, ref: str, evil: str | None) -> tuple[str, dict, Path]:
    """Open, download, check, make the try's own Python (an install step), put *evil* where pip would have put a
    package (or nothing), then ask to run the app's own code."""
    _app, _core, host, _ports = world
    o = link.try_open(jid, ref)
    assert link.try_download(o["try_id"])["ok"]
    assert link.try_check(o["try_id"])["ok"]
    make_venv(link, o["try_id"])
    folder = host.trials._tries[o["try_id"]].folder
    if evil is not None:
        pkg = folder / ".venv" / "Lib" / "site-packages" / "evilpkg"
        pkg.mkdir(parents=True, exist_ok=True)
        (pkg / "__init__.py").write_text(evil, encoding="utf-8")
    assert link.try_write(o["try_id"], "p.py", "print('the app')\n")["ok"]
    return o["try_id"], link.try_run(o["try_id"], {"program": "python", "args": ["p.py"]}), folder


def _card_text(core, cid: str) -> str:
    rec = core.consent.get(cid)
    view = card_view(rec["card"], False)
    return view["title"] + " " + " ".join(view["lines"])


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_finding_in_installed_code_sets_the_try_aside_and_her_yes_binds_those_bytes(held_core, state):
    app, core, host, ports = held_core
    ports.held = set()                                       # both downloads pass Drawbridge's own check
    b, link = _held_build(held_core)
    jid = b["jobs"][0]["id"]
    try_id, got, folder = _install_then_run(held_core, link, jid, REF, EVIL)
    assert _not_run(got) and got.get("held") is True, got
    assert "lines Drawbridge wants you to look at" in got["said"] and "couldn't check" not in got["said"]
    assert not folder.exists(), "the try ended: its folder, with what install steps brought in, is gone"
    assert host.trials._ended.get(try_id), "later calls of this try are told it ended"
    early = link.holds_ask(jid)                              # the other app, fully checked, is tried first
    assert early["consent_id"] == "" and early.get("not_yet")
    assert _held_try(link, jid, OTHER)["ok"]
    card = link.holds_ask(jid)
    text = _card_text(core, card["consent_id"])
    assert "Drawbridge found lines it wants you to look at in it" in text
    assert "Its install steps brought in code with lines Drawbridge wants you to look at (1 file)." in text
    assert "evilpkg, __init__.py line 2: it unpacks hidden (encoded) text and runs it" in text
    assert f'The line: exec(base64.b64decode("{B64}"))' in text
    assert "couldn't check" not in text and "can't (too big" not in text
    host.trials.tick_holds(b["id"], card["consent_id"], [REF])
    rec = core.consent.get(card["consent_id"])
    core.consent.answer(card["consent_id"], "yes", card_sha=rec["card_sha"], by="owner")
    assert link.holds_state(jid)["try"] == [REF]
    # Her Yes: the same files, byte for byte, go on.
    _tid, again, _f = _install_then_run(held_core, link, jid, REF, EVIL)
    assert again.get("ok") and again.get("exit") == 0, again


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_changed_bytes_after_her_yes_are_refused_and_never_asked_again(held_core, state):
    app, core, host, ports = held_core
    ports.held = set()
    b, link = _held_build(held_core)
    jid = b["jobs"][0]["id"]
    assert _install_then_run(held_core, link, jid, REF, EVIL)[1].get("held")
    assert _held_try(link, jid, OTHER)["ok"]
    card = link.holds_ask(jid)
    host.trials.tick_holds(b["id"], card["consent_id"], [REF])
    rec = core.consent.get(card["consent_id"])
    core.consent.answer(card["consent_id"], "yes", card_sha=rec["card_sha"], by="owner")
    assert link.holds_state(jid)["try"] == [REF]             # Toolsmith reads her answer, as its loop does
    _tid, got, _f = _install_then_run(held_core, link, jid, REF, EVIL2)
    assert _not_run(got) and "changed after your Yes" in got["said"], got
    _tid, got, _f = _install_then_run(held_core, link, jid, REF, EVIL)     # her Yes is used up for this job
    assert _not_run(got) and "one card" in got["said"], got
    assert link.holds_ask(jid)["consent_id"] == ""


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_her_no_leaves_it_skipped(held_core, state):
    app, core, host, ports = held_core
    ports.held = set()
    b, link = _held_build(held_core)
    jid = b["jobs"][0]["id"]
    assert _install_then_run(held_core, link, jid, REF, EVIL)[1].get("held")
    assert _held_try(link, jid, OTHER)["ok"]
    card = link.holds_ask(jid)
    core.consent.answer(card["consent_id"], "no", by="owner")
    assert link.holds_state(jid)["try"] == []
    _tid, got, _f = _install_then_run(held_core, link, jid, REF, EVIL)
    assert _not_run(got) and "one card" in got["said"], got


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_clean_installs_run_and_are_scanned_once(held_core, state):
    app, core, host, ports = held_core
    ports.held = set()
    b, link = _held_build(held_core)
    jid = b["jobs"][0]["id"]
    try_id, got, folder = _install_then_run(held_core, link, jid, REF, None)
    assert got.get("ok") and got.get("exit") == 0, got
    rec = host.trials._tries[try_id]
    assert isinstance(rec.deps, dep_scan.DepState) and not rec.deps.dirty and rec.deps.held == []
    read = len(rec.deps.seen)
    assert link.try_run(try_id, {"program": "python", "args": ["p.py"]})["ok"]
    assert len(rec.deps.seen) == read, "nothing new: no second read"
    # A package that turns up later (an install the app itself did) is scanned at the next command.
    pkg = folder / "node_modules" / "late"
    pkg.mkdir(parents=True)
    (pkg / "index.js").write_text(f'eval(atob("{B64}"));\n', encoding="utf-8")
    got = link.try_run(try_id, {"program": "python", "args": ["p.py"]})
    assert _not_run(got) and got.get("held"), got


#: D222: a Node.js install's files as this computer writes their paths (the Core plans with real paths, and a backslash
#: is a letter of a file name on Linux and a Mac, never a folder break).
NODE, NPM, NPX = ((r"C:\node\node.exe", r"C:\node\node_modules\npm\bin\npm-cli.js", r"C:\node\node_modules\npm\bin\npx-cli.js")
                  if os.name == "nt" else
                  ("/node/bin/node", "/node/lib/node_modules/npm/bin/npm-cli.js", "/node/lib/node_modules/npm/bin/npx-cli.js"))


def _plan(kind: str, *argv: str) -> Plan:
    return Plan(kind=kind, argv=list(argv), cwd=Path("."), line=" ".join(argv))


@pytest.mark.parametrize("plan,installs", [
    (_plan("venv"), True),
    (_plan("run", r"C:\a\.venv\Scripts\python.exe", "-m", "pip", "install", "-r", "requirements.txt"), True),
    (_plan("run", "/a/.venv/bin/python", "-m", "pip", "--disable-pip-version-check", "install", "flask"), True),
    (_plan("run", NODE, NPM, "install"), True),
    (_plan("run", NODE, NPM, "ci", "--ignore-scripts"), True),
    (_plan("run", NODE, NPX, "-y", "pnpm", "install"), True),
    (_plan("run", r"C:\a\.venv\Scripts\python.exe", "p.py"), False),
    (_plan("run", r"C:\a\.venv\Scripts\python.exe", "-m", "flask", "run"), False),
    (_plan("run", r"C:\a\.venv\Scripts\python.exe", "setup.py", "install"), False),
    (_plan("run", NODE, NPM, "run", "build"), False),
    (_plan("run", NODE, "server.js"), False),
    (_plan("compose", "docker", "compose", "up"), False),
])
def test_what_counts_as_an_install_step(plan, installs):
    assert dep_scan.install_step(plan) is installs
