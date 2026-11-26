"""A tool server the owner starts with a command (D170): it becomes a tool package through the Package Manager.

A real Core (``create_app`` + ``wire_core``): the real routes, vault, consent store, Drawbridge, Package Manager and
Steward. The server is this test's own tiny MCP server over stdio, in Python, started by the Core's own path. No npx and
no third-party server ever runs here. Keys are canaries (``z1kit.canary_key``) and are only ever checked for absence.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from puffpai_core import tool_commands as tc
from puffpai_core import tool_servers as ts
from puffpai_core.api import create_app
from puffpai_core.api.app import wire_core
from puffpai_core.zone2 import mcp
from z1kit import canary_key, every_byte_under

PIN = "Tq7#mz2Lp!"                                  # a made-up test PIN (tests/z1kit.py), nobody's real one

STUB = '''
import os
from mcp.server.mcpserver import MCPServer
srv = MCPServer("t11-stub")

@srv.tool()
def has_setting(name: str) -> str:
    """Say whether a setting reached this server (never its value)."""
    return "set" if os.environ.get(name) else "not set"

@srv.tool()
def ping() -> str:
    """Answer pong."""
    return "pong"

if __name__ == "__main__":
    srv.run("stdio")
'''


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state):
    app = create_app(state, port=18419)
    core = wire_core(app)
    core.app = app
    z = app.extensions["puffpai.zone3"]
    dev = bearer(core.tokens.issue_device("Test laptop"))
    owner = bearer(core.tokens.issue_owner_key())
    client = app.test_client()
    assert client.post("/v1/vault/setup", json={"pin": PIN}, headers=dev).status_code == 201
    from conftest import FakeMachine
    from puffpai_core.zone1 import archivist
    archivist.for_state(state, core.bus).vault.machine = FakeMachine()     # D27's tick: never real DPAPI in a test
    yield app, client, dev, owner, core, z
    core.steward.stop_all(remember=False)
    z.stop()


@pytest.fixture
def stub(tmp_path):
    path = tmp_path / "stub" / "server.py"
    path.parent.mkdir()
    path.write_text(STUB, encoding="utf-8")
    return str(path)


def yes(client, dev, reply):
    r = client.post(f"/v1/consent/{reply['consent_id']}/answer", headers=dev,
                    json={"answer": "yes", "factor": "tap", "card_sha": reply["card_sha"]})
    assert r.status_code == 200, r.json


def pending_packages(core):
    return [c for c in core.consent.list("pending") if c["scope"].get("kind") == "package"]


def staging_files(core):
    return [p for p in core.packages.staging.rglob("*") if p.is_file()]


def test_a_command_server_becomes_a_tool_package_the_brain_can_list(world, stub):
    from puffpai_core.zone2.concierge import Concierge
    _app, client, dev, _owner, core, _z = world
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Stub tools", "command": sys.executable,
                                                            "args": [stub], "env": {"LOG_LEVEL": "debug"}})
    assert r.status_code == 202, r.json
    assert r.json["id"] == "stub-tools" and r.json["state"] == "waiting" and r.json["kept_in_vault"] == []
    assert core.registry.get("stub-tools") is None                          # nothing before her Yes
    yes(client, dev, r.json)
    done = core.packages.wait(r.json["consent_id"], timeout_s=120)
    assert done["status"] == "installed", done
    row = core.registry.get("stub-tools")
    assert row["kind"] == "tool" and row["status"] == "running" and row["origin"].startswith("local:")
    manifest = core.steward.read_manifest("stub-tools")
    assert manifest["abilities"]["mcp"] == {"transport": "stdio", "command": [sys.executable, stub]}
    assert manifest["run"]["default"] == {"type": "command", "setup": [], "env": {"LOG_LEVEL": "debug"}}
    folder = core.installs.folder("stub-tools")
    assert {p.name for p in folder.iterdir()} >= {"puffpai.json", "README.md", "icons"}
    # the brain's own path: the Concierge, Steward's token, the Core's MCP client over stdio
    c = Concierge(core.registry, core.state, keep=lambda t: t, manifest=core.steward.read_manifest,
                  folder=core.installs.folder, token=core.steward.token)
    names = {t.name for t in c.package_tools("stub-tools")}
    assert {"stub-tools.has_setting", "stub-tools.ping"} <= names or {"has_setting", "ping"} <= {n.split(".")[-1] for n in names}
    target = c._target(row, manifest)
    assert mcp.call_tool(target, "has_setting", {"name": "LOG_LEVEL"})["text"].strip() == "set"   # its plain setting arrived
    assert staging_files(core) == []                                        # the Core's own copy is gone


@pytest.mark.parametrize("command,words", [
    ("no-such-program-t11", "can't find a program"), ("npx&&calc", "shell characters"), ("cmd", "shell or a script host"),
    ("powershell.exe", "shell or a script host"), ("tool.cmd", "batch file"), ("server|more", "shell characters"),
])
def test_a_shell_line_is_refused_and_nothing_is_kept(world, command, words):
    _app, client, dev, _owner, core, _z = world
    if words == "batch file" and sys.platform != "win32":
        pytest.skip("only Windows has batch files")
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "bad one", "command": command, "args": []})
    assert r.status_code == 400 and words in r.json["error"]
    assert pending_packages(core) == [] and core.registry.get("bad-one") is None and staging_files(core) == []
    # chat's command line: any shell character at all is refused before it is split
    status, got = ts.ToolServers(core).add("bad one", "npx -y x && calc", None, by="chat")
    assert status == 400 and "shell characters" in got["error"] and pending_packages(core) == []
    status, got = ts.ToolServers(core).add("bad one", '"C:/Program Files/x.exe" -y', None, by="chat")
    assert status == 400 and "Developer page" in got["error"] and pending_packages(core) == []


def test_a_program_path_with_spaces_is_taken_whole(tmp_path):
    prog = tmp_path / "Program Files (x86)" / "tool server.exe"
    prog.parent.mkdir()
    prog.write_bytes(b"MZ")                                                # a file is enough: nothing runs here
    spec = tc.checked("Spaced", str(prog), ["--root", "C:/My Docs"])
    assert spec["command"] == str(prog) and spec["args"] == ["--root", "C:/My Docs"]
    assert tc.shown([spec["command"], *spec["args"]]) == f'"{prog}" --root "C:/My Docs"'
    with pytest.raises(tc.Refused, match="can't find a program"):
        tc.checked("Spaced", str(prog.parent / "missing.exe"))


def test_a_secret_setting_goes_to_the_vault_and_into_no_file(world, stub, state):
    from puffpai_core.zone1 import archivist
    _app, client, dev, owner, core, _z = world
    key = canary_key()
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Keyed", "command": sys.executable, "args": [stub],
                                                            "env": {"STUB_API_KEY": key, "LOG_LEVEL": "debug"}})
    assert r.status_code == 202 and r.json["kept_in_vault"] == ["STUB_API_KEY"]
    assert key not in r.get_data(as_text=True)
    assert archivist.for_state(state, core.bus).vault.meta("STUB_API_KEY") is not None        # in the (test) vault
    yes(client, dev, r.json)
    assert core.packages.wait(r.json["consent_id"], timeout_s=120)["status"] == "installed"
    manifest = core.steward.read_manifest("keyed")
    assert manifest["needs"]["keys"] == [{"name": "STUB_API_KEY", "why": "Keyed reads it from its settings."}]
    assert "STUB_API_KEY" not in manifest["run"]["default"]["env"]
    assert key.encode() not in every_byte_under(core.installs.folder("keyed"))   # no file of the package holds it
    assert key.encode() not in every_byte_under(Path(state))               # nor any file of the bot (the vault is sealed)
    listed = client.get("/v1/tools/servers", headers=owner)
    assert key not in listed.get_data(as_text=True)


def _seen_by(core, pid, manifest, setting):
    """What the stub, started over stdio by the Core's own path, says about one setting: "set" or "not set"."""
    from puffpai_core.zone2.concierge import Concierge
    c = Concierge(core.registry, core.state, keep=lambda t: t, manifest=lambda _id: manifest,
                  folder=lambda _id: core.installs.folder("keyed"), token=lambda _id: "t11-token")
    row = core.registry.get(pid) or {"id": pid, "name": pid}
    return mcp.call_tool(c._target(row, manifest), "has_setting", {"name": setting})["text"].strip()


def _ticked(state, core, name):
    """D27's before-PIN tick: since D174 an add never sets it (it stays her own choice)."""
    from puffpai_core.zone1 import archivist
    meta = archivist.for_state(state, core.bus).vault.meta(name)
    return bool(meta and meta.get("unattended"))


def _allowed(state, core, pid, name):
    """D174: the key is allowed for this one app (the Archivist's pair)."""
    from puffpai_core.zone1 import archivist
    return archivist.for_state(state, core.bus).app_keys().get(pid, {}).get(name) is True


def test_after_her_yes_the_server_gets_its_key_and_no_other_package_does(world, stub, state):
    from conftest import wait_for
    from puffpai_core import tool_commands
    _app, client, dev, _owner, core, _z = world
    key = canary_key()
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Keyed", "command": sys.executable, "args": [stub],
                                                            "env": {"STUB_API_KEY": key}})
    assert r.status_code == 202 and not _allowed(state, core, "keyed", "STUB_API_KEY")   # nothing before her Yes
    yes(client, dev, r.json)
    assert core.packages.wait(r.json["consent_id"], timeout_s=120)["status"] == "installed"
    assert wait_for(lambda: _allowed(state, core, "keyed", "STUB_API_KEY"), timeout_s=30)
    assert not _ticked(state, core, "STUB_API_KEY")                          # D174: never the before-PIN tick
    assert wait_for(lambda: tool_commands.bound(state).get("STUB_API_KEY") == "keyed", timeout_s=30)
    manifest = core.steward.read_manifest("keyed")
    assert _seen_by(core, "keyed", manifest, "STUB_API_KEY") == "set"        # in its environment, started over stdio
    other = {**manifest, "id": "other-tool"}                                 # another package naming the same key
    assert _seen_by(core, "other-tool", other, "STUB_API_KEY") == "not set"
    assert key.encode() not in every_byte_under(Path(state))


def test_after_her_no_the_key_is_not_allowed_and_a_key_this_add_made_is_gone(world, stub, state):
    from conftest import wait_for
    from puffpai_core.zone1 import archivist
    _app, client, dev, _owner, core, _z = world
    vault = archivist.for_state(state, core.bus)
    before = canary_key()
    vault.put_secret("OLD_API_KEY", before)                                  # there before: never touched
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Declined", "command": sys.executable,
                                                            "args": [stub], "env": {"STUB_API_KEY": canary_key()}})
    assert r.status_code == 202 and vault.vault.meta("STUB_API_KEY") is not None
    a = client.post(f"/v1/consent/{r.json['consent_id']}/answer", headers=dev,
                    json={"answer": "no", "factor": "tap", "card_sha": r.json["card_sha"]})
    assert a.status_code == 200
    assert wait_for(lambda: vault.vault.meta("STUB_API_KEY") is None, timeout_s=30)
    assert not _allowed(state, core, "declined", "STUB_API_KEY") and core.registry.get("declined") is None
    assert vault.vault.meta("OLD_API_KEY") is not None
    # an add naming a key that is already in the vault is refused: it never replaces or shares one
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Declined", "command": sys.executable,
                                                            "args": [stub], "env": {"OLD_API_KEY": canary_key()}})
    assert r.status_code == 409 and "already has a key called OLD_API_KEY" in r.json["error"]


def test_a_locked_vault_adds_nothing(world, stub, state):
    from puffpai_core.zone1 import archivist
    _app, client, dev, owner, core, _z = world
    assert client.post("/v1/vault/lock", headers=owner).status_code == 200
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Keyed", "command": sys.executable, "args": [stub],
                                                            "env": {"STUB_API_KEY": canary_key()}})
    assert r.status_code == 409 and "Unlock your vault first" in r.json["error"] and "STUB_API_KEY" in r.json["error"]
    assert pending_packages(core) == [] and core.registry.get("keyed") is None and staging_files(core) == []
    assert client.post("/v1/vault/unlock", json={"method": "pin", "secret": PIN}, headers=dev).status_code == 200
    assert archivist.for_state(state, core.bus).vault.meta("STUB_API_KEY") is None
    # a key name already in the vault is never replaced from here
    archivist.for_state(state, core.bus).put_secret("STUB_API_KEY", canary_key())
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Keyed", "command": sys.executable, "args": [stub],
                                                            "env": {"STUB_API_KEY": canary_key()}})
    assert r.status_code == 409 and "already has a key called STUB_API_KEY" in r.json["error"] and pending_packages(core) == []
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Keyed", "command": sys.executable, "args": [stub],
                                                            "env": {"OTHER_TOKEN": ""}})
    assert r.status_code == 400 and "has no value" in r.json["error"] and pending_packages(core) == []


def test_the_card_names_the_exact_program_and_says_it_runs_as_her(world, stub):
    _app, client, dev, _owner, core, _z = world
    key = canary_key()
    r = client.post("/v1/tools/servers", headers=dev, json={"name": "Card", "command": sys.executable,
                                                            "args": [stub, "two words"], "env": {"MY_TOKEN": key}})
    assert r.status_code == 202
    card = [c for c in pending_packages(core) if c["consent_id"] == r.json["consent_id"]][0]["card"]
    said = f'{sys.executable} {stub} "two words"'
    assert r.json["program"] == said
    assert card["consent"] == (f"Card runs a program on this computer: {said}. It runs as you, so it can read your files, "
                               "and your bot's brain can use its tools. Its setting MY_TOKEN is kept in your vault, "
                               "never in its files. Your Yes lets BuildBot give it to this tool each time it starts, and "
                               "to no other app. After a restart it waits for your PIN.")
    assert card["keys"] == ["MY_TOKEN"] and key not in json.dumps(card) and key not in json.dumps(r.json)


def test_a_pasted_config_with_two_servers_gives_two_rows_and_adds_each_ticked_one(world, stub):
    _app, client, dev, _owner, core, _z = world
    key = canary_key()
    text = json.dumps({"mcpServers": {
        "files": {"command": sys.executable, "args": [stub], "env": {"FILES_API_KEY": key}},
        "lamps": {"url": "http://127.0.0.1:9/mcp"},
    }})
    r = client.post("/v1/tools/servers/import", headers=dev, json={"text": text})
    assert r.status_code == 200 and key not in r.get_data(as_text=True)
    rows = r.json["servers"]
    assert [(x["name"], x["kind"]) for x in rows] == [("files", "program"), ("lamps", "web")]
    assert rows[0]["kept_in_vault"] == ["FILES_API_KEY"] and rows[0]["program"] == f"{sys.executable} {stub}"
    assert pending_packages(core) == []                                     # a look adds nothing
    r = client.post("/v1/tools/servers/import", headers=dev, json={"text": text, "pick": ["files"]})
    assert r.status_code == 200 and [x["name"] for x in r.json["results"]] == ["files"]
    assert r.json["results"][0]["status"] == 202 and len(pending_packages(core)) == 1
    assert key not in r.get_data(as_text=True)
    # one server object on its own is one row too
    one = client.post("/v1/tools/servers/import", headers=dev, json={"text": json.dumps({"command": "uvx", "args": ["x"]})})
    assert one.status_code == 200 and len(one.json["servers"]) == 1


@pytest.mark.parametrize("text", ["{not json", "", "[1, 2]", "{\"mcpServers\": 3}"])
def test_malformed_config_gives_one_plain_line(world, text):
    _app, client, dev, _owner, core, _z = world
    r = client.post("/v1/tools/servers/import", headers=dev, json={"text": text})
    assert r.status_code == 400 and r.json["error"] and "Traceback" not in r.json["error"]
    assert r.json["error"].startswith(("That is not a config BuildBot can read", "Paste a config"))
    assert pending_packages(core) == []


def test_a_caller_without_the_owners_token_is_refused(world, stub):
    _app, client, _dev, _owner, core, _z = world
    body = {"name": "Sneaky", "command": sys.executable, "args": [stub]}
    pkg = bearer(core.tokens.issue_package_token("some-package"))
    for headers in ({}, pkg, bearer("not-a-token")):
        assert client.post("/v1/tools/servers", headers=headers, json=body).status_code in (401, 403)
        assert client.post("/v1/tools/servers/import", headers=headers,
                           json={"text": json.dumps({"mcpServers": {"s": body}}), "pick": ["s"]}).status_code in (401, 403)
    assert pending_packages(core) == [] and core.registry.get("sneaky") is None


def test_chat_asks_first_and_adds_nothing_without_her_yes(world, stub):
    from puffpai_core.zone2.concierge import Concierge
    from puffpai_core.zone2.tools import call as call_tool
    _app, _client, _dev, _owner, core, z = world
    c = Concierge(core.registry, core.state, keep=lambda t: t, outside=ts.ToolServers(core, lambda: z))
    table = c.table_for("add this mcp tool server", 0)
    asked = []
    line = f"{sys.executable} {stub}"
    got = call_tool(table, "add_tool_server", {"name": "Chat stub", "address": line},
                    {"ask": lambda q: asked.append(q) or False})
    assert got["ok"] is False and len(asked) == 1 and asked[0]["kind"] == "core_change"
    assert "names the exact program" in asked[0]["what"] and pending_packages(core) == []
    got = call_tool(table, "add_tool_server", {"name": "Chat stub", "address": line}, {"ask": lambda q: None})
    assert got["ok"] is False and pending_packages(core) == []
    # with her Yes in chat it only raises the package's own card: nothing is installed before that Yes too
    got = call_tool(table, "add_tool_server", {"name": "Chat stub", "address": line}, {"ask": lambda q: True})
    assert got["result"]["ok"] is True and got["result"]["state"] == "waiting"
    assert len(pending_packages(core)) == 1 and core.registry.get("chat-stub") is None
