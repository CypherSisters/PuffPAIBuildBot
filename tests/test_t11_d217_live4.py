"""D217 LIVE, round five: a try's build reads only the app's own folder; an ordinary build still works; BuildKit itself
keeps ``COPY ../x`` inside the context; a one-off never outlives its command. d217 names only; Docker listed before
and after, and the images these builds made are removed."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from test_t11_d217_live import PY, PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)


@pytest.fixture(autouse=True)
def no_built_images():
    """D217 (round thirteen): only the image test 3's own build could make, by its exact name (a try's own images
    are removed by the Core at its end). Never a name pattern: another session's d217 images are not this test's."""
    yield
    if dk("image", "inspect", "d217-dotdot-web:latest").returncode == 0:
        dk("image", "rm", "d217-dotdot-web:latest")


def compose_build(build: str, port: int) -> str:
    return ("services:\n  web:\n    build:\n" + build + "    command: [python, -m, http.server, " + q + "8000" + q +
            ", --directory, /srv]\n    ports:\n      - " + q + f"{port}:8000" + q + "\n")


def dockerfile(copy: str) -> str:
    return f"FROM {PYB}\n{copy}\n"


def test_1_a_build_never_reads_a_folder_outside_the_app(world, tmp_path, untouched):
    outside = tmp_path / "d217-outside"
    outside.mkdir()
    (outside / "m.txt").write_text("D217-OUTSIDE-FILE", encoding="utf-8")
    cases = {
        "the verifier's": ("      context: .\n      additional_contexts:\n        sec: " + outside.as_posix() + "\n",
                           "COPY --from=sec m.txt /srv/m.txt"),
        "a list": ("      context: .\n      additional_contexts:\n        - sec=" + outside.as_posix() + "\n",
                   "COPY --from=sec m.txt /srv/m.txt"),
        "a parent": ("      context: ..\n", "COPY d217-outside/m.txt /srv/m.txt"),
        "absolute": ("      context: " + outside.as_posix() + "\n", "COPY m.txt /srv/m.txt"),
    }
    for i, (what, (build, copy)) in enumerate(cases.items()):
        t, link, said, seen = drive(world, tmp_path / f"c{i}", f"d217-ctx{i}", compose_build(build, 18960 + i),
                                    [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/srv/m.txt"]],
                                    extra={"Dockerfile": dockerfile(copy)})
        print(f"[d217 live4] (1) {what}: {[s[:200] for s in said]}", flush=True)
        assert seen[0].get("ok") is False and "exit" not in seen[0]
        assert "builds from a folder that is not its own" in str(seen[0].get("said"))
        assert not any("D217-OUTSIDE-FILE" in str(g) for g in seen) and not any("D217-OUTSIDE-FILE" in s for s in said)
        t.close()


def test_2_an_ordinary_build_inside_the_folder_still_works(world, tmp_path, untouched):
    layouts = {
        "context . and its Dockerfile": ("      context: .\n", {"Dockerfile": dockerfile("COPY site/ /srv/")}),
        "a subfolder context": ("      context: ./web\n", {"web/Dockerfile": dockerfile("COPY page/ /srv/"),
                                                          "web/page/index.html": "D217-INSIDE-PAGE"}),
        "a Dockerfile in a subfolder": ("      context: .\n      dockerfile: docker/Dockerfile\n",
                                        {"docker/Dockerfile": dockerfile("COPY site/ /srv/")}),
    }
    for i, (what, (build, extra)) in enumerate(layouts.items()):
        t, link, said, seen = drive(world, tmp_path / f"o{i}", f"d217-bld{i}", compose_build(build, 18970 + i),
                                    [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "ls", "/srv"]],
                                    extra=extra)
        print(f"[d217 live4] (2) {what}: up exit {seen[0].get('exit')}; /srv has {str(seen[1].get('output'))[-80:]!r}",
              flush=True)
        assert seen[0].get("exit") == 0 and seen[1].get("exit") == 0 and "index.html" in str(seen[1].get("output"))
        t.close()


def test_3_buildkit_keeps_copy_dotdot_inside_its_context(tmp_path, untouched):
    root = tmp_path / "d217-dotdot"
    (root / "ctx").mkdir(parents=True)
    (root / "secret.txt").write_text("D217-PARENT-FILE", encoding="utf-8")
    (root / "ctx" / "Dockerfile").write_text(f"FROM {PYB}\nCOPY ../secret.txt /s.txt\nRUN cat /s.txt\n", encoding="utf-8")
    (root / "ctx" / "compose.yaml").write_text("services:\n  web:\n    build: .\n", encoding="utf-8")
    r = subprocess.run(["docker", "compose", "-p", "d217-dotdot", "-f", "compose.yaml", "build", "--progress", "plain"],
                       cwd=str(root / "ctx"), capture_output=True, text=True, timeout=600)
    text = r.stdout + r.stderr
    print(f"[d217 live4] (3) COPY ../ build exit {r.returncode}: {[ln for ln in text.splitlines() if 'secret' in ln][-2:]}",
          flush=True)
    assert r.returncode != 0 and "D217-PARENT-FILE" not in text


def test_4_a_one_off_stopped_by_the_cores_limit_is_removed(world, tmp_path, untouched):
    import time
    seen_after: dict = {}

    def look(n, link):
        if n == 1:                                            # a short quiet limit for this try's commands
            link.rec.broker.timing = {**link.rec.broker.timing, "command_wait_s": 6, "long_command_s": 30}
        if n == 2:
            seen_after["left"] = dk("ps", "-a", "-q", "--filter",
                                    f"label=com.docker.compose.project={link.rec.compose['project']}",
                                    "--filter", "label=com.docker.compose.oneoff=True").stdout.split()
    web = ("services:\n  web:\n    image: " + PY + "\n    command: [sleep, " + q + "600" + q + "]\n")
    started = time.monotonic()
    t, link, said, seen = drive(world, tmp_path, "d217-oneoff", web,
                                [["compose", "up", "-d"], ["compose", "run", "--rm", "-T", "web", "sleep", "100000"]],
                                after=look)
    print(f"[d217 live4] (4) the run returned after {time.monotonic() - started:.0f} s: {str(seen[1].get('said'))[:120]}; "
          f"one-offs left: {seen_after.get('left')}", flush=True)
    assert seen[1].get("ok") is False and seen_after.get("left") == []
    t.close()


def test_5_the_wall_alone_refuses_it_on_dockers_resolved_file(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall
    outside = tmp_path / "d217-outside2"
    outside.mkdir()
    app = tmp_path / "d217-wallonly"
    app.mkdir()
    (app / "compose.yaml").write_text("services:\n  web:\n    build:\n      context: .\n      additional_contexts:\n"
                                      "        sec: " + outside.as_posix() + "\n", encoding="utf-8")
    with pytest.raises(docker_wall.WallRefused) as e:
        docker_wall.override({"id": "d217wall"}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                             project="puffpai-try-d217wall-0a1b2c3d", out_dir=tmp_path / "snap")
    print(f"[d217 live4] (5) the wall: {e.value.problems}", flush=True)
    assert e.value.problems[0].startswith("This app's Docker file builds from a folder that is not its own")
