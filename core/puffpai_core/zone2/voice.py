"""Voice (D190): the Core's side of the slots ``zone2.speech-in`` and ``zone2.speech-out`` (contract 1).

The window and the dashboard never reach a speech provider themselves. They call the Core (``api/groups/voice.py``),
which checks what they send and forwards it on 127.0.0.1 to the provider that fills the slot:

- **Which provider.** A running ``kind: provider`` package that fills the slot: the one picked on the Developer page
  (``Providers.active``), or the only one installed. Nothing here ever starts, installs or downloads anything: with no
  such provider running, voice is off (:class:`VoiceOff`), and nothing loads.
- **Hearing.** The body must be a plain WAV, 16 kHz, mono, 16-bit PCM, at most :data:`MAX_SECONDS` seconds
  (:func:`check_wav`); the page makes it from the microphone with the Web Audio API, so no converter is needed. The
  text that comes back is only returned to the page: the page puts it in the chat box, and it is sent like anything
  she types (``POST /v1/chat/stream``, the one door, with its gate). This module never saves it, never runs a turn.
- **Speaking.** At most :data:`MAX_SAY_CHARS` characters of text; a WAV comes back.
- **Nothing is kept.** Audio and text are held in memory for the one request: no temp file, nothing in the library,
  the vault, the conversation store or a log (errors name their kind only).

The slot's wire form, which a provider answers on its own port: ``POST /speech-in`` (``audio/wav``) ->
``{"text"}``; ``POST /speech-out`` (``{"text"}``) -> ``audio/wav``; ``GET /health``. Each speech call carries the key
Steward gave that process at its start (``X-PuffPAI-Caller``, :meth:`Steward.caller`).
"""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
import wave
from typing import Any

SLOT_IN = "zone2.speech-in"
SLOT_OUT = "zone2.speech-out"
RATE = 16000
MAX_SECONDS = 60
#: The biggest WAV a page may send: the 44-byte header, 60 s of 16 kHz 16-bit mono, and room for a small extra chunk.
MAX_WAV_BYTES = 44 + MAX_SECONDS * RATE * 2 + 4096
MAX_SAY_CHARS = 1000
MAX_HEARD_CHARS = 2000
#: The biggest answer a provider may send back: 1000 characters of speech is well under two minutes of 22 kHz audio.
MAX_REPLY_BYTES = 16 * 1024 * 1024
TIMEOUT_S = 90.0
CALLER_HEADER = "X-PuffPAI-Caller"

OFF_LINE = "Voice is off. Turn it on in Settings, Voice."
STOPPED_LINE = "Voice is turned off. Turn it on again in Settings, Voice."
STARTING_LINE = "Voice is starting. Try again in a moment."
TWO_LINE = "More than one voice part is installed. Pick one on the Developer page."
FAILED_LINE = "Voice did not answer. Try again, or turn voice off and on in Settings."
NOT_WAV_LINE = "That was not a plain WAV recording (16 kHz, mono, 16-bit), so nothing was heard."
TOO_LONG_LINE = f"That recording is longer than {MAX_SECONDS} seconds, so nothing was heard."
TOO_BIG_LINE = "That recording is too big, so nothing was heard."
NO_TEXT_LINE = "Send the words to speak."
TOO_MUCH_TEXT_LINE = f"Voice reads at most {MAX_SAY_CHARS} characters at a time."


class VoiceOff(Exception):
    """No running provider for the slot. ``state``: off | stopped | starting | two."""

    def __init__(self, line: str, state: str) -> None:
        self.line = line
        self.state = state
        super().__init__(line)


class Refused(ValueError):
    """What the page sent can't be used. The message is one plain line."""


class ProviderFailed(Exception):
    """The provider did not give a usable answer. Its words are never passed on."""


def check_wav(body: Any) -> int:
    """The number of frames of a plain 16 kHz mono 16-bit PCM WAV of at most 60 seconds; :class:`Refused` else."""
    if not isinstance(body, (bytes, bytearray)):
        raise Refused(NOT_WAV_LINE)
    if len(body) > MAX_WAV_BYTES:
        raise Refused(TOO_BIG_LINE)
    if len(body) < 44 or body[:4] != b"RIFF" or body[8:12] != b"WAVE":
        raise Refused(NOT_WAV_LINE)
    try:
        with wave.open(io.BytesIO(bytes(body)), "rb") as w:
            shape = (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getcomptype())
            frames = w.getnframes()
            data = w.readframes(frames)
    except (wave.Error, EOFError, ValueError, OSError):
        raise Refused(NOT_WAV_LINE) from None
    if shape != (1, 2, RATE, "NONE"):
        raise Refused(NOT_WAV_LINE)
    if frames > MAX_SECONDS * RATE:
        raise Refused(TOO_LONG_LINE)
    if len(data) != frames * 2:
        raise Refused(NOT_WAV_LINE)
    return frames


def clean_text(text: Any, most: int) -> str:
    """Printable text only (anything else becomes a space), stripped, at most *most* characters."""
    out = "".join(ch if ch.isprintable() else " " for ch in str(text or "")).strip()
    return out[:most]


def provider_for(core: Any, slot: str) -> tuple[str, int, str]:
    """``(id, port, key)`` of the running provider of *slot*; :class:`VoiceOff` when there is none. Never starts one."""
    registry = getattr(core, "registry", None)
    steward = getattr(core, "steward", None)
    if registry is None or steward is None:
        raise VoiceOff(OFF_LINE, "off")
    rows = [r for r in registry.list(kind="provider")
            if any(isinstance(p, dict) and p.get("slot") == slot for p in r.get("provides") or [])]
    if not rows:
        raise VoiceOff(OFF_LINE, "off")
    picked = None
    providers = getattr(core, "providers", None)
    if providers is not None:
        try:
            picked = providers.active().get(slot)
        except Exception:  # noqa: BLE001 - no pick read: only one installed counts
            picked = None
    row = next((r for r in rows if r["id"] == picked), None)
    if row is None:
        if len(rows) > 1:
            raise VoiceOff(TWO_LINE, "two")
        row = rows[0]
    if row.get("status") != "running":
        raise VoiceOff(STOPPED_LINE if row.get("status") == "stopped" else OFF_LINE,
                       "stopped" if row.get("status") == "stopped" else "off")
    got = steward.caller(row["id"])
    if got is None:
        raise VoiceOff(STARTING_LINE, "starting")
    return row["id"], got[0], got[1]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 - urllib's own signature
        return None


def _call(port: int, key: str, path: str, body: bytes, kind: str) -> tuple[int, str, bytes]:
    """One POST to the provider on 127.0.0.1, with no proxy and no redirect: ``(status, content type, body)``."""
    req = urllib.request.Request(f"http://127.0.0.1:{int(port)}{path}", data=body, method="POST",
                                 headers={"Content-Type": kind, CALLER_HEADER: key})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=TIMEOUT_S) as resp:
            data = resp.read(MAX_REPLY_BYTES + 1)
            return resp.status, str(resp.headers.get("Content-Type") or ""), data
    except urllib.error.HTTPError as exc:
        return exc.code, "", b""
    except (urllib.error.URLError, OSError):
        raise ProviderFailed("unreachable") from None


def _healthy(port: int) -> bool:
    """The provider's own ``GET /health`` says its models are loaded (200). Nothing is sent but the request line."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(f"http://127.0.0.1:{int(port)}/health", timeout=3) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def hear(core: Any, body: Any) -> str:
    """The words in one WAV, as text for the chat box. :class:`Refused`, :class:`VoiceOff` or :class:`ProviderFailed`."""
    check_wav(body)
    _id, port, key = provider_for(core, SLOT_IN)
    status, _kind, data = _call(port, key, "/speech-in", bytes(body), "audio/wav")
    if status == 503:
        raise VoiceOff(STARTING_LINE, "starting")
    if status != 200 or len(data) > MAX_REPLY_BYTES:
        raise ProviderFailed(f"status {status}")
    try:
        got = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ProviderFailed("not json") from None
    if not isinstance(got, dict) or not isinstance(got.get("text"), str):
        raise ProviderFailed("no text")
    return clean_text(got["text"], MAX_HEARD_CHARS)


def say(core: Any, text: Any) -> bytes:
    """One WAV of *text* spoken. :class:`Refused`, :class:`VoiceOff` or :class:`ProviderFailed`."""
    if not isinstance(text, str) or not text.strip():
        raise Refused(NO_TEXT_LINE)
    if len(text) > MAX_SAY_CHARS:
        raise Refused(TOO_MUCH_TEXT_LINE)
    words = clean_text(text, MAX_SAY_CHARS)
    if not words:
        raise Refused(NO_TEXT_LINE)
    _id, port, key = provider_for(core, SLOT_OUT)
    status, kind, data = _call(port, key, "/speech-out", json.dumps({"text": words}).encode("utf-8"),
                               "application/json")
    if status == 503:
        raise VoiceOff(STARTING_LINE, "starting")
    if status != 200 or kind.split(";")[0].strip().lower() != "audio/wav" or len(data) > MAX_REPLY_BYTES \
            or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ProviderFailed(f"status {status}")
    return data


def builtin_provider() -> str | None:
    """The id of the provider that ships with BuildBot and fills both speech slots (what Turn voice on adds, with her
    card, through the Package Manager), or None. Read from the manifests, so no page names a package."""
    from ..desktop import builtin_dir
    for f in sorted(builtin_dir().glob("*/puffpai.json")):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        slots = {p.get("slot") for p in (m.get("provides") or []) if isinstance(p, dict)} if isinstance(m, dict) else set()
        if m.get("kind") == "provider" and {SLOT_IN, SLOT_OUT} <= slots and m.get("id") == f.parent.name:
            return f.parent.name
    return None


def status(core: Any) -> dict:
    """What the Voice tile shows: ``state`` on | off | stopped | starting | installing | broken | two, the provider's id,
    ``builtin`` (what Turn voice on adds when none is installed) and a plain line. Reads only; starts nothing."""
    out = {"state": "on", "id": None, "builtin": None, "line": "Voice is on."}
    try:
        pid, port, _key = provider_for(core, SLOT_IN)
        provider_for(core, SLOT_OUT)
        out["id"] = pid
        if not _healthy(port):
            raise VoiceOff(STARTING_LINE, "starting")
        return out
    except VoiceOff as exc:
        out.update(state=exc.state, line=exc.line)
    registry = getattr(core, "registry", None)
    rows = [r for r in (registry.list(kind="provider") if registry is not None else [])
            if any(isinstance(p, dict) and p.get("slot") in (SLOT_IN, SLOT_OUT) for p in r.get("provides") or [])]
    if len(rows) == 1:
        out["id"] = rows[0]["id"]
        st = rows[0].get("status")
        if st == "installing":
            out.update(state="installing", line="Voice is being set up: its download runs now.")
        elif st == "broken":
            out.update(state="broken", line="Voice did not start. Try again, or remove it and turn it on again.")
    if not rows:
        out["builtin"] = builtin_provider()
    return out


__all__ = ["builtin_provider", "MAX_SAY_CHARS", "MAX_SECONDS", "MAX_WAV_BYTES", "OFF_LINE", "ProviderFailed", "Refused", "SLOT_IN",
           "SLOT_OUT", "VoiceOff", "check_wav", "clean_text", "hear", "provider_for", "say", "status"]
