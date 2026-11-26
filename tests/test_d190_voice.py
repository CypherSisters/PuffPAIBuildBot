"""D190: voice, in its smallest form. The Core's routes (``api/groups/voice.py``, ``zone2/voice.py``), the voice
package's own downloader and server (``packages/local-voice``), Steward's install-only proxy and caller key for a
walled process, and the page's pure rules (``tests/js/voice.test.js``).

The speech engines are never run here: a fake provider answers the slot's wire form on 127.0.0.1.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import REPO, record_install, wait_for
from puffpai_core.api import create_app
from puffpai_core.zone2 import voice

PKG = REPO / "packages" / "local-voice"
NODE = shutil.which("node")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fetch_models = _load("voice_fetch_models", PKG / "fetch_models.py")
server = _load("voice_server", PKG / "server.py")


def wav_bytes(seconds: float = 1.0, rate: int = 16000, channels: int = 1, width: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(seconds * rate) * channels if width == 2 else b"\x01" * int(seconds * rate))
    return buf.getvalue()


# -- a fake provider of both slots, on 127.0.0.1 --------------------------------------------------------------------
class FakeProvider:
    KEY = "caller-key-for-tests"

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, str]] = []
        self.mode = "ok"
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                return

            def _send(self, code, body, kind="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                self._send(200 if fake.mode != "loading" else 503, b"{}")

            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.calls.append((self.path, len(body), self.headers.get("X-PuffPAI-Caller") or ""))
                if self.headers.get("X-PuffPAI-Caller") != fake.KEY:
                    return self._send(403, b"{}")
                if fake.mode == "fail":
                    return self._send(500, b'{"error": "my secret words"}')
                if fake.mode == "loading":
                    return self._send(503, b"{}")
                if self.path == "/speech-in":
                    text = "x" * 5000 if fake.mode == "long" else "add milk to the shopping list"
                    return self._send(200, json.dumps({"text": text}).encode())
                if fake.mode == "not_wav":
                    return self._send(200, b"<html>no</html>", "audio/wav")
                return self._send(200, wav_bytes(0.5, 22050), "audio/wav")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()


@pytest.fixture
def app(state):
    return create_app(state)


@pytest.fixture
def core(app):
    return app.extensions["puffpai"]


@pytest.fixture
def client(app):
    return app.test_client()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def device(core):
    return bearer(core.tokens.issue_device("Sam's laptop"))


@pytest.fixture
def no_start(core, monkeypatch):
    """Nothing may be started, set up or spawned: voice off must load nothing."""
    from puffpai_core.steward import jobs

    def refuse(*_a, **_k):
        raise AssertionError("voice started something")
    monkeypatch.setattr(core.steward, "start", refuse)
    monkeypatch.setattr(core.steward, "setup", refuse)
    monkeypatch.setattr(jobs.Job, "spawn", classmethod(lambda cls, *a, **k: refuse()))
    monkeypatch.setattr(core.packages, "add", refuse)


def provider_row(status="running", pid="speech-test"):
    return {"id": pid, "kind": "provider", "name": "Speech test", "origin": "made", "status": status, "reads": "raw",
            "provides": [{"slot": "zone2.speech-in", "contract": 1}, {"slot": "zone2.speech-out", "contract": 1}],
            }


@pytest.fixture
def fake(core, monkeypatch):
    f = FakeProvider()
    core.registry.add(provider_row())
    monkeypatch.setattr(core.steward, "caller", lambda pid: (f.port, f.KEY) if pid == "speech-test" else None)
    yield f
    f.close()


def _files(*roots: Path) -> set[str]:
    out = set()
    for root in roots:
        for p in Path(root).rglob("*"):
            try:
                if p.is_file():
                    out.add(str(p))
            except OSError:
                continue
    return out


# -- who may call -----------------------------------------------------------------------------------------------------
def test_only_her_paired_device_may_use_voice(core, client, fake):
    owner_key = bearer(core.tokens.issue_owner_key())
    package = bearer(core.tokens.issue_package_token("speech-test"))
    program = bearer(core.tokens.issue_program_key("home assistant"))
    calls = [("get", "/v1/voice", {}), ("post", "/v1/voice/hear", {"data": wav_bytes(), "content_type": "audio/wav"}),
             ("post", "/v1/voice/say", {"json": {"text": "hello"}})]
    for method, path, kw in calls:
        assert getattr(client, method)(path, **kw).status_code == 401, path
        for who in (owner_key, package, program):
            assert getattr(client, method)(path, headers=who, **kw).status_code in (401, 403), (path, who)
    assert fake.calls == []                                     # nothing reached the provider


# -- voice off: one plain line, and nothing loads ---------------------------------------------------------------------
def test_voice_off_says_so_and_loads_nothing(core, client, device, no_start):
    r = client.get("/v1/voice", headers=device)
    assert r.status_code == 200 and r.json["state"] == "off" and r.json["builtin"] == "local-voice"
    for path, kw in (("/v1/voice/hear", {"data": wav_bytes(), "content_type": "audio/wav"}),
                     ("/v1/voice/say", {"json": {"text": "hello"}})):
        r = client.post(path, headers=device, **kw)
        assert r.status_code == 409 and r.json == {"error": voice.OFF_LINE, "state": "off"}, path
    core.registry.add(provider_row(status="stopped"))           # installed, but she turned it off
    r = client.post("/v1/voice/say", headers=device, json={"text": "hello"})
    assert r.status_code == 409 and r.json["state"] == "stopped" and "Turn it on again" in r.json["error"]
    assert client.get("/v1/voice", headers=device).json["state"] == "stopped"


def test_a_running_row_with_no_live_process_is_starting_not_on(core, client, device, monkeypatch, no_start):
    core.registry.add(provider_row())
    monkeypatch.setattr(core.steward, "caller", lambda pid: None)
    r = client.post("/v1/voice/say", headers=device, json={"text": "hello"})
    assert r.status_code == 409 and r.json["state"] == "starting"


def test_two_providers_and_no_pick_is_refused(core, client, device, fake):
    core.registry.add(provider_row(pid="speech-two"))
    r = client.post("/v1/voice/say", headers=device, json={"text": "hello"})
    assert r.status_code == 409 and r.json["state"] == "two" and fake.calls == []


def test_the_providers_list_says_what_voice_really_uses(core, client, device, fake):
    def slots():
        return {s["slot"]: s for s in client.get("/v1/providers", headers=device).json}
    on = slots()                                                # running, nothing picked: voice uses it
    assert client.get("/v1/voice", headers=device).json["id"] == "speech-test"
    assert on["zone2.speech-in"]["active"] == on["zone2.speech-out"]["active"] == "speech-test"
    assert [on[s]["own"] for s in ("zone2.speech-in", "zone2.vision", "zone2.reranker")] == [False, False, False]
    assert [on[s]["own"] for s in ("zone1.vault-store", "zone2.runtime", "zone2.embedder")] == [True, True, True]
    core.registry.update("speech-test", status="stopped")      # she turned voice off: nothing fills the slot
    off = slots()
    assert off["zone2.speech-in"]["active"] is None and off["zone2.speech-in"]["installed"] == ["speech-test"]


# -- bodies that are not what they should be never reach the provider ---------------------------------------------------
def test_bad_recordings_are_refused_before_the_provider(client, device, fake):
    def hear(body, kind="audio/wav"):
        return client.post("/v1/voice/hear", headers=device, data=body, content_type=kind)
    assert hear(wav_bytes(), "application/octet-stream").status_code == 415
    assert hear(b"RIFF\x00\x00\x00\x00WAVEnot really a wav at all, just words" * 2).status_code == 400
    assert hear(b"<html>not audio</html>").status_code == 400
    assert hear(wav_bytes(rate=8000)).status_code == 400                      # another rate
    assert hear(wav_bytes(channels=2)).status_code == 400                     # stereo
    assert hear(wav_bytes(width=1)).status_code == 400                        # 8-bit
    too_long = hear(wav_bytes(seconds=60.05))                                  # under the byte cap, over 60 seconds
    assert too_long.status_code == 400 and too_long.json["error"] == voice.TOO_LONG_LINE
    big = hear(b"RIFF" + b"\x00" * (voice.MAX_WAV_BYTES + 10))
    assert big.status_code == 413
    assert fake.calls == []


def test_text_to_speak_is_capped_and_checked(client, device, fake):
    def say(**kw):
        return client.post("/v1/voice/say", headers=device, **kw)
    assert say(json={"text": ""}).status_code == 400
    assert say(json={"text": "   "}).status_code == 400
    assert say(json={"text": 5}).status_code == 400
    assert say(json={"words": "hello"}).status_code == 400
    assert say(data="hello", content_type="text/plain").status_code == 400
    assert say(json={"text": "a" * (voice.MAX_SAY_CHARS + 1)}).status_code == 400
    assert say(json={"text": "a" * 20000}).status_code == 413
    assert fake.calls == []
    r = say(json={"text": "Hello there.\x00\x1b[31m"})
    assert r.status_code == 200 and r.mimetype == "audio/wav" and r.data[:4] == b"RIFF"
    assert r.headers["Cache-Control"] == "no-store"
    assert fake.calls == [("/speech-out", len(json.dumps({"text": "Hello there.  [31m"}).encode()), FakeProvider.KEY)]


def test_a_bad_provider_answer_is_not_passed_on(client, device, fake):
    fake.mode = "not_wav"
    r = client.post("/v1/voice/say", headers=device, json={"text": "hello"})
    assert r.status_code == 502 and r.json["error"] == voice.FAILED_LINE
    fake.mode = "fail"
    r = client.post("/v1/voice/hear", headers=device, data=wav_bytes(), content_type="audio/wav")
    assert r.status_code == 502 and "secret" not in r.get_data(as_text=True)
    fake.mode = "long"
    r = client.post("/v1/voice/hear", headers=device, data=wav_bytes(), content_type="audio/wav")
    assert r.status_code == 200 and len(r.json["text"]) == voice.MAX_HEARD_CHARS
    fake.mode = "loading"
    r = client.post("/v1/voice/hear", headers=device, data=wav_bytes(), content_type="audio/wav")
    assert r.status_code == 409 and r.json["state"] == "starting"
    assert client.get("/v1/voice", headers=device).json["state"] == "starting"


# -- nothing is kept, after a success or a failure -----------------------------------------------------------------------
def test_no_recording_or_words_are_kept(core, client, device, fake, state, caplog, tmp_path, monkeypatch):
    temp = tmp_path / "temp"                                   # this test's own temp folder: anything made there shows
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(temp))
    roots = (state, temp)
    before = _files(*roots)
    caplog.set_level("DEBUG")
    r = client.post("/v1/voice/hear", headers=device, data=wav_bytes(2.0), content_type="audio/wav")
    assert r.status_code == 200 and r.json == {"text": "add milk to the shopping list"}
    assert r.headers["Cache-Control"] == "no-store"
    fake.mode = "fail"
    assert client.post("/v1/voice/hear", headers=device, data=wav_bytes(), content_type="audio/wav").status_code == 502
    fake.mode = "ok"
    assert client.post("/v1/voice/say", headers=device, json={"text": "a private sentence"}).status_code == 200
    new = _files(*roots) - before
    assert not [f for f in new if str(temp) in f], new                     # no temp file left, after success or failure
    assert not [f for f in new if f.lower().endswith((".wav", ".part", ".tmp")) or "chat" in f or "library" in f
                or "vault" in f], new
    assert not (state / "chat").exists() or not any((state / "chat").iterdir())     # no conversation was written
    logs = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in (state / "logs").glob("*") if p.is_file()) \
        if (state / "logs").exists() else ""
    for words in ("add milk", "a private sentence"):
        assert words not in logs and words not in caplog.text


# -- heard words enter the chat by the same door as typed words -----------------------------------------------------------
def test_heard_words_go_through_the_chat_like_typed_words(core, client, device, fake, monkeypatch):
    from puffpai_core.zone2 import brain as brain_mod
    turns = []

    def turn(self, text, conversation="main", emit=None, cancelled=None, personal=False):
        turns.append((text, conversation, personal))
        out = {"text": "Added.", "empty": False, "notice": "", "changed": [], "used": [], "steps": []}
        if emit:
            emit({"type": "done", **out})
        return out
    monkeypatch.setattr(brain_mod.Brain, "turn", turn)
    heard = client.post("/v1/voice/hear", headers=device, data=wav_bytes(), content_type="audio/wav").json["text"]
    assert turns == []                                         # hearing runs no turn and saves nothing
    typed = "add milk to the shopping list"
    for text in (heard, typed):                                # the page sends both the same way
        r = client.post("/v1/chat/stream", headers=device, json={"text": text})
        assert r.status_code == 200 and b'"done"' in r.data
    assert turns[0] == turns[1] == (typed, "main", True)       # same route, same gate, same conversation, same her
    if NODE:                                                   # and the page sends heard words by its own form's submit
        got = subprocess.run([NODE, str(REPO / "tests" / "js" / "voice.test.js")], capture_output=True, text=True, timeout=60)
        assert got.returncode == 0 and got.stdout.strip() == "ok", got.stdout + got.stderr


# -- the voice package's downloader ----------------------------------------------------------------------------------------
class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _pin(data: bytes, url="https://alphacephei.com/m.bin", name="m.bin") -> dict:
    return {"name": name, "url": url, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def test_the_download_takes_only_https_from_the_named_hosts_and_the_pinned_bytes(tmp_path):
    hosts = ["alphacephei.com", "huggingface.co", "us.aws.cdn.hf.co"]
    data = b"model bytes " * 1000
    part = tmp_path / ".m.part"
    seen = []

    def serve(body, redirect=None):
        def open_url(url):
            seen.append(url)
            if redirect and url == redirect[0]:
                raise urllib.error.HTTPError(url, 302, "Found", {"Location": redirect[1]}, None)
            return Resp(body)
        return open_url
    fetch_models.fetch(_pin(data), hosts, part, serve(data))                 # the good file
    assert part.read_bytes() == data
    for bad_url, why in (("http://alphacephei.com/m.bin", "not https"), ("https://evil.example/m.bin", "not on your card"),
                         ("https://alphacephei.com:8443/m.bin", "not a plain https"),
                         ("https://user:pw@alphacephei.com/m.bin", "not a plain https")):
        seen.clear()
        with pytest.raises(fetch_models.Refused, match=why):
            fetch_models.fetch(_pin(data, bad_url), hosts, part, serve(data))
        assert seen == [] and not part.exists()                           # nothing was even asked
    with pytest.raises(fetch_models.Refused, match="not on your card"):    # a redirect to a place not on the card
        fetch_models.fetch(_pin(data, "https://huggingface.co/m"), hosts, part,
                           serve(data, ("https://huggingface.co/m", "https://cdn.other.example/m")))
    with pytest.raises(fetch_models.Refused, match="not https"):           # or to plain http
        fetch_models.fetch(_pin(data, "https://huggingface.co/m"), hosts, part,
                           serve(data, ("https://huggingface.co/m", "http://us.aws.cdn.hf.co/m")))
    fetch_models.fetch(_pin(data, "https://huggingface.co/m"), hosts, part,  # a redirect to a named host is fine
                       serve(data, ("https://huggingface.co/m", "https://us.aws.cdn.hf.co/x?sig=1")))
    assert part.read_bytes() == data
    with pytest.raises(fetch_models.Refused, match="did not match"):       # a bad hash: deleted
        fetch_models.fetch({**_pin(data), "sha256": "0" * 64}, hosts, part, serve(data))
    assert not part.exists()
    with pytest.raises(fetch_models.Refused, match="bigger"):              # more bytes than pinned: stopped, deleted
        fetch_models.fetch(_pin(data), hosts, part, serve(data + b"more"))
    assert not part.exists()
    with pytest.raises(fetch_models.Refused, match="did not match"):       # fewer bytes
        fetch_models.fetch(_pin(data), hosts, part, serve(data[:-1]))
    assert not part.exists()


def test_the_speech_model_zip_is_unpacked_only_inside_its_folder(tmp_path):
    def zipped(names):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in names:
                z.writestr(n, "x")
        p = tmp_path / "m.zip"
        p.write_bytes(buf.getvalue())
        return p
    (tmp_path / "models").mkdir()
    out = fetch_models.unpack(zipped(["model/a.txt", "model/sub/b.txt"]), tmp_path / "models", "model")
    assert (out / "sub" / "b.txt").is_file()
    for bad in (["model/../../evil.txt"], ["other/a.txt"], ["/abs.txt"], ["C:/x.txt"], ["model/a", "../x"]):
        with pytest.raises(fetch_models.Refused, match="outside"):
            fetch_models.unpack(zipped(bad), tmp_path / "models", "model")
    assert not (tmp_path / "evil.txt").exists()


def test_install_skips_what_is_here_and_writes_only_under_models(tmp_path):
    data = b"voice model " * 500
    pins = {"hosts": ["alphacephei.com"], "files": [_pin(data, name="voice.onnx")]}
    calls = []
    fetch_models.install(tmp_path, pins, lambda url: calls.append(url) or Resp(data), say=lambda _l: None)
    fetch_models.install(tmp_path, pins, lambda url: calls.append(url) or Resp(data), say=lambda _l: None)
    assert len(calls) == 1                                                  # the second run finds it checked
    assert sorted(p.name for p in tmp_path.rglob("*")) == [".done.json", "models", "voice.onnx"]


def test_the_pins_and_the_card_agree():
    manifest = json.loads((PKG / "puffpai.json").read_text(encoding="utf-8"))
    pins = fetch_models.load_pins()
    needs = manifest["needs"]
    assert manifest["kind"] == "provider" and manifest["reads"] == "raw"
    assert {p["slot"] for p in manifest["provides"]} == {voice.SLOT_IN, voice.SLOT_OUT}
    assert needs["hosts"] == []                                             # no internet at run time
    assert set(needs["install_hosts"]) == set(pins["hosts"]) | {"pypi.org", "files.pythonhosted.org"}
    for f in pins["files"]:
        assert f["url"].startswith("https://") and fetch_models.check_url(f["url"], pins["hosts"])
        assert f"{round(f['size'] / 1_000_000)} MB" in manifest["consent"], f["name"]
        assert f["license"]
    for host in needs["install_hosts"]:
        assert host in manifest["consent"], host
    for words in ("After this download voice works with the internet off", "the sound is not saved",
                  "turned into text on this computer"):
        assert words in manifest["consent"]
    setup = " ".join(manifest["run"]["default"]["setup"])
    assert "--require-hashes" in setup and "--only-binary=:all:" in setup and "--no-cache-dir" in setup
    lines = [x for x in (PKG / "requirements.txt").read_text(encoding="ascii").splitlines() if x.strip()]
    assert lines and all("==" in x and "--hash=sha256:" in x for x in lines)
    from puffpai_core.packages.manager import SYSTEM_PARTS
    assert "local-voice" not in SYSTEM_PARTS                               # never added without her card (D172)


def test_turning_voice_on_is_one_floor_card_with_the_download_on_it(core, drawbridge, archivist):
    from puffpai_core.consent import ConsentError
    from puffpai_core.packages.manager import builtin_source
    staged = core.packages.add(builtin_source(voice.builtin_provider()))
    assert staged["floor"] is True and staged["id"] == "local-voice"
    card = staged["card"]
    assert card["install_hosts"] and card["hosts"] == [] and card["reads"] == "raw"
    assert "41 MB" in card["consent"] and "64 MB" in card["consent"]
    pending = core.consent.list(status="pending")
    assert [p["consent_id"] for p in pending] == [staged["consent_id"]]    # one card
    from puffpai_core.consent import card_sha
    with pytest.raises(ConsentError):                                      # a tap is not enough
        core.consent.answer(staged["consent_id"], "yes", "tap", None, by="test", card_sha=card_sha(card))
    core.consent.answer(staged["consent_id"], "no", "tap", None, by="test", card_sha=card_sha(card))
    assert core.registry.get("local-voice") is None                        # no Yes, nothing installed


# -- Steward: the proxy for install only, and the caller key ----------------------------------------------------------------
def test_a_walled_process_gets_the_proxy_only_while_it_installs(core):
    raw = {"kind": "provider", "reads": "raw", "provides": [{"slot": "zone2.speech-in", "contract": 1}]}
    run = core.steward.env("x", raw, 18500, "ppt_new", {"K": "v"})
    assert not {"PUFFPAI_TOKEN", "K", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"} & set(run)
    install = core.steward.env("x", raw, None, None, {"K": "v"}, phase="install")
    assert install["HTTPS_PROXY"] and install["HTTP_PROXY"]
    assert not {"PUFFPAI_TOKEN", "K", "PUFFPAI_CALLER_KEY"} & set(install)


def test_a_walled_process_gets_a_caller_key_and_no_token(core, tmp_path):
    folder = tmp_path / "speech-fake"
    folder.mkdir()
    (folder / "run.py").write_text(
        "import os, sys, json, time, pathlib\n"
        "p = pathlib.Path(os.environ['PUFFPAI_DATA']) / 'seen.json'\n"
        "p.write_text(json.dumps({k: os.environ.get(k) for k in ('PUFFPAI_CALLER_KEY', 'PUFFPAI_TOKEN', 'HTTPS_PROXY')}))\n"
        "time.sleep(60)\n", encoding="utf-8")
    manifest = {"schema": "puffpai-package/1", "id": "speech-fake", "kind": "provider", "name": "Speech fake",
                "version": "1.0.0", "description": "A test.", "author": "Cypher Sisters", "license": "Apache-2.0",
                "provides": [{"slot": "zone2.speech-in", "contract": 1}], "reads": "raw",
                "run": {"default": {"type": "command", "start": ["{python}", "run.py"]}}, "consent": "A test.",
                "health": {"url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60}}
    (folder / "puffpai.json").write_text(json.dumps(manifest), encoding="utf-8")
    record_install(core, folder, manifest, "made", status="stopped")
    try:
        core.steward.start("speech-fake")
        seen_file = core.steward.data_dir("speech-fake") / "seen.json"
        assert wait_for(seen_file.exists, 20)
        seen = json.loads(seen_file.read_text(encoding="utf-8"))
        port, key = core.steward.caller("speech-fake")
        assert seen == {"PUFFPAI_CALLER_KEY": key, "PUFFPAI_TOKEN": None, "HTTPS_PROXY": None} and len(key) >= 40
        assert core.steward.token("speech-fake") is None
        assert core.tokens.lookup(key) is None                              # it opens nothing on the Core API
        log = core.steward.log_path("speech-fake").read_text(encoding="utf-8")
        assert key not in log
    finally:
        core.steward.stop("speech-fake")
    assert core.steward.caller("speech-fake") is None


# -- the voice process itself -----------------------------------------------------------------------------------------------
class FakeEngines:
    def __init__(self):
        self.ready = threading.Event()
        self.ready.set()
        self.failed = ""
        self.heard = 0

    def hear(self, frames):
        self.heard += 1
        return "hello"

    def say(self, text):
        return wav_bytes(0.1)


def test_the_voice_process_answers_only_the_core(tmp_path):
    import http.client
    eng = FakeEngines()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(eng, 0, "k" * 43))
    port = srv.server_address[1]
    srv.RequestHandlerClass = server.make_handler(eng, port, "k" * 43)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def call(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            c.request(method, path, body, {"Content-Type": "audio/wav", **(headers or {})})
            r = c.getresponse()
            r.read()
        except ConnectionError:
            return "closed"                     # refused before the body was read: Windows resets the rest
        finally:
            c.close()
        return r.status

    def refused(*args):
        """Never answered 2xx and the engine never called. The process refuses before reading the body, so Windows
        sometimes resets the connection before the 403 is read: a 403 or a closed connection both count as refused."""
        before = eng.heard
        got = call(*args)
        return got in (403, "closed") and eng.heard == before
    try:
        assert call("GET", "/health") == 200
        ok = {"X-PuffPAI-Caller": "k" * 43}
        assert call("POST", "/speech-in", wav_bytes(), ok) == 200
        assert refused("POST", "/speech-in", wav_bytes())                                   # no key
        assert refused("POST", "/speech-in", wav_bytes(), {"X-PuffPAI-Caller": "k" * 42})
        assert refused("POST", "/speech-in", wav_bytes(), {**ok, "Origin": "http://evil.example"})   # a web page
        assert refused("POST", "/speech-in", wav_bytes(), {**ok, "Host": "rebound.example:80"})     # DNS rebinding
        assert call("POST", "/speech-in", wav_bytes(rate=8000), ok) == 400
        assert call("POST", "/speech-in", b"x" * (server.MAX_WAV_BYTES + 1), ok) in (413, "closed")
        assert eng.heard == 1
    finally:
        srv.shutdown()
    no_key = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(eng, 0, ""))   # started with no key: refuses all
    port = no_key.server_address[1]
    no_key.RequestHandlerClass = server.make_handler(eng, port, "")
    threading.Thread(target=no_key.serve_forever, daemon=True).start()
    try:
        assert refused("POST", "/speech-in", wav_bytes(), {"X-PuffPAI-Caller": ""})
    finally:
        no_key.shutdown()


def test_the_voice_process_makes_no_outgoing_connection_once_loaded():
    code = ("import importlib.util, socket, sys\n"
            f"s = importlib.util.spec_from_file_location('v', {str(PKG / 'server.py')!r}); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
            "m.no_outgoing_connections()\n"
            "for f in (lambda: socket.create_connection(('127.0.0.1', 9), 1), lambda: socket.socket().connect(('127.0.0.1', 9))):\n"
            "    try:\n        f()\n        sys.exit(1)\n    except OSError as e:\n        assert 'no outgoing' in str(e)\n"
            "print('refused')\n")
    got = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0 and got.stdout.strip() == "refused", got.stdout + got.stderr


def test_docs_say_voice_is_built_and_what_is_not(core):
    notices = (REPO / "core" / "puffpai_core" / "notices.py").read_text(encoding="utf-8")
    assert "voice is not in this" not in notices
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "Not in v2 yet:** voice," not in readme
    decisions = (REPO / "docs" / "00_INTENT_AND_DECISIONS.md").read_text(encoding="utf-8")
    assert "| D190 | 11-12 |" in decisions
