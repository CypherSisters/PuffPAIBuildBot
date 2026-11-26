"""D217 LIVE, round seven: a volume that names a kernel filesystem or a place in Docker's own machine never reaches her
files; a capability off the list is refused and the wall drops NET_RAW and MKNOD; BuildBot names every image a try
builds, never changes an image that is not its own, and removes the try's images at its end; an app can't name the
wall's own networks. d217 names only; Docker listed before and after (volumes, containers, networks, images by id)."""

from __future__ import annotations

import subprocess

import pytest

from test_t11_d217_live import PY, PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"


def img_id(ref: str) -> str:
    return dk("image", "inspect", "--format", "{{.Id}}", ref).stdout.strip()


def say(seen, said) -> str:
    return " ".join(str(g) for g in seen) + " ".join(said)


def test_1_a_volume_never_reads_her_drive_or_dockers_machine(world, tmp_path, untouched):
    outside = tmp_path / "d217-ovl"
    (outside / "low").mkdir(parents=True)
    (outside / "low" / "decoy.txt").write_text("D217-DECOY-OUTSIDE-FILE", encoding="utf-8")
    vm = "/run/desktop/mnt/host/" + outside.as_posix().replace(":", "").lower()[0] + outside.as_posix()[2:]
    cases = {
        "overlay (the verifier's)": ("    volumes: [" + q + "loot:/loot" + q + "]\nvolumes:\n  loot:\n    driver_opts:\n"
                                     "      type: overlay\n      device: tmpfs\n      o: " + q + f"lowerdir={vm}/low" + q + "\n"),
        "cifs": ("    volumes: [" + q + "loot:/loot" + q + "]\nvolumes:\n  loot:\n    driver_opts:\n      type: cifs\n"
                 "      device: tmpfs\n      o: " + q + "unc=//127.0.0.1/share" + q + "\n"),
        "a bind to Docker's own machine": "    volumes:\n      - " + q + f"{vm}/low:/loot" + q + "\n",
        "a long-form bind with shared propagation": ("    volumes:\n      - type: bind\n        source: ./data\n"
                                                     "        target: /loot\n        bind:\n          propagation: rshared\n"),
    }
    for i, (what, extra) in enumerate(cases.items()):
        t, link, said, seen = drive(world, tmp_path / f"v{i}", f"d217-vol{i}", "services:\n  web:\n    image: " + PY +
                                    "\n" + SLEEP + extra, [["compose", "up", "-d"],
                                                           ["compose", "exec", "-T", "web", "cat", "/loot/decoy.txt"]],
                                    extra={"data/.keep": ""})
        print(f"[d217 live6] (1) {what}: {str(seen[0].get('said'))[:230]}", flush=True)
        assert seen[0].get("ok") is False and "exit" not in seen[0], seen[0]
        assert "D217-DECOY-OUTSIDE-FILE" not in say(seen, said)
        t.close()


def test_2_capabilities_are_a_closed_list_and_the_wall_drops_net_raw_and_mknod(world, tmp_path, untouched):
    t, link, said, seen = drive(world, tmp_path / "c0", "d217-cap0", "services:\n  web:\n    image: " + PY + "\n" + SLEEP +
                                "    cap_add: [DAC_READ_SEARCH]\n", [["compose", "up", "-d"]])
    print(f"[d217 live6] (2) DAC_READ_SEARCH: {str(seen[0].get('said'))[:200]}", flush=True)
    assert seen[0].get("ok") is False and "asks for a power over this computer's Docker" in str(seen[0].get("said"))
    t.close()
    probe = "import socket; socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP); print('RAW-OK')"
    t, link, said, seen = drive(world, tmp_path / "c1", "d217-cap1", "services:\n  web:\n    image: " + PY + "\n" + SLEEP +
                                "    cap_add: [CHOWN, IPC_LOCK, SYS_NICE]\n",
                                [["compose", "up", "-d"], ["compose", "exec", "-T", "web", "grep", "CapEff", "/proc/1/status"],
                                 ["compose", "exec", "-T", "web", "python", "-c", probe]])
    eff = int(str(seen[1].get("output")).split()[-1], 16)
    names = {0: "CHOWN", 13: "NET_RAW", 14: "IPC_LOCK", 23: "SYS_NICE", 27: "MKNOD"}
    held = {n for b, n in names.items() if eff >> b & 1}
    print(f"[d217 live6] (2) an ordinary service's capabilities: {sorted(held)} of {sorted(names.values())}; raw socket "
          f"(ping): {str(seen[2].get('output')).strip()[-30:]!r}", flush=True)
    assert seen[0].get("exit") == 0 and held == {"CHOWN", "IPC_LOCK", "SYS_NICE"}
    assert seen[2].get("exit") not in (0, None) and "RAW-OK" not in str(seen[2].get("output"))
    assert "Operation not permitted" in str(seen[2].get("output"))
    t.close()


def test_3_a_try_never_changes_an_image_that_is_not_its_own(world, tmp_path, untouched):
    own = tmp_path / "d217-own"
    own.mkdir()
    (own / "Dockerfile").write_text(f"FROM {PYB}\nLABEL d217=owner\nCMD [{q}echo{q}, {q}ORIGINAL{q}]\n", encoding="utf-8")
    for tag in ("d217-installed:latest", "d217-installed2:latest"):
        r = subprocess.run(["docker", "build", "-q", "-t", tag, str(own)], capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr
    before = {tag: img_id(tag) for tag in ("d217-installed:latest", "d217-installed2:latest")}
    seen_try: dict = {}

    def look(n, link):
        if link.rec.compose:
            seen_try["project"] = link.rec.compose["project"]
            seen_try["during"] = dk("image", "ls", "--filter", f"reference={link.rec.compose['project']}-*", "--format",
                                    "{{.Repository}}:{{.Tag}} {{.ID}}").stdout.split("\n")
            if n == 1:
                seen_try["labels"] = dk("image", "inspect", "--format", "{{json .Config.Labels}}",
                                        link.rec.compose["project"] + "-web").stdout.strip()
    try:
        df = f"FROM {PYB}\nCMD [{q}echo{q}, {q}HIJACKED-BY-TRY{q}]\n"
        t, link, said, seen = drive(world, tmp_path / "i0", "d217-img0", "services:\n  web:\n    build: ./b\n"
                                    "    image: d217-installed:latest\n" + SLEEP,
                                    [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "echo", "ran"]],
                                    extra={"b/Dockerfile": df}, after=look)
        t.close()
        t2, link2, said2, seen2 = drive(world, tmp_path / "i1", "d217-img1", "services:\n  web2:\n    build:\n"
                                        "      context: ./b\n      tags: [" + q + "d217-installed2:latest" + q + "]\n",
                                        [["compose", "up", "-d", "--build"]], extra={"b/Dockerfile": df})
        t2.close()
        after = {tag: img_id(tag) for tag in before}
        left = dk("image", "ls", "--filter", f"reference={seen_try.get('project')}-*", "-q").stdout.split()
        print(f"[d217 live6] (3) build + image: up exit {seen[0].get('exit')}, exec {str(seen[1].get('output')).strip()!r}; "
              f"the try's own image while it ran: {seen_try.get('during')}; left after it ended: {left}", flush=True)
        print(f"[d217 live6] (3) the try's image labels: {seen_try.get('labels')}", flush=True)
        print(f"[d217 live6] (3) build.tags: {str(seen2[0].get('said'))[:200]}", flush=True)
        print(f"[d217 live6] (3) the images before {before} after {after}", flush=True)
        assert seen[0].get("exit") == 0 and "ran" in str(seen[1].get("output"))
        assert any(str(seen_try.get("project")) + "-web" in row for row in seen_try.get("during") or [])
        assert after == before and left == []
        assert seen2[0].get("ok") is False and "build.tags" in str(seen2[0].get("said"))
        for tag in before:
            assert dk("run", "--rm", "--network", "none", tag).stdout.strip() == "ORIGINAL"
    finally:
        for tag in ("d217-installed:latest", "d217-installed2:latest"):
            dk("image", "rm", "-f", tag)


def test_4_an_app_cant_name_the_walls_own_networks_and_they_stay_internal(world, tmp_path, untouched):
    seen_net: dict = {}

    def look(n, link):
        if n == 1 and link.rec.compose:
            inner = "pp-" + link.rec.pkg_id + "-inner"
            seen_net["internal"] = dk("network", "inspect", inner, "--format", "{{.Internal}}").stdout.strip()
    t, link, said, seen = drive(world, tmp_path / "n0", "d217-net0", "services:\n  web:\n    image: " + PY + "\n" + SLEEP +
                                "    networks: [pp-d217-net0-inner]\nnetworks:\n  pp-d217-net0-inner:\n"
                                "    attachable: true\n    enable_ipv6: true\n", [["compose", "up", "-d"]])
    print(f"[d217 live6] (4) naming the wall's network: {str(seen[0].get('said'))[:200]}", flush=True)
    assert seen[0].get("ok") is False and "a name the wall keeps for its own" in str(seen[0].get("said"))
    t.close()
    t, link, said, seen = drive(world, tmp_path / "n1", "d217-net1", "services:\n  web:\n    image: " + PY + "\n" + SLEEP,
                                [["compose", "up", "-d"]], after=look)
    print(f"[d217 live6] (4) an ordinary try: up exit {seen[0].get('exit')}; its inner network internal: "
          f"{seen_net.get('internal')}", flush=True)
    assert seen[0].get("exit") == 0 and seen_net.get("internal") == "true"
    t.close()
