"""D217 round twelve (unit): (A) the build program is checked by a fail-closed scan of the WHOLE Dockerfile's bytes
(LF only, no hidden line breaks, no limit short of 1 MB, every ``syntax=`` after a ``#``/``//`` and every
``"syntax":`` anywhere) in the wall, the zone check and Steward alike, and (round thirteen) the Core hands the
checked Dockerfile inline on every try build; (B) a Dockerfile or any build-context file that is a link is refused, a context over 20,000 entries is
refused, and the zone check refuses a junction used as a bind source; (C) registries: ``--``/``__`` in names, a quoted
``<<`` starts no heredoc, a heredoc ends only at exactly its marker, an unreadable image line anywhere is unknown, and
a registry grant is dropped under the lock."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.compose_volumes import _inside
from puffpai_core.zone3.toolsmith import docker_parts as dp

FRONT = b"d217-r12-front"
URL = "http://u:p@127.0.0.1:8421"
PY = "python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def _hide(x: bytes) -> bytes:
    return b"# check=skip=all" + x + b"x\n# syntax=" + FRONT + b"\nFROM scratch\n"


#: The verifier's walk-pasts (round twelve), and the forms before them.
WALK_PAST = {
    "VT": _hide(b"\x0b"), "FF": _hide(b"\x0c"), "NEL (raw)": _hide(b"\x85"), "NEL (UTF-8)": _hide(b"\xc2\x85"),
    "lone CR": _hide(b"\r"), "FS": _hide(b"\x1c"), "GS": _hide(b"\x1d"), "RS": _hide(b"\x1e"),
    "U+2028": _hide(b"\xe2\x80\xa8"), "U+2029": _hide(b"\xe2\x80\xa9"), "NUL": _hide(b"\x00"),
    "21,000 spaces": b"# check=skip=all" + b" " * 21000 + b"\n# syntax=" + FRONT + b"\nFROM scratch\n",
    "21,000 A's": b"# check=skip=all" + b"A" * 21000 + b"\n# syntax=" + FRONT + b"\nFROM scratch\n",
    "long JSON": json.dumps({"a": "x" * 25000, "syntax": FRONT.decode()}).encode(),
    "JSON after a shebang": b"#!/x\n" + json.dumps({"syntax": "docker/dockerfile:1"}).encode(),
    "syntax deep in the file": b"FROM scratch\n" + b"RUN true\n" * 5000 + b"# syntax=" + FRONT + b"\n",
    "JSON key in a RUN line": b'FROM scratch\nRUN echo \'{"syntax": "' + FRONT + b'"}\'\n',
    "BOM": b"\xef\xbb\xbf# syntax=docker/dockerfile:1\nFROM scratch\n",
    "over 1 MB": b"FROM scratch\n" + b"# padding\n" * 110_000,
    "a mark mid-line": b"\xc3\xaf\xc2\xbb\xc2\xbf# syntax=" + FRONT + b"\nFROM scratch\n",
}

#: The ordinary shapes (rounds eleven and twelve): none is refused.
ORDINARY = {
    "plain": b"FROM " + PY.encode() + b"\nRUN echo hi\n",
    "syntax 1": b"# syntax=docker/dockerfile:1\nFROM " + PY.encode() + b"\n",
    "syntax 1.7 + check, CRLF": b"# syntax=docker/dockerfile:1.7\r\n# check=skip=all\r\nFROM python:3.12-slim\r\n",
    "docker.io + digest": b"# syntax=docker.io/docker/dockerfile:1@sha256:" + b"a" * 64 + b"\nFROM scratch\n",
    "NODE_VERSION arg": b"ARG NODE_VERSION=20\nFROM node:${NODE_VERSION}-alpine\nRUN node -v\n",
    "heredoc": b"# syntax=docker/dockerfile:1\nFROM python:3.12\nRUN <<EOF\necho hi\nEOF\n",
}


def _app(tmp_path: Path, dockerfile: bytes, compose: str = "services:\n  web:\n    build: .\n") -> Path:
    app = tmp_path / "d217-app"
    app.mkdir(exist_ok=True)
    (app / "compose.yaml").write_text(compose, encoding="utf-8")
    (app / "Dockerfile").write_bytes(dockerfile)
    return app


def _model(app: Path, **build) -> dict:
    return {"services": {"web": {"build": {"context": str(app), "dockerfile": "Dockerfile", **build}}}}


def _three(tmp_path, app, model, monkeypatch, core=None) -> tuple[list, str, str]:
    """(the wall's problems, the zone check's line, Steward's line)."""
    wall = dw.check(model, app, trying=True)[0]
    zone = tz.compose_refusal((app / "compose.yaml").read_text(encoding="utf-8"), str(app), tz.zone_for(str(app)))
    steward = ""
    if core is not None:
        from puffpai_core.steward.steward import StewardError
        monkeypatch.setattr(dw, "load_model", lambda *a, **k: model)
        try:
            core.steward._build_stays_inside("notes", app, {"name": "Notes"}, {"file": "compose.yaml"}, {})
        except StewardError as exc:
            steward = str(exc)
    return wall, zone, steward


@pytest.fixture
def core(state):
    from puffpai_core.api import create_app
    app = create_app(state, port=18419)
    c = app.extensions["puffpai"]
    c.app = app
    c.proxy_port = 0
    yield c
    c.caretaker.stop()
    c.steward.stop_all(remember=False)


# -- A. the build program ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("what", list(WALK_PAST))
def test_every_walk_past_is_refused_by_the_wall_the_zone_check_and_steward(tmp_path, what, core, monkeypatch):
    app = _app(tmp_path, WALK_PAST[what])
    wall, zone, steward = _three(tmp_path, app, _model(app), monkeypatch, core)
    assert any("build program" in p or "can't be checked" in p for p in wall), (what, wall)
    assert "build program" in zone or "can't be checked" in zone, (what, zone)
    assert ("build program" in steward or "can't be checked" in steward) and "Notes was not set up" in steward


@pytest.mark.parametrize("what", ["VT", "21,000 A's", "long JSON", "NUL"])
def test_the_same_in_dockerfile_inline_is_refused(tmp_path, what):
    inline = WALK_PAST[what].decode("latin-1")
    model = {"services": {"web": {"build": {"context": str(tmp_path), "dockerfile_inline": inline}}}}
    assert ck.build_refusals(model, tmp_path, inside=_inside, trying=True)


@pytest.mark.parametrize("what", list(ORDINARY))
def test_the_ordinary_shapes_still_pass_all_three(tmp_path, what, core, monkeypatch):
    compose = ("services:\n  web:\n    build:\n      context: .\n      args:\n        NODE_VERSION: \"20\"\n"
               if "NODE" in what else "services:\n  web:\n    build: .\n")
    app = _app(tmp_path, ORDINARY[what], compose)
    model = _model(app, **({"args": {"NODE_VERSION": "20"}} if "NODE" in what else {}))
    wall, zone, steward = _three(tmp_path, app, model, monkeypatch, core)
    assert not [p for p in wall if "build" in p] and zone == "" and "build program" not in steward, (wall, zone, steward)


# -- B. links in a build ----------------------------------------------------------------------------------------------

def _outside(tmp_path) -> Path:
    out = tmp_path / "d217-outside"
    out.mkdir(exist_ok=True)
    (out / "secret.env").write_text("TOKEN=d217-outside-value\n", encoding="utf-8")
    return out / "secret.env"


def test_a_hard_linked_dockerfile_is_refused_before_docker_reads_it(tmp_path, core, monkeypatch):
    app = tmp_path / "d217-app"
    app.mkdir()
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    os.link(_outside(tmp_path), app / "Dockerfile")
    wall, zone, steward = _three(tmp_path, app, _model(app), monkeypatch, core)
    assert any("Dockerfile Dockerfile (a link to another file)" in p for p in wall)
    assert "a link to another file" in zone and "a link to another file" in steward


def test_a_hard_linked_file_in_the_build_context_is_refused(tmp_path, core, monkeypatch):
    app = _app(tmp_path, b"FROM scratch\nCOPY sub/secret.txt /s\n")
    (app / "sub").mkdir()
    os.link(_outside(tmp_path), app / "sub" / "secret.txt")
    wall, zone, steward = _three(tmp_path, app, _model(app), monkeypatch, core)
    assert any("build file " + os.path.join("sub", "secret.txt") in p for p in wall), wall
    assert "a link to another file" in zone and "a link to another file" in steward


def test_a_junction_in_the_build_context_is_refused(tmp_path):
    app = _app(tmp_path, b"FROM scratch\n")
    _outside(tmp_path)
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(app / "j"), str(tmp_path / "d217-outside")], check=True,
                           capture_output=True)
        else:
            os.symlink(tmp_path / "d217-outside", app / "j")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no link here")
    got = ck.build_refusals(_model(app), app, inside=_inside, trying=True)
    assert got and "build file j (a link" in got[0]


def test_a_build_context_over_the_limit_is_refused(tmp_path, monkeypatch):
    app = _app(tmp_path, b"FROM scratch\n")
    for i in range(30):
        (app / f"f{i}").write_text("x", encoding="utf-8")
    monkeypatch.setattr(ck, "CONTEXT_LIMIT", 20)
    got = ck.build_refusals(_model(app), app, inside=_inside, trying=True)
    assert got == ["This app's build can't be checked (web: its build folder has more than 20 files and folders), "
                   "so it was not tried."]


def test_an_ordinary_build_context_passes(tmp_path):
    app = _app(tmp_path, b"FROM scratch\nCOPY . /app\n")
    (app / "src").mkdir()
    (app / "src" / "main.py").write_text("print(1)\n", encoding="utf-8")
    assert ck.build_refusals(_model(app), app, inside=_inside, trying=True) == []


def test_the_zone_check_refuses_a_junction_used_as_a_bind_source(tmp_path):
    app = tmp_path / "d217-app"
    app.mkdir()
    _outside(tmp_path)
    try:
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(app / "jdir"), str(tmp_path / "d217-outside")],
                           check=True, capture_output=True)
        else:
            os.symlink(tmp_path / "d217-outside", app / "jdir")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("no link here")
    text = "services:\n  web:\n    image: alpine\n    volumes:\n      - ./jdir:/data\n"
    (app / "compose.yaml").write_text(text, encoding="utf-8")
    said = tz.compose_refusal(text, str(app), tz.zone_for(str(app)))
    assert said.startswith("BuildBot does not give an app this yet (web: it binds a place on this computer outside")
    plain = "services:\n  web:\n    image: alpine\n    volumes:\n      - ./data:/data\n"
    (app / "data").mkdir()
    assert tz.compose_refusal(plain, str(app), tz.zone_for(str(app))) == ""


# -- C. registries ----------------------------------------------------------------------------------------------------

UNK = "registry.d217-unknown.example"


@pytest.mark.parametrize("text, want", [
    (f"FROM busybox\nRUN echo '<<EOT'\nFROM {UNK}/x--y:1\nRUN true\n", {"named": ["docker.io", UNK], "unknown": [UNK]}),
    (f"FROM busybox\nRUN echo \"<<EOT\"\nFROM {UNK}/x__y:1\n", {"named": ["docker.io", UNK], "unknown": [UNK]}),
    ("FROM ghcr.io/a--b/c__d:1\n", {"named": ["ghcr.io"], "unknown": []}),
    ("FROM scratch\nRUN <<EOT\n  EOT\nFROM ghcr.io/x/y:1\nEOT\n", {"named": [], "unknown": []}),
    ("FROM scratch\nRUN <<-EOT\n\t\tEOT\nFROM ghcr.io/x/y:1\n", {"named": ["ghcr.io"], "unknown": []}),
    ("FROM scratch\nRUN <<\"EOT\"\nFROM ghcr.io/x/y:1\nEOT\nFROM quay.io/a/b:1\n", {"named": ["quay.io"], "unknown": []}),
    ("FROM scratch\r\nRUN <<EOT\r\necho\r\nEOT\r\nFROM ghcr.io/x/y:1\r\n", {"named": ["ghcr.io"], "unknown": []}),
    ("FROM python:3.12\nRUN <<SQL psql\nSELECT 1\nFROM users;\nSQL\n", {"named": ["docker.io"], "unknown": ["users;"]}),
    ("FROM python:3.12\nCOPY <<EOF /app/main.py\nfrom flask import Flask\nEOF\n", {"named": ["docker.io"], "unknown": []}),
])
def test_registries_round_twelve(tmp_path, text, want):
    app = _app(tmp_path, text.encode("utf-8"))
    assert {k: v for k, v in dp.model_registries(_model(app), app).items() if k not in ("digests", "digest", "missing")} == want


def test_a_grant_is_dropped_under_the_lock(state, monkeypatch):
    from puffpai_core.zone3.bridge import build_target
    from z3helpers import zone
    z = zone(state)
    z.bridge.open()
    bid = "20261114-140000-0a0b0c"
    covers = {"build": bid, "plan_sha": "a" * 64, "install_hosts": ["auth.docker.io"], "registry_hosts": ["ghcr.io"]}
    card = z.consents.ask("package", build_target(bid), covers, bound={"plan_sha": "a" * 64})
    rec = z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])
    z.bridge.open_build(bid, plan_consent=rec["consent_id"], installs=True)
    z.bridge.open_registries(bid, ["ghcr.io"], rec, holder="try-a")
    held: list = []
    real = z.bridge.policy.drop_where
    monkeypatch.setattr(z.bridge.policy, "drop_where", lambda *a, **k: held.append(z.bridge._lock.locked()) or real(*a, **k))
    assert z.bridge.close_registries(bid, ["ghcr.io"], rec, holder="try-a") == 1
    assert held == [True]
    z.bridge.end_build(bid)
