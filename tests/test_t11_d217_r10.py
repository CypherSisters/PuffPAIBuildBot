"""D217, round ten: a try's build reaches the sign-in host of exactly the registries its own files name (from the data
file, confirmed live), only while it runs and only hosts her tries card shows; an unknown registry is refused in plain
words. Fakes and a real Bridge; real Docker is ``test_t11_d217_live9.py``."""

from __future__ import annotations

import json

import pytest

from puffpai_core.zone3.bridge import build_target
from puffpai_core.zone3.toolsmith import docker_parts as dp
from z3helpers import zone

BID = "20261114-120000-0a0b0c"
DOCKER_HUB = ["auth.docker.io", "production.cloudflare.docker.com", "registry-1.docker.io"]


@pytest.fixture(autouse=True)
def _no_keyring(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")


def app_with(tmp_path, compose: str, dockerfile: str = "") -> object:
    folder = tmp_path / "d217-app"
    folder.mkdir()
    (folder / "compose.yaml").write_text(compose, encoding="utf-8")
    if dockerfile:
        (folder / "Dockerfile").write_text(dockerfile, encoding="utf-8")
    return folder


# -- the data file ----------------------------------------------------------------------------------------------------

def test_the_data_file_lists_exact_hosts_and_shows_every_one_it_grants():
    for reg, row in dp.REGISTRIES.items():
        assert row["downloads"] and all("*" not in h and "/" not in h for h in row["downloads"]), reg
        assert set(row["token"]) <= set(row["downloads"]), reg            # nothing granted the card does not name
        assert row.get("checked"), reg
    assert set(dp.REGISTRIES) >= {"docker.io", "ghcr.io", "quay.io", "lscr.io", "gcr.io", "mcr.microsoft.com",
                                  "registry.gitlab.com", "public.ecr.aws"}
    assert dp.SIGN_IN_HOSTS == ["auth.docker.io", "gcr.io", "ghcr.io", "gitlab.com", "public.ecr.aws", "quay.io"]
    assert dp.REGISTRIES["lscr.io"]["token"] == ["ghcr.io"] and dp.REGISTRIES["mcr.microsoft.com"]["token"] == []


# -- what a try's files name ----------------------------------------------------------------------------------------

def test_an_app_naming_ghcr_and_quay_gets_exactly_their_sign_in_hosts(tmp_path):
    folder = app_with(tmp_path, "services:\n  web:\n    build: .\n  db:\n    image: quay.io/prometheus/busybox:latest\n",
                      "FROM ghcr.io/containerd/busybox:1.36\nCOPY --from=lscr.io/linuxserver/baseimage-alpine:3.20 / /x\n")
    got = dp.try_registries(folder, "compose.yaml")
    assert sorted(got["hosts"]) == ["ghcr.io", "quay.io"] and got["unknown"] == []


def test_nothing_is_granted_for_a_registry_the_app_does_not_name(tmp_path):
    folder = app_with(tmp_path, "services:\n  web:\n    build: .\n", "FROM gcr.io/distroless/static:latest\n")
    assert dp.try_registries(folder, "compose.yaml") == {"hosts": ["gcr.io"], "unknown": [], "digest": []}
    folder2 = tmp_path / "two"
    folder2.mkdir()
    (folder2 / "compose.yaml").write_text("services:\n  web:\n    image: mcr.microsoft.com/oss/kubernetes/pause:3.6\n",
                                          encoding="utf-8")
    assert dp.try_registries(folder2, "compose.yaml") == {"hosts": [], "unknown": [], "digest": []}      # mcr: no sign-in


def test_a_build_from_an_unknown_registry_is_refused_in_plain_words(tmp_path):
    folder = app_with(tmp_path, "services:\n  web:\n    build: .\n",
                      "FROM registry.d217-unknown.example/team/app:1\n")
    got = dp.try_registries(folder, "compose.yaml")
    assert got == {"hosts": [], "unknown": ["registry.d217-unknown.example"], "digest": []}
    assert dp.UNKNOWN_REGISTRY.format(registry=got["unknown"][0]) == (
        "This app builds from an image on registry.d217-unknown.example, which BuildBot does not know, so it was not "
        "tried.")
    parts = dp.parts(folder, "compose.yaml")
    assert "registry.d217-unknown.example" in parts["hosts"] and "registry.d217-unknown.example" not in parts["token_hosts"]


def test_an_image_from_an_unknown_registry_is_not_refused(tmp_path):
    """Docker itself pulls an image: (outside the Bridge, named on the card): only a build asks through the Bridge."""
    folder = app_with(tmp_path, "services:\n  web:\n    image: registry.d217-unknown.example/x:1\n")
    assert dp.try_registries(folder, "compose.yaml") == {"hosts": [], "unknown": [], "digest": []}


# -- the Bridge: exactly those hosts, only while the try runs, only what the card shows --------------------------------

def _plan_yes(z, bid):
    covers = {"build": bid, "plan_sha": "a" * 64, "install_hosts": DOCKER_HUB,
              "registry_hosts": [h for h in dp.SIGN_IN_HOSTS if h != "auth.docker.io"]}
    card = z.consents.ask("package", build_target(bid), covers, bound={"plan_sha": "a" * 64})
    return z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])


def _allowed(z, host):
    return z.bridge.allowed(f"pkg:{build_target(BID)}", host, phase="install").verdict == "allow"


def test_the_bridge_grants_exactly_the_named_registries_while_the_try_runs(state):
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, BID)
    z.bridge.open_build(BID, plan_consent=rec["consent_id"], installs=True)
    assert not _allowed(z, "ghcr.io") and not _allowed(z, "quay.io")             # her Yes alone grants none of them
    assert _allowed(z, "auth.docker.io")                                           # Docker Hub's, as before
    got = z.bridge.open_registries(BID, ["ghcr.io", "quay.io", "evil.example"], rec, holder="t1")
    assert got == ["ghcr.io", "quay.io"]                                           # never a host the card does not show
    assert _allowed(z, "ghcr.io") and _allowed(z, "quay.io")
    assert not _allowed(z, "gitlab.com") and not _allowed(z, "public.ecr.aws") and not _allowed(z, "evil.example")
    assert z.bridge.allowed(f"pkg:{build_target(BID)}", "ghcr.io", phase="run").verdict != "allow"
    assert z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="t1") == ["ghcr.io"]         # again: no second grant
    assert len([g for g in z.bridge.posture()["grants"] if g.get("host") == "ghcr.io"]) == 1
    assert z.bridge.close_registries(BID, ["ghcr.io", "quay.io", "auth.docker.io"], rec, holder="t1") == 2
    assert not _allowed(z, "ghcr.io") and _allowed(z, "auth.docker.io")           # the plan's own stay
    z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="t1")
    z.bridge.end_build(BID)
    assert not _allowed(z, "ghcr.io")                                              # the build's end closes them too
    assert z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="t1") == []                   # not running: nothing


def test_no_tries_yes_or_another_build_grants_nothing(state):
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, BID)
    z.bridge.open_build(BID, plan_consent=rec["consent_id"], installs=False)
    assert z.bridge.open_registries(BID, ["ghcr.io"], rec, holder="t1") == []
    other = "20261114-120000-111111"
    z.bridge.open_build(other)
    assert z.bridge.open_registries(other, ["ghcr.io"], rec, holder="t1") == []
    z.bridge.end_build(other)
    z.bridge.end_build(BID)


# -- the card shows them --------------------------------------------------------------------------------------------

def test_the_tries_card_and_her_yes_card_show_the_sign_in_hosts():
    from puffpai_core.consent import shown
    from puffpai_core.zone3.toolsmith_host import store
    job = {"n": 1, "name": "Notes", "plan": {"reuse": None, "candidates": [
        {"name": "notes", "url": "https://github.com/x/notes", "runtime": "docker", "tries_in": "docker"}]}}
    regs = [h for h in dp.SIGN_IN_HOSTS if h != "auth.docker.io"]
    cards = store.part_cards([job], {"where": "local"}, envelope={"registry_hosts": regs})
    lines = " ".join(cards["tries"]["lines"])
    assert all(h in lines for h in regs) and "only for a registry the app's own files name" in lines
    view = shown.view({"scope": {"kind": "package", "target": build_target(BID)},
                       "covers": {"install_hosts": DOCKER_HUB, "registry_hosts": regs}})
    assert any(ln.startswith("Sign-in places of Docker registries") and "ghcr.io" in ln for ln in view["lines"])


# -- the try --------------------------------------------------------------------------------------------------------

@pytest.fixture
def world(tmp_path, state):
    from toolsmith_fakes import FIXTURES, World
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    yield w
    w.host.stop(timeout=10)


def _try_with(world, compose, dockerfile):
    from test_toolsmith_loop import make_try
    from d217_docker_fake import Docker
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
def test_a_try_from_an_unknown_registry_is_refused_before_docker(world):
    t, rec = _try_with(world, "services:\n  web:\n    build: .\n", "FROM registry.d217-unknown.example/x:1\n")
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv == [] and said.startswith("This app builds from an image on registry.d217-unknown.example")


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_try_opens_its_registries_and_closes_them_at_its_end(world, monkeypatch):
    from puffpai_core.zone3.toolsmith_host import known_bad
    calls: list = []

    class B:
        def open_registries(self, bid, hosts, rec, *, holder):
            calls.append(("open", bid, list(hosts)))
            return list(hosts)

        def close_registries(self, bid, hosts, rec, *, holder):
            calls.append(("close", bid, list(hosts)))
            return len(hosts)
    monkeypatch.setattr(known_bad, "_plan_record", lambda host, bid: {"consent_id": "c1"})
    monkeypatch.setattr(world.ports, "zone3", lambda: type("Z", (), {"bridge": B()})(), raising=False)
    t, rec = _try_with(world, "services:\n  web:\n    build: .\n  db:\n    image: quay.io/prometheus/busybox:latest\n",
                       "FROM ghcr.io/containerd/busybox:1.36\n")
    argv, said = world.host.trials._compose(rec, ["up", "-d", "--build"])
    assert argv and not said, said
    world.host.trials._compose(rec, ["ps"])                                        # already open: asked once
    opens = [c for c in calls if c[0] == "open"]                                  # once, in either order
    assert len(opens) == 1 and opens[0][1] == rec.build_id and sorted(opens[0][2]) == ["ghcr.io", "quay.io"]
    world.host.trials.stop_started(rec)
    assert calls[-1][:2] == ("close", rec.build_id) and sorted(calls[-1][2]) == ["ghcr.io", "quay.io"]
    assert rec.registry_hosts == []
