"""D223 second fix round: ONE name rule (``names.name_problem``) and ONE way a name is shown (``names.shown``) on every
path, and "this computer" for the watch and the proxy means every address this computer has, not only loopback.

Stand-ins on free ports, real child processes, a real proxy. No Docker, no internet, never port 8188.
"""

from __future__ import annotations

import ast
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import HELLO, REPO
from test_d226_connect_flow import chat_table, flows_for, stand_in  # noqa: F401  (stand_in is a fixture)
from z3helpers import send_all, zone
from puffpai_core.connect import integrate, look
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.zone3 import bypass
from puffpai_core.zone3.bypass import Conn, find_bypass, tcp_table
from puffpai_core.zone3.policy import Decision
from puffpai_core.zone3.proxy import Credentials, Proxy
from puffpai_core.zone2.tools import call

PID = "comfy-link"


def with_name(name: str, *, reach: bool = False) -> dict:
    data = json.loads((HELLO / "puffpai.json").read_text(encoding="utf-8"))
    data.update(id=PID, name="Comfy Link")
    data["needs"] = {"hosts": []}
    if reach:
        data["reach"] = {"way": "files", "what": name}
    else:
        data["needs"]["local_services"] = [{"name": name, "port": 9000}]
    return data


REFUSED = ["BuildBot-Core", "PuffPAI_Vault", "Core+", "0", "42", "everything else", "Ollama", "Ollama API", "port 8421",
           "Puff", "Bridge 2", "the Core", "everything on this computer", "Соre", "Ｃｏｍｆｙ",
           "Comfy UI", "Comfy‮IU", "Comfy\nUI", "Comfy UI", "Comfy\tUI", "Your Vault", "all files"]
KEPT = ["ComfyUI", "Stable Diffusion", "n8n", "C++", "LM Studio", "Home-Assistant_2", "Coreline", "Comfy1"]


# -- 1a, 1d: the one rule, for local services and for reach.what ------------------------------------------------------------

@pytest.mark.parametrize("name", REFUSED)
@pytest.mark.parametrize("where", ["local_services", "reach.what"])
def test_one_rule_refuses_these_names_everywhere_in_the_manifest(name, where):
    assert manifest_mod.validate(with_name(name, reach=where == "reach.what")), (where, ascii(name))


@pytest.mark.parametrize("name", KEPT)
@pytest.mark.parametrize("where", ["local_services", "reach.what"])
def test_one_rule_keeps_plain_names(name, where):
    assert manifest_mod.validate(with_name(name, reach=where == "reach.what")) == [], (where, name)


# -- 1b: the look route and the chat tool call the same rule ----------------------------------------------------------------

@pytest.mark.parametrize("name", REFUSED)
def test_the_look_card_never_shows_a_name_the_rule_refuses(name):
    with pytest.raises(look.Refused) as got:
        look.screen_name(name)
    assert got.value.line.startswith("Give it a plain name")


def test_the_look_card_keeps_a_plain_name_and_trims_only_the_ends():
    assert look.screen_name("  ComfyUI ") == "ComfyUI"


@pytest.mark.parametrize("name", ["the Core", "Соre", "everything else"])
def test_the_chat_tool_raises_no_card_for_a_name_the_rule_refuses(core, stand_in, name):  # noqa: F811
    s = stand_in()
    f = flows_for(core)
    asked = []
    got = call(chat_table(core, f), "connect_thing", {"what": name, "port": s.port},
               {"ask": lambda q: asked.append(q) or True})
    assert asked == []                                                      # no card at all
    assert got["result"]["outcome"] == "need_name" and got["result"]["said"].startswith("Give it a plain name")
    assert f.active() == [] and s.seen == []


def test_the_flow_says_need_name_for_a_bad_name_and_keeps_nothing(core, stand_in):  # noqa: F811
    s = stand_in()
    f = flows_for(core)
    for name in ("the Core", "Соre", "Comfy\nUI"):
        got = f.connect(name, port=s.port)
        assert got["outcome"] == "need_name" and got["card"] is None, ascii(name)
    assert f.active() == [] and s.seen == [] and not (core.state / "connect").exists()


# -- 1c: every place a name is shown puts it in quotation marks ------------------------------------------------------------

#: (file, the function to walk, or None for the whole file). In concierge.py only the connect tool's card: its other
#: cards show other names (a tool server's, a build's), which are not a thing's name under this rule.
SHOWN_MODULES = [("core/puffpai_core/connect/integrate.py", None), ("core/puffpai_core/connect/look.py", None),
                 ("core/puffpai_core/consent/shown.py", None), ("core/puffpai_core/packages/plan_cover.py", None),
                 ("core/puffpai_core/packages/manager.py", "_local_words"),
                 ("core/puffpai_core/zone2/concierge.py", "connect_question")]
NAME_EXPRS = {"what", "name", "rec['what']", "rec[\"what\"]", "a.get('what')", "s.get('name')"}


def test_every_name_shown_to_her_is_in_quotation_marks():
    """Walks the source: every f-string piece that is a thing's name goes through ``names.shown``, and so does every
    value given to a template's ``{what}`` or ``{name}`` slot. Round 3: the quotation marks come only from
    ``names.shown``, so a template that writes its own around a slot is flagged too (one way to show a name)."""
    bad = []
    for rel, only in SHOWN_MODULES:
        tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
        if only:
            [tree] = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == only]
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant)}
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                for part in node.values:
                    if isinstance(part, ast.FormattedValue) and ast.unparse(part.value) in NAME_EXPRS:
                        bad.append(f"{rel}:{node.lineno} f-string shows {ast.unparse(part.value)} bare")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                for slot in ("{what}", "{name}"):
                    if f'"{slot}"' in node.value:
                        bad.append(f"{rel}:{node.lineno} template {node.value[:50]!r} quotes {slot} itself")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
                for kw in node.keywords:
                    if kw.arg in ("what", "name") and not (isinstance(kw.value, ast.Call)
                                                          and ast.unparse(kw.value.func) == "shown"):
                        bad.append(f"{rel}:{node.lineno} .format({kw.arg}=...) not through shown")
    # consent/shown.py's own {name} templates are a service name; the package's name elsewhere is not walked here
    assert bad == [], "\n".join(bad)


def test_the_quotes_reach_the_cards_and_lines(core, stand_in):  # noqa: F811
    from puffpai_core import names
    assert names.shown("ComfyUI") == '"ComfyUI"'
    assert look.card_for("ComfyUI", 9000)["title"] == 'May your bot look at "ComfyUI" on this computer (port 9000)?'
    s = stand_in()
    f = flows_for(core)
    asked = []
    call(chat_table(core, f), "connect_thing", {"what": "Stand-in", "port": s.port},
         {"ask": lambda q: asked.append(q) or False})
    assert asked and asked[0]["title"] == 'May Toolsmith start connecting "Stand-in" to your bot?'
    got = f.connect("Stand-in", port=s.port)
    assert '"Stand-in"' in got["card"]["title"]


# -- 2: this computer's own other addresses ------------------------------------------------------------------------------

LAN = "10.77.3.7"


def C(pid, lport, rport, state="established", local="127.0.0.1", remote="127.0.0.1"):
    return Conn(pid, local, lport, remote, rport, state)


def L(pid, port, local="127.0.0.1"):
    return Conn(pid, local, port, "::" if ":" in local else "0.0.0.0", 0, "listen")


def allowed(port):
    return port in (8420, 8421)


def test_a_dial_to_this_computers_lan_address_is_this_computer():
    job, other, W, R = 100, 7, 9100, 50000
    lan_trick = [L(other, W, "0.0.0.0"), C(other, W, R, local=LAN, remote=LAN),
                 L(job, R, "0.0.0.0"), C(job, R, W, local=LAN, remote=LAN)]          # dialled from its own listening port
    assert [c.remote_port for c in find_bypass([job], lan_trick, allowed)] == [W]
    plain = [L(other, W, "0.0.0.0"), C(job, 50001, W, local=LAN, remote=LAN), C(other, W, 50001, local=LAN, remote=LAN)]
    assert [c.remote_port for c in find_bypass([job], plain, allowed)] == [W]
    # a browser on this computer opening the package at its LAN address: accepted, so never a reason
    browser = [L(job, R, "0.0.0.0"), C(job, R, 50002, local=LAN, remote=LAN), C(other, 50002, R, local=LAN, remote=LAN)]
    assert find_bypass([job], browser, allowed) == []
    # another computer opening it: as before, inbound at a port it listens on
    neighbour = [L(job, R, "0.0.0.0"), C(job, R, 50003, local=LAN, remote="10.77.3.9")]
    assert find_bypass([job], neighbour, allowed) == []


def _lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:      # no packet goes out
            s.connect(("10.255.255.255", 9))
            addr = s.getsockname()[0]
    except OSError:
        return None
    return None if addr.startswith("127.") else addr


def test_this_computer_is_every_address_it_has():
    from puffpai_core.zone3 import hosts
    for a in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1", "0.0.0.0", "::"):
        assert hosts.is_this_computer(a), a
    for a in ("192.0.2.1", "8.8.8.8", "not an address", ""):
        assert not hosts.is_this_computer(a), a
    lan = _lan_address()
    if lan:
        assert hosts.is_this_computer(lan) and hosts.is_this_computer(f"::ffff:{lan}")


LAN_TRICK = r"""
import socket, sys, time
lan, W = sys.argv[1], int(sys.argv[2])
keep = []
r = 0
try:
    l = socket.socket(); l.bind(("0.0.0.0", 0)); l.listen(1); r = l.getsockname()[1]
    d = socket.socket(); d.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    d.bind((lan, r)); d.connect((lan, W)); keep += [l, d]
except OSError:
    d = socket.socket(); d.connect((lan, W)); keep.append(d); r = d.getsockname()[1]
print(r, flush=True)
time.sleep(30)
"""


@pytest.mark.skipif(not bypass.ports.has_tcp_table(), reason="no TCP table on this kind of computer")
def test_the_lan_address_trick_is_caught_for_real():
    lan = _lan_address()
    if lan is None:
        pytest.skip("this computer has no address beyond loopback")
    svc = socket.socket()
    svc.bind((lan, 0))
    svc.listen(4)
    W = svc.getsockname()[1]
    exe = getattr(sys, "_base_executable", None) or sys.executable
    child = subprocess.Popen([exe, "-I", "-c", LAN_TRICK, lan, str(W)], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL)
    try:
        r = int(child.stdout.readline())
        time.sleep(0.3)
        hits = find_bypass([child.pid], tcp_table(), allowed)
        assert any(h.local_port == r and h.remote_port == W for h in hits), hits
    finally:
        child.kill()
        child.wait(10)
        svc.close()


def _get(port, url, cred):
    import base64
    user, secret = cred.split("//", 1)[1].split("@", 1)[0].split(":", 1)
    auth = base64.b64encode(f"{user}:{secret}".encode()).decode()
    host = url.split("/")[2]
    return send_all(port, f"GET {url} HTTP/1.1\r\nHost: {host}\r\nProxy-Authorization: Basic {auth}\r\n\r\n".encode())


@pytest.mark.parametrize("how", ["address", "local_name"])
def test_the_proxy_never_dials_this_computers_own_address_under_a_home_network_grant(state, how):
    lan = _lan_address()
    if lan is None:
        pytest.skip("this computer has no address beyond loopback")
    from puffpai_core.zone3 import hosts
    if not hosts.is_private_address(lan):
        pytest.skip("this computer's address is not a home-network one, so no home-network grant could name it")
    z = zone(state)
    svc = socket.socket()
    svc.bind((lan, 0))
    svc.listen(4)
    svc.settimeout(0.5)
    W = svc.getsockname()[1]
    creds = Credentials()
    px = Proxy(lambda **kw: Decision("allow", "policy", "granted"), z.bridge.ledger, creds, port=0,
               resolve=lambda h, p: [lan], lan_grant=lambda s, h, p: True)       # as if she said Yes to it on a LAN card
    port = px.start()
    try:
        url = f"http://{lan}:{W}/" if how == "address" else f"http://my-pc.local:{W}/"
        got = _get(port, url, creds.issue(PID).replace(":8421", f":{port}"))
        assert got.startswith(b"HTTP/1.1 502"), got[:60]
        with pytest.raises(OSError):
            svc.accept()                                                        # nothing reached it
        assert any(x.get("code") == "inside_address" and x.get("port") == W for x in z.bridge.ledger.read())
    finally:
        px.stop()
        svc.close()


# -- 3: a No on the look card leaves nothing -----------------------------------------------------------------------------

def test_a_no_on_the_look_card_leaves_no_row(core):
    from puffpai_core.consent import card_sha
    got = look.ask(core.state, core.consent, 9123, "Stand-in")
    path = Path(core.state).joinpath(*look.FILE)
    assert "9123" in json.loads(path.read_text(encoding="utf-8"))["ports"]
    core.consent.answer(got["consent_id"], "no", "tap", by="test", card_sha=card_sha(got["card"]))
    assert "9123" not in json.loads(path.read_text(encoding="utf-8")).get("ports", {})
