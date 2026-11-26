"""D212, round three of an independent verifier: the start sweep removed ANOTHER bot's live try box when the two bot
folders shared a name. Every bot now has its own random install id (``install_id``), on every Docker thing BuildBot
makes, and every removal by label needs it to match. Also: the sweep runs in the background under one deadline, a try's
box waits for it, and a Yes on a try's own card whose try is gone says so."""

from __future__ import annotations

import json
import secrets
import shutil
import subprocess
import threading
import time

import pytest

from puffpai_core import install_id
from puffpai_core.zone3 import docker_labels, docker_wall
from puffpai_core.zone3.toolsmith_host import try_box
from test_i18e_check_again import _world
from toolsmith_fakes import World


# -- the install id ---------------------------------------------------------------------------------------------------
def test_each_bot_gets_its_own_random_id_made_once_and_kept(tmp_path):
    a, b = tmp_path / "one" / "buildbot", tmp_path / "two" / "buildbot"          # the same folder name
    ida, idb = install_id.get(a), install_id.get(b)
    assert len(ida) == 32 and int(ida, 16) >= 0 and ida != idb
    install_id._cache.clear()
    assert install_id.get(a) == ida and install_id.peek(a) == ida            # kept: the same after a restart
    assert json.loads(install_id.path(a).read_text(encoding="utf-8"))["id"] == ida
    assert "buildbot" not in ida and str(a) not in install_id.path(a).read_text(encoding="utf-8")


def test_a_copied_bot_folder_gets_a_new_id(tmp_path):
    a = tmp_path / "one" / "buildbot"
    ida = install_id.get(a)
    copy = tmp_path / "copy" / "buildbot"
    shutil.copytree(a, copy)
    install_id._cache.clear()
    assert install_id.peek(copy) == "" and install_id.get(copy) != ida
    assert install_id.get(a) == ida


def test_peek_never_makes_one(tmp_path):
    assert install_id.peek(tmp_path / "x") == "" and not install_id.path(tmp_path / "x").exists()


# -- on every label set BuildBot makes, except an app's named Compose volumes -----------------------------------------
def test_the_wall_puts_the_install_id_on_containers_networks_and_builds_never_on_a_data_volume():
    model = {"services": {"web": {"image": "x/web", "build": "."}}, "volumes": {"data": {}}}
    text = docker_wall.render("lab", model, "http://u:p@127.0.0.1:8421", bot="b", install="0123456789abcdef0123456789abcdef")
    lines = [ln for ln in text.splitlines() if "labels:" in ln]
    volume_line = text.split("volumes:")[-1]
    assert sum("com.puffpai.install" in ln for ln in lines) >= 4                 # the app, its build, the gate, networks
    assert "com.puffpai.install" not in volume_line
    assert "com.puffpai.install" in docker_wall.build_labels("lab", model, bot="b", install="0123456789abcdef0123456789abcdef")


def test_a_box_labels_carry_the_install_id(tmp_path):
    (tmp_path / "packages" / "boxy").mkdir(parents=True)
    box = try_box.Box(tmp_path / "packages" / "boxy", "boxy", 18555, "http://ts-x:s3cret-cred@127.0.0.1:8421", bot="b",
                      install="0123456789abcdef0123456789abcdef", build="20261113-010101-aaaaaa")
    got = " ".join(box._labels("try"))
    assert "com.puffpai.install=0123456789abcdef0123456789abcdef" in got and "com.puffpai.build=20261113-010101-aaaaaa" in got


# -- every removal by label needs the install id ----------------------------------------------------------------------
class Docker:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def __call__(self, args, **kw):
        self.calls.append(list(args[1:]))
        joined = " ".join(args[1:])
        out = ""
        if "--format" in args:
            kind = "container" if joined.startswith("ps") else joined.split()[0]
            from d217_docker_fake import render                   # D217: rows as the format asks; ID = name here
            out = "\n".join(render(args[-1], {"ID": n, "Names": n, "Name": n}, {"com.puffpai.install": i})
                            for k, n, i in self.rows if k == kind)
        return subprocess.CompletedProcess(args, 0, out, "")


def test_the_sweep_names_the_install_id_and_with_none_removes_nothing():
    d = Docker([])
    assert try_box.remove_try_boxes("buildbot", "", runner=d) == [] and d.calls == []
    try_box.remove_try_boxes("buildbot", "aa" * 16, runner=d)
    assert d.calls and all(f"label={docker_labels.INSTALL}={'aa' * 16}" in " ".join(c) for c in d.calls)


def test_box_sweep_takes_its_own_and_an_older_versions_never_another_bots(tmp_path):
    mine, other = "aa" * 16, "bb" * 16
    d = Docker([("container", "ppbox-boxy-gate", mine), ("container", "ppbox-boxy-page", other),
                ("network", "ppbox-boxy-in", ""), ("network", "ppbox-boxy-out", other), ("volume", "ppbox-boxy-venv", mine)])
    (tmp_path / "packages" / "boxy").mkdir(parents=True)
    box = try_box.Box(tmp_path / "packages" / "boxy", "boxy", 18555, "http://ts-x:s3cret-cred@127.0.0.1:8421", bot="b",
                      install=mine, runner=d)
    box.sweep()
    removed = [c for c in d.calls if "--format" not in c]
    assert ["rm", "-f", "ppbox-boxy-gate"] in removed and ["network", "rm", "ppbox-boxy-in"] in removed
    assert ["volume", "rm", "-f", "ppbox-boxy-venv"] in removed
    assert ["rm", "-f", "ppbox-boxy-page"] not in removed and ["network", "rm", "ppbox-boxy-out"] not in removed


def test_the_listing_says_whose_each_item_is():
    mine, other = "aa" * 16, "bb" * 16

    def runner(args, **kw):
        sub = args[1]
        if sub == "ps":
            out = "\n".join([f"c1\trunning\tbuildbot\tp\ttry\t1\t{mine}", f"c2\trunning\tbuildbot\tp\ttry\t1\t{other}",
                             "c3\texited\tbuildbot\tp\ttry\t1\t"])
        else:
            out = ""
        return subprocess.CompletedProcess(args, 0, out, "")
    code, lines = docker_labels.listing(runner=runner, docker="docker", install=mine)
    text = "\n".join(lines)
    assert "c1  running  (try, this bot)" in text and "c2  running  (try, another bot with this name)" in text
    assert "c3  exited  (try, from an older version)" in text


# -- the start sweep: in the background, under one deadline, and a try waits for it ------------------------------------
def test_with_docker_hung_the_start_is_not_held_and_the_sweep_keeps_its_deadline(tmp_path, state, monkeypatch):
    monkeypatch.setattr(try_box, "SWEEP_S", 1.5)
    w = _world(tmp_path, state)
    seen = []

    def hung(args, **kw):
        seen.append(kw.get("timeout"))
        time.sleep(min(float(kw.get("timeout") or 60), 30))
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))

    def engine(timeout=20):
        seen.append(timeout)
        return ""                                             # it answers once, then every call hangs
    w.ports.box_engine = engine
    w.ports.box_runner = hung
    t0 = time.monotonic()
    w.host.settle_after_restart()
    assert time.monotonic() - t0 < 0.5                       # the Core is not held
    assert w.host.box_sweep.wait(5)
    assert time.monotonic() - t0 < 1.5 + 1.0                  # one deadline for all of it
    assert all(x is None or x <= 1.5 for x in seen)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_trys_box_waits_for_the_start_sweep(tmp_path, state, monkeypatch):
    from test_d193_try_box import FakeDocker, _open, world  # noqa: F401
    w = World(tmp_path, state)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("print('hi')\n")
    w.ports.fixture_repo = repo
    w.ports.proxy_env = lambda name, subject, phase="install": {"HTTPS_PROXY": "http://ts-x:s3cret-cred@127.0.0.1:8421"}
    d = FakeDocker()
    w.ports.box_engine = lambda: ""
    w.ports.box_runner = d
    try:
        b, rec = _open(w, box=True)
        w.host.box_sweep.clear()                              # a start sweep running
        threading.Timer(0.6, w.host.box_sweep.set).start()
        t0 = time.monotonic()
        w.host.trials.check(rec)
        assert time.monotonic() - t0 >= 0.5 and rec.box is not None
    finally:
        w.host.stop(timeout=10)


# -- a Yes on a try's own card whose try is gone ----------------------------------------------------------------------
def test_a_yes_on_a_try_card_whose_try_is_gone_says_so(tmp_path, state):
    w = World(tmp_path, state)
    store = w.core.consent
    card = {"title": "Let Toolsmith try this app?", "try_hold": {"name": "noter", "lines": ["x"]}}
    cid = store.request({"kind": "package", "target": "toolsmith-build-aaaaaa.holds-0"}, card, False)
    owner = {"Authorization": "Bearer " + w.core.tokens.issue_device("laptop")}
    sha = store.get(cid)["card_sha"]
    r = w.app.test_client().post(f"/v1/consent/{cid}/answer", json={"answer": "yes", "card_sha": sha}, headers=owner)
    assert r.status_code == 409 and r.get_json()["error"] == "That try has ended, so nothing was done."
    assert store.get(cid)["status"] == "expired"


# -- two bots with the SAME folder name, with real Docker ---------------------------------------------------------------
def _left(prefix):
    out = {}
    for kind, args in (("containers", ["ps", "-a", "--format", "{{.Names}}"]), ("networks", ["network", "ls", "--format", "{{.Name}}"]),
                       ("volumes", ["volume", "ls", "--format", "{{.Name}}"])):
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
        out[kind] = [n for n in r.stdout.split() if n.startswith(prefix)]
    return out


def _bot(tmp_path, parent, name):
    from test_d193_try_box import URL
    w = World(tmp_path / (parent + "-tmp"), tmp_path / parent / name)
    repo = tmp_path / (parent + "-repo")
    repo.mkdir()
    (repo / "app.py").write_text("print('hi')\n")
    w.ports.fixture_repo = repo
    w.ports.proxy_env = lambda n, subject, phase="install": {"HTTPS_PROXY": URL}
    w.ports.box_engine = lambda: ""
    return w


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_two_bots_with_the_same_folder_name_with_real_docker(tmp_path):
    if try_box.engine():
        pytest.skip("Docker is not answering here")
    name = f"d212same{secrets.token_hex(3)}"
    pkg = f"d212live{secrets.token_hex(3)}"
    a, b = _bot(tmp_path, "botA", name), _bot(tmp_path, "botB", name)
    copied = f"d212copied{secrets.token_hex(3)}"
    try:
        st = a.host.settings()
        job = {"name": "Notes", "does": "keeps notes", "sample_ask": "What did I note?"}
        bb = a.host.store.create("notes", [job], st)
        a.host.store.set_plan(bb["id"], {"jobs": [{**job, "plan": {"candidates": [
            {"name": pkg, "full_name": "example/" + pkg, "runtime": "python", "source": "github"}]}}]}, {**st, "box": True}, "")
        a.host.store.change(bb["id"], lambda x: x.update(yes={"given": True, "consent_id": "c", "sha": x["plan_sha"]}))
        bb = a.host.store.read(bb["id"])
        t = a.host.trials.open(bb["id"], bb["jobs"][0]["id"], "github:example/" + pkg)
        rec = a.host.trials.get(bb["id"], t["try_id"])
        assert a.host.trials.download(rec)["ok"]
        a.host.trials.check(rec)
        assert rec.box is not None and rec.box.is_up
        prefix = rec.box.prefix
        before = _left(prefix)
        assert before["containers"] and before["networks"] and before["volumes"]
        # a container that copied A's labels but not its install id (an older version, or another bot)
        made = subprocess.run(["docker", "create", "--name", copied, "--label", "com.puffpai.buildbot=1", "--label",
                               f"com.puffpai.bot={name}", "--label", "com.puffpai.try=1", "--label", "com.puffpai.package=x",
                               docker_wall.GATE_IMAGE, "-V"], capture_output=True, text=True, timeout=60)
        assert made.returncode == 0, made.stderr
        assert install_id.get(a.state) != install_id.get(b.state)
        b.host.settle_after_restart()                         # bot B starts: same folder name, its own install id
        assert b.host.box_sweep.wait(30)
        assert _left(prefix) == before and rec.box.is_up       # A's live box is untouched
        assert _left(copied)["containers"] == [copied]          # no install id: never the start sweep's
        a.host.settle_after_restart()                         # A's own next start takes A's (no try outlives its Core)
        assert a.host.box_sweep.wait(30)
        assert _left(prefix) == {"containers": [], "networks": [], "volumes": []}
    finally:
        subprocess.run(["docker", "rm", "-f", copied], capture_output=True)
        left = _left(f"ppbox-{pkg}")
        for n in left["containers"]:
            subprocess.run(["docker", "rm", "-f", n], capture_output=True)
        for n in left["networks"]:
            subprocess.run(["docker", "network", "rm", n], capture_output=True)
        for n in left["volumes"]:
            subprocess.run(["docker", "volume", "rm", "-f", n], capture_output=True)
        a.host.stop(timeout=10)
        b.host.stop(timeout=10)
