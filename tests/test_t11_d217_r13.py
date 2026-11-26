"""D217 round thirteen (unit): Docker's own ``docker/dockerfile-upstream`` is a build program again; the zone check
refuses a ``BUILDKIT_*`` build arg in an included or extended file as the wall does; a try builds the checked
Dockerfile, inline, with BuildKit's built-in reader. (Round thirteen's digest question, ``digest_here``, is gone:
round fourteen refuses every digest in a try's build, ``test_t11_d217_r14.py``.)"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.compose_volumes import _inside
from puffpai_core.zone3.toolsmith import docker_parts as dp

D = "sha256:" + "ab" * 32
E = "sha256:" + "cd" * 32


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def _model(app: Path, dockerfile: str, **build) -> dict:
    (app / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return {"services": {"web": {"build": {"context": str(app), "dockerfile": "Dockerfile", **build}}}}


# -- small extras -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["docker/dockerfile-upstream:master", "docker.io/docker/dockerfile-upstream:1.7",
                                  "docker/dockerfile-upstream"])
def test_dockers_own_upstream_build_program_passes(tmp_path, name):
    model = _model(tmp_path, f"# syntax={name}\nFROM scratch\n")
    assert ck.build_refusals(model, tmp_path, inside=_inside, trying=True) == []


@pytest.mark.parametrize("layout", ["extends", "include"])
def test_the_zone_check_refuses_a_buildkit_arg_in_an_extended_or_included_file(tmp_path, layout):
    app = tmp_path / "d217-app"
    (app / "sub").mkdir(parents=True)
    (app / "sub" / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    (app / "sub" / "base.yaml").write_text("services:\n  b:\n    build:\n      context: .\n      args:\n"
                                           "        BUILDKIT_SYNTAX: d217-r13-front\n", encoding="utf-8")
    top = ("services:\n  web:\n    extends:\n      file: sub/base.yaml\n      service: b\n" if layout == "extends"
           else "include:\n  - sub/base.yaml\n")
    (app / "compose.yaml").write_text(top, encoding="utf-8")
    said = tz.compose_refusal(top, str(app), tz.zone_for(str(app)))
    assert "own build program (b: build arg BUILDKIT_SYNTAX)" in said, said


# -- round twelve's pin, replaced: the checked Dockerfile, inline, read by BuildKit's built-in reader ------------------

URL = "http://u:p@127.0.0.1:8421"
PY = "python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
PLAIN = "FROM " + PY + "\nRUN echo hi\n"


def _app(tmp_path: Path, dockerfile: bytes) -> Path:
    app = tmp_path / "d217-app"
    app.mkdir(exist_ok=True)
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    (app / "Dockerfile").write_bytes(dockerfile)
    return app


def _m(app: Path) -> dict:
    return {"services": {"web": {"build": {"context": str(app), "dockerfile": "Dockerfile"}}}}


def test_a_try_builds_from_the_checked_dockerfile_with_dockers_built_in_reader(tmp_path):
    """Round thirteen replaces round twelve's pin: any build program but BuildKit's built-in one (Docker's own
    docker/dockerfile included) reads FROM from this computer's images even with pulling forced, so the Core hands
    the checked text inline, its syntax lines out, $ kept from Compose."""
    app = _app(tmp_path, PLAIN.encode())
    (app / "b").mkdir()
    (app / "b" / "Dockerfile").write_bytes(b"# syntax=docker/dockerfile:1.7-labs\n# escape=`\nARG V=1\nFROM python:${V}\n")
    model = {"services": {"web": {"build": {"context": str(app)}},
                          "api": {"build": {"context": str(app / "b")}}, "db": {"image": "postgres:16"}}}
    inlines = ck.checked_dockerfiles(model, app, inside=_inside)
    assert inlines == {"web": PLAIN, "api": "# escape=`\nARG V=1\nFROM python:$${V}\n"}   # as Compose reads it
    text = dw.render("d217-app", model, URL, trying=True, project="puffpai-try-d217-app-0a0b0c0d", inlines=inlines)
    assert text.count("dockerfile_inline:") == 2 and text.count("dockerfile: !reset null") == 2
    assert "BUILDKIT_SYNTAX" not in text and "python:$${V}" in text and "syntax=" not in text
    assert "dockerfile_inline" not in dw.render("d217-app", model, URL, trying=False, project="puffpai-d217-app")


def test_a_dockerfile_that_is_not_utf8_is_refused(tmp_path):
    app = _app(tmp_path, b"FROM scratch\nLABEL x=\xff\n")
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    assert ck.checked_dockerfiles(_m(app), app, inside=_inside) == {"web": None}
