"""D228: "Connect" on Developer, the connect flow (D226) by clicking.

The block's behavior runs in node (tests/js/d228_connect.test.js) against the reply shapes of
``core/puffpai_core/connect/integrate.py``: the body for each way (never a port for a way with none), the shared card
with no default, the next step only after her answer, the Core's lines as given, and her picks (D236): "Keep only
these" sends exactly the ticked names and shows the card raised again; Yes and Go on send no pick, which the Core reads
as "what the card says"; a lost reply is recovered by reading the flow again. Here: the file loads in both the window
and the dashboard, before the Developer page, and is the first row under "Connect what you already have"; and the
Core's side the page relies on.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from conftest import REPO
from test_d226_connect_flow import Company, answer, flows_for, good_answer, stand_in, to_abilities, toolsmith  # noqa: F401

NODE = shutil.which("node")
WEB = REPO / "packages" / "desktop" / "web"


@pytest.mark.parametrize("page,script,developer", [("window.html", "connectrow.js", "pages/developer.js"),
                                                   ("index.html", "/ui/connectrow.js", "/ui/pages/developer.js")])
def test_both_faces_load_it_before_the_developer_page(page, script, developer):
    html = (WEB / page).read_text(encoding="utf-8")
    assert html.count(f'<script src="{script}"></script>') == 1
    assert html.index(f'"{script}"') < html.index(f'"{developer}"')


def test_it_is_the_first_row_under_connect_what_you_already_have():
    dev = (WEB / "pages" / "developer.js").read_text(encoding="utf-8")
    over = dev[dev.index("async function overview("):dev.index("/* ---- Zone 1: Vault")]
    own = over[over.index('"data-dev": "add-your-own" }, ['):]
    first = own[len('"data-dev": "add-your-own" }, ['):]
    assert first.startswith("window.PuffConnect ? window.PuffConnect.block({ frame: row }) : null,")
    rows = (WEB / "devzones.js").read_text(encoding="utf-8")
    assert rows.index("connect: {") < rows.index('"own-programs": {')


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_row_in_node():
    got = subprocess.run([NODE, "--check", str(WEB / "connectrow.js")], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    got = subprocess.run([NODE, str(REPO / "tests" / "js" / "d228_connect.test.js")], capture_output=True, text=True, timeout=120)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stderr


def test_the_face_line_says_only_what_is_always_true():
    rows = (WEB / "devzones.js").read_text(encoding="utf-8")
    assert 'line: "Say what you already have. Toolsmith looks for a way in." }' in rows
    assert "can write one" not in rows


# -- the Core's side of the abilities step, as the page relies on it ---------------------------------------------------
def _offer(core, stand_in, tmp_path):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    Company(ports, [good_answer(s.port)])
    f = flows_for(core, host)
    offer = to_abilities(core, f, s.port)
    assert offer["outcome"] == "abilities" and [a["name"] for a in offer["abilities"]] == ["list_items", "get_item"]
    return f, offer


def _staged(core, got):
    assert got["outcome"] == "install", got
    return list(core.packages._pending[got["card"]["consent_id"]].manifest["abilities"]["tools"])


def test_while_the_card_waits_every_reply_carries_the_list_and_a_pick_raises_a_card_naming_only_those(
        core, drawbridge, no_brain, stand_in, tmp_path):
    f, offer = _offer(core, stand_in, tmp_path)
    waiting = f.advance(offer["id"])                                    # the page's Go on before her answer
    assert waiting["outcome"] == "abilities" and waiting["card"]["consent_id"] == offer["card"]["consent_id"]
    assert [a["name"] for a in waiting["abilities"]] == ["list_items", "get_item"]
    assert waiting["picked"] == ["list_items", "get_item"]
    fewer = f.advance(offer["id"], pick=["list_items"])                 # D236: the pick closes that card, raises one
    assert fewer["picked"] == ["list_items"] and core.consent.get(offer["card"]["consent_id"])["status"] == "expired"
    seen = f.view(offer["id"])                                          # a page that lost that reply reads it again
    assert seen["outcome"] == "abilities" and seen["picked"] == ["list_items"] and len(seen["abilities"]) == 2
    assert seen["card"]["consent_id"] == fewer["card"]["consent_id"]
    answer(core, fewer)
    assert _staged(core, f.advance(offer["id"])) == ["list_items"]      # no pick: exactly what that card names


def test_after_her_yes_a_step_with_no_pick_keeps_what_the_card_names(core, drawbridge, no_brain, stand_in, tmp_path):
    f, offer = _offer(core, stand_in, tmp_path)
    answer(core, offer)                                                 # the first card names both, by name
    assert "Yes: Toolsmith writes this connection with all of these: list_items, get_item." in offer["card"]["lines"]
    refused = f.advance(offer["id"], pick=[])                           # D236: an empty pick changes nothing
    assert refused["outcome"] == "abilities" and "nothing changed" in refused["line"]
    assert _staged(core, f.advance(offer["id"])) == ["list_items", "get_item"]
