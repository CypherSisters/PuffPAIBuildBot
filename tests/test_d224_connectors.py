"""D224 (lane c-templates): one connector template per way in, and ComfyUI made from the web API one.

Every test works on a copy, with stand-in servers and programs it makes itself, on ports the OS picks. Nothing here
calls the owner's ComfyUI (port 8188) or the internet: the ComfyUI package's base is pointed at a stand-in first."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import REPO
from puffpai_core import cli

TEMPLATES = {way: REPO / "templates" / f"connector-{way}" for way in ("web-api", "command", "files")}
COMFY = REPO / "packages" / "comfyui"
TOKEN = "t" * 32


def _copy(src: Path, dest: Path, conn: dict | None = None, manifest: dict | None = None) -> Path:
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__"))
    if conn is not None:
        (dest / "connector.json").write_text(json.dumps(conn), encoding="utf-8")
    if manifest is not None:
        (dest / "puffpai.json").write_text(json.dumps(manifest), encoding="utf-8")
    return dest


def _read(folder: Path) -> tuple[dict, dict]:
    return (json.loads((folder / "connector.json").read_text(encoding="utf-8")),
            json.loads((folder / "puffpai.json").read_text(encoding="utf-8")))


def _module(folder: Path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(folder))
    for name in ("connector",):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location(f"d224_{folder.name}_{id(folder)}", folder / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.base = sys.modules["connector"]                     # connector.py, the shared part
    return mod


def _thing(way: str, tmp_path, monkeypatch, conn=None, manifest=None, env=None, src=None):
    """The server's object for a copy of a template (or *src*), with *conn* / *manifest* changed by a function."""
    folder = _copy(src or TEMPLATES[way], tmp_path / f"pkg-{way}")
    c, m = _read(folder)
    if conn:
        conn(c)
    if manifest:
        manifest(m)
    mod = _module(folder, monkeypatch)
    cls = {"web-api": "WebApi", "command": "Command", "files": "Files"}[way]
    return mod, getattr(mod, cls)(c, m, env or {})


# -- stand-ins --------------------------------------------------------------------------------------------------------
class StandIn(BaseHTTPRequestHandler):
    """Shaped like ComfyUI's own routes (docs.comfy.org "Routes"), plus a redirect and a very long answer."""
    seen: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj, headers=None):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.seen.append(("GET", self.path, dict(self.headers), None))
        path = self.path.split("?", 1)[0]
        if path == "/":
            return self._send(200, {"ok": True})
        if path == "/system_stats":
            return self._send(200, {"system": {"os": "nt", "python_version": "3.12"}, "devices": [{"name": "cuda:0"}],
                                    "extra": "x"})
        if path == "/queue":
            return self._send(200, {"queue_running": [], "queue_pending": [], "extra": "x"})
        if path == "/models/checkpoints":
            return self._send(200, ["v1-5-pruned-emaonly.safetensors"])
        if path.startswith("/history"):
            return self._send(200, {"abc": {"status": {"completed": True}}})
        if path == "/moved":
            return self._send(302, {}, {"Location": "http://127.0.0.1:1/elsewhere"})
        if path == "/big":
            return self._send(200, {"text": "x" * 100_000})
        self._send(404, {"error": "no"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        self.seen.append(("POST", self.path, dict(self.headers), body))
        self._send(200, {"prompt_id": "p1", "number": 1, "node_errors": {}, "extra": "x"})


@pytest.fixture
def standin():
    handler = type("H", (StandIn,), {"seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], handler.seen
    server.shutdown()
    server.server_close()


def _closed_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _point(port: int):
    """Point a web API connector's two files at 127.0.0.1:<port>."""
    def conn(c):
        c["base"] = f"http://127.0.0.1:{port}"

    def manifest(m):
        m["reach"]["address"] = f"http://127.0.0.1:{port}"
        m["needs"]["local_services"] = [{"name": m["reach"]["what"], "port": port}]
    return conn, manifest


# -- the files as written -----------------------------------------------------------------------------------------------
def test_the_shared_part_is_the_same_everywhere():
    shared = (TEMPLATES["web-api"] / "connector.py").read_bytes()
    for folder in [*TEMPLATES.values(), COMFY]:
        assert (folder / "connector.py").read_bytes() == shared, folder
    assert (COMFY / "server.py").read_bytes() == (TEMPLATES["web-api"] / "server.py").read_bytes()


@pytest.mark.parametrize("folder", [*TEMPLATES.values(), COMFY], ids=lambda p: p.name)
def test_each_one_as_written_agrees_with_itself(folder, tmp_path):
    copy_ = _copy(folder, tmp_path / "c")
    got = subprocess.run([sys.executable, "-B", "server.py", "--check"], cwd=copy_, capture_output=True, text=True,
                         timeout=60)
    assert got.returncode == 0 and "agree" in got.stdout, got.stdout + got.stderr


@pytest.mark.parametrize("folder", [*TEMPLATES.values(), COMFY], ids=lambda p: p.name)
def test_the_only_schema_problems_are_the_two_new_fields(folder):
    """Until the new fields are in the contract, the manifest is valid without them (and nothing else is wrong)."""
    from puffpai_core.packages import manifest as manifest_mod
    m = json.loads((folder / "puffpai.json").read_text(encoding="utf-8").replace("__ID__", "my-thing"))
    m.pop("reach")
    m["needs"].pop("local_services", None)
    assert manifest_mod.validate(m) == []


# -- web API: the rules -------------------------------------------------------------------------------------------------
def _ability(**over):
    return {"name": "x_thing", "does": "Does a harmless thing.", "changes": False, "method": "GET", "path": "/x",
            "args": {}, **over}


@pytest.mark.parametrize("path", ["/../admin", "/a/../../b", "http://evil.example/x", "//evil.example/x",
                                  "/a@evil.example", "/a\\b", "x", "/%2e%2e/x", "/a:b"])
def test_a_path_that_could_leave_the_base_is_refused(path, tmp_path, monkeypatch):
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=lambda c: c["abilities"].append(_ability(path=path)))
    assert any("path" in p for p in t.problems())


@pytest.mark.parametrize("base", ["http://user:pw@127.0.0.1:8765", "ftp://127.0.0.1:8765", "http://127.0.0.1:8765?k=1",
                                  "http://localhost:8765", "file:///etc"])
def test_a_base_that_is_not_one_plain_address_is_refused(base, tmp_path, monkeypatch):
    def conn(c):
        c["base"] = base
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn)
    assert any("base" in p or "127.0.0.1" in p for p in t.problems())


def test_methods_and_changes(tmp_path, monkeypatch):
    def conn(c):
        c["abilities"] = [_ability(name="a_trace", method="TRACE"), _ability(name="b_post", method="POST"),
                          _ability(name="c_delete", method="DELETE", changes=True)]
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn, manifest=lambda m: m["abilities"].update(
        changes=["c_delete"]))
    found = " ".join(t.problems())
    assert "abilities[0].method must be one of GET, POST, PUT, PATCH, DELETE" in found
    assert 'abilities[1] uses POST, so it must be marked "changes": true' in found
    assert "abilities[2]" not in found


def test_the_two_files_must_agree_on_what_changes(tmp_path, monkeypatch):
    def conn(c):
        c["abilities"].append(_ability(name="make_it", method="POST", changes=True))
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn)
    assert any("abilities.changes in puffpai.json must list exactly" in p for p in t.problems())
    _mod, t = _thing("web-api", tmp_path / "2", monkeypatch, conn=conn,
                     manifest=lambda m: m["abilities"].update(changes=["make_it"]))
    assert t.problems() == []
    _mod, t = _thing("web-api", tmp_path / "3", monkeypatch, manifest=lambda m: m["abilities"].update(changes=["status"]))
    assert any("must list exactly" in p for p in t.problems())


def test_the_server_will_not_start_when_they_disagree(tmp_path):
    c, m = _read(TEMPLATES["web-api"])
    m["abilities"]["changes"] = ["status"]
    folder = _copy(TEMPLATES["web-api"], tmp_path / "c", manifest=m)
    got = subprocess.run([sys.executable, "-B", "server.py", "--port", "1"], cwd=folder, capture_output=True,
                         text=True, timeout=60)
    assert got.returncode == 1 and "must list exactly" in got.stdout


def test_eight_abilities_at_most(tmp_path, monkeypatch):
    def conn(c):
        c["abilities"] = [_ability(name=f"a{i}") for i in range(9)]
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn)
    assert any("8 abilities at most" in p for p in t.problems())


def test_where_it_may_call_is_declared(tmp_path, monkeypatch):
    _mod, t = _thing("web-api", tmp_path, monkeypatch, manifest=lambda m: m["needs"].update(local_services=[]))
    assert any("needs.local_services" in p for p in t.problems())
    _mod, t = _thing("web-api", tmp_path / "2", monkeypatch, manifest=lambda m: m["reach"].update(address="x"))
    assert any("reach.address" in p for p in t.problems())

    def outside(c):
        c["base"] = "https://api.example.com"
    _mod, t = _thing("web-api", tmp_path / "3", monkeypatch, conn=outside,
                     manifest=lambda m: m["reach"].update(address="https://api.example.com"))
    assert any("needs.hosts in puffpai.json must name api.example.com" in p for p in t.problems())


def test_a_key_comes_only_from_the_vault(tmp_path, monkeypatch, standin):
    port, seen = standin
    point_c, point_m = _point(port)

    def conn(c):
        point_c(c)
        c["key"] = {"env": "THING_KEY", "header": "Authorization", "prefix": "Bearer "}

    def manifest(m):
        point_m(m)
        m["needs"]["keys"] = [{"name": "THING_KEY", "why": "It needs a key."}]
    _mod, t = _thing("web-api", tmp_path, monkeypatch, conn=conn, manifest=manifest, env={"THING_KEY": "k-123"})
    assert t.problems() == []
    t.call("status", {})
    assert seen[-1][2].get("Authorization") == "Bearer k-123"
    mod, t = _thing("web-api", tmp_path / "2", monkeypatch, conn=conn, manifest=manifest, env={})
    with pytest.raises(mod.Refused, match="needs its key"):
        t.call("status", {})
    # a key written into connector.json, or one not declared in needs.keys, is refused
    for key in ({"env": "THING_KEY", "header": "Authorization", "value": "k-123"}, {"env": "OTHER", "header": "X"}):
        _mod, t = _thing("web-api", tmp_path / f"k{len(key)}{key['env']}", monkeypatch, manifest=manifest,
                         conn=lambda c, key=key: (point_c(c), c.update(key=key)))
        assert any("lives in your vault" in p for p in t.problems())


def test_a_path_argument_can_not_climb_out(tmp_path, monkeypatch, standin):
    port, seen = standin
    point_c, point_m = _point(port)
    mod, t = _thing("web-api", tmp_path, monkeypatch, src=COMFY, conn=point_c, manifest=point_m)
    for bad in ("..", ".", ""):
        with pytest.raises(mod.Refused):
            t.call("job_result", {"prompt_id": bad})
    t.call("job_result", {"prompt_id": "../../x?y=1"})
    assert seen[-1][1] == "/history/..%2F..%2Fx%3Fy%3D1"
    with pytest.raises(mod.Refused, match="no argument called"):
        t.call("job_result", {"prompt_id": "a", "other": 1})
    with pytest.raises(mod.Refused, match="must be a string"):
        t.call("job_result", {"prompt_id": 5})


def test_a_redirect_is_never_followed(tmp_path, monkeypatch, standin):
    port, seen = standin
    point_c, point_m = _point(port)
    mod, t = _thing("web-api", tmp_path, monkeypatch, conn=lambda c: (point_c(c), c["abilities"].append(
        _ability(name="moved", path="/moved"))), manifest=point_m)
    with pytest.raises(mod.Refused, match="answered 302"):
        t.call("moved", {})
    assert [s[1] for s in seen] == ["/moved"]


def test_an_answer_is_cut_at_64_kb(tmp_path, monkeypatch, standin):
    port, _seen = standin
    point_c, point_m = _point(port)
    mod, t = _thing("web-api", tmp_path, monkeypatch, conn=lambda c: (point_c(c), c["abilities"].append(
        _ability(name="big", path="/big"))), manifest=point_m)
    answer = mod.base.mcp_answer("x", t.abilities, t.call, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": "big", "arguments": {}}})
    text = answer["result"]["content"][0]["text"]
    assert text.endswith("[Cut off at 64 KB: the answer was longer than that.]")
    assert len(text.encode("utf-8")) < 64 * 1024 + 100


def test_when_the_thing_is_not_running_every_tool_says_one_plain_line(tmp_path, monkeypatch):
    point_c, point_m = _point(_closed_port())
    mod, t = _thing("web-api", tmp_path, monkeypatch, src=COMFY, conn=point_c, manifest=point_m)
    line = "ComfyUI isn't answering on this computer. Start it and try again."
    for a in t.abilities:
        args = {n: "v1-5.safetensors" for n in a["args"]}
        with pytest.raises(mod.Refused) as got:
            t.call(a["name"], args)
        assert str(got.value) == line
    assert t.health() == {"what": "ComfyUI", "answering": False, "line": line}


# -- ComfyUI, against a stand-in ----------------------------------------------------------------------------------------
def _post(port, msg, token=TOKEN):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(msg).encode("utf-8"),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as r:
        return json.loads(r.read())


def test_comfyui_through_its_own_mcp_server(tmp_path, monkeypatch, standin):
    port, seen = standin
    point_c, point_m = _point(port)
    mod, t = _thing("web-api", tmp_path, monkeypatch, src=COMFY, conn=point_c, manifest=point_m)
    assert t.problems() == []
    server = mod.base.make_server(0, TOKEN, "comfyui", t.abilities, t.call, t.health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    me = server.server_address[1]
    try:
        with pytest.raises(urllib.error.HTTPError) as no:
            _post(me, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token="wrong")
        assert no.value.code == 401
        tools = _post(me, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        assert [x["name"] for x in tools] == ["system_stats", "queue_status", "list_models", "recent_results",
                                             "job_result", "make_picture"]
        assert {x["name"] for x in tools if not x["annotations"]["readOnlyHint"]} == {"make_picture"}

        def call(name, args=None):
            got = _post(me, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                             "params": {"name": name, "arguments": args or {}}})["result"]
            assert not got.get("isError"), got
            return json.loads(got["content"][0]["text"])
        assert call("system_stats") == {"system": {"os": "nt", "python_version": "3.12"}, "devices": [{"name": "cuda:0"}]}
        assert call("queue_status") == {"queue_running": [], "queue_pending": []}
        assert call("list_models") == ["v1-5-pruned-emaonly.safetensors"]
        call("recent_results")
        assert seen[-1][1] == "/history?max_items=3"
        assert call("make_picture", {"words": "a red fox", "checkpoint": "v1-5-pruned-emaonly.safetensors"}) == {
            "prompt_id": "p1", "number": 1, "node_errors": {}}
        method, path, _h, body = seen[-1]
        assert (method, path) == ("POST", "/prompt")
        want = copy.deepcopy(next(a for a in _read(COMFY)[0]["abilities"] if a["name"] == "make_picture")["body"])
        want["prompt"]["4"]["inputs"]["ckpt_name"] = "v1-5-pruned-emaonly.safetensors"
        want["prompt"]["6"]["inputs"]["text"] = "a red fox"
        assert body == want                                  # only the two slots changed
        h = urllib.request.Request(f"http://127.0.0.1:{me}/health", headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(h, timeout=30) as r:
            assert json.loads(r.read()) == {"ok": True, "what": "ComfyUI", "answering": True, "line": ""}
    finally:
        server.shutdown()
        server.server_close()


# -- command ------------------------------------------------------------------------------------------------------------
def _cmd(tmp_path, monkeypatch, run, args=None, **over):
    def conn(c):
        c["program"] = sys.executable
        c["abilities"] = [{"name": "say", "does": "Says the words back.", "changes": False, "run": run,
                           "args": args or {}, **over}]
    return _thing("command", tmp_path, monkeypatch, conn=conn,
                  manifest=lambda m: m["reach"].update(address=sys.executable), env={"PUFFPAI_DATA": str(tmp_path / "d")})


ECHO = ["-c", "import sys; print(sys.argv[1:])", "{word}"]
WORD = {"word": {"type": "string", "does": "A word."}}


def test_a_command_runs_with_no_shell_one_word_per_slot(tmp_path, monkeypatch):
    _mod, t = _cmd(tmp_path, monkeypatch, ECHO, WORD)
    assert t.problems() == []
    assert t.call("say", {"word": "a; echo hi && b"}).strip() == "['a; echo hi && b']"


def test_a_slot_value_may_not_begin_with_a_dash(tmp_path, monkeypatch):
    mod, t = _cmd(tmp_path, monkeypatch, ECHO, WORD)
    for bad in ("--output=/x", "-rf", "two\nlines", ""):
        with pytest.raises(mod.Refused):
            t.call("say", {"word": bad})
    _mod, t = _cmd(tmp_path / "2", monkeypatch, ECHO, WORD, dash_ok=True)
    assert t.call("say", {"word": "-n"}).strip() == "['-n']"


@pytest.mark.parametrize("run", [["--out={word}"], ["{word}", "{word}"], ["{other}"], "--version"])
def test_slots_are_whole_words_and_match_the_args(run, tmp_path, monkeypatch):
    _mod, t = _cmd(tmp_path, monkeypatch, run, WORD)
    assert t.problems()


@pytest.mark.parametrize("program", ["bash", "cmd", "powershell", os.path.join("x", "go.bat"), "GO.CMD", "a|b"])
def test_never_a_shell_or_a_script_file(program, tmp_path, monkeypatch):
    def conn(c):
        c["program"] = program
    _mod, t = _thing("command", tmp_path, monkeypatch, conn=conn, manifest=lambda m: m["reach"].update(address=program))
    assert any("never a shell" in p for p in t.problems())


def test_a_command_is_stopped_after_its_time_and_its_output_cut(tmp_path, monkeypatch):
    mod, t = _cmd(tmp_path, monkeypatch, ["-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(mod, "TIMEOUT", 1)
    with pytest.raises(mod.Refused, match="did not finish within 1 seconds"):
        t.call("say", {})
    mod, t = _cmd(tmp_path / "2", monkeypatch, ["-c", "print('x' * 100000)"])
    answer = mod.base.mcp_answer("x", t.abilities, t.call, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": "say", "arguments": {}}})
    assert answer["result"]["content"][0]["text"].endswith("longer than that.]")


def test_a_command_that_is_not_installed_says_so(tmp_path, monkeypatch):
    def conn(c):
        c["program"] = "no-such-program-d224"
    mod, t = _thing("command", tmp_path, monkeypatch, conn=conn,
                    manifest=lambda m: m["reach"].update(address="no-such-program-d224"))
    assert t.problems() == []
    with pytest.raises(mod.Refused, match="isn't on this computer"):
        t.call("version", {})
    assert t.health()["answering"] is False


# -- files --------------------------------------------------------------------------------------------------------------
class FakeCore:
    """What ``GET /v1/owner-files?path=`` answers: hers inside *mine*, else the Core's own refusal."""

    def __init__(self, mine, place="mine"):
        self.mine, self.place = os.path.realpath(mine), place

    def ask(self, path=None):
        if path is None:
            return {"made": self.mine}
        real = os.path.realpath(path)
        if not os.path.isfile(real):
            return {"line": "I could not find that file."}
        if os.path.commonpath([real, self.mine]) != self.mine:
            return {"line": "I can only change files in your data folder or a folder you linked."}
        return {"path": real, "place": self.place}


def _files(tmp_path, monkeypatch, write=False, place="mine"):
    mine = tmp_path / "mine"
    notes = mine / "notes"
    notes.mkdir(parents=True)
    (notes / "list.md").write_text("milk", encoding="utf-8")
    (notes / "big.txt").write_text("x" * 3000, encoding="utf-8")
    (notes / "photo.png").write_bytes(b"\x89PNG")
    (notes / "bad.txt").write_bytes(b"\xff\xfe\x00bad")
    (mine / "secret.md").write_text("not in the folder", encoding="utf-8")

    def conn(c):
        c.update(folder=str(notes), max_kb=2, write=write)

    def manifest(m):
        m["needs"]["owner_files"] = "write" if write else "read"
        m["abilities"]["changes"] = ["write"] if write else []
    mod, t = _thing("files", tmp_path, monkeypatch, conn=conn, manifest=manifest)
    t.core = FakeCore(mine, place)
    return mod, t, notes


def test_files_lists_and_reads_only_what_the_core_says_is_hers(tmp_path, monkeypatch):
    mod, t, notes = _files(tmp_path, monkeypatch)
    assert t.problems() == []
    assert [a["name"] for a in t.abilities] == ["list", "read"]
    assert [f["path"] for f in json.loads(t.call("list", {}))] == ["bad.txt", "big.txt", "list.md"]
    assert t.call("read", {"path": "list.md"}) == "milk"
    for path, why in (("../secret.md", "not in the folder"), ("photo.png", "only work on"),
                      ("big.txt", "over 2 KB"), ("bad.txt", "not plain text"), ("nope.md", "could not find")):
        with pytest.raises(mod.Refused, match=why):
            t.call("read", {"path": path})
    t.core = FakeCore(tmp_path / "elsewhere")                # the Core says none of these are hers
    (tmp_path / "elsewhere").mkdir()
    with pytest.raises(mod.Refused, match="only change files in your data folder"):
        t.call("list", {})
    with pytest.raises(mod.Refused, match="only change files in your data folder"):
        t.call("read", {"path": "list.md"})


def test_files_write_is_marked_and_keeps_a_linked_original(tmp_path, monkeypatch):
    _mod, t, notes = _files(tmp_path, monkeypatch, write=True, place="linked")
    assert t.problems() == []
    w = next(a for a in t.abilities if a["name"] == "write")
    assert w["changes"] is True and set(w["args"]) == {"path", "text"}
    assert t.call("write", {"path": "list.md", "text": "milk\neggs"}).startswith("Changed list.md.")
    assert (notes / "list.md").read_text(encoding="utf-8") == "milk\neggs"
    assert (notes / "list (before BuildBot).md").read_text(encoding="utf-8") == "milk"


def test_files_write_must_agree_with_owner_files(tmp_path, monkeypatch):
    _mod, t, _n = _files(tmp_path, monkeypatch, write=True)
    t.manifest["needs"]["owner_files"] = "read"
    assert any('needs.owner_files in puffpai.json must be "write"' in p for p in t.problems())
    t.manifest["needs"]["owner_files"] = "write"
    t.manifest["abilities"]["changes"] = []
    assert any("must list exactly" in p for p in t.problems())


# -- puffpai new connector ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("way", ["web-api", "command", "files"])
def test_new_connector_writes_one_that_agrees(way, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["new", "connector", "my-thing", "--way", way]) == 0
    folder = tmp_path / "my-thing"
    assert not [p for p in folder.rglob("*") if p.is_file() and p.suffix != ".svg"
                and ("__ID__" in p.read_text(encoding="utf-8") or "__NAME__" in p.read_text(encoding="utf-8"))]
    _c, m = _read(folder)
    assert m["id"] == "my-thing" and m["name"] == "My Thing" and m["reach"]["way"] == way.replace("-", "_")
    got = subprocess.run([sys.executable, "-B", "server.py", "--check"], cwd=folder, capture_output=True, text=True,
                         timeout=60)
    assert got.returncode == 0, got.stdout
    assert "Fill in connector.json" in capsys.readouterr().out


def test_new_connector_for_a_tool_server_says_there_is_nothing_to_build(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["new", "connector", "my-server", "--way", "tool-server"]) == 0
    assert [p.name for p in (tmp_path / "my-server").iterdir()] == ["README.md"]
    assert "nothing to build" in capsys.readouterr().out


def test_new_connector_needs_a_way_and_writes_nothing_without_one(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["new", "connector", "my-thing"]) == 2
    with pytest.raises(SystemExit):
        cli.main(["new", "connector", "my-thing", "--way", "screen"])
    assert list(tmp_path.iterdir()) == []


# -- puffpai check, with the two new fields known --------------------------------------------------------------------------
@pytest.fixture
def new_fields_known(monkeypatch):
    """The contract with ``reach`` and ``needs.local_services`` in it, as the brief gives them (another lane adds
    them to contracts/puffpai-package.schema.json). Already there: nothing changes."""
    from jsonschema import Draft202012Validator
    from puffpai_core.packages import manifest as manifest_mod
    schema = copy.deepcopy(manifest_mod.schema())
    schema["properties"].setdefault("reach", {"type": "object", "required": ["way", "what"], "properties": {
        "way": {"enum": ["tool_server", "web_api", "command", "files"]}, "what": {"type": "string", "minLength": 1},
        "address": {"type": "string"}}, "additionalProperties": False})
    schema["properties"]["needs"]["properties"].setdefault("local_services", {"type": "array", "items": {
        "type": "object", "required": ["name", "port"], "additionalProperties": False, "properties": {
            "name": {"type": "string", "minLength": 1}, "port": {"type": "integer", "minimum": 1, "maximum": 65535}}}})
    validator = Draft202012Validator(schema)
    monkeypatch.setattr(manifest_mod, "schema", lambda: schema)
    monkeypatch.setattr(manifest_mod, "_validator", lambda: validator)


@pytest.mark.parametrize("name", ["web-api", "command", "files", "comfyui"])
def test_each_passes_puffpai_check_levels_1_and_2(name, tmp_path, monkeypatch, new_fields_known, standin, capsys):
    from puffpai_core.packages.check import FAIL, check
    if name == "comfyui":                                    # never the owner's ComfyUI: the stand-in
        c, m = _read(COMFY)
        point_c, point_m = _point(standin[0])
        point_c(c)
        point_m(m)
        folder = _copy(COMFY, tmp_path / "comfyui", conn=c, manifest=m)
    else:                                                    # the template as written, through puffpai new
        monkeypatch.chdir(tmp_path)
        assert cli.main(["new", "connector", "my-thing", "--way", name]) == 0
        folder = tmp_path / "my-thing"
    report = check(folder, start_timeout_s=60)
    assert report.passed() >= 2, "\n".join(report.lines())
    assert not [i for i in report.items if i[2] == FAIL], "\n".join(report.lines())
