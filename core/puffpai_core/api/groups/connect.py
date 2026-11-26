"""Core API group ``connect`` (D225, D226): the look step, "what ways in does this thing have?", and the connect flow.

``POST /v1/connect/look`` with ``{"way": "local", "port", "name"}``, ``{"way": "command", "program"}`` or
``{"way": "folder", "path"}``. The logic and its limits: ``puffpai_core/connect/look.py``.

``POST /v1/connect`` with ``{"what", "port"?, "wants"?, "way"?, "command"?, "folder"?}`` (D243) starts (or finds) a flow, or with ``{"id", "pick"?}``
takes its next step once the card it waits on has her answer (D236: on the abilities card a ``pick`` re-raises the
card naming only those; with no pick the step keeps exactly what the card she said Yes to names); ``GET
/v1/connect/<id>`` says where it stands without a step, with the abilities list and ``picked`` while that card waits.
202 while a card waits for her, else 200. The flow: ``puffpai_core/connect/integrate.py``. The same guard.

The Developer routes' own guard (her paired device, never an owner API key, a package, Toolsmith or the terminal key;
refused in safe mode) and only on this computer itself, never through the home-network listener. A local look with no
Yes yet answers 202 with its card and sends nothing; after her Yes, 200 with the look. Every look writes one audit line:
the way, the port and how many requests went (local), whether it was found (command), the file count (folder). Never
an answer, a name, a path or a key. No audit line, no result.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify

from ...connect import integrate, look
from ..auth import OWNER_DEVICE
from ..routing import current_core, route
from .dev import TERMINAL_REFUSED, _refused as _dev_refused
from .programs import _from_afar
from .zones import _body, _no_store

bp = Blueprint("connect", __name__)

NOT_HER = "Connecting something is only for you at a paired device. A key or a program can't start it."


def _not_her():
    """The Developer guard, with words about connecting, not about the command line."""
    refused = _dev_refused()
    if refused is not None and refused[1] == 403 and (refused[0].get_json() or {}).get("error") == TERMINAL_REFUSED:
        return _no_store({"error": NOT_HER, "line": NOT_HER}, 403)
    return refused

WAY_LINE = "Say which way to look: local, command or folder."
HERE_ONLY = "A look works only on this computer itself, not from another device."
NO_AUDIT = "BuildBot could not write the audit line, so the look is not shown."


def _audit(**fields) -> bool:
    try:
        from ...zone3.service import for_app
        for_app(current_app).audit.append({"actor": "owner", "action": "connect_look", **fields})
        return True
    except Exception:  # noqa: BLE001 - no line: no result
        return False


@route(bp, "POST", "/v1/connect/look", access=OWNER_DEVICE)
def connect_look():
    refused = _not_her()
    if refused:
        return refused
    if _from_afar():
        return jsonify(error=HERE_ONLY), 403
    core, body = current_core(), _body()
    way = body.get("way")
    try:
        if way == "local":
            port, name = look.port_of(body.get("port")), look.screen_name(body.get("name"))
            look.check_port(port, core.state)
            got = look.ask(core.state, core.consent, port, name)
            if not got.get("yes"):
                return _no_store({"state": "waiting", "line": look.WAITING_LINE, **got}, 202)
            result = look.look_local(port, name, state=core.state, consent=core.consent)
            logged = _audit(way="local", port=port, requests=result["requests"])
        elif way == "command":
            result = look.look_command(body.get("program"))
            logged = _audit(way="command", found=result["found"])
        elif way == "folder":
            result = look.look_folder(core.state, body.get("path"))
            logged = _audit(way="folder", files=result["files"])
        else:
            return _no_store({"error": WAY_LINE, "line": WAY_LINE}, 400)
    except look.Refused as exc:
        return _no_store({"error": exc.line, "line": exc.line}, exc.status)
    if not logged:
        return _no_store({"error": NO_AUDIT, "line": NO_AUDIT}, 503)
    return _no_store({"look": result})


def flows(app) -> integrate.Flows:
    """The connect flows of this Core, with Toolsmith's host (its model choice and its cloud path) and the audit log."""
    core = app.extensions["puffpai"]

    def host():
        from .toolsmith import service
        try:
            with app.app_context():
                return service()
        except Exception:  # noqa: BLE001 - no Toolsmith here: the flow says what that means
            return None

    def audit(line: dict) -> None:
        from ...zone3.service import for_app
        for_app(app).audit.append(line)
    return integrate.Flows(core, toolsmith=host, audit=audit)


def _flow_reply(got: dict):
    return _no_store(got, 202 if got.get("card") else 200)


@route(bp, "POST", "/v1/connect", access=OWNER_DEVICE)
def connect_start():
    refused = _not_her() or (_no_store({"error": HERE_ONLY, "line": HERE_ONLY}, 403) if _from_afar() else None)
    if refused:
        return refused
    body = _body()
    f = flows(current_app._get_current_object())
    try:
        if "id" in body:
            # D236: a pick of any shape goes to the flow, which refuses one that is not a list of names on the card
            return _flow_reply(f.advance(body.get("id"), body.get("pick")))
        return _flow_reply(f.connect(body.get("what"), body.get("port"), body.get("wants") or "", body.get("way") or "port",
                                     body.get("command"), body.get("folder")))
    except look.Refused as exc:
        return _no_store({"error": exc.line, "line": exc.line}, exc.status)


@route(bp, "GET", "/v1/connect/<id>", access=OWNER_DEVICE)
def connect_view(id: str):
    refused = _not_her() or (_no_store({"error": HERE_ONLY, "line": HERE_ONLY}, 403) if _from_afar() else None)
    if refused:
        return refused
    try:
        return _flow_reply(flows(current_app._get_current_object()).view(id))
    except look.Refused as exc:
        return _no_store({"error": exc.line, "line": exc.line}, exc.status)
