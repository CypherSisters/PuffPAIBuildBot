"""Core API group `routines` (D169): Majordomo's routines, for the owner only.

- ``GET /v1/routines``: every routine, each with ``when_words`` and ``next_words`` in plain words.
- ``POST /v1/routines`` ``{"ask", "name"?, "time"?, "days"?, "every_hours"?, "date"?}``: add one (201).
- ``PUT /v1/routines/<id>`` ``{"on"?, "name"?, "ask"?, and the schedule fields?}``: change one.
- ``DELETE /v1/routines/<id>``: remove one.
- ``POST /v1/routines/<id>/run``: run it now (202); its answer comes as a notice.

The same module as chat's tools and the terminal (``puffpai_core.routines``). A package token gets none of these.
"""

from datetime import datetime

from flask import Blueprint, jsonify, request

from ...routines.store import MAX_ROUTINES, RoutineError, RoutineStore, iso, make_when, next_after, view
from ..auth import OWNER
from ..routing import current_core, route

bp = Blueprint("routines", __name__)
NOT_RUNNING = "Routines run only while BuildBot is running. Start it, then try again."
SCHEDULE = ("time", "days", "every_hours", "date")


def _store() -> RoutineStore:
    return RoutineStore.for_bot(current_core().state)


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _missing(id):
    return jsonify(error=f"No routine with id {id!r}."), 404


@route(bp, "GET", "/v1/routines", access=OWNER)
def routines_list():
    now = datetime.now()
    return jsonify(routines=[view(r, now) for r in _store().list()], max=MAX_ROUTINES)


@route(bp, "POST", "/v1/routines", access=OWNER)
def routines_add():
    body = _body()
    try:
        when = make_when(*(body.get(k) for k in SCHEDULE))
        r = _store().add(body.get("ask"), when, body.get("name"))
    except RoutineError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(view(r)), 201


@route(bp, "PUT", "/v1/routines/<id>", access=OWNER)
def routines_change(id):
    store, body = _store(), _body()
    r = store.get(id)
    if r is None:
        return _missing(id)
    fields = {}
    try:
        if any(body.get(k) not in (None, "") for k in SCHEDULE):
            fields["when"] = make_when(*(body.get(k) for k in SCHEDULE))
            first = next_after(fields["when"], datetime.now())
            if first is None:
                raise RoutineError("That time has passed. Pick a time still to come.")
            fields["next_run"] = iso(first)
        if "ask" in body:
            ask = " ".join(str(body.get("ask") or "").split())
            if not ask or len(ask) > 500:
                raise RoutineError("Say what it should do, in one sentence (under 500 characters).")
            fields["ask"] = ask
        if "name" in body:
            fields["name"] = " ".join(str(body.get("name") or "").split())[:80] or r["name"]
        if fields:
            store.change(id, **fields)
        if "on" in body:
            store.switch(id, body.get("on") is True)
    except RoutineError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(view(store.get(id)))


@route(bp, "DELETE", "/v1/routines/<id>", access=OWNER)
def routines_remove(id):
    if not _store().remove(id):
        return _missing(id)
    return jsonify(ok=True)


@route(bp, "POST", "/v1/routines/<id>/run", access=OWNER)
def routines_run(id):
    if _store().get(id) is None:
        return _missing(id)
    clock = getattr(current_core(), "routines", None)
    if clock is None or not getattr(clock, "running", False):
        return jsonify(error=NOT_RUNNING), 409
    clock.run_now(id)
    return jsonify(ok=True, said="It runs now. Its answer shows up as a notice."), 202


__all__ = ["bp"]
