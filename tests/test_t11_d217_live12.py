"""D217 LIVE, round fourteen: (1) a try build whose Dockerfile is empty, only a syntax line, or missing is refused at the
check, so a Dockerfile swapped in later is never built; (2) a try's build naming a local-only image of this test's own
(``d217-r14-x``) by digest is refused before Docker in every form (FROM, COPY --from, RUN --mount from=, a
docker-image:// context, name:tag@digest, the platform manifest's digest, a ``# hello`` / ``# escape=`` Dockerfile), and
a service that runs it as it is by digest is refused by Docker's own forced pull ("pull access denied"); (3) an app's
own dockerfile_inline with ``$$`` and a Dockerfile with characters outside the BMP still build. d217 names only, removed
by exact name; Docker listed before and after."""

from __future__ import annotations

import subprocess

import pytest

from test_t11_d217_live import PYB, dk, made_project, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"
BUILD = "services:\n  web:\n    build: .\n" + SLEEP
LOCAL = "d217-r14-x:latest"
DIGEST_LINE = "This app names an image by an exact fingerprint. BuildBot can't be sure that comes from the registry"


def outcome(seen) -> str:
    return str(seen[0].get("said") or seen[0].get("output") or "")


def test_1_a_missing_or_empty_dockerfile_is_refused_at_the_check(world, tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    forms = {"empty": {"Dockerfile": ""}, "only a syntax line": {"Dockerfile": "# syntax=docker/dockerfile:1\n"},
             "missing": {}}
    for i, (what, extra) in enumerate(forms.items()):
        t, link, said, seen = drive(world, tmp_path / f"m{i}", f"d217-r14m{i}", BUILD, [["compose", "up", "-d", "--build"]],
                                    extra=extra)
        t.close()
        print(f"[d217 live12] (1) {what}: {'refused before docker' if 'exit' not in seen[0] else seen[0]['exit']}: "
              f"{outcome(seen)[-110:]}", flush=True)
        assert "exit" not in seen[0] and "Dockerfile is missing or empty" in outcome(seen)
    # the verifier's swap: empty at the check, a real Dockerfile put in after it: the check refused, so the Core wrote
    # no files to build from
    app = tmp_path / "d217-r14-swap"
    app.mkdir()
    (app / "compose.yaml").write_text(BUILD, encoding="utf-8")
    (app / "Dockerfile").write_text("", encoding="utf-8")
    snap = tmp_path / "d217-r14-swap-snap"
    with pytest.raises(dw.WallRefused):
        dw.override({"id": "d217-r14-swap"}, app / "compose.yaml", proxy_url="http://u:s@127.0.0.1:8421", trying=True,
                    project="puffpai-try-d217-r14-swap-0a0b0c0d", out_dir=snap)
    (app / "Dockerfile").write_text(f"FROM {PYB}\nRUN echo SWAPPED\n", encoding="utf-8")
    print(f"[d217 live12] (1) swapped after a refused check: the Core's files to build from exist: "
          f"{(snap / 'compose.puffpai.yml').exists()}", flush=True)
    assert not (snap / "compose.puffpai.yml").exists()


@pytest.fixture
def local(tmp_path):
    d = tmp_path / "d217-r14-x"
    d.mkdir()
    (d / "f.txt").write_text("D217-R14-LOCAL-ONLY", encoding="utf-8")
    (d / "Dockerfile").write_text("FROM scratch\nCOPY f.txt /f.txt\n", encoding="utf-8")
    assert dk("build", "-q", "-t", LOCAL, str(d)).returncode == 0
    index = dk("image", "inspect", "--format", "{{.Id}}", LOCAL).stdout.strip()
    platform = dk("image", "inspect", "--platform", "linux/amd64", "--format", "{{.Id}}", LOCAL).stdout.strip()
    yield index, platform
    dk("image", "rm", LOCAL)


def test_2_any_digest_in_a_try_build_is_refused_and_a_run_as_is_digest_is_never_read_from_here(world, tmp_path,
                                                                                             untouched, local):
    index, platform = local
    assert index.startswith("sha256:") and platform.startswith("sha256:") and index != platform
    ref = f"d217-r14-x@{index}"
    forms = {
        "FROM": (BUILD, {"Dockerfile": f"FROM {ref}\n"}),
        "COPY --from": (BUILD, {"Dockerfile": f"FROM {PYB}\nCOPY --from={ref} /f.txt /f.txt\n"}),
        "RUN --mount from=": (BUILD, {"Dockerfile": f"FROM {PYB}\nRUN --mount=from={ref},target=/m cat /m/f.txt\n"}),
        "a docker-image:// context": ("services:\n  web:\n    build:\n      context: .\n      additional_contexts:\n"
                                      f"        base: docker-image://{ref}\n" + SLEEP,
                                      {"Dockerfile": f"FROM {PYB}\nCOPY --from=base /f.txt /f.txt\n"}),
        "name:tag@digest": (BUILD, {"Dockerfile": f"FROM d217-r14-x:latest@{index}\n"}),
        "the platform manifest's digest": (BUILD, {"Dockerfile": f"FROM d217-r14-x@{platform}\n"}),
        "# hello then # escape=": (BUILD, {"Dockerfile": f"# hello\n# escape=`\nFROM {PYB}\nRUN true # `\n"
                                                         f"COPY --from={ref} /f.txt /f.txt\n"}),
    }
    for i, (what, (compose, extra)) in enumerate(forms.items()):
        t, link, said, seen = drive(world, tmp_path / f"d{i}", f"d217-r14d{i}", compose,
                                    [["compose", "up", "-d", "--build"]], extra=extra)
        t.close()
        print(f"[d217 live12] (2) {what}: {'refused before docker' if 'exit' not in seen[0] else seen[0]['exit']}: "
              f"{outcome(seen)[-120:]}", flush=True)
        assert "exit" not in seen[0] and DIGEST_LINE in outcome(seen) and "D217-R14-LOCAL-ONLY" not in str(seen)
    # a service that runs it as it is, by digest: the Core's own files (pull_policy: always) make Docker fetch it
    from puffpai_core.zone3 import docker_wall as dw
    app = tmp_path / "d217-r14-asis"
    app.mkdir()
    (app / "compose.yaml").write_text(f"services:\n  web:\n    image: {ref}\n" + SLEEP, encoding="utf-8")
    project = made_project("puffpai-try-d217-r14-asis-0a0b0c0d")
    snap = tmp_path / "d217-r14-asis-snap"
    dw.override({"id": "d217-r14-asis"}, app / "compose.yaml", proxy_url="http://u:s@127.0.0.1:8421", trying=True,
                project=project, out_dir=snap)
    r = subprocess.run(["docker", "compose", *dw.run_args(project, app, snap), "up", "-d", "web"], capture_output=True,
                       text=True, timeout=300)
    out = r.stdout + r.stderr
    running = dk("ps", "-a", "--filter", f"label=com.docker.compose.project={project}", "--filter",
                 "label=com.docker.compose.service=web", "--format", "{{.Names}}").stdout.split()
    print(f"[d217 live12] (2) run as it is by a local digest: up exit {r.returncode}; "
          f"{[ln.strip() for ln in out.splitlines() if 'denied' in ln][:1]}; its container: {running}", flush=True)
    assert r.returncode != 0 and "denied" in out and running == []
    subprocess.run(["docker", "compose", *dw.run_args(project, app, snap), "down"], capture_output=True, timeout=300)


def test_3_dollar_signs_and_characters_outside_the_bmp_still_build(world, tmp_path, untouched):
    shapes = {
        "an app's own dockerfile_inline with $$": (
            "services:\n  web:\n    build:\n      context: .\n      dockerfile_inline: |\n"
            f"        FROM {PYB}\n" "        RUN echo \"VAL=[$$(echo hi)] [$${HOME}]\" > /built\n" + SLEEP, {},
            "VAL=[hi] [/root]"),
        "a Dockerfile with an emoji": (
            BUILD, {"Dockerfile": "# a comment " + chr(0x1F600) + "\n" f"FROM {PYB}\nRUN echo D217-R14-EMOJI > /built\n"},
            "D217-R14-EMOJI"),
    }
    for i, (what, (compose, extra, want)) in enumerate(shapes.items()):
        t, link, said, seen = drive(world, tmp_path / f"e{i}", f"d217-r14e{i}", compose,
                                    [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/built"]],
                                    extra=extra)
        t.close()
        print(f"[d217 live12] (3) {what}: up exit {seen[0].get('exit')}; reads {str(seen[1].get('output')).strip()!r}",
              flush=True)
        assert seen[0].get("exit") == 0 and want in str(seen[1].get("output")), (what, seen)
