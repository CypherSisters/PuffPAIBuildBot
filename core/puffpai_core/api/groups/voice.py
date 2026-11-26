"""Core API group `voice` (D190): speech to text and text to speech for her own paired devices.

- ``GET /v1/voice``: ``{"state", "id", "line"}``: on | off | stopped | starting | installing | broken | two. Reads only.
- ``POST /v1/voice/hear``: the body is a WAV (``Content-Type: audio/wav``): 16 kHz, mono, 16-bit PCM, at most 60
  seconds -> ``{"text"}``. The page puts the text in the chat box; it is sent like anything she types.
- ``POST /v1/voice/say`` ``{"text"}`` (at most 1000 characters) -> ``audio/wav``.

Owner device only (her paired window or browser), never an API key, a package or Toolsmith. With voice off, both
speech routes answer 409 ``{"error": "Voice is off...", "state": "off"}`` and nothing is started or loaded. Audio and
text are held in memory for the one request and never saved or logged (``zone2.voice``).
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from ...zone2 import voice
from ..auth import OWNER_DEVICE
from ..routing import current_core, route

bp = Blueprint("voice", __name__)
SAY_MAX_BYTES = 16_000                          # 1000 characters as JSON, with room for escapes


def _off(exc: voice.VoiceOff):
    return jsonify(error=exc.line, state=exc.state), 409


@route(bp, "GET", "/v1/voice", OWNER_DEVICE)
def voice_status():
    resp = jsonify(voice.status(current_core()))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@route(bp, "POST", "/v1/voice/hear", OWNER_DEVICE)
def voice_hear():
    kind = (request.mimetype or "").lower()
    if kind not in ("audio/wav", "audio/x-wav", "audio/wave"):
        return jsonify(error=voice.NOT_WAV_LINE), 415
    length = request.content_length
    if length is None or length > voice.MAX_WAV_BYTES:
        return jsonify(error=voice.TOO_BIG_LINE), 413
    body = request.stream.read(voice.MAX_WAV_BYTES + 1)
    try:
        text = voice.hear(current_core(), body)
    except voice.Refused as exc:
        return jsonify(error=str(exc)), (413 if str(exc) == voice.TOO_BIG_LINE else 400)
    except voice.VoiceOff as exc:
        return _off(exc)
    except voice.ProviderFailed:
        return jsonify(error=voice.FAILED_LINE), 502
    resp = jsonify(text=text)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@route(bp, "POST", "/v1/voice/say", OWNER_DEVICE)
def voice_say():
    if request.content_length is None or request.content_length > SAY_MAX_BYTES:
        return jsonify(error=voice.TOO_MUCH_TEXT_LINE), 413
    data = request.get_json(silent=True)
    text = data.get("text") if isinstance(data, dict) else None
    try:
        wav = voice.say(current_core(), text)
    except voice.Refused as exc:
        return jsonify(error=str(exc)), 400
    except voice.VoiceOff as exc:
        return _off(exc)
    except voice.ProviderFailed:
        return jsonify(error=voice.FAILED_LINE), 502
    return Response(wav, mimetype="audio/wav", headers={"Cache-Control": "no-store"})
