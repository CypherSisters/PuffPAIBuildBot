"""D217 round fifteen (unit): three blunt rules. (1) A try's Dockerfile may not change its escape character, and
BuildBot's own reading never honours one; (2) the literal ``sha256:`` / ``sha512:`` anywhere in a try's build refuses
it; (3) the second check (``trials._open_registries``) reads the Dockerfile text the wall wrote into its override,
never the file on disk again. Plus: the wall's merged-model assertion runs with the run's own profiles."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import docker_wall as dw
from puffpai_core.zone3.compose_volumes import _inside
from puffpai_core.zone3.toolsmith import docker_parts as dp

URL = "http://u:p@127.0.0.1:8421"
PROJECT = "puffpai-try-d217-r15-0a0b0c0d"
HEX = "fe5cc62c44daf253131a11c23f6eac4ba8f915a675f8cf4c80a3ff520d0e8c7d"
#: The verifier's exact file (C:\tmp\t11-verify-x\apps\a2_escfold_arg\Dockerfile, 227 bytes).
VERIFIER = ("# hello\n# escape=`\nARG AT=@\nFROM busybox AS base\nRUN true # `\n"
            f"FROM d217v-loc7${{AT}}sha256:{HEX} AS a\nFROM busybox\nCOPY --from=a /f.txt /f.txt\n"
            "RUN echo GOT=$(cat /f.txt)\n").encode()


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHONKEYRING_BACKEND", "keyring.backends.fail.Keyring")


def _app(tmp_path: Path, dockerfile: bytes) -> tuple[Path, dict]:
    app = tmp_path / "d217-app"
    app.mkdir(exist_ok=True)
    (app / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    (app / "Dockerfile").write_bytes(dockerfile)
    return app, {"name": PROJECT, "services": {"web": {"build": {"context": str(app), "dockerfile": "Dockerfile"}}}}


def merged_ok(argv, **kw):
    import yaml

    class _T(yaml.SafeLoader):
        pass
    _T.add_multi_constructor("!", lambda lo, sfx, node: lo.construct_mapping(node) if isinstance(node, yaml.MappingNode)
                             else lo.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
                             else lo.construct_scalar(node))
    over = Path(argv[argv.index("-f", argv.index("-f") + 1) + 1])
    got = yaml.load(over.read_text(encoding="utf-8"), Loader=_T)  # noqa: S506
    out = {"services": {n: {"build": {"dockerfile_inline": s["build"]["dockerfile_inline"]}}
                        for n, s in got["services"].items() if isinstance(s.get("build"), dict)
                        and "dockerfile_inline" in s["build"]}}
    merged_ok.argv = argv
    return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")


def _override(app, model, tmp_path, **kw):
    return dw.override({"id": "d217-app"}, app / "compose.yaml", proxy_url=URL, trying=True, project=PROJECT,
                       out_dir=tmp_path / "snap", model=model, runner=merged_ok, **kw)


def _refused(app, model, tmp_path) -> list[str]:
    with pytest.raises(dw.WallRefused) as e:
        _override(app, model, tmp_path)
    return e.value.problems


# -- the verifier's file and its variants ----------------------------------------------------------------------------------

def test_the_verifiers_exact_file_is_refused_by_the_wall_before_docker(tmp_path):
    assert len(VERIFIER) == 227 and VERIFIER == Path(r"C:\tmp\t11-d217\r15_verifier_Dockerfile.bin").read_bytes() \
        if Path(r"C:\tmp\t11-d217\r15_verifier_Dockerfile.bin").exists() else len(VERIFIER) == 227
    app, model = _app(tmp_path, VERIFIER)
    got = _refused(app, model, tmp_path)
    assert ck.ESCAPE_TRY in got and ck.DIGEST_TRY in got
    assert ck.ESCAPE_TRY == ("This app's Dockerfile changes its escape character, which BuildBot does not read, so it "
                             "was not tried.")
    assert not (tmp_path / "snap" / "compose.puffpai.yml").exists()


@pytest.mark.parametrize("line", ["# escape=`", "#escape=\\", "  #  ESCAPE = `", "\t# Escape=`"])
def test_an_escape_directive_is_refused_anywhere(tmp_path, line):
    app, model = _app(tmp_path, f"# hi\nFROM busybox\n{line}\nRUN true\n".encode())
    assert _refused(app, model, tmp_path) == [ck.ESCAPE_TRY]


def test_without_the_escape_lines_the_split_at_is_refused_by_the_literal_sha256(tmp_path):
    app, model = _app(tmp_path, f"ARG AT=@\nFROM busybox AS base\nFROM d217v-loc7${{AT}}sha256:{HEX} AS a\n".encode())
    assert _refused(app, model, tmp_path) == [ck.DIGEST_TRY]


@pytest.mark.parametrize("text", ["sha256:", "SHA512:", f"sha256:{HEX}"])
def test_the_literal_digest_word_anywhere_is_refused(tmp_path, text):
    app, model = _app(tmp_path, f"FROM busybox\nRUN echo {text}\n".encode())
    assert _refused(app, model, tmp_path) == [ck.DIGEST_TRY]


def test_the_literal_digest_word_in_the_build_section_or_image_is_refused(tmp_path):
    app, model = _app(tmp_path, b"FROM busybox\n")
    model["services"]["web"]["build"]["args"] = {"H": f"sha256:{HEX}"}
    assert _refused(app, model, tmp_path) == [ck.DIGEST_TRY]
    app, model = _app(tmp_path, b"FROM busybox\n")
    model["services"]["web"]["image"] = f"x:sha256:{HEX}"
    assert ck.try_build_refusals(model, ck.checked_dockerfiles(model, app, inside=_inside)) == [ck.DIGEST_TRY]


SPLIT = (f"ARG AT=@\nARG H=sha\nFROM busybox AS base\nFROM d217v-loc7${{AT}}${{H}}256:{HEX} AS a\n"
         "FROM busybox\nCOPY --from=a /f.txt /f.txt\n")


def test_sha256_split_across_args_passes_the_raw_scan_but_the_second_check_refuses_it(tmp_path):
    """The split-ARG answer: no literal sha256: and no @$ is in the text, so the wall's raw scans pass it; the
    second check reads the same inline text with its ARGs put in and sees a reference by digest."""
    app, model = _app(tmp_path, SPLIT.encode())
    out = _override(app, model, tmp_path)
    texts = dp.override_texts(out)
    assert texts == {"web": SPLIT}                               # exactly the checked text, read back as Compose reads it
    got = dp.try_registries(app, "compose.yaml", model=model, texts=texts)
    assert got["digest"] == [f"d217v-loc7@sha256:{HEX}"]


@pytest.mark.parametrize("dockerfile, refused", [
    (f"ARG AT\nFROM d217v-loc7${{AT}}x:1\n", True),                     # still holds $ once put in: unknown
    (f"FROM busybox\nCOPY --from=x${{NOPE}} / /\n", True),
    ("ARG NODE_VERSION=20\nFROM node:${NODE_VERSION}-alpine\nRUN node -v\n", False),
])
def test_a_reference_with_a_setting_left_or_by_digest_once_put_in_is_refused(tmp_path, dockerfile, refused):
    app, model = _app(tmp_path, dockerfile.encode())
    texts = dp.override_texts(_override(app, model, tmp_path))
    got = dp.try_registries(app, "compose.yaml", model=model, texts=texts)
    assert bool(got["unknown"] or got["digest"]) is refused, got


# -- BuildBot's own reading never honours an escape directive ---------------------------------------------------------------

def test_the_reading_joins_lines_with_a_backslash_only():
    lines = dp._instructions("# escape=`\nFROM busybox AS b\nRUN true # `\nFROM x@sha256:" + HEX + "\n")
    assert [ln for ln, _doc in lines] == ["FROM busybox AS b", "RUN true # `", "FROM x@sha256:" + HEX]


# -- the second check reads the override, never the file on disk ------------------------------------------------------------

def test_the_second_check_reads_the_wall_s_text_not_the_file_on_disk(tmp_path):
    app, model = _app(tmp_path, b"FROM busybox\nRUN echo $HOME\n")
    out = _override(app, model, tmp_path)
    (app / "Dockerfile").write_bytes(b"FROM ghcr.io/x/y:1\n")             # changed after the check
    texts = dp.override_texts(out)
    assert texts == {"web": "FROM busybox\nRUN echo $HOME\n"}
    assert dp.try_registries(app, "compose.yaml", model=model, texts=texts)["hosts"] == ["auth.docker.io"]
    assert dp.try_registries(app, "compose.yaml", model=model, texts={}).get("missing") == ["web"]


@pytest.fixture
def world(tmp_path, state):
    from toolsmith_fakes import FIXTURES, World
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_trials_hands_the_override_text_to_the_second_check(world, monkeypatch):
    from d217_docker_fake import Docker
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    (t.folder / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    (t.folder / "Dockerfile").write_text("FROM busybox\nRUN echo $HOME\n", encoding="utf-8", newline="\n")
    world.ports.docker_wall = True
    world.ports.docker_runner = Docker()
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}
    seen: dict = {}
    real = dp.try_registries
    monkeypatch.setattr(dp, "try_registries", lambda *a, **k: seen.update(k) or real(*a, **k))
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv and not said, said
    assert seen.get("texts") == {"web": "FROM busybox\nRUN echo $HOME\n"}


# -- ordinary controls ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("dockerfile", [
    "ARG NODE_VERSION=20\nFROM node:${NODE_VERSION}-alpine\nRUN node -v\n",
    "FROM busybox\nRUN apk add --no-cache \\\n    curl \\\n    git\n",
    "# syntax=docker/dockerfile:1\nFROM python:3.12\nRUN <<EOF\necho hi\nEOF\nCOPY <<EOT /a.txt\nhello\nEOT\n",
])
def test_ordinary_dockerfiles_still_pass(tmp_path, dockerfile):
    app, model = _app(tmp_path, dockerfile.encode())
    texts = dp.override_texts(_override(app, model, tmp_path))
    got = dp.try_registries(app, "compose.yaml", model=model, texts=texts)
    assert got["unknown"] == [] and got["digest"] == []


def test_the_merged_model_is_asserted_with_the_runs_profiles(tmp_path):
    app, model = _app(tmp_path, b"FROM busybox\n")
    _override(app, model, tmp_path, profiles=("p1",))
    argv = merged_ok.argv
    assert argv[argv.index("--profile") + 1] == "p1" and argv.index("--profile") < argv.index("config")


def test_add_checksum_is_refused_too_over_refusal_accepted(tmp_path):
    """Round fifteen's literal rule: an ADD --checksum=sha256: line is refused as well (over-refusal accepted)."""
    app, model = _app(tmp_path, ("FROM busybox\nADD --checksum=sha256:" + HEX + " https://example.org/x /x\n").encode())
    assert _refused(app, model, tmp_path) == [ck.DIGEST_TRY]


# -- two services that build one image (round eight's shared build), through the real wall and the second check --------

@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_two_services_that_build_one_image_pass_the_real_wall_and_the_second_check(world, monkeypatch):
    """live8 test 2's shape: web and worker both build ./b as d217two:latest. The real wall builds it once (worker's
    build is reset and it runs web's image); the second check reads only web's text, and refuses nothing."""
    import yaml
    from d217_docker_fake import Docker
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    sleep = "    command: [sleep, \"600\"]\n"
    (t.folder / "compose.yaml").write_text("services:\n  web:\n    build: ./b\n    image: d217two:latest\n" + sleep +
                                           "  worker:\n    build: ./b\n    image: d217two:latest\n" + sleep,
                                           encoding="utf-8")
    (t.folder / "b").mkdir()
    (t.folder / "b" / "Dockerfile").write_text("FROM python:3.12-slim\nRUN echo D217 > /built\n", encoding="utf-8")
    calls: list = []

    def real_wall(manifest, compose_path, project=None, out_dir=None, profiles=()):
        written = yaml.safe_load(Path(compose_path).read_text(encoding="utf-8"))
        model = {"name": project, "services": {n: {**s, "build": {"context": str(Path(compose_path).parent / "b"),
                                                                   "dockerfile": "Dockerfile"}}
                                               for n, s in written["services"].items()}}
        calls.append(project)
        return dw.override(manifest, compose_path, proxy_url=URL, trying=True, project=project, out_dir=out_dir,
                           model=model, runner=merged_ok, profiles=profiles)
    world.ports.docker_override = real_wall
    world.ports.docker_wall = True
    world.ports.docker_runner = Docker()
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert calls and argv and not said, said
    snap = Path(argv[argv.index("-f", argv.index("-f") + 1) + 1]).parent
    assert set(dp.override_texts(snap / "compose.puffpai.yml")) == {"web"}          # worker builds nothing


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_build_with_no_checked_text_is_refused_as_missing_never_as_a_registry(world):
    from d217_docker_fake import Docker
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    (t.folder / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")   # no Dockerfile
    world.ports.docker_wall = True
    world.ports.docker_runner = Docker()
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv == [] and said == ck.DOCKERFILE_MISSING_TRY
