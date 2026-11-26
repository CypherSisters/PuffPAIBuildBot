"""Core API group `wizard` (lane L5): steps, progress and answers, for the browser renderer.

``GET /v1/wizard`` is the step list with each step's state. ``POST
/v1/wizard/<step>`` with ``{"answers": {...}, "renderer": "browser"}`` returns
the next screen (``wizard.engine.Engine.submit``). The terminal renderer
(``puffpai setup``) calls the same engine in process. A reply may carry the
recovery code, so every reply here is ``no-store``, like the vault routes (D106).

D172: the finish step's "Use it from your phone too?" turns the home network on through the same one step as
``PUT /v1/network`` (``groups.network.turn``), and only for the callers that route takes: this computer's terminal key
and paired browsers, never an owner API key.
"""

from flask import Blueprint, current_app, g, has_request_context, request

from ...wizard import Engine, StepListError, default_services
from ...wizard import lines as L
from ..auth import OWNER, OWNER_DEVICE, decide
from ..routing import route
from .vault import _reply

bp = Blueprint("wizard", __name__)


def init_app(app) -> None:
    app.extensions["puffpai.wizard"] = None          # made on first use, so other lanes' parts are in place


def brain_json(app):
    """The local brain's one small JSON ask, thinking off (the name and look steps): the same Brain chat uses."""
    def ask(system: str, user: str):
        with app.app_context():
            from .chat import brain
            return brain().ask_json(system, user, think=False)
    return ask


def network_on(app):
    """Setup's phone question (D172): ``(on) -> lines``. The same step, audit line and callers as ``PUT /v1/network``."""
    def turn(on: bool) -> list[str]:
        from .network import turn as network_turn
        if has_request_context() and decide(OWNER_DEVICE, getattr(g, "caller", None), {}) is not None:
            return [L.PHONE_NOT_HERE]
        with app.app_context():
            refused = network_turn(app, bool(on))
        return [refused] if refused else [L.PHONE_ON]
    return turn


def engine() -> Engine:
    eng = current_app.extensions.get("puffpai.wizard")
    if eng is None:
        core = current_app.extensions["puffpai"]
        services = default_services(core)
        services.brain = brain_json(current_app._get_current_object())
        services.network = network_on(current_app._get_current_object())
        eng = Engine(core.state, services, registry=core.registry, bus=core.bus)
        current_app.extensions["puffpai.wizard"] = eng
    return eng


@route(bp, "GET", "/v1/wizard", access=OWNER)
def wizard_overview():
    try:
        return _reply(engine().overview())
    except StepListError as exc:
        return _reply({"error": str(exc)}, 500)


@route(bp, "POST", "/v1/wizard/find", access=OWNER)
def wizard_find():
    """D172: Home's Try again, when the finding after setup failed. Reply: the finding, {state, line, at}."""
    try:
        return _reply(engine().find_again())
    except StepListError as exc:
        return _reply({"error": str(exc)}, 500)


@route(bp, "POST", "/v1/wizard/<step>", access=OWNER)
def wizard_answer(step):
    body = request.get_json(silent=True) or {}
    answers = body.get("answers") if isinstance(body, dict) else None
    if answers is not None and not isinstance(answers, dict):
        return _reply({"error": "answers is one object: {\"<field id>\": value}."}, 400)
    try:
        eng = engine()
        return _reply(eng.submit(step, answers or {}, renderer=body.get("renderer", "browser")))
    except KeyError:
        return _reply({"error": f"There is no setup step {step!r}."}, 404)
    except StepListError as exc:
        return _reply({"error": str(exc)}, 500)
