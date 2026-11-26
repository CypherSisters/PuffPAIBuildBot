"""D217 LIVE, round ten: a try's forced-pull build FROM a small public image on ghcr.io passes when its proxy lets
exactly the sign-in host the Core grants for that app (``docker_parts.try_registries``), and fails without it. The
live harness's proxy stands in for the Bridge (the Bridge's own grant path is ``test_t11_d217_r10.py``, on a real
Bridge). d217 names only; Docker listed before and after (images by id)."""

from __future__ import annotations

import pytest

import test_d214_recipe_live as d214
from test_t11_d217_live import PY, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
BASE = "ghcr.io/containerd/busybox:1.36"
COMPOSE = "services:\n  web:\n    build: ./b\n    command: [sleep, " + q + "600" + q + "]\n"
DOCKERFILE = f"FROM {BASE}\nRUN echo D217-BUILT-FROM-GHCR > /built\n"


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_a_ghcr_build_passes_with_exactly_the_granted_sign_in_host(world, tmp_path, untouched, proxy, monkeypatch):
    from puffpai_core.zone3.toolsmith import docker_parts as dp
    (tmp_path / "probe" / "b").mkdir(parents=True)
    (tmp_path / "probe" / "compose.yaml").write_text(COMPOSE, encoding="utf-8")
    (tmp_path / "probe" / "b" / "Dockerfile").write_text(DOCKERFILE, encoding="utf-8")
    granted = dp.try_registries(tmp_path / "probe", "compose.yaml")["hosts"]
    assert granted == ["ghcr.io"]
    # without the grant (the harness's proxy lets only the package registries): the forced pull can't sign in
    t, link, said, seen = drive(world, tmp_path / "a", "d217-ghcr0", COMPOSE, [["compose", "up", "-d", "--build"]],
                                extra={"b/Dockerfile": DOCKERFILE})
    t.close()
    out0 = str(seen[0].get("output"))
    print(f"[d217 live9] without the grant: up exit {seen[0].get('exit')}: "
          f"{[ln for ln in out0.splitlines() if 'ghcr.io' in ln][-1:]}", flush=True)
    assert seen[0].get("exit") not in (0, None)
    # with exactly what the Core grants this app
    monkeypatch.setattr(d214, "ALLOWED", d214.ALLOWED | set(granted))
    before = len(proxy.asked)
    t, link, said, seen = drive(world, tmp_path / "b", "d217-ghcr1", COMPOSE,
                                [["compose", "up", "-d", "--build"], ["compose", "exec", "-T", "web", "cat", "/built"]],
                                extra={"b/Dockerfile": DOCKERFILE})
    t.close()
    asked = sorted(set(proxy.asked[before:]))
    print(f"[d217 live9] with the grant: up exit {seen[0].get('exit')}; the build reads "
          f"{str(seen[1].get('output')).strip()!r}; the proxy was asked for {asked}", flush=True)
    assert seen[0].get("exit") == 0 and "D217-BUILT-FROM-GHCR" in str(seen[1].get("output"))
    assert asked in (["ghcr.io"], ["auth.docker.io", "ghcr.io"])     # the stand-in now passes Docker Hub too
