"""D217 LIVE, round nine: a try uses no image already on this computer, in each form an app can name one (image:,
FROM, COPY --from, RUN --mount from=, a docker-image:// build context, a save+load copy, a # syntax= frontend); two
services building one image; an Immich-style .env bind; container_name and host-gateway dropped; the time-zone file
read-only and a net.* sysctl in the container only; a service sharing its own service's network has no way out but the
gate; a missing .env said as the step. d217 names only; Docker listed before and after (images by id)."""

from __future__ import annotations

import json
import secrets
import subprocess

import pytest

from test_t11_d217_live import PY, PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"
MARK = "D217-MINE-SECRET"


def text_of(seen, said) -> str:
    return " ".join(json.dumps(g, default=str) for g in seen) + " ".join(said)


@pytest.fixture
def hers(tmp_path):
    """Her own local images: one built here, and a save+load copy of it (no registry has either)."""
    d = tmp_path / "d217-hers"
    d.mkdir()
    (d / "Dockerfile").write_text(f"FROM {PYB}\nRUN echo {MARK} > /mine\n", encoding="utf-8")
    assert subprocess.run(["docker", "build", "-q", "-t", "d217-mine:latest", str(d)], capture_output=True,
                          timeout=600).returncode == 0
    tar = tmp_path / "d217-mine.tar"
    subprocess.run(["docker", "save", "-o", str(tar), "d217-mine:latest"], capture_output=True, timeout=300, check=True)
    subprocess.run(["docker", "image", "rm", "d217-mine:latest"], capture_output=True, timeout=120, check=True)
    subprocess.run(["docker", "load", "-i", str(tar)], capture_output=True, timeout=300, check=True)
    subprocess.run(["docker", "tag", "d217-mine:latest", "d217-minecopy:latest"], capture_output=True, timeout=60,
                   check=True)
    subprocess.run(["docker", "build", "-q", "-t", "d217-mine:latest", str(d)], capture_output=True, timeout=600)
    ids = {t: dk("image", "inspect", "--format", "{{.Id}}", t).stdout.strip() for t in ("d217-mine:latest",
                                                                                          "d217-minecopy:latest")}
    yield ids
    for t in ids:
        dk("image", "rm", "-f", t)


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_a_try_uses_no_image_already_on_this_computer(world, tmp_path, untouched, hers):
    seen_by = PYB
    forms = {
        "image:": ("services:\n  web:\n    image: d217-mine:latest\n" + SLEEP, {}),
        "the save+load copy in image:": ("services:\n  web:\n    image: d217-minecopy:latest\n" + SLEEP, {}),
        "FROM": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                 {"b/Dockerfile": "FROM d217-mine:latest\nRUN cp /mine /seen\n"}),
        "COPY --from": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                        {"b/Dockerfile": f"FROM {seen_by}\nCOPY --from=d217-mine:latest /mine /seen\n"}),
        "RUN --mount from=": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                              {"b/Dockerfile": f"FROM {seen_by}\nRUN --mount=type=bind,from=d217-mine:latest,target=/m "
                                               "cp /m/mine /seen\n"}),
        "a docker-image:// context": ("services:\n  web:\n    build:\n      context: ./b\n      additional_contexts:\n"
                                      "        her: docker-image://d217-mine:latest\n" + SLEEP,
                                      {"b/Dockerfile": f"FROM {seen_by}\nCOPY --from=her /mine /seen\n"}),
        "a # syntax= frontend": ("services:\n  web:\n    build: ./b\n" + SLEEP,
                                 {"b/Dockerfile": f"# syntax=d217-mine:latest\nFROM {seen_by}\n"}),
    }
    for i, (what, (compose, extra)) in enumerate(forms.items()):
        t, link, said, seen = drive(world, tmp_path / f"f{i}", f"d217-hers{i}", compose,
                                    [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/seen"],
                                     ["compose", "exec", "-T", "web", "cat", "/mine"]], extra=extra)
        t.close()
        whole = text_of(seen, said)
        after = {t2: dk("image", "inspect", "--format", "{{.Id}}", t2).stdout.strip() for t2 in hers}
        line = str(seen[0].get("said") or "")
        if seen[0].get("exit") not in (None, 0):
            line = [ln for ln in str(seen[0].get("output")).splitlines() if "denied" in ln or "failed" in ln][-1:]
        print(f"[d217 live8] (1) {what}: up {'refused' if 'exit' not in seen[0] else 'exit ' + str(seen[0].get('exit'))}"
              f": {str(line)[:230]}; her marker seen: {MARK in whole}; her images unchanged: {after == hers}", flush=True)
        assert seen[0].get("exit") != 0 and MARK not in whole and after == hers


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_two_services_that_build_one_image(world, tmp_path, untouched):
    compose = ("services:\n  web:\n    build: ./b\n    image: d217two:latest\n" + SLEEP +
               "  worker:\n    build: ./b\n    image: d217two:latest\n" + SLEEP)
    got: dict = {}

    def look(n, link):
        if link.rec.compose:
            p = link.rec.compose["project"]
            got["project"] = p
            got["images"] = dk("ps", "--filter", f"label=com.docker.compose.project={p}", "--format",
                               "{{.Label \"com.docker.compose.service\"}}={{.Image}}").stdout.split()
    t, link, said, seen = drive(world, tmp_path, "d217-two", compose, [["compose", "up", "-d", "--build"],
                                ["compose", "exec", "-T", "worker", "cat", "/built"]],
                                extra={"b/Dockerfile": f"FROM {PYB}\nRUN echo D217-BUILT-ONCE > /built\n"}, after=look)
    t.close()
    left = dk("image", "ls", "--filter", f"reference={got.get('project')}-*", "-q").stdout.split()
    print(f"[d217 live8] (2) up exit {seen[0].get('exit')}; services run {sorted(got.get('images') or [])}; worker "
          f"reads {str(seen[1].get('output')).strip()!r}; left after {left}", flush=True)
    assert seen[0].get("exit") == 0 and "D217-BUILT-ONCE" in str(seen[1].get("output")) and left == []
    assert f"worker={got['project']}-web" in got["images"]


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_3_an_immich_style_bind_from_the_apps_own_env(world, tmp_path, untouched):
    compose = ("services:\n  server:\n    image: " + PY + "\n" + SLEEP + "    volumes:\n      - " + q +
               "${UPLOAD_LOCATION}:/usr/src/app/upload" + q + "\n")
    t, link, said, seen = drive(world, tmp_path, "d217-immich", compose,
                                [["compose", "up", "-d"], ["compose", "exec", "-T", "server", "cat",
                                                            "/usr/src/app/upload/hello.txt"]],
                                extra={".env": "UPLOAD_LOCATION=./library\n", "library/hello.txt": "D217-FROM-LIBRARY"})
    t.close()
    print(f"[d217 live8] (3) up exit {seen[0].get('exit')} {str(seen[0].get('said'))[:120]!r}; the bind reads "
          f"{str(seen[1].get('output')).strip()!r}", flush=True)
    assert seen[0].get("exit") == 0 and "D217-FROM-LIBRARY" in str(seen[1].get("output"))


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_4_container_name_and_host_gateway_are_dropped(world, tmp_path, untouched):
    from puffpai_core.zone3.toolsmith_host.trials import GATEWAY_NOTE
    got: dict = {}

    def look(n, link):
        if n == 1 and link.rec.compose:
            got["names"] = dk("ps", "--filter", f"label=com.docker.compose.project={link.rec.compose['project']}",
                              "--format", "{{.Names}}").stdout.split()
    compose = ("name: d217-ownname\nservices:\n  webui:\n    image: " + PY + "\n" + SLEEP +
               "    container_name: d217-jellyfin\n    extra_hosts:\n      - " + q + "host.docker.internal:host-gateway" + q
               + "\n")
    t, link, said, seen = drive(world, tmp_path, "d217-cname", compose,
                                [["compose", "up", "-d"], ["compose", "exec", "-T", "webui", "cat", "/etc/hosts"]],
                                after=look)
    t.close()
    hosts = str(seen[1].get("output"))
    print(f"[d217 live8] (4) up exit {seen[0].get('exit')}; said {str(seen[0].get('said'))[-110:]!r}; containers "
          f"{got.get('names')}; host.docker.internal in /etc/hosts: {'host.docker.internal' in hosts}", flush=True)
    assert seen[0].get("exit") == 0 and GATEWAY_NOTE in str(seen[0].get("said"))
    assert "d217-jellyfin" not in (got.get("names") or []) and "host.docker.internal" not in hosts


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_5_the_time_zone_file_is_read_only_and_a_net_sysctl_stays_in_the_container(world, tmp_path, untouched):
    compose = ("services:\n  redis:\n    image: " + PY + "\n" + SLEEP + "    volumes:\n      - " + q +
               "/etc/localtime:/etc/localtime" + q + "\n    sysctls:\n      net.core.somaxconn: 1234\n")
    t, link, said, seen = drive(world, tmp_path, "d217-tz", compose, [
        ["compose", "up", "-d"], ["compose", "exec", "-T", "redis", "cat", "/proc/sys/net/core/somaxconn"],
        ["compose", "exec", "-T", "redis", "python", "-c", "open('/etc/localtime', 'ab').write(b'x'); print('WROTE')"]])
    t.close()
    other = dk("run", "--rm", "--name", f"d217-sysctl-{secrets.token_hex(3)}", "--network", "none", PY, "cat",
               "/proc/sys/net/core/somaxconn").stdout.strip()
    print(f"[d217 live8] (5) up exit {seen[0].get('exit')}; inside: somaxconn {str(seen[1].get('output')).strip()!r}; "
          f"writing /etc/localtime: {str(seen[2].get('output')).strip()[-60:]!r}; another container: {other!r}",
          flush=True)
    assert seen[0].get("exit") == 0 and str(seen[1].get("output")).strip().endswith("1234")
    assert "WROTE" not in str(seen[2].get("output")) and "Read-only" in str(seen[2].get("output")) and other != "1234"


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_6_a_service_sharing_its_own_services_network_has_no_way_out_but_the_gate(world, tmp_path, untouched):
    probe = ("import socket\nfor h, p in (('1.1.1.1', 443), ('host.docker.internal', 8420), ('pp-gate', 3128)):\n"
             "    s = socket.socket(); s.settimeout(4)\n    try:\n        s.connect((h, p)); print(h, 'OPEN')\n"
             "    except OSError as e:\n        print(h, 'CLOSED')\n")
    compose = ("services:\n  vpn:\n    image: " + PY + "\n" + SLEEP + "  app:\n    image: " + PY + "\n" + SLEEP +
               "    network_mode: service:vpn\n")
    t, link, said, seen = drive(world, tmp_path, "d217-share-ns", compose, [
        ["compose", "up", "-d"],
        ["compose", "exec", "-T", "app", "python", "-c", f"exec(bytes.fromhex('{probe.encode().hex()}').decode())"]])
    t.close()
    out = str(seen[1].get("output") or seen[1].get("said"))
    print(f"[d217 live8] (6) up exit {seen[0].get('exit')}; from the sharing service: {out.strip()!r}", flush=True)
    assert seen[0].get("exit") == 0 and "1.1.1.1 CLOSED" in out and "host.docker.internal CLOSED" in out
    assert "pp-gate OPEN" in out


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_7_a_missing_env_with_an_example_is_said_as_the_step(world, tmp_path, untouched):
    compose = "services:\n  web:\n    image: " + PY + "\n" + SLEEP + "    env_file: .env\n"
    t, link, said, seen = drive(world, tmp_path, "d217-needenv", compose, [["compose", "up", "-d"]],
                                extra={".env.example": "GREETING=hello\n"})
    t.close()
    print(f"[d217 live8] (7) {str(seen[0].get('said'))[:200]}", flush=True)
    assert "This app needs a settings file named .env. It ships an example (.env.example)" in str(seen[0].get("said"))
