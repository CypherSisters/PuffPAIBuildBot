"""Voice: one small local process that fills the slots zone2.speech-in and zone2.speech-out (contract 1).

Started by Steward with the package's own Python (.venv). It is a raw reader (``reads: raw``), so it gets no Core
token, no keys and no proxy (X13). It serves, on 127.0.0.1 only:

- ``GET /health``: 200 once both models are loaded, 503 while they load.
- ``POST /speech-in``: a 16 kHz mono 16-bit PCM WAV, at most 60 seconds -> ``{"text": "..."}`` (Vosk).
- ``POST /speech-out``: ``{"text": "..."}``, at most 1000 characters -> a WAV (Piper).

Only the Core may call the two speech routes: each needs the header ``X-PuffPAI-Caller`` with the key Steward gave this
process at start (``PUFFPAI_CALLER_KEY``); with no key set, they refuse everything. A request whose Host is not this
address, or that carries an Origin (a web page), is refused. Audio and text are handled in memory only: nothing is
written to disk and nothing of what was said or spoken is logged. The models are read only from ``<data>/models`` and
from this folder's ``piper`` folder. Once they are loaded this process refuses to open any outgoing connection.
"""

from __future__ import annotations

import argparse
import hmac
import io
import json
import os
import socket
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
VOICE_CONFIG = HERE / "piper" / "en_US-ljspeech-medium.onnx.json"
VOSK_DIR = "vosk-model-small-en-us-0.15"
PIPER_MODEL = "en_US-ljspeech-medium.onnx"
RATE = 16000
MAX_SECONDS = 60
MAX_WAV_BYTES = 44 + MAX_SECONDS * RATE * 2 + 4096
MAX_TEXT = 1000
MAX_JSON_BYTES = 16_000
CALLER_HEADER = "X-PuffPAI-Caller"


class Engines:
    """The two models, loaded once, used one request at a time."""

    def __init__(self, models: Path) -> None:
        self.models = models
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.failed = ""
        self.stt = None
        self.tts = None

    def load(self) -> None:
        try:
            from vosk import Model, SetLogLevel
            from piper import PiperVoice
            SetLogLevel(-1)                       # Kaldi's own log stays quiet
            self.stt = Model(str(self.models / VOSK_DIR))
            self.tts = PiperVoice.load(str(self.models / PIPER_MODEL), config_path=str(VOICE_CONFIG), use_cuda=False)
            no_outgoing_connections()
            self.ready.set()
        except Exception as exc:  # noqa: BLE001 - said once, by type only
            self.failed = type(exc).__name__
            print(f"voice: the models did not load ({self.failed})", file=sys.stderr, flush=True)

    def hear(self, frames: bytes) -> str:
        from vosk import KaldiRecognizer
        with self.lock:
            rec = KaldiRecognizer(self.stt, RATE)
            for i in range(0, len(frames), 16000):
                rec.AcceptWaveform(frames[i:i + 16000])
            return str(json.loads(rec.FinalResult()).get("text") or "")

    def say(self, text: str) -> bytes:
        buf = io.BytesIO()
        with self.lock, wave.open(buf, "wb") as w:
            self.tts.synthesize_wav(text, w)
        return buf.getvalue()


def no_outgoing_connections() -> None:
    """After the models load nothing here needs the network: any outgoing connection is refused in this process."""
    def refuse(*_a, **_k):
        raise OSError("voice makes no outgoing connections")
    socket.socket.connect = refuse            # type: ignore[method-assign]
    socket.socket.connect_ex = refuse         # type: ignore[method-assign]
    socket.create_connection = refuse         # type: ignore[assignment]


def pcm_frames(body: bytes) -> bytes:
    """The PCM frames of a plain 16 kHz mono 16-bit WAV of at most 60 seconds; ValueError for anything else."""
    if len(body) > MAX_WAV_BYTES or body[:4] != b"RIFF" or body[8:12] != b"WAVE":
        raise ValueError("not a plain WAV")
    with wave.open(io.BytesIO(body), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype()) != (1, 2, RATE, "NONE"):
            raise ValueError("not 16 kHz mono 16-bit")
        if w.getnframes() > MAX_SECONDS * RATE:
            raise ValueError("too long")
        return w.readframes(w.getnframes())


def clean_text(text: object) -> str:
    if not isinstance(text, str):
        raise ValueError("no text")
    out = "".join(ch if ch.isprintable() else " " for ch in text).strip()
    if not out or len(out) > MAX_TEXT:
        raise ValueError("text empty or too long")
    return out


def make_handler(engines: Engines, port: int, key: str):
    here = {f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "puffpai-voice"
        sys_version = ""

        def log_message(self, format, *args):  # noqa: A002 - nothing about a request is logged
            return

        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: dict) -> None:
            self._send(code, json.dumps(data).encode("ascii"))

        def _allowed(self) -> bool:
            if self.headers.get("Host") not in here or self.headers.get("Origin") is not None:
                self._json(403, {"error": "refused"})
                return False
            return True

        def do_GET(self):  # noqa: N802 - http.server's name
            if not self._allowed():
                return
            if self.path != "/health":
                return self._json(404, {"error": "no such route"})
            if engines.ready.is_set():
                return self._json(200, {"ok": True})
            return self._json(503, {"ok": False, "loading": not engines.failed})

        def _body(self, most: int) -> bytes | None:
            try:
                length = int(self.headers.get("Content-Length") or "-1")
            except ValueError:
                length = -1
            if length < 0 or length > most:
                self._json(413, {"error": "too big"})
                return None
            return self.rfile.read(length)

        def do_POST(self):  # noqa: N802 - http.server's name
            if not self._allowed():
                return
            given = self.headers.get(CALLER_HEADER) or ""
            if not key or not hmac.compare_digest(given.encode(), key.encode()):
                return self._json(403, {"error": "refused"})
            if self.path not in ("/speech-in", "/speech-out"):
                return self._json(404, {"error": "no such route"})
            if not engines.ready.is_set():
                return self._json(503, {"error": "loading"})
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            try:
                if self.path == "/speech-in":
                    if kind != "audio/wav":
                        return self._json(415, {"error": "send audio/wav"})
                    body = self._body(MAX_WAV_BYTES)
                    if body is None:
                        return None
                    return self._json(200, {"text": engines.hear(pcm_frames(body))})
                if kind != "application/json":
                    return self._json(415, {"error": "send application/json"})
                body = self._body(MAX_JSON_BYTES)
                if body is None:
                    return None
                data = json.loads(body.decode("utf-8"))
                text = clean_text(data.get("text") if isinstance(data, dict) else None)
                return self._send(200, engines.say(text), "audio/wav")
            except ValueError:
                return self._json(400, {"error": "refused"})
            except Exception as exc:  # noqa: BLE001 - the type only, never what was said
                print(f"voice: a request failed ({type(exc).__name__})", file=sys.stderr, flush=True)
                return self._json(500, {"error": "failed"})

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PuffPAI voice: speech to text and text to speech on this computer.")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", required=True)
    args = ap.parse_args(argv)
    key = os.environ.pop("PUFFPAI_CALLER_KEY", "")
    engines = Engines(Path(args.data) / "models")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(engines, args.port, key))
    threading.Thread(target=engines.load, name="voice-load", daemon=True).start()
    print(f"voice: listening on 127.0.0.1:{args.port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
