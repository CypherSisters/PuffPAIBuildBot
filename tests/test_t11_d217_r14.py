"""D217 round fourteen (unit), blunt and fail closed: (1) every built service of a try gets non-empty Dockerfile text
with a FROM line, and Docker's own merged model of the Core's files is asserted to build from it (an empty, syntax-only
or missing Dockerfile is refused); (2) a try's build may name no image by digest (raw scans; round thirteen's
``digest_here`` question is removed); (3) the text is handed to Compose exactly once escaped, characters outside the BMP
included."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import compose_volumes as cv
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3.compose_volumes import _inside
from puffpai_core.zone3.toolsmith import docker_parts as dp

URL = "http://u:p@127.0.0.1:8421"
PROJECT = "puffpai-try-d217-r14-0a0b0c0d"
D = "sha256:" + "ab" * 32


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def _app(tmp_path: Path, dockerfile: str | None, build: dict | None = None) -> tuple[Path, dict]:
    app = tmp_path / "d217-app"
    app.mkdir(exist_ok=True)
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    if dockerfile is not None:
        (app / "Dockerfile").write_bytes(dockerfile.encode("utf-8"))
    b = {"context": str(app), "dockerfile": "Dockerfile", **(build or {})}
    return app, {"name": PROJECT, "services": {"web": {"build": b}}}


class _Tags(yaml.SafeLoader):
    """Compose's own tags (!reset, !override) read as their plain values."""


_Tags.add_multi_constructor("!", lambda loader, suffix, node: (
    loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else
    loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)))


def _load(text: str):
    return yaml.load(text, Loader=_Tags)  # noqa: S506 - a SafeLoader with two tag readers


def merged_ok(argv, **kw):
    """Docker's merged model of the Core's two files, as it is when the override did its work."""
    text = (Path(argv[argv.index("-f", argv.index("-f") + 1) + 1])).read_text(encoding="utf-8")
    inline = _load(text)["services"]["web"]["build"].get("dockerfile_inline")
    out = {"services": {"web": {"build": {"context": ".", "dockerfile_inline": inline}}, "pp-gate": {"image": "x"}}}
    return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")


def _override(app: Path, model: dict, tmp_path: Path, runner=merged_ok):
    return dw.override({"id": "d217-app"}, app / "compose.yaml", proxy_url=URL, trying=True, project=PROJECT,
                       out_dir=tmp_path / "snap", model=model, runner=runner)


# -- 1. text with a FROM for every build, and Docker's merged model asserted --------------------------------------------

@pytest.mark.parametrize("dockerfile", ["", "\n\n", "# syntax=docker/dockerfile:1\n", "# just a comment\n",
                                        "RUN echo no base\n", None])
def test_a_build_with_no_dockerfile_text_holding_a_from_is_refused(tmp_path, dockerfile):
    app, model = _app(tmp_path, dockerfile)
    with pytest.raises(dw.WallRefused) as e:
        _override(app, model, tmp_path)
    assert e.value.problems == [ck.DOCKERFILE_MISSING_TRY]
    assert ck.DOCKERFILE_MISSING_TRY == "This app's Dockerfile is missing or empty, so it was not tried."


def test_an_ordinary_dockerfile_passes_and_the_merged_model_builds_from_the_inline_text(tmp_path):
    app, model = _app(tmp_path, "# syntax=docker/dockerfile:1\nARG V=1\nFROM busybox:${V}.36\nRUN echo $V\n")
    out = _override(app, model, tmp_path)
    text = out.read_text(encoding="utf-8")
    assert "dockerfile: !reset null" in text and "syntax=" not in text
    assert _load(text)["services"]["web"]["build"]["dockerfile_inline"] == \
        "ARG V=1\nFROM busybox:$${V}.36\nRUN echo $$V\n"          # every $ doubled once, as Compose reads it


@pytest.mark.parametrize("merged", [
    {"services": {"web": {"build": {"context": ".", "dockerfile": "Dockerfile"}}}},             # inline dropped
    {"services": {"web": {"build": {"context": ".", "dockerfile_inline": ""}}}},
    {"services": {"web": {"build": {"context": ".", "dockerfile_inline": "FROM x", "dockerfile": "Dockerfile"}}}},
    {"services": {"web": {"build": "."}}},
    None])
def test_the_merged_model_docker_gives_must_build_from_inline_text(tmp_path, merged):
    app, model = _app(tmp_path, "FROM busybox\n")

    def runner(argv, **kw):
        return subprocess.CompletedProcess(argv, 0 if merged is not None else 1, json.dumps(merged), "")
    with pytest.raises(dw.WallRefused):
        _override(app, model, tmp_path, runner=runner)
    assert not (tmp_path / "snap" / "compose.puffpai.yml").exists()        # nothing left to run from


def test_a_service_running_another_ones_build_needs_no_text(tmp_path):
    app, model = _app(tmp_path, "FROM busybox\n")
    model["services"]["web"]["image"] = "d217app:1"
    model["services"]["worker"] = {"build": dict(model["services"]["web"]["build"]), "image": "d217app:1"}

    def runner(argv, **kw):
        text = Path(argv[argv.index("-f", argv.index("-f") + 1) + 1]).read_text(encoding="utf-8")
        got = _load(text)["services"]
        out = {"services": {"web": {"build": {"dockerfile_inline": got["web"]["build"]["dockerfile_inline"]}},
                            "worker": {"image": "x"}}}
        return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")
    assert _override(app, model, tmp_path, runner=runner).is_file()


# -- 2. no image by digest in a try's build ------------------------------------------------------------------------------

@pytest.mark.parametrize("dockerfile, build", [
    (f"FROM busybox@{D}\n", {}),
    (f"FROM busybox\nCOPY --from=d217-x@{D} /f /f\n", {}),
    (f"FROM busybox\nRUN --mount=from=d217-x@{D},target=/m true\n", {}),
    (f"FROM d217-x:latest@{D}\n", {}),
    (f"FROM busybox@SHA256:{'AB' * 32}\n", {}),
    (f"FROM busybox@sha512:{'ab' * 64}\n", {}),
    ("ARG D=sha256:" + "ab" * 32 + "\nFROM busybox@${D}\n", {}),
    ("ARG D\nFROM busybox@$D\n", {}),
    (f"# hello\n# escape=`\nFROM busybox\nRUN true # `\nCOPY --from=d217-x@{D} /f /f\n", {}),
    ("FROM base\n", {"additional_contexts": {"base": f"docker-image://d217-x@{D}"}}),
    ("FROM busybox\n", {"cache_from": [f"type=registry,ref=d217-x@{D}"]}),
    ("ARG IMG\nFROM ${IMG}\n", {"args": {"IMG": f"busybox@{D}"}}),
])
def test_a_digest_anywhere_in_a_try_build_is_refused(tmp_path, dockerfile, build):
    app, model = _app(tmp_path, dockerfile, build)
    with pytest.raises(dw.WallRefused) as e:
        _override(app, model, tmp_path)
    assert ck.DIGEST_TRY in e.value.problems          # round fifteen: an escape= line is refused too
    assert ck.DIGEST_TRY.startswith("This app names an image by an exact fingerprint. BuildBot can't be sure")


def test_a_digest_in_a_built_services_image_name_is_refused(tmp_path):
    app, model = _app(tmp_path, "FROM busybox\n")
    model["services"]["web"]["image"] = f"d217-x@{D}"
    assert ck.try_build_refusals(model, ck.checked_dockerfiles(model, app, inside=_inside)) == [ck.DIGEST_TRY]


def test_a_digest_put_together_from_settings_is_refused_by_the_reading_of_its_references(tmp_path):
    app, model = _app(tmp_path, "ARG A=@\nARG D=sha256:" + "ab" * 32 + "\nFROM busybox${A}${D}\n")
    assert dp.model_registries(model, app)["digest"] == [f"busybox@{D}"]


@pytest.mark.parametrize("dockerfile", [
    "FROM busybox:1.36\n", "ARG NODE_VERSION=20\nFROM node:${NODE_VERSION}-alpine\n",
    "FROM --platform=$BUILDPLATFORM golang:1.22 AS b\nFROM busybox\nCOPY --from=b /x /x\n",
    "FROM busybox\nRUN echo 'user@example.org' $HOME\n"])
def test_ordinary_builds_are_not_refused(tmp_path, dockerfile):
    app, model = _app(tmp_path, dockerfile)
    assert _override(app, model, tmp_path).is_file()


def test_an_image_only_service_by_digest_is_not_judged_here(tmp_path):
    """Its forced pull fetches the digest from the registry (seen live: a local-only one is 'pull access denied')."""
    model = {"services": {"db": {"image": f"postgres@{D}"}}}
    assert ck.try_build_refusals(model, {}) == []


def test_round_thirteens_digest_question_is_gone():
    from puffpai_core.zone3.toolsmith_host import trials
    assert not hasattr(cv, "digest_here") and not hasattr(cv, "repository_of")
    assert not hasattr(trials.Trials, "_digests_here")


# -- 3. escaped once, any character ---------------------------------------------------------------------------------------

def test_an_apps_own_inline_text_is_not_escaped_again(tmp_path):
    app, model = _app(tmp_path, None, {"dockerfile_inline": 'FROM busybox\nRUN echo "[$$(echo hi)] [$${HOME}]"\n'})
    model["services"]["web"]["build"].pop("dockerfile")
    got = ck.checked_dockerfiles(model, app, inside=_inside)
    assert got == {"web": 'FROM busybox\nRUN echo "[$$(echo hi)] [$${HOME}]"\n'}


@pytest.mark.parametrize("text", [
    "# " + chr(0x1F600) + " " + chr(0x10FFFF) + "\nFROM busybox\n", 'FROM busybox\nRUN echo "a\\b" \'c\'\t\n',
    "FROM busybox\nRUN echo \x85 \x7f \x01\n", "FROM x\n# --- ... : | > & * ! % @ `\n", "é ñ 中文\nFROM x\n"])
def test_the_text_reads_back_exactly(text):
    assert yaml.safe_load("k: " + dw._yaml_text(text))["k"] == text
    assert "\\ud83d" not in dw._yaml_text(text)                              # never a surrogate pair
