"""D184 (D11): outside AI apps on a running bot, through ``puffpai mcp``.

Off by default; on only after her Yes with her PIN; the outside-AI token reaches its four routes and nothing else;
off and revoked mean refused; the read-only turn runs no changing tool; read_logs sends nothing without a Yes;
search_library never returns her own files; ``puffpai mcp`` never uses the terminal key or an owner token.
A test gate and a fake model stand in; no real model, no real vault.
"""

from __future__ import annotations

import io
import json
import urllib.error

import anyio
import pytest

from puffpai_core import outside_ai, outside_mcp
from puffpai_core.api import auth, create_app
from puffpai_core.consent import card_sha
from puffpai_core.zone1 import fetched
from puffpai_core.zone3.service import for_app
from zone2_doubles import FakeRuntime, GateDouble, call, make_brain

PIN = "4321"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def app(state, archivist, monkeypatch):
    monkeypatch.setattr(outside_ai, "_gate", lambda: GateDouble().gate())
    monkeypatch.setattr(outside_ai, "LOGS_WAIT_S", 0.2)
    return create_app(state)


@pytest.fixture
def core(app):
    return app.extensions["puffpai"]


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def device(core):
    return bearer(core.tokens.issue_device("her laptop"))


def turn_on(client, core, device) -> str:
    """Her two steps: ask, then her Yes with her PIN. Returns the outside-AI token the Core wrote."""
    r = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    assert r.status_code == 202 and r.json["floor"] is True
    yes = client.post(f"/v1/consent/{r.json['consent_id']}/answer", headers=device,
                      json={"answer": "yes", "factor": "pin", "pin": PIN, "card_sha": card_sha(r.json["card"])})
    assert yes.status_code == 200, yes.json
    v = client.get("/v1/outside-ai", headers=device).json
    assert v["on"] is True
    token = outside_ai.read_key(core.state)
    assert token and token.startswith("ppo_")
    return token


# -- off by default, on only by her Yes with her PIN ------------------------------------------------------------------
def test_off_by_default_and_the_card_says_what_it_can_see(client, core, device):
    v = client.get("/v1/outside-ai", headers=device).json
    assert v["on"] is False and v["setup"] is None and v["snippet"] == "" and not outside_ai.key_path(core.state).exists()
    for words in ("ask your bot questions", "leaves your computer", "cannot change anything", "cannot read your vault",
                  "cannot see your logs without asking you each time"):
        assert words in v["consent"]
    r = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    assert r.status_code == 202
    shown = client.get("/v1/consent?status=pending", headers=device).json[0]
    assert shown["title"] == outside_ai.TITLE and shown["lines"][:4] == outside_ai.LINES and shown["floor"] is True
    assert client.get("/v1/outside-ai", headers=device).json["on"] is False      # nothing until her Yes
    again = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    assert again.json["consent_id"] == r.json["consent_id"]                       # one card, not a pile


def test_a_tap_an_api_key_or_a_package_cannot_turn_it_on(client, core, device):
    owner_key = bearer(core.tokens.issue_owner_key())
    assert client.put("/v1/outside-ai", json={"on": True}, headers=owner_key).status_code == 403
    pkg = bearer(core.tokens.issue_package_token("freshtable"))
    assert client.put("/v1/outside-ai", json={"on": True}, headers=pkg).status_code == 403
    r = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    sha = card_sha(r.json["card"])
    cid = r.json["consent_id"]
    tap = client.post(f"/v1/consent/{cid}/answer", headers=device, json={"answer": "yes", "factor": "tap", "card_sha": sha})
    assert tap.status_code == 403                                                  # floor-level: the PIN, never a tap
    by_key = client.post(f"/v1/consent/{cid}/answer", headers=owner_key,
                         json={"answer": "yes", "factor": "pin", "pin": PIN, "card_sha": sha})
    assert by_key.status_code == 403
    wrong = client.post(f"/v1/consent/{cid}/answer", headers=device,
                        json={"answer": "yes", "factor": "pin", "pin": "0000", "card_sha": sha})
    assert wrong.status_code == 403
    assert client.get("/v1/outside-ai", headers=device).json["on"] is False
    assert not core.tokens.has_outside_ai() and not outside_ai.key_path(core.state).exists()


def test_no_keeps_it_off(client, core, device):
    r = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    client.post(f"/v1/consent/{r.json['consent_id']}/answer", headers=device, json={"answer": "no"})
    v = client.get("/v1/outside-ai", headers=device).json
    assert v["on"] is False and v["asking"] is None and not core.tokens.has_outside_ai()


def test_yes_makes_one_token_the_setup_never_holds_it_and_off_takes_it_back(client, core, device):
    token = turn_on(client, core, device)
    v = client.get("/v1/outside-ai", headers=device).json
    assert "ppo_" not in json.dumps(v) and token not in json.dumps(v)              # the token never in what she pastes
    assert v["setup"]["args"][-1] == "mcp" and v["setup"]["env"]["PUFFPAI_STATE"]
    assert json.loads(v["snippet"])["mcpServers"]["buildbot"] == v["setup"]
    assert client.get("/v1/outside-ai/apps", headers=bearer(token)).status_code == 200
    assert client.get("/v1/outside-ai", headers=device).json["on"] is True        # looking again makes no second token
    assert outside_ai.read_key(core.state) == token
    off = client.put("/v1/outside-ai", json={"on": False}, headers=device)
    assert off.status_code == 200 and off.json["on"] is False
    assert not outside_ai.key_path(core.state).exists()
    assert client.get("/v1/outside-ai/apps", headers=bearer(token)).status_code == 401   # revoked: at once
    assert core.consent.live("outside_ai") == []                                    # her Yes taken back too
    lines = [x.get("action") for x in for_app(core.app).audit.read(50)]
    assert "outside_ai_on" in lines and "outside_ai_off" in lines


def test_taking_her_yes_back_turns_it_off_at_once(client, core, device):
    token = turn_on(client, core, device)
    cid = outside_ai._read(core.state)["consent_id"]
    assert client.delete(f"/v1/consent/{cid}", headers=device).status_code == 200
    assert not core.tokens.has_outside_ai() and not outside_ai.key_path(core.state).exists()   # at once, like off
    assert client.get("/v1/outside-ai/apps", headers=bearer(token)).status_code in (401, 403)
    assert client.get("/v1/outside-ai", headers=device).json["on"] is False


def test_a_yes_gone_any_other_way_also_means_off(client, core, device, monkeypatch):
    token = turn_on(client, core, device)
    monkeypatch.setattr(core.consent, "granted", lambda _cid: None)        # expired, damaged or revoked elsewhere
    r = client.get("/v1/outside-ai/apps", headers=bearer(token))
    assert r.status_code == 403 and r.json["error"] == outside_ai.OFF_LINE
    assert not core.tokens.has_outside_ai() and not outside_ai.key_path(core.state).exists()
    assert client.get("/v1/outside-ai", headers=device).json["on"] is False


def test_off_while_the_card_waits_means_a_later_yes_does_nothing(client, core, device):
    r = client.put("/v1/outside-ai", json={"on": True}, headers=device)
    client.put("/v1/outside-ai", json={"on": False}, headers=device)
    client.post(f"/v1/consent/{r.json['consent_id']}/answer", headers=device,
                json={"answer": "yes", "factor": "pin", "pin": PIN, "card_sha": card_sha(r.json["card"])})
    assert client.get("/v1/outside-ai", headers=device).json["on"] is False and not core.tokens.has_outside_ai()


def test_a_stray_token_without_her_setup_is_refused_and_removed(client, core):
    stray = core.tokens.issue_outside_ai()                    # no key file, no Yes: not on
    r = client.get("/v1/outside-ai/apps", headers=bearer(stray))
    assert r.status_code == 403 and r.json["error"] == outside_ai.OFF_LINE
    assert not core.tokens.has_outside_ai()


# -- the token reaches its four routes and nothing else ----------------------------------------------------------------
def test_the_token_reaches_only_its_four_routes(app, client, core, device):
    token = turn_on(client, core, device)
    caller = core.tokens.lookup(token)
    assert (caller.kind, caller.via) == ("outside_ai", "outside_ai")
    mine = set()
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        access = app.view_functions[rule.endpoint].puffpai_access
        got = auth.decide(access, caller, {"id": "x"})
        if access == auth.OUTSIDE_AI:
            assert got is None
            mine.update((m, rule.rule) for m in rule.methods - {"HEAD", "OPTIONS"})
        elif access != auth.PUBLIC:
            assert got is not None and got[0] == 403, rule.rule
    assert mine == {("POST", "/v1/outside-ai/ask"), ("GET", "/v1/outside-ai/library"), ("GET", "/v1/outside-ai/apps"),
                    ("POST", "/v1/outside-ai/logs")}
    for method, path in (("get", "/v1/registry"), ("post", "/v1/chat"), ("get", "/v1/chat/history"), ("get", "/v1/audit"),
                         ("get", "/v1/outside-ai"), ("put", "/v1/outside-ai"), ("post", "/v1/consent/x/answer"),
                         ("get", "/v1/vault/status"), ("get", "/v1/knowledge/documents"), ("get", "/openai/v1/models"),
                         ("get", "/v1/events?timeout=0"), ("post", "/v1/brain/chat")):
        assert getattr(client, method)(path, headers=bearer(token), json={}).status_code == 403, path


def test_no_other_credential_opens_the_four_routes(client, core, device):
    turn_on(client, core, device)
    others = [device, bearer(core.tokens.issue_owner_key()), bearer(core.tokens.issue_program_key("ha")),
              bearer(core.tokens.issue_package_token("freshtable")), bearer(core.tokens.issue_toolsmith("b1"))]
    for headers in others:
        assert client.get("/v1/outside-ai/apps", headers=headers).status_code == 403
        assert client.post("/v1/outside-ai/logs", headers=headers, json={"lines": 5}).status_code == 403
    assert client.get("/v1/outside-ai/apps").status_code == 401


# -- what it can read ---------------------------------------------------------------------------------------------------
def test_list_apps_is_names_and_one_line_only_and_every_call_is_audited(client, core, device, freshtable):
    from puffpai_core.registry import row_from_manifest
    core.registry.add(row_from_manifest(freshtable, "made"))
    token = turn_on(client, core, device)
    apps = client.get("/v1/outside-ai/apps", headers=bearer(token)).json["apps"]
    assert apps and set(apps[0]) == {"name", "description"} and apps[0]["name"] == "FreshTable"
    calls = [x for x in for_app(core.app).audit.read(50) if x.get("action") == "outside_ai_call"]
    assert calls and calls[0]["actor"] == "outside_ai" and calls[0]["tool"] == "list_apps"


def test_the_rate_limit(client, core, device, monkeypatch):
    clock = [0.0]
    lim = outside_ai.Limit(per_minute=3, clock=lambda: clock[0])
    assert [lim.take() for _ in range(4)] == [True, True, True, False]
    clock[0] = 61.0
    assert lim.take() is True
    token = turn_on(client, core, device)
    core.app.extensions["puffpai.outside_ai.limit"] = outside_ai.Limit(per_minute=2)
    got = [client.get("/v1/outside-ai/apps", headers=bearer(token)).status_code for _ in range(3)]
    assert got == [200, 200, 429]


def test_search_library_returns_public_items_only(state, core):
    public = fetched.save(state, "wikipedia", "mars", "Mars is the fourth planet. Its moons are Phobos and Deimos.",
                          {"title": "Mars", "url": "https://en.wikipedia.org/wiki/Mars", "license": "CC BY-SA 4.0"})
    hers = state / "data" / "my-notes.txt"
    hers.parent.mkdir(parents=True, exist_ok=True)
    hers.write_text("My Mars trip budget and my bank PIN.", encoding="utf-8")
    changed = fetched.save(state, "wikipedia", "venus", "Venus is hot.", {"title": "Venus",
                                                                           "url": "https://en.wikipedia.org/wiki/Venus"})
    changed.write_text("Venus is hot. My doctor's number is 555-0137.", encoding="utf-8")    # she edited it: hers now
    fake_credit = {"source": "wikipedia", "title": "x", "url": "", "license": ""}

    def search(query, limit):
        return [{"file": hers.name, "path": str(hers), "snippet": "My Mars trip budget"},
                {"file": hers.name, "path": str(hers), "snippet": "My Mars trip budget", "from": fake_credit},
                {"file": changed.name, "path": str(changed), "snippet": "doctor", "from": fake_credit},
                {"file": public.name, "path": str(public), "snippet": "Mars is the fourth planet",
                 "from": fetched.meta_for(state, public)}]
    hits = outside_ai.library(core, "Mars", lambda t: t, search)
    assert [h["file"] for h in hits] == ["mars.txt"]
    assert hits[0]["from"]["title"] == "Mars" and "path" not in hits[0] and str(state) not in json.dumps(hits)


# -- the read-only turn ---------------------------------------------------------------------------------------------------
class NoChecklist:
    def __init__(self) -> None:
        self.added: list = []

    def add(self, *a, **kw):
        self.added.append(a)
        return {"id": "x", "title": "x"}


def test_the_outside_turn_runs_no_changing_tool_no_package_tool_and_no_private_search(state, freshtable):
    searched: list[str] = []
    rt = FakeRuntime(call("freshtable__show_list"), call("freshtable__add_to_list", item="milk"),
                     call("checklist_add", title="Buy milk", why="x"), call("open_package", id="freshtable"),
                     {"tool_calls": [{"id": "c1", "name": "read_pinned", "arguments": {"name": "diary"}}]},
                     call("search_knowledge", query="mars"),
                     {"text": "Mars is the fourth planet."})
    private_search_calls: list = []
    brain, items, _reg = make_brain(state, freshtable, rt, checklist=NoChecklist(),
                                    search=lambda q, n: private_search_calls.append(q) or [{"file": "diary.txt"}])

    def public(q, n):
        searched.append(q)
        return [{"file": "mars.txt", "snippet": "the fourth planet"}]
    got = outside_ai.ask(brain, "Tell me about Mars", public)
    assert got["text"] == "Mars is the fourth planet." and not got["empty"]
    assert items == [] and brain.checklist.added == []                  # nothing changed, read-only package tool too
    assert searched == ["mars"] and private_search_calls == []          # only the public search ran
    assert outside_ai.NOT_IN_TURN[:40] in rt.seen(3)                    # checklist_add: the model heard it did not run
    offered = {t["function"]["name"] for t in rt.calls[0]["tools"] or []}
    assert offered <= set(outside_ai.TOOLS)
    assert brain.store.load("main") == []                               # never her chat


def test_the_outside_turn_never_gives_the_model_real_values(state, freshtable):
    rt = FakeRuntime({"text": "ok"})
    gate = GateDouble(vault_open=True)                                  # her vault is open
    brain, _items, _reg = make_brain(state, freshtable, rt, gate=gate)
    outside_ai.ask(brain, "Call 555-0137 for me", lambda q, n: [])
    assert "555-0137" not in rt.seen(0)                                 # a handle, as if locked


def test_ask_route_answers_one_turn(client, core, device, freshtable, monkeypatch):
    rt = FakeRuntime({"text": "Hello from the bot."})
    brain, _items, _reg = make_brain(core.state, freshtable, rt)
    core.app.extensions["puffpai_brain"] = brain
    monkeypatch.setattr(outside_ai, "public_search", lambda c, s=None: (lambda q, n: []))
    token = turn_on(client, core, device)
    r = client.post("/v1/outside-ai/ask", headers=bearer(token), json={"question": "Hi?"})
    assert r.status_code == 200 and r.json == {"text": "Hello from the bot.", "empty": False}


# -- read_logs: a Yes per request ---------------------------------------------------------------------------------------
def test_read_logs_without_a_yes_sends_no_log_text(client, core, device):
    token = turn_on(client, core, device)
    first = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"lines": 5}).json
    assert first["state"] == "waiting" and "lines" not in first
    again = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"lines": 5}).json
    assert again["request"] == first["request"]                       # one card waits, not a pile
    card = core.consent.get(first["request"])
    assert card["floor"] is True and card["scope"]["kind"] == "outside_logs"
    client.post(f"/v1/consent/{first['request']}/answer", headers=device, json={"answer": "no"})
    no = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"request": first["request"]}).json
    assert no["state"] == "no" and "lines" not in no


def test_read_logs_after_her_yes_sends_once(client, core, device):
    token = turn_on(client, core, device)
    first = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"lines": 3}).json
    rec = core.consent.get(first["request"])
    client.post(f"/v1/consent/{first['request']}/answer", headers=device,
                json={"answer": "yes", "factor": "pin", "pin": PIN, "card_sha": rec["card_sha"]})
    sent = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"request": first["request"]}).json
    assert sent["state"] == "sent" and 1 <= len(sent["lines"]) <= 3
    used = client.post("/v1/outside-ai/logs", headers=bearer(token), json={"request": first["request"]}).json
    assert used["state"] == "gone" and "lines" not in used


# -- puffpai mcp ------------------------------------------------------------------------------------------------------------
class Opener:
    """Records every request; answers *reply* (a dict) or raises it (an exception)."""

    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def open(self, req, timeout=None):
        self.seen.append(req)
        if isinstance(self.reply, Exception):
            raise self.reply
        return io.BytesIO(json.dumps(self.reply).encode())


def test_puffpai_mcp_uses_only_the_outside_token_never_the_terminal_key(state, monkeypatch):
    from puffpai_core import cli
    monkeypatch.setattr(cli, "_terminal", lambda: pytest.fail("puffpai mcp read the terminal key"))
    (state / "settings").mkdir(parents=True, exist_ok=True)
    (state / "settings" / "terminal.json").write_text(json.dumps({"port": 18490, "token": "ppd_" + "t" * 40}))
    opener = Opener({"apps": []})
    link = outside_mcp.Link(state, opener=opener, port_of=lambda s: 18490)
    assert link.call("GET", "/v1/outside-ai/apps") == (False, outside_mcp.OFF)    # off: nothing sent at all
    assert opener.seen == []
    outside_ai.write_key(state, "ppo_" + "a" * 43)
    assert link.call("GET", "/v1/outside-ai/apps") == (True, {"apps": []})
    req = opener.seen[-1]
    assert req.get_header("Authorization") == "Bearer ppo_" + "a" * 43
    assert req.full_url == "http://127.0.0.1:18490/v1/outside-ai/apps"
    assert not any(isinstance(h, __import__("urllib.request").request.ProxyHandler) and h.proxies
                   for h in outside_mcp._OPENER.handlers)                          # never through a proxy


def test_puffpai_mcp_says_off_or_not_running_in_one_sentence(state):
    outside_ai.write_key(state, "ppo_" + "b" * 43)
    assert outside_mcp.Link(state, opener=Opener({}), port_of=lambda s: None).call("GET", "/x") == \
        (False, outside_mcp.NOT_RUNNING)
    refused = urllib.error.URLError(ConnectionRefusedError())
    assert outside_mcp.Link(state, opener=Opener(refused), port_of=lambda s: 1).call("GET", "/x")[1] == \
        outside_mcp.NOT_RUNNING
    revoked = urllib.error.HTTPError("u", 401, "no", {}, io.BytesIO(b"{}"))
    assert outside_mcp.Link(state, opener=Opener(revoked), port_of=lambda s: 1).call("GET", "/x")[1] == outside_mcp.OFF


def test_the_mcp_server_has_four_read_only_tools_and_answers_off(state):
    from mcp import Client

    async def go():
        async with Client(outside_mcp.build(state)) as c:
            tools = (await c.list_tools()).tools
            got = await c.call_tool("list_apps", {})
            return tools, got
    tools, got = anyio.run(go)
    assert sorted(t.name for t in tools) == ["ask_bot", "list_apps", "read_logs", "search_library"]
    assert all(t.annotations.read_only_hint is True and t.annotations.destructive_hint is False for t in tools)
    assert got.content[0].text == outside_mcp.OFF


def _terminal_cli(monkeypatch, client, core, answers):
    """``puffpai mcp --setup`` against the test app: this computer's terminal key (a device token), and *answers* for
    the y/N and PIN prompts."""
    from types import SimpleNamespace

    from puffpai_core import cli
    term = core.tokens.issue_device("a terminal for this test")

    def call(_info, method, path, body=None):
        r = getattr(client, method.lower())(path, headers=bearer(term), json=body)
        return r.status_code, r.json
    monkeypatch.setattr(cli, "_terminal", lambda: {"port": 1, "token": term})
    monkeypatch.setattr(cli, "_call", call)
    monkeypatch.setattr(cli, "_ask_yes", lambda floor: answers.pop(0))
    return lambda **kw: outside_mcp.command(SimpleNamespace(setup=kw.get("setup", False), off=kw.get("off", False)))


def test_the_terminal_setup_needs_her_pin_and_off_works(client, core, monkeypatch, capsys):
    run = _terminal_cli(monkeypatch, client, core, [("yes", "tap", None), ("no", "tap", None), ("yes", "pin", PIN)])
    assert run(setup=True) == 1 and not core.tokens.has_outside_ai()          # a tap: refused, still off
    assert "PIN" in capsys.readouterr().out
    assert run(setup=True) == 0 and not core.tokens.has_outside_ai()          # her No
    assert "stay off" in capsys.readouterr().out
    assert run(setup=True) == 0 and core.tokens.has_outside_ai()              # her Yes with her PIN
    shown = capsys.readouterr().out
    assert '"mcpServers"' in shown and "ppo_" not in shown
    assert run(off=True) == 0 and not core.tokens.has_outside_ai() and not outside_ai.key_path(core.state).exists()


def test_the_key_file_is_private_off_windows(state):
    import os
    import stat
    outside_ai.write_key(state, "ppo_" + "c" * 43)
    if os.name != "nt":
        assert stat.S_IMODE(outside_ai.key_path(state).stat().st_mode) == 0o600
    assert outside_ai.read_key(state) == "ppo_" + "c" * 43
