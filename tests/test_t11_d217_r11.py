"""D217 round eleven (unit): (A) no build program but Docker's own, in every form BuildKit reads one (a shebang first
line, ``//`` and JSON directives, a byte-order mark, a ``BUILDKIT_*`` build arg, ``--build-arg``); (B1) a registry
sign-in host is held per try; (B2) the registries a try builds from are read from the model the wall checked, with
ARG defaults and build args put in, its escape directive honoured, a heredoc's body never granted, and anything that
can't be read refused; (C) no file Docker reads (``.env``, a compose file on the way, an env_file) is a link, and a
download never checks out a symbolic link."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from puffpai_core.zone3 import compose_keys as ck
from puffpai_core.zone3 import docker_wall
from puffpai_core.zone3 import toolsmith_zone as tz
from puffpai_core.zone3.bridge import build_target
from puffpai_core.zone3.compose_volumes import _inside
from puffpai_core.zone3.toolsmith import docker_parts as dp
from puffpai_core.zone3.toolsmith_host import allowlist

BID = "20261114-130000-0a0b0c"
DOCKER_HUB = ["auth.docker.io", "production.cloudflare.docker.com", "registry-1.docker.io"]
FRONT = "d217-r11-front:latest"
UNK = "registry.d217-unknown.example"


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def built(folder: Path, dockerfile: bytes | None = None, *, args=None, inline: str | None = None) -> dict:
    b: dict = {"context": str(folder)}
    if args is not None:
        b["args"] = args
    if inline is not None:
        b["dockerfile_inline"] = inline
    if dockerfile is not None:
        (folder / "Dockerfile").write_bytes(dockerfile)
    return {"services": {"web": {"build": b}}}


# -- A. the build program --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    b"\xef\xbb\xbf# syntax=" + FRONT.encode() + b"\nFROM scratch\n",
    b"\xef\xbb\xbf# syntax=docker/dockerfile:1\nFROM scratch\n",            # a mark at all is refused
    b"//syntax=" + FRONT.encode() + b"\nFROM scratch\n",
    b"// syntax = " + FRONT.encode() + b"\nFROM scratch\n",
    b"#!/usr/bin/env buildctl\n# syntax=" + FRONT.encode() + b"\nFROM scratch\n",
    b"#!/x\n//syntax=" + FRONT.encode() + b"\nFROM scratch\n",
    b'{"syntax": "' + FRONT.encode() + b'"}\n',
    b'#!/x\n{"Syntax": "' + FRONT.encode() + b'", "x": 1}',
    b"# escape=`\n\n# SYNTAX=" + FRONT.encode() + b"\nFROM scratch\n",
    b"# syntax=docker/dockerfile:1 " + FRONT.encode() + b"\nFROM scratch\n",   # a value with a space in it
])
def test_every_form_buildkit_reads_a_frontend_in_is_refused(tmp_path, text):
    assert ck.build_refusals(built(tmp_path, text), tmp_path, inside=_inside, trying=True)   # round twelve


@pytest.mark.parametrize("inline", ["\ufeff# syntax=" + FRONT + "\nFROM scratch\n", "//syntax=" + FRONT + "\nFROM scratch\n",
                                    "#!/x\n# syntax=" + FRONT + "\nFROM scratch\n"])
def test_the_same_forms_in_dockerfile_inline_are_refused(tmp_path, inline):
    assert ck.build_refusals(built(tmp_path, inline=inline), tmp_path, inside=_inside, trying=True)


@pytest.mark.parametrize("text", [b"FROM python:3.12-slim\n", b"# syntax=docker/dockerfile:1.7\nFROM scratch\n",
                                  b"#!/x\n# syntax=docker/dockerfile:1\n# check=skip=all\nFROM scratch\n",
                                  b"# escape=`\n// a comment\nFROM scratch\n", b"# a comment syntax is fine\nFROM scratch\n"])
def test_ordinary_dockerfiles_still_pass(tmp_path, text):
    assert ck.frontends(built(tmp_path, text), tmp_path, inside=_inside) == []


@pytest.mark.parametrize("args", [{"BUILDKIT_SYNTAX": FRONT}, [f"BUILDKIT_SYNTAX={FRONT}"], ["BUILDKIT_SYNTAX"],
                                  {"buildkit_inline_cache": "1"}, {"BUILDKIT_CONTEXT_KEEP_GIT_DIR": "1"}])
def test_a_buildkit_build_arg_is_refused_in_both_forms(tmp_path, args):
    model = built(tmp_path, b"FROM scratch\n", args=args)
    assert ck.frontends(model, tmp_path, inside=_inside)
    problems, _floor = docker_wall.check(model, tmp_path, trying=True)
    assert any("build program" in p for p in problems)


def test_ordinary_build_args_still_pass(tmp_path):
    model = built(tmp_path, b"ARG VERSION=1\nFROM scratch\n", args={"VERSION": "2", "NODE_ENV": "production"})
    assert ck.frontends(model, tmp_path, inside=_inside) == []


def test_the_zone_check_refuses_a_buildkit_arg_and_a_marked_dockerfile(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    text = f"services:\n  web:\n    build:\n      context: .\n      args:\n        BUILDKIT_SYNTAX: {FRONT}\n"
    assert "own build program" in tz.compose_refusal(text, str(tmp_path), tz.zone_for(str(tmp_path)))
    (tmp_path / "Dockerfile").write_bytes(b"\xef\xbb\xbf# syntax=" + FRONT.encode() + b"\nFROM scratch\n")
    text = "services:\n  web:\n    build: .\n"
    assert "byte-order mark" in tz.compose_refusal(text, str(tmp_path), tz.zone_for(str(tmp_path)))


@pytest.mark.parametrize("rest", [["build", "--pull", "--build-arg", f"BUILDKIT_SYNTAX={FRONT}"],
                                  ["build", f"--build-arg=BUILDKIT_SYNTAX={FRONT}"], ["build", "--build-arg", "V=1"]])
def test_build_arg_on_the_command_line_is_refused_in_both_passes(rest):
    with pytest.raises(allowlist.Refusal):
        allowlist.compose_rest(rest, {"web"})
    line = allowlist.join(["docker", "compose", *rest])
    assert tz.compose_command_refusal(json.dumps({"line": line, "services": ["web"]}))


# -- B1. a sign-in host is held per try -------------------------------------------------------------------------------

def _plan_yes(z, bid):
    covers = {"build": bid, "plan_sha": "a" * 64, "install_hosts": DOCKER_HUB,
              "registry_hosts": [h for h in dp.SIGN_IN_HOSTS if h != "auth.docker.io"]}
    card = z.consents.ask("package", build_target(bid), covers, bound={"plan_sha": "a" * 64})
    return z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])


def _allowed(z, host):
    return z.bridge.allowed(f"pkg:{build_target(BID)}", host, phase="install").verdict == "allow"


def test_a_sign_in_host_stays_open_while_any_try_that_named_it_runs(state):
    from z3helpers import zone
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, BID)
    z.bridge.open_build(BID, plan_consent=rec["consent_id"], installs=True)
    assert z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="try-a") == ["ghcr.io"]
    assert z.bridge.open_registries(BID, ["ghcr.io", "quay.io"], rec, holder="try-b") == ["ghcr.io", "quay.io"]
    assert z.bridge.close_registries(BID, ["ghcr.io"], rec, holder="try-a") == 0     # try-b still holds it
    assert _allowed(z, "ghcr.io") and _allowed(z, "quay.io")
    assert z.bridge.close_registries(BID, ["ghcr.io"], rec, holder="try-c") == 0     # never held it: no say
    assert _allowed(z, "ghcr.io")
    assert z.bridge.close_registries(BID, ["ghcr.io", "quay.io"], rec, holder="try-b") == 2
    assert not _allowed(z, "ghcr.io") and not _allowed(z, "quay.io") and _allowed(z, "auth.docker.io")
    z.bridge.open_registries(BID, ["gcr.io"], rec, holder="try-d")
    z.bridge.end_build(BID)
    assert not _allowed(z, "gcr.io") and z.bridge._registry_holds == {}


def test_a_try_given_nothing_holds_nothing(state, monkeypatch):
    """Held before the grant is made (another try's end can't drop it in between); released when nothing is given."""
    from z3helpers import zone
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, BID)
    z.bridge.open_build(BID, plan_consent=rec["consent_id"], installs=True)
    z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="try-a")
    real = z.bridge.policy.fresh
    monkeypatch.setattr(z.bridge.policy, "fresh", lambda: (_ for _ in ()).throw(ValueError("x")))
    assert z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="try-b") == []
    monkeypatch.setattr(z.bridge.policy, "fresh", real)
    assert z.bridge._registry_holds == {(BID, "ghcr.io"): {"try-a"}}
    z.bridge.close_registries(BID, ["ghcr.io"], rec, holder="try-a")
    assert not _allowed(z, "ghcr.io") and z.bridge._registry_holds == {}
    z.bridge.end_build(BID)


def test_a_try_that_names_nothing_never_keeps_a_host_open(state):
    """Try a names ghcr.io, try b names nothing: a's end closes it, whatever b does."""
    from z3helpers import zone
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, BID)
    z.bridge.open_build(BID, plan_consent=rec["consent_id"], installs=True)
    z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="try-a")
    assert z.bridge.open_registries(BID, [], rec, holder="try-b") == []
    z.bridge.close_registries(BID, ["ghcr.io"], rec, holder="try-a")
    assert not _allowed(z, "ghcr.io")
    z.bridge.end_build(BID)


# -- B2. what a try builds from ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, args, want", [
    ("ARG REG=registry.d217-unknown.example\nFROM ${REG}/x:1\n", None, {"named": [UNK], "unknown": [UNK]}),
    ("ARG REG\nFROM ${REG}/containerd/busybox:1.36\n", {"REG": "ghcr.io"}, {"named": ["ghcr.io"], "unknown": []}),
    ("ARG REG=docker.io\nFROM ${REG}/library/python:3.12\n", {"REG": "quay.io"}, {"named": ["quay.io"], "unknown": []}),
    ("ARG REG\nFROM ${REG}/x:1\n", None, {"named": [], "unknown": ["${REG}/x:1"]}),             # no value: refused
    ("FROM ${UNDECLARED}/x:1\n", {"UNDECLARED": "ghcr.io"}, {"named": [], "unknown": ["${UNDECLARED}/x:1"]}),
    ("ARG PY=3.12\nFROM --platform=$BUILDPLATFORM python:${PY}-slim AS b\nFROM b\n", None,
     {"named": ["docker.io"], "unknown": []}),
    ("FROM python:3.12\nARG REG=ghcr.io\nFROM ${REG}/x:1\n", None, {"named": ["docker.io"], "unknown": ["${REG}/x:1"]}),
    ("\ufeffFROM registry.d217-unknown.example/x:1\n", None, {"named": [UNK], "unknown": [UNK]}),
    ("FROM \\\n  ghcr.io/x/y:1\n", None, {"named": ["ghcr.io"], "unknown": []}),
    ("FROM alpine\nRUN <<EOT\nFROM ghcr.io/not/used\nEOT\n", None, {"named": ["docker.io"], "unknown": []}),
    ("FROM alpine\nRUN <<EOT\nFROM registry.d217-unknown.example/x\nEOT\n", None,
     {"named": ["docker.io"], "unknown": ["registry.d217-unknown.example"]}),
    ("FROM python:3.12\nCOPY <<EOF /app/main.py\nfrom flask import Flask\nEOF\nRUN <<-SQL psql\nSELECT 1\nFROM users\nSQL\n",
     None, {"named": ["docker.io"], "unknown": []}),
    ("FROM python:3.12\nRUN --mount=type=bind,from=${IMG},target=/x true\n", None,
     {"named": ["docker.io"], "unknown": ["${IMG}"]}),
    ("FROM python:3.12\nCOPY --from=gcr.io/distroless/static:latest / /\n", None,
     {"named": ["docker.io", "gcr.io"], "unknown": []}),
    ("FROM ghcr.io./x/y:1\n", None, {"named": [], "unknown": ["ghcr.io./x/y:1"]}),
    ("FROM a b c\n", None, {"named": [], "unknown": ["FROM a b c"]}),
])
def test_a_build_reads_its_registries_with_args_put_in(tmp_path, text, args, want):
    model = built(tmp_path, text.encode("utf-8"), args=args)
    assert {k: v for k, v in dp.model_registries(model, tmp_path).items() if k not in ("digests", "digest", "missing")} == want


def test_a_named_build_context_is_not_an_image(tmp_path):
    model = built(tmp_path, b"FROM base\nCOPY --from=tools / /\n")
    model["services"]["web"]["build"]["additional_contexts"] = {"base": "docker-image://ghcr.io/x/y:1", "tools": "./t"}
    got = dp.model_registries(model, tmp_path)
    assert (got["named"], got["unknown"]) == (["ghcr.io"], [])


def test_an_included_service_in_the_resolved_model_is_read(tmp_path):
    """Docker's resolved model has an included file's service with its own context (a sub folder)."""
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "Dockerfile").write_text("FROM registry.d217-unknown.example/x:1\n", encoding="utf-8")
    model = {"services": {"web": {"image": "quay.io/prometheus/busybox:latest"},
                          "inc": {"build": {"context": str(sub), "dockerfile": "Dockerfile"}}}}
    got = dp.try_registries(tmp_path, "compose.yaml", model=model)
    assert got == {"hosts": ["quay.io"], "unknown": ["registry.d217-unknown.example"], "digest": []}


def test_with_no_model_an_include_or_extends_is_refused(tmp_path):
    (tmp_path / "compose.yaml").write_text("include:\n  - sub/compose.yaml\n", encoding="utf-8")
    assert dp.try_registries(tmp_path, "compose.yaml")["unknown"]
    (tmp_path / "compose.yaml").write_text("services:\n  web:\n    extends:\n      file: b.yaml\n      service: w\n",
                                           encoding="utf-8")
    assert dp.try_registries(tmp_path, "compose.yaml")["unknown"]


@pytest.fixture
def world(tmp_path, state):
    from toolsmith_fakes import FIXTURES, World
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


def _try_with(world, compose, dockerfile):
    from d217_docker_fake import Docker
    from test_toolsmith_loop import make_try
    t, _ = make_try(world)
    t.call("download", {})
    (t.folder / "compose.yaml").write_text(compose, encoding="utf-8")
    (t.folder / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    world.ports.docker_wall = True
    world.ports.docker_runner = Docker()
    rec = world.host.trials.get(t.link.build_id, t.try_id)
    rec.broker.core_run = lambda argv, cwd, line, **kw: {"ok": True, "exit": 0, "output": ""}   # never real Docker
    return t, rec


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_reads_what_the_wall_checked_and_holds_its_hosts_as_itself(world, monkeypatch):
    from puffpai_core.zone3.toolsmith_host import known_bad
    calls: list = []

    class B:
        def open_registries(self, bid, hosts, rec, *, holder):
            calls.append(("open", list(hosts), holder))
            return list(hosts)

        def close_registries(self, bid, hosts, rec, *, holder):
            calls.append(("close", list(hosts), holder))
            return len(hosts)
    monkeypatch.setattr(known_bad, "_plan_record", lambda host, bid: {"consent_id": "c1"})
    monkeypatch.setattr(world.ports, "zone3", lambda: type("Z", (), {"bridge": B()})(), raising=False)
    t, rec = _try_with(world, "services:\n  web:\n    build:\n      context: .\n      args:\n        REG: ghcr.io\n",
                       "ARG REG\nFROM ${REG}/containerd/busybox:1.36\n")
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv and not said, said
    assert calls == [("open", ["ghcr.io"], rec.id)]
    world.host.trials.stop_started(rec)
    assert calls[-1] == ("close", ["ghcr.io"], rec.id)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_whose_checked_model_cant_be_read_is_not_run(world, monkeypatch):
    t, rec = _try_with(world, "services:\n  web:\n    build: .\n", "FROM python:3.12\n")
    monkeypatch.setattr(dp, "model_registries", lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv == [] and said == dp.REGISTRIES_UNREAD


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_whose_arg_names_an_unknown_registry_is_refused_before_docker(world):
    t, rec = _try_with(world, "services:\n  web:\n    build: .\n",
                       "ARG REG=registry.d217-unknown.example\nFROM ${REG}/x:1\n")
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv == [] and said.startswith("This app builds from an image on registry.d217-unknown.example")


# -- C. no file Docker reads is a link --------------------------------------------------------------------------------

def _outside(tmp_path) -> Path:
    out = tmp_path / "d217-outside"
    out.mkdir()
    (out / "secret.env").write_text("TOKEN=d217-outside-value\n", encoding="utf-8")
    return out / "secret.env"


def _app(tmp_path, compose="services:\n  web:\n    image: alpine\n    environment:\n      - X=${TOKEN}\n") -> Path:
    app = tmp_path / "d217-app"
    app.mkdir()
    (app / "compose.yaml").write_text(compose, encoding="utf-8")
    return app


def test_a_hard_linked_env_is_refused_before_docker_reads_it(tmp_path):
    app = _app(tmp_path)
    os.link(_outside(tmp_path), app / ".env")
    assert os.stat(app / ".env").st_nlink == 2 and ck.linked(app / ".env")
    calls: list = []

    def runner(argv, **kw):
        calls.append(argv)
        raise AssertionError("docker ran")
    with pytest.raises(docker_wall.WallRefused) as e:
        docker_wall.override({"id": "d217-app"}, app / "compose.yaml", proxy_url="http://u:s@127.0.0.1:1",
                             trying=True, project="puffpai-try-d217-app-0a0b0c0d", out_dir=tmp_path / "snap",
                             runner=runner)
    assert calls == [] and ".env (a link to another file)" in e.value.problems[0]
    assert ck.read_dotenv(app) == {}
    said = tz.compose_refusal((app / "compose.yaml").read_text(encoding="utf-8"), str(app), tz.zone_for(str(app)))
    assert "a link to another file" in said


def test_a_hard_linked_env_file_or_compose_file_on_the_way_is_refused(tmp_path):
    app = _app(tmp_path, "include:\n  - sub/compose.yaml\nservices:\n  web:\n    image: alpine\n    env_file: [a.env]\n")
    os.link(_outside(tmp_path), app / "a.env")
    got = ck.chain_outside(app, inside=_inside, start=app / "compose.yaml")
    assert any("env_file a.env (a link" in g for g in got)
    (app / "sub").mkdir()
    other = tmp_path / "d217-outside" / "compose.yaml"
    other.write_text("services:\n  inc:\n    image: alpine\n", encoding="utf-8")
    os.link(other, app / "sub" / "compose.yaml")
    got = ck.chain_outside(app, inside=_inside, start=app / "compose.yaml")
    assert any(g.startswith("include sub/compose.yaml (a link") for g in got)


def test_plain_files_still_pass(tmp_path):
    app = _app(tmp_path, "services:\n  web:\n    image: alpine\n    env_file: [a.env]\n")
    (app / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    (app / "a.env").write_text("A=1\n", encoding="utf-8")
    assert not ck.linked(app / ".env") and ck.chain_outside(app, inside=_inside, start=app / "compose.yaml") == []
    assert ck.read_dotenv(app) == {"TOKEN": "x"}


def test_a_download_never_checks_out_a_symbolic_link(tmp_path, monkeypatch):
    from puffpai_core.zone3.toolsmith_host import broker
    seen: list = []

    def spawn(argv, cwd, env, log):
        seen.append(argv)
        return None
    monkeypatch.setattr(broker, "spawn", spawn, raising=False)
    broker.fetch_repo("https://github.com/example/app", tmp_path / "d217-dl")
    argv = seen[0]
    i = argv.index("clone")
    assert "core.symlinks=false" in argv[:i]                     # for the clone's own checkout
    assert argv[i + 1:i + 3] == ["--config", "core.symlinks=false"]    # and kept in the copy's settings
