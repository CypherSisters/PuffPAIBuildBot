"""Core API group `outside_ai` (D11, D184): outside AI apps on a running bot, through ``puffpai mcp``.

The owner's two routes, ``owner_device`` (her paired browser or this computer's terminal key, never an API key):
- ``GET /v1/outside-ai``: on or off, the consent words, and once on, the setup to paste into the outside app.
- ``PUT /v1/outside-ai`` ``{"on": true}``: raises her floor-level card (202, ``consent_id``); nothing is on until her Yes
  with her PIN. ``{"on": false}``: off at once, the token, its file and her Yes taken back (200).

The outside-AI token's four routes, ``outside_ai`` (that token only; every other credential is refused there, and that
token is refused everywhere else). Each one is rate limited, written to the audit record first, and refused when it is
off:
- ``POST /v1/outside-ai/ask`` ``{"question"}``: one read-only turn (``outside_ai.ask``).
- ``GET /v1/outside-ai/library?q=``: public library items only.
- ``GET /v1/outside-ai/apps``: names and one-line descriptions.
- ``POST /v1/outside-ai/logs`` ``{"lines", "request"?}``: a Yes card per request; lines only after her Yes, once.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from ... import outside_ai
from ...zone2.errors import BrainError
from ..auth import OUTSIDE_AI, OWNER_DEVICE
from ..routing import current_core, route

bp = Blueprint("outside_ai", __name__)
LIMIT = "puffpai.outside_ai.limit"
LOGS = "puffpai.outside_ai.logs"


def init_app(app) -> None:
    app.extensions[LIMIT] = outside_ai.Limit()
    app.extensions[LOGS] = outside_ai.LogRequests()


def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@route(bp, "GET", "/v1/outside-ai", access=OWNER_DEVICE)
def outside_get():
    return _no_store(jsonify(outside_ai.view(current_core())))


@route(bp, "PUT", "/v1/outside-ai", access=OWNER_DEVICE)
def outside_put():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) != {"on"} or not isinstance(body["on"], bool):
        return jsonify(error='Send {"on": true} or {"on": false}.'), 400
    core = current_core()
    if not body["on"]:
        outside_ai.turn_off(core)
        return _no_store(jsonify(outside_ai.view(core)))
    try:
        card = outside_ai.turn_on(core)
    except Exception as exc:  # noqa: BLE001 - a card that can't be raised: still off, said plainly
        return jsonify(error=getattr(exc, "message", None) or "BuildBot could not show the card, so nothing changed."), 503
    if not card:
        return _no_store(jsonify(outside_ai.view(core)))
    return _no_store(jsonify(card)), 202


def _first(tool: str):
    """Every outside call: still on, under the limit, and one audit line before anything is read. None when it may go on."""
    core = current_core()
    if not outside_ai.is_on(core):
        return jsonify(error=outside_ai.OFF_LINE), 403
    if not current_app.extensions[LIMIT].take():
        outside_ai.audit_line(core, "outside_ai_call", tool=tool, result="too_many")
        return jsonify(error=outside_ai.TOO_MANY), 429
    if not outside_ai.audit_line(core, "outside_ai_call", tool=tool):
        return jsonify(error=outside_ai.NO_AUDIT), 503
    return None


def _keep():
    """The privacy screen's locked form, or a BrainError (no screen: nothing is sent)."""
    return outside_ai._gate().keep


@route(bp, "POST", "/v1/outside-ai/ask", access=OUTSIDE_AI)
def outside_ask():
    body = request.get_json(silent=True)
    question = str(body.get("question") or "").strip() if isinstance(body, dict) else ""
    if not question:
        return jsonify(error='Send {"question": "..."}: what to ask the bot.'), 400
    refused = _first("ask_bot")
    if refused:
        return refused
    limit = current_app.extensions[LIMIT]
    if not limit.asking.acquire(blocking=False):
        return jsonify(error=outside_ai.BUSY), 429
    try:
        from .chat import brain
        core = current_core()
        got = outside_ai.ask(brain(), question, outside_ai.public_search(core))
    except BrainError as exc:
        return jsonify(error=exc.message, state=exc.code), 503
    finally:
        limit.asking.release()
    return _no_store(jsonify(text=got["text"], empty=got["empty"]))


@route(bp, "GET", "/v1/outside-ai/library", access=OUTSIDE_AI)
def outside_library():
    query = str(request.args.get("q") or "").strip()
    if not query:
        return jsonify(error="Send ?q=<words to look for>."), 400
    refused = _first("search_library")
    if refused:
        return refused
    try:
        hits = outside_ai.library(current_core(), query, _keep())
    except BrainError:
        return jsonify(error=outside_ai.NO_GATE), 503
    except RuntimeError as exc:                 # the index is not here (no vault yet)
        return jsonify(error=f"The library can't be searched now: {exc}."), 503
    return _no_store(jsonify(hits=hits))


@route(bp, "GET", "/v1/outside-ai/apps", access=OUTSIDE_AI)
def outside_apps():
    refused = _first("list_apps")
    if refused:
        return refused
    try:
        return _no_store(jsonify(apps=outside_ai.apps(current_core(), _keep())))
    except BrainError:
        return jsonify(error=outside_ai.NO_GATE), 503


@route(bp, "POST", "/v1/outside-ai/logs", access=OUTSIDE_AI)
def outside_logs():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    refused = _first("read_logs")
    if refused:
        return refused
    core = current_core()
    try:
        got = outside_ai.read_logs(core, current_app.extensions[LOGS], body.get("lines", 50), body.get("request"),
                                   wait_s=outside_ai.LOGS_WAIT_S)
    except Exception as exc:  # noqa: BLE001 - a card that can't be raised: nothing is sent
        return jsonify(error=getattr(exc, "message", None) or "BuildBot could not ask the owner, so nothing was sent."), 503
    outside_ai.audit_line(core, "outside_ai_logs", result=got["state"])
    return _no_store(jsonify(got))
