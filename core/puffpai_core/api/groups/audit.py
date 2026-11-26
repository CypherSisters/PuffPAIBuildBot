"""Core API group `audit` (lane L4). The audit log, read only, names and codes, never values.

The log is a hash chain written only by the Core (X14). No route writes it. ``check`` (D218) says whether it is whole
against BuildBot's sealed record of its length, in the owner's words; ``chain_ok`` is true only when it is.
"""

from flask import Blueprint, current_app, jsonify, request

from ...zone3.service import for_app
from ..auth import OWNER
from ..routing import route

bp = Blueprint("audit", __name__)


@route(bp, "GET", "/v1/audit", OWNER)
def audit_get():
    z = for_app(current_app)
    try:
        limit = max(1, min(int(request.args.get("limit", 200)), 2000))
    except ValueError:
        limit = 200
    check = z.log_check("audit")
    bad = check["at"] if check["state"] == "changed" and isinstance(check.get("at"), int) else 0
    return jsonify(chain_ok=check["state"] == "whole", bad_line=bad, check=check, lines=z.audit.read(limit))
