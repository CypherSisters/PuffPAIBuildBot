"""Core API group ``safety`` (D198): what the safety checks after install did, and her answers. Nothing here deletes.

- ``GET /v1/safety``: the daily known bad check (on or off, its last run, the last good one), the apps a safety check
  stopped and why, the known problems with a fix, the apps whose file changed, and the apps no Yes covers yet. An
  unknown state says unknown, never "all clear" (``packages.safety.daily_line``).
- ``POST /v1/safety/daily`` ``{"on": true | false}``: the one switch. Off: nothing is sent, from the next send on.
- ``POST /v1/safety/older``: one Yes card for the apps added before the daily check's line was on their card.
- ``POST /v1/safety/<id>/keep``: Keep it stopped. The hold stays; the card stops asking.
- ``POST /v1/safety/<id>/allow``: Start it anyway, only for code held at install (her choice binds those files'
  bytes). A package on the known bad list has no run anyway (409), whatever else holds it too.
- ``POST /v1/safety/<id>/keep_change``: Keep this change, for an app whose own files changed (D196's start check):
  bound to exactly the files the card named; never for a missing or unreadable record or a changed ``.buildbot`` file.

Removing is the Package Manager's own ``DELETE /v1/packages/<id>``; Update and Stop are its own routes too.
"""

from __future__ import annotations

from flask import Blueprint, jsonify

from ...consent import ConsentError, card_sha, card_view
from ...packages import safety
from ..auth import OWNER, OWNER_DEVICE
from ..routing import current_core, route
from .zones import _body, _no_store

bp = Blueprint("safety", __name__)


def _safety():
    return getattr(current_core(), "safety", None)


@route(bp, "GET", "/v1/safety", OWNER)
def safety_status():
    core = current_core()
    return _no_store(safety.status(core.state, core.registry, _safety()))


@route(bp, "POST", "/v1/safety/daily", OWNER_DEVICE)
def safety_daily():
    on = _body().get("on")
    if not isinstance(on, bool):
        return jsonify(error='Send {"on": true} or {"on": false}.'), 400
    core = current_core()
    safety.set_daily(core.state, on)
    return _no_store({"on": on, "line": safety.daily_line(core.state, _safety() is not None)})


@route(bp, "POST", "/v1/safety/older", OWNER_DEVICE)
def safety_older():
    s = _safety()
    if s is None:
        return jsonify(error="The daily check is not running in this BuildBot, so no card was raised."), 409
    try:
        got = s.ask_older()
    except ConsentError as exc:
        return jsonify(error=exc.message, code=exc.code), exc.status
    if "consent_id" not in got:
        return _no_store({"line": got["line"]})
    seen = card_view(got["card"], False)
    return _no_store({"consent_id": got["consent_id"], "card_sha": card_sha(got["card"]), "title": seen["title"],
                      "lines": seen["lines"]}, 202)


def _known(id: str):
    core = current_core()
    if core.registry.get(id) is None:
        return None, (jsonify(error="That app is not installed."), 404)
    return core, None


@route(bp, "POST", "/v1/safety/<id>/keep", OWNER_DEVICE)
def safety_keep(id):
    core, bad = _known(id)
    if bad:
        return bad
    why = safety.keep_stopped(core.state, id)
    if why:
        return jsonify(error=why), 409
    return _no_store({"id": id, "line": "Kept stopped. Remove it whenever you like."})


@route(bp, "POST", "/v1/safety/<id>/allow", OWNER_DEVICE)
def safety_allow(id):
    core, bad = _known(id)
    if bad:
        return bad
    why = safety.allow(core.state, id)
    if why:
        return jsonify(error=why), 409
    return _no_store({"id": id, "line": "It may start now, with exactly the files that were held. Press Start."})


@route(bp, "POST", "/v1/safety/<id>/keep_change", OWNER_DEVICE)
def safety_keep_change(id):
    """D196: her Keep this change on a changed app (a paired device): its files as they are now become what it starts
    with, only when exactly the files her card named differ (409 when they changed again, or it can't be kept)."""
    core, bad = _known(id)
    if bad:
        return bad
    folder = core.installs.folder(id)
    if folder is None or (core.installs.get(id) or {}).get("link"):
        return jsonify(error="Its files are not where they were installed."), 409
    why = safety.keep_change(core.state, id, folder)
    if why:
        return jsonify(error=why), 409
    return _no_store({"id": id, "line": safety.KEPT_CHANGE})
