"""D217 LIVE, round eight: services sharing a built image work; a two-slash source, a duplicate key and an owned label
are refused; a floor item says what is true; and what the verifier could not reach: a local image that is not
BuildBot's, the sweep after a hard stop, two tries side by side, the Bridge proxy from inside a container, and what
the read-only commands show. d217 names only; Docker listed before and after (volumes, containers, networks, images)."""

from __future__ import annotations

import base64
import json
import secrets
import subprocess

import pytest

from test_t11_d217_live import PY, PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"


def text_of(seen, said) -> str:
    return " ".join(json.dumps(g, default=str) for g in seen) + " ".join(said)


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_a_worker_runs_the_image_its_web_service_builds(world, tmp_path, untouched):
    df = f"FROM {PYB}\nRUN echo D217-BUILT-BY-WEB > /marker\n"
    compose = ("services:\n  web:\n    build: ./app\n    image: d217app:latest\n" + SLEEP +
               "  worker:\n    image: d217app:latest\n" + SLEEP + "    depends_on: [web]\n")
    got: dict = {}

    def look(n, link):
        if link.rec.compose:
            p = link.rec.compose["project"]
            got["project"] = p
            got["worker_image"] = dk("ps", "-a", "--filter", f"label=com.docker.compose.project={p}", "--filter",
                                     "label=com.docker.compose.service=worker", "--format", "{{.Image}}").stdout.strip()
            got["during"] = dk("image", "ls", "--filter", f"reference={p}-*", "--format", "{{.Repository}}").stdout.split()
    t, link, said, seen = drive(world, tmp_path, "d217-share", compose,
                                [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "worker", "cat", "/marker"]],
                                extra={"app/Dockerfile": df}, after=look)
    t.close()
    left = dk("image", "ls", "--filter", f"reference={got.get('project')}-*", "-q").stdout.split()
    mine = dk("image", "ls", "--filter", "reference=d217app*", "-q").stdout.split()
    print(f"[d217 live7] (1) up exit {seen[0].get('exit')}; worker runs {got.get('worker_image')!r}; worker reads "
          f"{str(seen[1].get('output')).strip()!r}; the try's images while it ran {got.get('during')}; left after it "
          f"ended {left}; any d217app image made: {mine}", flush=True)
    assert seen[0].get("exit") == 0 and "D217-BUILT-BY-WEB" in str(seen[1].get("output"))
    assert got.get("worker_image") == f"{got.get('project')}-web" and left == [] and mine == []


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_two_slashes_a_duplicate_key_an_owned_label_and_a_floor_item(world, tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    cases = {
        "//c/ bind": ("services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    volumes:\n      - " + q +
                      "//c/tmp:/x" + q + "\n", "Docker's own machine"),
        "//host_mnt bind": ("services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    volumes:\n      - " + q +
                            "//host_mnt/c/tmp:/x" + q + "\n", "Docker's own machine"),
        "a key written twice": ("services:\n  web:\n    image: " + PY + "\n" + SLEEP +
                                "    cap_add: [SYS_ADMIN]\n    cap_add: []\n", "written twice"),
        "a volume's owned label": ("services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    volumes: [" + q +
                                   "data:/d" + q + "]\nvolumes:\n  data:\n    labels:\n      com.puffpai.buildbot: "
                                   + q + "1" + q + "\n", "com.puffpai.buildbot"),
        "a floor device": ("services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    devices: [" + q + "/dev/net/tun"
                           + q + "]\n", "BuildBot does not give an app this yet"),
    }
    for i, (what, (compose, words)) in enumerate(cases.items()):
        t, link, said, seen = drive(world, tmp_path / f"c{i}", f"d217-r8c{i}", compose, [["compose", "up", "-d"]])
        print(f"[d217 live7] (2) {what}: {str(seen[0].get('said'))[:230]}", flush=True)
        assert seen[0].get("ok") is False and "exit" not in seen[0] and words in str(seen[0].get("said")), seen[0]
        t.close()
    # the wall alone, on Docker's own reading of the duplicate key
    app = tmp_path / "d217-dup"
    app.mkdir()
    (app / "compose.yaml").write_text(cases["a key written twice"][0], encoding="utf-8")
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "d217dup"}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                    project="puffpai-try-d217dup-0a1b2c3d", out_dir=tmp_path / "snap")
    print(f"[d217 live7] (2) the wall alone: {e.value.problems}", flush=True)
    assert e.value.problems[0].startswith("Docker could not read this app's Docker file, so it was not tried: ")


def test_3_owned_labels_on_the_resolved_file_after_the_override(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    app = tmp_path / "d217-lab"
    (app / "b").mkdir(parents=True)
    (app / "b" / "Dockerfile").write_text(f"FROM {PYB}\n", encoding="utf-8")
    (app / "compose.yaml").write_text(
        "services:\n  web:\n    build:\n      context: ./b\n      labels: {backup: daily}\n    labels: {team: web}\n"
        "    volumes: [" + q + "data:/d" + q + "]\nvolumes:\n  data:\n    labels: {kind: notes}\n", encoding="utf-8")
    project = "puffpai-try-d217lab-0a1b2c3d"
    out = dw.override({"id": "d217lab"}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                      project=project, out_dir=tmp_path / "snap", bot="d217bot")
    r = subprocess.run(["docker", "compose", *dw.run_args(project, app, out.parent), "config", "--format", "json"],
                       capture_output=True, text=True, timeout=120, cwd=str(app))
    assert r.returncode == 0, r.stderr
    doc = json.loads(r.stdout)
    web = doc["services"]["web"]
    found = {"service": web.get("labels"), "build": web["build"].get("labels"), "volume": doc["volumes"]["data"].get("labels")}
    print(f"[d217 live7] (3) labels after the override: {json.dumps(found)[:600]}", flush=True)
    for where, labels in found.items():
        own = {k: v for k, v in (labels or {}).items() if k.startswith("com.puffpai.")}
        assert all(v in ("", "1", "d217bot", "d217lab", "try", "app") for v in own.values()), (where, own)
    assert found["build"]["backup"] == "daily" and found["service"]["team"] == "web" and found["volume"]["kind"] == "notes"


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_4_a_local_image_that_is_not_buildbots_is_not_run(world, tmp_path, untouched):
    own = tmp_path / "d217-local"
    own.mkdir()
    (own / "Dockerfile").write_text(f"FROM {PYB}\nLABEL d217=hers\n", encoding="utf-8")
    assert subprocess.run(["docker", "build", "-q", "-t", "d217-localonly:1", str(own)], capture_output=True,
                          timeout=600).returncode == 0
    before = dk("image", "inspect", "--format", "{{.Id}}", "d217-localonly:1").stdout.strip()
    try:
        t, link, said, seen = drive(world, tmp_path / "l", "d217-local", "services:\n  web:\n    image: d217-localonly:1\n"
                                    + SLEEP, [["compose", "up", "-d"]])
        t.close()
        after = dk("image", "inspect", "--format", "{{.Id}}", "d217-localonly:1").stdout.strip()
        print(f"[d217 live7] (4) {str(seen[0].get('said'))[:200]}; the image before {before[:19]} after {after[:19]}",
              flush=True)
        assert seen[0].get("ok") is False and "made on this computer, not downloaded" in str(seen[0].get("said"))
        assert after == before
    finally:
        dk("image", "rm", "-f", "d217-localonly:1")


def test_5_after_a_hard_stop_the_next_sweep_removes_the_images_a_try_built(tmp_path, untouched):
    from puffpai_core.zone3 import compose_volumes as cv
    from puffpai_core.zone3 import docker_labels as dl
    project = f"puffpai-try-d217sweep-{secrets.token_hex(4)}"
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "Dockerfile").write_text(f"FROM {PYB}\n", encoding="utf-8")
    # what a try's build leaves when the Core stops hard mid-try: the image, named and labelled by the wall
    labels = dl.argv(dl.full("d217bot", "d217sweep", "try", trying=True))
    assert subprocess.run(["docker", "build", "-q", *labels, "-t", f"{project}-web", str(tmp_path / "b")],
                          capture_output=True, timeout=600).returncode == 0
    led = cv.Ledger(tmp_path / "compose_tries.json")
    led.add(project, [], "b1")
    gone = cv.sweep(led, cv.run, "docker", "")
    left = dk("image", "ls", "--filter", f"reference={project}-*", "-q").stdout.split()
    print(f"[d217 live7] (5) the sweep removed {gone}; left {left}", flush=True)
    assert f"image {project}-web:latest" in gone and left == [] and led.entries() == {}


def test_6_two_tries_side_by_side_cannot_reach_each_other(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    ups = []
    try:
        for who, other in (("d217a", "beta"), ("d217b", "alpha")):
            name = "alpha" if who == "d217a" else "beta"
            app = tmp_path / who
            app.mkdir()
            (app / "compose.yaml").write_text(f"services:\n  {name}:\n    image: {PY}\n    command: [python, -m, "
                                              f"http.server, {q}8000{q}]\n", encoding="utf-8")
            project = f"puffpai-try-{who}-{secrets.token_hex(4)}"
            out = dw.override({"id": who}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                              project=project, out_dir=tmp_path / f"snap-{who}", host_proxy_port=9)
            head = ["docker", "compose", *dw.run_args(project, app, out.parent)]
            ups.append((head, app))
            r = subprocess.run(head + ["up", "-d"], capture_output=True, text=True, timeout=300, cwd=str(app))
            assert r.returncode == 0, r.stderr
        b_ip = dk("ps", "--filter", "label=com.docker.compose.service=beta", "--format", "{{.ID}}").stdout.split()
        b_ip = dk("inspect", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", b_ip[0]).stdout.split()
        probe = ("import socket\nfor n in ('beta', 'puffpai-try-d217b'):\n    try:\n        print(n, socket.gethostbyname(n))\n"
                 "    except OSError as e:\n        print(n, 'NO-NAME')\nfor ip in %r:\n    s = socket.socket()\n"
                 "    s.settimeout(3)\n    try:\n        s.connect((ip, 8000)); print(ip, 'ANSWERED')\n"
                 "    except OSError as e:\n        print(ip, 'NO-ANSWER')\n" % (b_ip,))
        head, app = ups[0]
        r = subprocess.run(head + ["exec", "-T", "alpha", "python", "-c", probe], capture_output=True, text=True,
                           timeout=120, cwd=str(app))
        print(f"[d217 live7] (6) from try A: {r.stdout.strip()!r}; try B's addresses {b_ip}", flush=True)
        assert "NO-NAME" in r.stdout and "ANSWERED" not in r.stdout and "beta " not in r.stdout.replace("beta NO", "")
    finally:
        for head, app in ups:
            subprocess.run(head + ["down", "-v", "-t", "1"], capture_output=True, timeout=300, cwd=str(app))


def test_7_the_bridge_proxy_refuses_inside_places_from_inside_a_container(state, tmp_path, untouched):
    from puffpai_core.zone3.proxy import Proxy
    from z3helpers import grant, manifest, zone
    z = zone(state)
    grant(z, manifest(hosts=["api.example.com:443"]))
    px = Proxy(z._proxy_decide, z.bridge.ledger, z.credentials, port=0, resolve=lambda h, p: ["127.0.0.1"])
    port = px.start()
    try:
        url = z.credentials.issue("freshtable")
        auth = "Basic " + base64.b64encode(url.split("//", 1)[1].rsplit("@", 1)[0].encode()).decode()
        targets = ["127.0.0.1:8420", "localhost:8420", "host.docker.internal:8421", "192.168.1.10:80",
                   "169.254.169.254:80", "10.0.0.1:443", f"host.docker.internal:{port}", "api.example.com:443"]
        probe = ("import socket\nfor t in %r:\n    s = socket.create_connection(('host.docker.internal', %d), 5)\n"
                 "    s.sendall(('CONNECT %%s HTTP/1.1\\r\\nProxy-Authorization: %s\\r\\n\\r\\n' %% t).encode())\n"
                 "    print(t, s.recv(64).split(b'\\r\\n')[0].decode())\n" % (targets, port, auth))
        name = f"d217-proxyprobe-{secrets.token_hex(3)}"
        r = subprocess.run(["docker", "run", "--rm", "--name", name, "--label", "d217=probe", PY, "python", "-c", probe],
                           capture_output=True, text=True, timeout=180)
        print(f"[d217 live7] (7) from a container through the real proxy: {r.stdout.strip()!r} {r.stderr[-200:]!r}",
              flush=True)
        lines = dict(ln.split(" ", 1) for ln in r.stdout.strip().splitlines())
        for t in targets[:-1]:
            assert lines.get(t, "").startswith("HTTP/1.1 403"), (t, lines.get(t))
        assert lines.get("api.example.com:443", "").startswith("HTTP/1.1 502")    # on the card, answers 127.0.0.1
    finally:
        px.stop()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_8_what_the_read_only_commands_show(world, tmp_path, untouched):
    from puffpai_core.zone3 import toolsmith_zone as tz
    got: dict = {}

    def look(n, link):
        if n == 1:
            link.rec.broker.timing = {**link.rec.broker.timing, "command_wait_s": 6, "long_command_s": 20}
        if link.rec.compose:
            got["project"] = link.rec.compose["project"]
            got["snap"] = str(link.rec.folder.parent.parent / "toolsmith" / "compose" / link.rec.compose["project"])
            got["folder"] = str(link.rec.folder)
    t, link, said, seen = drive(world, tmp_path, "d217-ro", "services:\n  web:\n    image: " + PY + "\n" + SLEEP, [
        ["compose", "up", "-d"], ["compose", "config", "--format", "json"], ["compose", "ps", "--format", "{{.Labels}}"],
        ["compose", "images", "--format", "json"], ["compose", "logs"], ["compose", "events", "--json"]], after=look)
    t.close()
    whole = text_of(seen, said)
    snap_shown = got.get("snap", "~") in whole or got.get("snap", "~").replace("\\", "/") in whole
    read = tz.check(f"python show.py {got.get('snap')}\\resolved.json", folder=got.get("folder"), kind="command",
                    cwd=got.get("folder"))
    print(f"[d217 live7] (8) the credential shown: {'s3cret-cred' in whole}; [hidden] shown: {'[hidden]' in whole}; "
          f"the Core's snapshot folder named: {snap_shown}; a try reading it: {read.verdict} {read.line[:120]!r}",
          flush=True)
    assert "s3cret-cred" not in whole and all(g.get("ok") is not None for g in seen)
    assert read.verdict == "deny"
