"""D226: the connect flow (``connect.integrate``), chat's ``connect_thing`` and ``POST /v1/connect``.

A real Core (consent store, Package Manager with the Drawbridge double, Steward), stand-in servers on free loopback
ports (never 8188), and Toolsmith's real cloud sender with a fake company (``toolsmith_fakes.FakePorts``): no internet,
no Docker, no real model. What must NOT happen is tested as much as what must.
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from toolsmith_fakes import FakePorts
from puffpai_core.connect import integrate, look
from puffpai_core.consent import card_sha
from puffpai_core.zone2 import concierge as concierge_mod
from puffpai_core.zone2.tools import ToolTable, call
from puffpai_core.zone3.toolsmith_host import ToolsmithHost, sender
from puffpai_core.zone3.toolsmith_host import settings as settings_mod

VALUE = "VALUE-ZEBRA-42"                 # a value only the stand-in's answers hold: it must never reach a prompt
PROVIDER = sender.load_providers()["anthropic"]


# -- stand-ins --------------------------------------------------------------------------------------------------------
class StandIn:
    def __init__(self, answer):
        self.seen: list[tuple[str, str]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _any(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size) if size else b""
                outer.seen.append((self.command, self.path))
                answer(self, self.command, self.path.split("?", 1)[0], body)

            do_GET = do_POST = do_DELETE = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        assert self.port != 8188
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def reply(h, status, obj):
    data = json.dumps(obj).encode()
    h.send_response(status)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


OPENAPI = {"openapi": "3.0.0", "info": {"title": "Stand-in API", "version": "1"},
           "paths": {"/items": {}, "/items/{item_id}": {}, "/status": {}}}


def web_api(h, method, path, _body):
    if method == "GET" and path == "/openapi.json":
        return reply(h, 200, OPENAPI)
    if method == "GET" and path == "/health":
        return reply(h, 200, {"ok": True, "note": VALUE})
    if method == "GET" and path == "/items":
        return reply(h, 200, {"items": [VALUE]})
    reply(h, 404, {"detail": "Not Found"})


def mcp_server(h, method, path, body):
    if method != "POST" or path != "/mcp":
        return reply(h, 404, {"detail": "Not Found"})
    msg = json.loads(body)
    if msg.get("method") == "initialize":
        return reply(h, 200, {"jsonrpc": "2.0", "id": msg["id"], "result": {
            "protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
            "serverInfo": {"name": "stand-in", "version": "1"}}})
    if msg.get("method") == "tools/list":
        return reply(h, 200, {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [
            {"name": "list_things", "inputSchema": {"type": "object"}}]}})
    h.send_response(202)
    h.send_header("Content-Length", "0")
    h.end_headers()


@pytest.fixture
def stand_in():
    made = []

    def make_one(answer=web_api):
        s = StandIn(answer)
        made.append(s)
        return s
    yield make_one
    for s in made:
        s.close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# -- the company, faked; Toolsmith's own sender ------------------------------------------------------------------------
def good_answer(port: int) -> dict:
    return {"base": f"http://127.0.0.1:{port}", "abilities": [
        {"name": "list_items", "does": "Lists the items the stand-in keeps.", "example": "what items are there?",
         "changes": False, "method": "GET", "path": "/items"},
        {"name": "get_item", "does": "Shows one item by its id.", "example": "show item 3", "changes": False,
         "method": "GET", "path": "/items/{item_id}",
         "args": {"item_id": {"type": "string", "does": "The item's id.", "in": "path"}}}]}


class Company:
    """The company's side: each call gets the next answer (the last one repeats); what was sent is kept."""

    def __init__(self, ports: FakePorts, answers: list):
        self.answers, self.bodies = list(answers), []
        ports.http_send_fn = self.send

    def send(self, method, url, headers, body):
        self.bodies.append(body.decode("utf-8"))
        got = self.answers[0] if len(self.answers) == 1 else self.answers.pop(0)
        text = got if isinstance(got, str) else json.dumps(got)
        return 200, {}, json.dumps({"content": [{"type": "text", "text": text}], "stop_reason": "end_turn",
                                    "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0,
                                              "cache_creation_input_tokens": 0}}).encode()


def toolsmith(state, tmp_path, where="cloud"):
    ports = FakePorts(tmp_path)
    ports.keys["toolsmith.anthropic"] = "sk-ant-" + "A" * 40
    if where == "cloud":
        settings_mod.write(state, {"where": "cloud", "provider": "anthropic",
                                   "model": PROVIDER["toolsmith_model"]["default_model"], "cost_cap_usd": 5.0,
                                   "consent": {"sha": sender.consent_sha(PROVIDER)}})
    else:
        settings_mod.write(state, {"where": "local"})
    return ToolsmithHost(state, ports, None, None, runner=object(), provider_dirs=[], sleep=lambda s: None), ports


@pytest.fixture
def audit():
    return []


def flows_for(core, host=None, audit=None):
    lines = audit if audit is not None else []
    return integrate.Flows(core, toolsmith=lambda: host, audit=lines.append)


def answer(core, out, word="yes"):
    cid = out["card"]["consent_id"]
    rec = core.consent.get(cid)
    core.consent.answer(cid, word, "tap", by="test", card_sha=rec["card_sha"] if word == "yes" else None)


def staged_left(state):
    folder = state / "packages" / ".staging"
    return [p.name for p in folder.iterdir() if p.name.startswith("connect-")] if folder.is_dir() else []


# -- 1. in the store: the normal install card, nothing looked at, no model ----------------------------------------------
@pytest.mark.parametrize("said", ["comfyui", "Comfy UI", "my ComfyUI"])
def test_comfyui_is_in_the_store_and_gets_its_normal_install_card(core, drawbridge, tmp_path, said, audit):
    host, ports = toolsmith(core.state, tmp_path)
    company = Company(ports, ["{}"])
    got = flows_for(core, host, audit).connect(said, wants="make pictures")
    assert got["outcome"] == "in_store" and got["package"] == "comfyui"
    assert 'It will talk to a program on this computer at port 8188. This package calls it "ComfyUI".' in got["card"]["lines"]
    assert core.consent.get(got["card"]["consent_id"])["scope"] == {"kind": "package", "target": "comfyui"}
    assert company.bodies == [] and audit == []
    assert not [r for r in core.consent.list() if r["scope"]["kind"] in ("local_look", "connect")]


def test_a_part_of_a_name_is_not_a_match():
    assert integrate.names_match("Comfy UI", "comfyui") and integrate.names_match("COMFYUI please", "ComfyUI")
    assert not integrate.names_match("comfy", "comfyui") and not integrate.names_match("uncomfyuix", "comfyui")


# -- 2, 3, 7: the ways that need no look -------------------------------------------------------------------------------
def test_no_port_asks_for_one_and_keeps_nothing(core):
    f = flows_for(core)
    got = f.connect("Stand-in")
    assert got["outcome"] == "need_port" and got["line"] == integrate.NEED_PORT and got["card"] is None
    assert f.active() == [] and not (core.state / "connect").exists()


def test_command_names_its_template_and_files_asks_for_the_folder(core):
    # D243: a program run by name that is not a tool server is still by hand; files are written by the flow
    got = flows_for(core).connect("My notes", way="command")
    assert got["outcome"] == "template" and "connector-command" in got["line"] and "--way command" in got["line"]
    got = flows_for(core).connect("My notes", way="files")
    assert got["outcome"] == "need_folder" and got["card"] is None


# -- 4: the look, behind its own card ----------------------------------------------------------------------------------
def test_her_no_on_the_look_card_sends_nothing_and_leaves_nothing(core, stand_in):
    s = stand_in()
    f = flows_for(core)
    got = f.connect("Stand-in", port=s.port)
    assert got["outcome"] == "look" and got["card"]["card"]["puffpai_yes"]["scope"]["kind"] == "local_look"
    assert f.advance(got["id"])["outcome"] == "look"            # still waiting: nothing is sent
    answer(core, got, "no")
    ended = f.advance(got["id"])
    assert ended["outcome"] == "ended" and ended["line"] == integrate.SAID_NO
    assert s.seen == [] and f.active() == [] and not (core.state / "connect" / got["id"]).exists()


def test_nothing_listening_is_not_yet_with_the_looks_line(core, audit):
    port = closed_port()
    f = flows_for(core, audit=audit)
    got = f.connect("Stand-in", port=port)
    answer(core, got)
    done = f.advance(got["id"])
    assert done["outcome"] == "not_yet" and f"Nothing answered on port {port}." in done["line"]
    assert f.active() == [] and audit and audit[0]["port"] == port


def test_a_tool_server_goes_to_add_my_own_tool(core, stand_in, tmp_path):
    # D243: no pointer any more; a card for Add my own tool's own add (tests/test_d243_connect_integrations.py)
    s = stand_in(mcp_server)
    host, ports = toolsmith(core.state, tmp_path)
    company = Company(ports, ["{}"])
    f = flows_for(core, host)
    got = f.connect("Thing Tools", port=s.port)
    answer(core, got)
    done = f.advance(got["id"])
    assert done["outcome"] == "add_server" and done["card"]["card"]["tools"] == ["list_things"]
    assert done["card"]["card"]["address"] == f"http://127.0.0.1:{s.port}/mcp" and "add" not in done
    assert company.bodies == [] and staged_left(core.state) == []


def test_a_web_api_with_only_a_local_model_writes_nothing(core, stand_in, tmp_path):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path, where="local")
    company = Company(ports, ["{}"])
    f = flows_for(core, host)
    got = f.connect("Stand-in", port=s.port)
    answer(core, got)
    done = f.advance(got["id"])
    assert done["outcome"] == "local_only"
    assert "Your bot's model on this computer can't write this connection." in done["line"]
    assert f"http://127.0.0.1:{s.port}" in done["line"] and done["card"] is None
    assert company.bodies == [] and staged_left(core.state) == [] and f.active() == []
    assert not [r for r in core.consent.list() if r["scope"]["kind"] == "connect"]


# -- 5: a company's model writes connector.json, checked in code -------------------------------------------------------
def to_abilities(core, f, port, company=None):
    got = f.connect("Stand-in", port=port, wants="list my items")
    answer(core, got)
    asked = f.advance(got["id"])
    assert asked["outcome"] == "ask_model", asked
    lines = " ".join(asked["card"]["lines"])
    assert "Anthropic" in asked["card"]["title"] and "names of the routes" in lines and "Never what" in lines
    if company is not None:
        assert company.bodies == []                              # nothing goes to the company before this Yes
    answer(core, asked)
    return f.advance(got["id"])


@pytest.fixture
def started(core):
    """The Core started the way ``serve`` starts it (``start_core``): Zone 3, the Bridge proxy on a free port, the bypass
    watch, and Steward giving each package its proxy credential. ``create_app`` alone runs no proxy, so a package
    there gets an address where nothing listens and can reach nothing (D223: no proxy, no way out)."""
    from puffpai_core.api.app import start_core, stop_core
    terminal = start_core(core.app)
    assert core.zone3 is not None and core.zone3.proxy is not None
    yield core
    stop_core(core, terminal)


def install_and_ask(core, f, s, tmp_path, audit=None):
    host, ports = toolsmith(core.state, tmp_path)
    company = Company(ports, [good_answer(s.port)])
    f = flows_for(core, host, audit)
    offer = to_abilities(core, f, s.port, company)
    assert offer["outcome"] == "abilities", offer
    assert len(company.bodies) == 1                                # asked once
    sent = company.bodies[0]
    assert VALUE not in sent and "/items/{item_id}" in sent and "Stand-in API" in sent and "list my items" in sent
    assert ports.sent[0]["subject"] == "toolsmith:cloud"
    assert offer["card"]["title"] == 'Here is what your bot could do with "Stand-in":'
    assert "list_items: Lists the items the stand-in keeps." in offer["card"]["lines"]
    answer(core, offer)
    install = f.advance(offer["id"])
    assert install["outcome"] == "install", install
    assert "It will talk to a program on this computer at port %d. This package calls it \"Stand-in\"." % s.port in install["card"]["lines"]
    assert install["card"]["card"]["built_by"] == "Toolsmith"
    assert staged_left(core.state) == []                           # the Package Manager holds its own copy
    rec = core.consent.get(install["card"]["consent_id"])
    core.consent.answer(rec["consent_id"], "yes", "tap", by="test", card_sha=rec["card_sha"])
    assert core.packages.wait(rec["consent_id"], timeout_s=300)["status"] == "installed"
    return f, offer, f.advance(offer["id"])


def test_a_web_api_is_written_checked_and_offered_with_its_install_card(started, drawbridge, no_brain, stand_in,
                                                                         tmp_path, audit):
    core, s = started, stand_in()
    core.zone3.bridge.open()
    f, offer, done = install_and_ask(core, None, s, tmp_path, audit)
    assert done["outcome"] == "done", done
    assert done["line"].startswith('"Stand-in" is connected. Asked list_items: it answered') and VALUE in done["line"]
    assert f.active() == [] and json.loads((core.state / "connect" / offer["id"] / "usage.json").read_text())
    log = [x for x in core.zone3.bridge.ledger.read() if x.get("port") == s.port]
    assert log and all(x["via"] == "proxy" for x in log)          # through the Bridge, never dialled directly


def test_installed_but_the_bridge_refused_its_first_ask_is_not_done(started, drawbridge, no_brain, stand_in, tmp_path):
    core, s = started, stand_in()
    core.zone3.bridge.close()
    f, offer, got = install_and_ask(core, None, s, tmp_path)
    assert got["outcome"] == "installed" and got["package"] == "stand-in", got
    assert got["line"].startswith('"Stand-in" is added, but its first ask did not work: asked list_items, ')
    assert 'The Bridge did not let this through to "Stand-in": the Bridge is closed' in got["line"], got["line"]
    assert "isn't answering" not in got["line"]
    assert ("GET", "/items") not in s.seen and f.active() == []


@pytest.mark.parametrize("name", ["My Computer", "Toolsmith helper", "a.b"])
def test_a_name_a_package_could_not_carry_asks_for_a_plain_one(core, stand_in, name):
    s = stand_in()
    f = flows_for(core)
    got = f.connect(name, port=s.port)
    assert got["outcome"] == "need_name" and got["card"] is None and got["line"].startswith("Give it a plain name")
    assert f.active() == [] and s.seen == [] and not (core.state / "connect").exists()


BAD = {
    "junk": lambda port: "I think you should use the items route.",
    "post_not_marked": lambda port: {**good_answer(port), "abilities": [
        {"name": "add_item", "does": "Adds one item.", "example": "add an item", "changes": False, "method": "POST",
         "path": "/items"}]},
    "path_never_seen": lambda port: {**good_answer(port), "abilities": [
        {"name": "secrets", "does": "Reads its secrets.", "example": "show secrets", "changes": False,
         "method": "GET", "path": "/admin/secrets"}]},
    "nine_abilities": lambda port: {**good_answer(port), "abilities": [
        {"name": f"list_{i}", "does": "Lists the items again.", "example": "list them", "changes": False,
         "method": "GET", "path": "/items"} for i in range(9)]},
    "base_elsewhere": lambda port: {**good_answer(port), "base": "http://127.0.0.1:1"},
}


@pytest.mark.parametrize("kind", sorted(BAD))
def test_a_bad_answer_is_refused_in_code_asked_once_more_then_stops(core, drawbridge, stand_in, tmp_path, kind):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    company = Company(ports, [BAD[kind](s.port)])
    f = flows_for(core, host)
    stopped = to_abilities(core, f, s.port)
    assert stopped["outcome"] == "stopped" and "Nothing was written." in stopped["line"], stopped
    assert len(company.bodies) == 2                                # once, then once more with the checker's words
    assert integrate.RETRY.strip() in company.bodies[1]
    assert staged_left(core.state) == [] and f.active() == [] and core.registry.get("stand-in") is None
    assert f.advance(stopped["id"])["outcome"] == "stopped"        # an ended flow asks nothing more


def test_a_good_second_answer_goes_on(core, stand_in, tmp_path):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    company = Company(ports, [BAD["base_elsewhere"](s.port), good_answer(s.port)])
    offer = to_abilities(core, flows_for(core, host), s.port)
    assert offer["outcome"] == "abilities" and len(company.bodies) == 2
    assert 'base must be exactly "http://127.0.0.1:%d".' % s.port in str(json.loads(company.bodies[1])["messages"])


def test_her_no_on_the_abilities_card_writes_nothing(core, stand_in, tmp_path):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    Company(ports, [good_answer(s.port)])
    f = flows_for(core, host)
    offer = to_abilities(core, f, s.port)
    answer(core, offer, "no")
    assert f.advance(offer["id"])["outcome"] == "ended"
    assert staged_left(core.state) == [] and f.active() == [] and not (core.state / "connect" / offer["id"]).exists()
    assert not [r for r in core.consent.list() if r["scope"]["kind"] == "package"]


def test_a_restart_between_the_abilities_card_and_her_answer_resumes(core, drawbridge, no_brain, stand_in, tmp_path):
    s = stand_in()
    host, ports = toolsmith(core.state, tmp_path)
    Company(ports, [good_answer(s.port)])
    offer = to_abilities(core, flows_for(core, host), s.port)
    assert offer["outcome"] == "abilities"
    again_host, again_ports = toolsmith(core.state, tmp_path / "again")      # a new run: nothing kept in memory
    company = Company(again_ports, ["{}"])
    after = flows_for(core, again_host)
    assert [r["id"] for r in after.active()] == [offer["id"]]
    assert after.view(offer["id"])["outcome"] == "abilities"
    fewer = after.advance(offer["id"], pick=["list_items"])        # D236: she picks first; the card is raised again
    assert fewer["card"]["consent_id"] != offer["card"]["consent_id"] and fewer["picked"] == ["list_items"]
    answer(core, fewer)
    install = after.advance(offer["id"])                           # her Yes covers what that card names
    assert install["outcome"] == "install", install
    assert company.bodies == []                                    # her answer did not ask the model again
    staged = core.packages._pending[install["card"]["consent_id"]].manifest      # only what she kept
    assert list(staged["abilities"]["tools"]) == ["list_items"] and staged["origin"] == "made"


# -- the chat tool: it asks first, and never runs a step without that step's card ---------------------------------------
def chat_table(core, f):
    c = concierge_mod.Concierge(core.registry, core.state, keep=lambda s: s, connect=lambda: f)
    table = ToolTable()
    for t in c.core_tools(lambda: table, concierge_mod.words("connect my Stand-in")):
        table.add(t)
    return table


def test_chat_asks_first_and_her_no_starts_nothing(core, stand_in):
    s = stand_in()
    f = flows_for(core)
    asked = []
    got = call(chat_table(core, f), "connect_thing", {"what": "Stand-in", "port": s.port},
               {"ask": lambda q: asked.append(q) or False})
    assert not got["ok"] and asked and asked[0]["kind"] == "core_change" and asked[0]["tool"] == "connect_thing"
    assert f.active() == [] and s.seen == []
    assert not [r for r in core.consent.list() if r["scope"]["kind"] == "local_look"]


def test_chat_goes_on_only_after_each_steps_own_card(core, stand_in):
    s = stand_in()
    f = flows_for(core)
    asked = []
    ask = lambda q: asked.append(q) or True                        # noqa: E731
    first = call(chat_table(core, f), "connect_thing", {"what": "Stand-in", "port": s.port}, {"ask": ask})
    assert first["ok"] and first["result"]["outcome"] == "look" and len(asked) == 1
    assert first["result"]["said"].endswith("Then tell me to go on.")
    again = call(chat_table(core, f), "connect_thing", {"what": "Stand-in"}, {"ask": ask})
    assert again["result"]["outcome"] == "look" and len(asked) == 1     # no start card twice; the look card waits
    assert s.seen == []


def test_the_tool_is_offered_on_a_turn_about_connecting_or_while_a_flow_is_open(core, stand_in):
    f = flows_for(core)
    c = concierge_mod.Concierge(core.registry, core.state, keep=lambda s: s, connect=lambda: f)
    names = lambda text: [t.name for t in c.core_tools(lambda: None, concierge_mod.words(text))]   # noqa: E731
    assert "connect_thing" in names("connect my ComfyUI") and "connect_thing" not in names("what time is it")
    f.connect("Stand-in", port=stand_in().port)
    assert "connect_thing" in names("go on")


# -- the routes ----------------------------------------------------------------------------------------------------
def test_the_routes_start_and_show_a_flow_for_her_device_only(core, stand_in):
    client = core.app.test_client()
    device = {"Authorization": f"Bearer {core.tokens.issue_device('her laptop')}"}
    assert client.post("/v1/connect", json={"what": "Stand-in"}).status_code == 401
    r = client.post("/v1/connect", json={"what": "Stand-in"}, headers=device)
    assert r.status_code == 200 and r.json["outcome"] == "need_port"
    port = stand_in().port
    r = client.post("/v1/connect", json={"what": "Stand-in", "port": port}, headers=device)
    assert r.status_code == 202 and r.json["outcome"] == "look" and r.headers["Cache-Control"] == "no-store"
    shown = client.get(f"/v1/connect/{r.json['id']}", headers=device)
    assert shown.status_code == 202 and shown.json["card"]["consent_id"] == r.json["card"]["consent_id"]
    assert client.get("/v1/connect/000000000000", headers=device).status_code == 404
    bad = client.post("/v1/connect", json={"what": "Stand-in", "port": 11434}, headers=device)
    assert bad.status_code == 400 and look.OWN_PORT_LINE.format(port=11434) == bad.json["line"]
    assert card_sha(r.json["card"]["card"]) == r.json["card"]["card_sha"]
