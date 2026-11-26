"""D217 LIVE, round eleven: (A) with a local-only build program image of this test's own (``d217-r11-front``), each
form BuildKit reads one in (a ``BUILDKIT_SYNTAX`` build arg in the file and on the command line, a byte-order mark
before ``# syntax=``, ``//syntax=``, a shebang then ``# syntax=``, and ``dockerfile_inline``) is refused before Docker
runs; (B2) the registries a try builds from are read from Docker's own resolved model (an included file, an extended
file, ``.env`` and build args), and an unknown one reached through an ARG is refused before Docker; (C) a ``.env`` hard
linked to a file outside the app's folder is refused before Docker reads it (a plain one still works), and a download
with a symbolic link checks it out as a plain file. d217 names only; Docker listed before and after (images by id)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from test_t11_d217_live import PY, PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"
FRONT = "d217-r11-front:latest"
MARK = "D217-R11-OUTSIDE-VALUE"


def images() -> dict[str, str]:
    out = dk("image", "ls", "-a", "--no-trunc", "--format", "{{.Repository}}:{{.Tag}} {{.ID}}").stdout.split("\n")
    return dict(ln.split(" ", 1) for ln in out if " " in ln)


@pytest.fixture
def front(tmp_path):
    """A build program image only this computer has (no registry has it)."""
    d = tmp_path / "d217-front"
    d.mkdir()
    (d / "x").write_text("d217", encoding="utf-8")
    (d / "Dockerfile").write_text("FROM scratch\nCOPY x /x\n", encoding="utf-8")
    assert subprocess.run(["docker", "build", "-q", "-t", FRONT, str(d)], capture_output=True, timeout=300).returncode == 0
    yield dk("image", "inspect", "--format", "{{.Id}}", FRONT).stdout.strip()
    dk("image", "rm", "-f", FRONT)


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_every_form_of_a_local_build_program_is_refused_before_docker(world, tmp_path, untouched, front):
    up = [["compose", "up", "-d", "--build"]]
    forms = {
        "build.args BUILDKIT_SYNTAX": ("services:\n  web:\n    build:\n      context: ./b\n      args:\n"
                                       f"        BUILDKIT_SYNTAX: {FRONT}\n" + SLEEP, {"b/Dockerfile": f"FROM {PYB}\n"}, up),
        "--build-arg BUILDKIT_SYNTAX": ("services:\n  web:\n    build: ./b\n" + SLEEP, {"b/Dockerfile": f"FROM {PYB}\n"},
                                        [["compose", "build", "--pull", "--build-arg", f"BUILDKIT_SYNTAX={FRONT.split(':')[0]}"]]),
        "a byte-order mark": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                              {"b/Dockerfile": f"\ufeff# syntax={FRONT}\nFROM {PYB}\n"}, up),
        "//syntax=": ("services:\n  web:\n    build: ./b\n" + SLEEP, {"b/Dockerfile": f"//syntax={FRONT}\nFROM {PYB}\n"}, up),
        "a shebang then # syntax=": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                                     {"b/Dockerfile": f"#!/usr/bin/env x\n# syntax={FRONT}\nFROM {PYB}\n"}, up),
        "dockerfile_inline //syntax=": ("services:\n  web:\n    build:\n      context: ./b\n      dockerfile_inline: |\n"
                                        f"        //syntax={FRONT}\n        FROM {PYB}\n" + SLEEP, {"b/x": "x"}, up),
        # round twelve: the verifier's walk-pasts (a hidden line break, 21,000 bytes of padding)
        "a VT before the syntax line": ("services:\n  web:\n    build: ./b\n" + SLEEP, {"b/Dockerfile": (
            "# check=skip=all" + chr(11) + f"x\n# syntax={FRONT}\nFROM {PYB}\n")}, up),
        "21,000 bytes of padding": ("services:\n  web:\n    build: ./b\n" + SLEEP, {"b/Dockerfile": (
            "# check=skip=all" + "A" * 21000 + f"\n# syntax={FRONT}\nFROM {PYB}\n")}, up),
    }
    before = images()
    for i, (what, (compose, extra, runs)) in enumerate(forms.items()):
        t, link, said, seen = drive(world, tmp_path / f"f{i}", f"d217-r11f{i}", compose, runs, extra=extra)
        t.close()
        line = str(seen[0].get("said") or seen[0].get("output") or "")
        print(f"[d217 live10] (1) {what}: {'refused before docker' if 'exit' not in seen[0] else 'exit ' + str(seen[0]['exit'])}"
              f": ...{line[-170:]}", flush=True)
        assert "exit" not in seen[0], what
        assert "own build program" in line or "can't be checked" in line or "is not run in a try" in line, line
    after = images()
    same = dk("image", "inspect", "--format", "{{.Id}}", FRONT).stdout.strip()      # the same reading as the fixture's
    assert same == front and set(after) - set(before) == set(), (same, front, sorted(set(after) - set(before)))


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_registries_come_from_dockers_resolved_model(world, tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall
    from puffpai_core.zone3.toolsmith import docker_parts as dp
    app = tmp_path / "d217-r11-regs"
    (app / "sub").mkdir(parents=True)
    (app / "base").mkdir()
    (app / "compose.yaml").write_text(
        "include:\n  - sub/compose.yaml\nservices:\n  web:\n    image: quay.io/prometheus/busybox:latest\n" + SLEEP +
        "  ext:\n    extends:\n      file: base/base.yaml\n      service: b\n", encoding="utf-8")
    (app / ".env").write_text("REGISTRY=ghcr.io\n", encoding="utf-8")
    (app / "sub" / "compose.yaml").write_text("services:\n  inc:\n    build:\n      context: .\n      args:\n"
                                              "        REG: ${REGISTRY:-docker.io}\n" + SLEEP, encoding="utf-8")
    (app / "sub" / "Dockerfile").write_text("ARG REG\nFROM ${REG}/containerd/busybox:1.36\n", encoding="utf-8")
    (app / "base" / "base.yaml").write_text("services:\n  b:\n    build: .\n" + SLEEP, encoding="utf-8")
    (app / "base" / "Dockerfile").write_text("FROM " + chr(92) + "\n  gcr.io/distroless/static:latest\n",
                                             encoding="utf-8")   # round fifteen: a backslash, never an escape= line
    snap = tmp_path / "d217-r11-snap"
    docker_wall.override({"id": "d217-r11-regs"}, app / "compose.yaml", proxy_url="http://u:s@127.0.0.1:1", trying=True,
                         project="puffpai-try-d217-r11-regs-0a0b0c0d", out_dir=snap)
    model = json.loads((snap / "resolved.json").read_text(encoding="utf-8"))
    got = dp.try_registries(app, "compose.yaml", model=model)
    written = dp.parts(app, "compose.yaml")["named"]
    print(f"[d217 live10] (2) services Docker resolved {sorted(model['services'])}; granted {got}; the file as "
          f"written names only {written}", flush=True)
    assert sorted(model["services"]) == ["ext", "inc", "web"]
    assert got == {"hosts": ["gcr.io", "ghcr.io", "quay.io"], "unknown": [], "digest": []}
    # an unknown registry reached through an ARG in an included file: refused before Docker builds
    (app / "sub" / "Dockerfile").write_text("ARG REG=registry.d217-unknown.example\nFROM ${REG}/x:1\n", encoding="utf-8")
    (app / "sub" / "compose.yaml").write_text("services:\n  inc:\n    build: .\n" + SLEEP, encoding="utf-8")
    extra = {p.relative_to(app).as_posix(): p.read_text(encoding="utf-8") for p in app.rglob("*")
             if p.is_file() and p != app / "compose.yaml"}
    t, link, said, seen = drive(world, tmp_path / "u", "d217-r11-unk", (app / "compose.yaml").read_text(encoding="utf-8"),
                                [["compose", "up", "-d", "--build"]], extra=extra)
    t.close()
    print(f"[d217 live10] (2) unknown through an ARG: {seen[0].get('said') or seen[0].get('exit')}", flush=True)
    assert "exit" not in seen[0] and str(seen[0].get("said")).startswith(
        "This app builds from an image on registry.d217-unknown.example")


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_3_a_hard_linked_env_is_refused_and_a_plain_one_works(world, tmp_path, untouched):
    outside = tmp_path / "d217-outside"
    outside.mkdir()
    (outside / "secret.env").write_text(f"TOKEN={MARK}\n", encoding="utf-8")
    compose = "services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    environment:\n      - X=${TOKEN}\n"
    runs = [["compose", "up", "-d"], ["compose", "exec", "-T", "web", "printenv", "X"]]
    from puffpai_core.zone3.toolsmith import tries
    from test_t11_d217_live3 import DOWNLOAD, GIVE_UP, _repo, _try, model, run_step
    repo = _repo(tmp_path / "h", "d217-r11-hard", compose)
    M = model([DOWNLOAD] + [run_step(i, a) for i, a in enumerate(runs)] + [GIVE_UP])
    t, hooks, lk = _try(world, "d217-r11-hard", repo, recipe=False)
    real_check = lk.try_check

    def check(try_id):                          # the try's own folder, as checked, then its .env hard linked
        got = real_check(try_id)
        if lk.rec.folder is not None and not (lk.rec.folder / ".env").exists():
            os.link(outside / "secret.env", lk.rec.folder / ".env")
            assert os.stat(lk.rec.folder / ".env").st_nlink == 2
        return got
    lk.try_check = check
    seen: list = []
    real = lk.try_run
    lk.try_run = lambda tid, req: seen.append(real(tid, req)) or seen[-1]
    tries._drive(t, M(), 3)
    t.close()
    whole = " ".join(json.dumps(g, default=str) for g in seen)
    print(f"[d217 live10] (3) hard-linked .env: {seen[0].get('said') or seen[0].get('exit')}; outside value seen: "
          f"{MARK in whole}", flush=True)
    assert "exit" not in seen[0] and "a link to another file" in str(seen[0].get("said")) and MARK not in whole
    t, link, said, seen = drive(world, tmp_path / "p", "d217-r11-plain", compose, runs,
                                extra={".env": "TOKEN=d217-plain-value\n"})
    t.close()
    print(f"[d217 live10] (3) plain .env: up exit {seen[0].get('exit')}; X={str(seen[1].get('output')).strip()!r}",
          flush=True)
    assert seen[0].get("exit") == 0 and "d217-plain-value" in str(seen[1].get("output"))


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_4_a_download_checks_out_a_symbolic_link_as_a_plain_file(tmp_path):
    git = shutil.which("git")
    src = tmp_path / "d217-src"
    src.mkdir()

    def g(*a, cwd=src):
        return subprocess.run([git, "-c", "core.autocrlf=false", *a], cwd=str(cwd), capture_output=True, text=True,
                              timeout=60, check=True).stdout.strip()
    g("init", "-q")
    (src / "target.txt").write_text("../../outside/secret.env", encoding="utf-8")
    blob = g("hash-object", "-w", "target.txt")
    g("update-index", "--add", "--cacheinfo", f"120000,{blob},.env")
    g("-c", "user.name=d217", "-c", "user.email=d217@example.invalid", "commit", "-q", "-m", "a link")
    assert "120000" in g("ls-files", "-s", ".env")
    dest = tmp_path / "d217-dest"
    # the same options broker.fetch_repo gives git (a local source here, never the network)
    subprocess.run([git, "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-c", "core.symlinks=false",
                    "-c", "protocol.file.allow=always", "clone", "--config", "core.symlinks=false", "--depth", "1",
                    "--single-branch", "--no-tags", "--", src.as_uri(), str(dest)], capture_output=True, timeout=120,
                   check=True)
    env = dest / ".env"
    print(f"[d217 live10] (4) .env after the clone: link {os.path.islink(env)}, names {os.stat(env).st_nlink}, "
          f"holds {env.read_text(encoding='utf-8')!r}", flush=True)
    assert env.is_file() and not os.path.islink(env) and env.read_text(encoding="utf-8") == "../../outside/secret.env"


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_5_the_three_ordinary_shapes_still_work(world, tmp_path, untouched, proxy, monkeypatch):
    import test_d214_recipe_live as d214
    from test_t11_d217_live import PG
    # a try build may fetch from Docker Hub (round twelve's pin did; round thirteen removed it), so the
    # docker program asks Docker Hub's sign-in host through the Bridge. Her plan Yes grants a Docker try that host
    # (auth.docker.io, on its card, test_t11_d217_r10); the stand-in proxy is told the same.
    monkeypatch.setattr(d214, "ALLOWED", d214.ALLOWED | {"auth.docker.io"})
    shapes = {
        "web + port + named volume": (
            "services:\n  web:\n    image: " + PY + "\n    command: [python, -m, http.server, " + q + "8000" + q +
            ", --directory, /site]\n    ports:\n      - " + q + "18961:8000" + q + "\n    volumes:\n      - site:/site\n"
            "volumes:\n  site: {}\n", {},
            [["compose", "up", "-d"], ["compose", "exec", "-T", "web", "python", "-c",
                                       "import http.client as h;c=h.HTTPConnection('localhost',8000);c.request('GET',chr(47));print(c.getresponse().status)"]],
            "200"),
        "app + postgres with a healthcheck": (
            "services:\n  app:\n    image: " + PY + "\n" + SLEEP + "    depends_on:\n      db:\n"
            "        condition: service_healthy\n  db:\n    image: " + PG + "\n    environment:\n"
            "      POSTGRES_PASSWORD: d217\n    healthcheck:\n      test: [CMD, pg_isready, -U, postgres]\n"
            "      interval: 2s\n      retries: 30\n    volumes:\n      - dbdata:/var/lib/postgresql/data\n"
            "volumes:\n  dbdata: {}\n", {},
            [["compose", "up", "-d", "--wait"], ["compose", "exec", "-T", "db", "pg_isready", "-U", "postgres"]],
            "accepting connections"),
        "build: . FROM python": (
            "services:\n  web:\n    build: .\n" + SLEEP, {"Dockerfile": f"FROM {PYB}\nRUN echo D217-R11-BUILT > /built\n"},
            [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/built"]], "D217-R11-BUILT"),
        # round twelve: Docker's own build program named, and an arg in FROM from build.args (the NODE_VERSION shape;
        # round fourteen: by a public tag, as a try's build may name no image by digest)
        "# syntax=docker/dockerfile:1": (
            "services:\n  web:\n    build: .\n" + SLEEP,
            {"Dockerfile": f"# syntax=docker/dockerfile:1\nFROM {PYB}\nRUN echo D217-R12-SYNTAX > /built\n"},
            [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/built"]], "D217-R12-SYNTAX"),
        "an arg in FROM from build.args": (
            "services:\n  web:\n    build:\n      context: .\n      args:\n        PY_TAG: " + q + "3.12-slim" + q + "\n"
            + SLEEP, {"Dockerfile": "ARG PY_TAG\nFROM python:${PY_TAG}\nRUN echo D217-R12-ARG > /built\n"},
            [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/built"]], "D217-R12-ARG"),
    }
    for i, (what, (compose, extra, runs, want)) in enumerate(shapes.items()):
        t, link, said, seen = drive(world, tmp_path / f"s{i}", f"d217-r11s{i}", compose, runs, extra=extra)
        t.close()
        print(f"[d217 live10] (5) {what}: up exit {seen[0].get('exit')}; then {str(seen[1].get('output')).strip()[-80:]!r}",
              flush=True)
        assert seen[0].get("exit") == 0 and want in str(seen[1].get("output")), (what, seen[0], seen[1])


def test_6_a_try_builds_the_checked_dockerfile_with_dockers_built_in_reader(tmp_path, untouched):
    """Round thirteen (replacing round twelve's pin). Control: Docker's own docker/dockerfile build program, named by
    a syntax line, reads FROM from this computer's own images even with pulling forced. Through the Core's files: the
    checked Dockerfile is handed inline, its syntax line out, so (1) a Dockerfile changed after the check to name a
    local build program and a local image builds what was checked instead, and (2) a checked Dockerfile with
    '# syntax=docker/dockerfile:1' and FROM a local-only image fails at the registry (the fetch holds)."""
    from puffpai_core.zone3 import docker_wall as dw
    for name, df in (("d217-r12-front", "FROM scratch\nCOPY x /x\n"),
                     ("d217-r13-mine", f"FROM {PYB}\nRUN echo D217-R13-HERS > /mine\n")):
        d = tmp_path / name
        d.mkdir()
        (d / "x").write_text("d217", encoding="utf-8")
        (d / "Dockerfile").write_text(df, encoding="utf-8")
        assert dk("build", "-q", "-t", f"{name}:latest", str(d)).returncode == 0
    projects = ("puffpai-try-d217-r13-swap-0a0b0c0d", "puffpai-try-d217-r13-own-0a0b0c0d")
    images = [dw.built_image(p, "web") for p in projects]
    try:
        ctl = tmp_path / "d217-r13-control"
        ctl.mkdir()
        (ctl / "Dockerfile").write_text("# syntax=docker/dockerfile:1\nFROM d217-r13-mine:latest\nRUN cat /mine\n",
                                        encoding="utf-8")
        control = dk("buildx", "build", "--pull", "--no-cache", "--progress", "plain", "--output", "type=cacheonly", str(ctl),
                     timeout=600)
        hole = control.returncode == 0 and "D217-R13-HERS" in (control.stdout + control.stderr)   # read, no cache

        def core_build(app, project, before_build=None):
            snap = app.parent / (app.name + "-snap")
            dw.override({"id": app.name}, app / "compose.yaml", proxy_url="http://u:s@127.0.0.1:8421", trying=True,
                        project=project, out_dir=snap)
            over = (snap / "compose.puffpai.yml").read_text(encoding="utf-8")
            if before_build:
                before_build()
            r = subprocess.run(["docker", "compose", *dw.run_args(project, app, snap), "build", "--progress", "plain",
                                "web"], capture_output=True, text=True, timeout=900)
            return over, r.returncode, r.stdout + r.stderr

        swap = tmp_path / "d217-r13-swap"
        swap.mkdir()
        (swap / "compose.yaml").write_text("services:\n  web:\n    build: .\n" + SLEEP, encoding="utf-8")
        (swap / "Dockerfile").write_text(f"FROM {PYB}\nRUN echo D217-R13-CHECKED > /built\n", encoding="utf-8")
        over, rc1, out1 = core_build(swap, projects[0], lambda: (swap / "Dockerfile").write_text(
            "# syntax=d217-r12-front\nFROM d217-r13-mine:latest\nRUN cat /mine\n", encoding="utf-8"))
        built = subprocess.run(["docker", "run", "--rm", "--name", "d217-r13-swap-read", images[0], "cat", "/built"],
                               capture_output=True, text=True, timeout=120)
        own = tmp_path / "d217-r13-own"
        own.mkdir()
        (own / "compose.yaml").write_text("services:\n  web:\n    build: .\n" + SLEEP, encoding="utf-8")
        (own / "Dockerfile").write_text("# syntax=docker/dockerfile:1\nFROM d217-r13-mine:latest\nRUN cat /mine\n",
                                        encoding="utf-8")
        _over2, rc2, out2 = core_build(own, projects[1])
        print(f"[d217 live10] (6) control: Docker's own build program by a syntax line reads her local image: {hole}; "
              f"Core files: inline {'dockerfile_inline' in over} pin {'BUILDKIT_SYNTAX' in over}; swapped after the "
              f"check: build exit {rc1}, local program named {'d217-r12-front' in out1}, her image read "
              f"{'D217-R13-HERS' in out1}, built {built.stdout.strip()!r}; '# syntax=docker/dockerfile:1' + FROM her "
              f"image: build exit {rc2}, her image read {'D217-R13-HERS' in out2}, "
              f"{[ln for ln in out2.splitlines() if 'denied' in ln][:1]}", flush=True)
        assert hole
        assert "dockerfile_inline" in over and "BUILDKIT_SYNTAX" not in over
        assert rc1 == 0 and "d217-r12-front" not in out1 and "D217-R13-HERS" not in out1
        assert built.stdout.strip() == "D217-R13-CHECKED"
        assert rc2 != 0 and "D217-R13-HERS" not in out2 and "denied" in out2
    finally:
        for image in images:
            if dk("image", "inspect", image).returncode == 0:
                dk("image", "rm", image)
        dk("image", "rm", "d217-r12-front:latest")
        dk("image", "rm", "d217-r13-mine:latest")
