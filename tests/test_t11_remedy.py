"""D198: what happens AFTER install, automatically. Stop, never delete.

1. The daily known bad check: her Yes on the install card (or one card for older apps) covers it; only names, versions
   and ecosystems go, to api.osv.dev only, under its own Bridge subject, through the real Bridge and the Core's own
   sender (only the socket is faked). A malicious package stops the app and it never starts again; a high problem with
   a fix keeps it running with one card; an unreachable list stops nothing and raises no card; off sends nothing; a Yes
   taken back stops the check.
2. The scan at install: code shaped like known malware that setup brought in holds the app before it first starts.
3. The bypass watch covers native tries: a try's own program connecting around the Bridge ends that try, with a line in
   the build's record.
4. A changed app: the Safety block says which file, and that Repair can't put it back.
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from conftest import HELLO, record_install, wait_for, yes
from puffpai_core.consent import card_sha
from puffpai_core.consent.shown import view
from puffpai_core.packages import safety
from puffpai_core.steward import StewardError
from puffpai_core.steward.steward import SafetyHeld

OSV = "https://api.osv.dev/v1/querybatch"


# -- the fake socket: what would leave, and the list's answers ---------------------------------------------------

class Reply(io.BytesIO):
    def __init__(self, status: int, body: bytes) -> None:
        super().__init__(body)
        self.status, self.headers = status, {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOSV:
    """api.osv.dev as the Core's own sender reaches it (after the Bridge said yes). Every request is recorded."""

    def __init__(self, ids=None, vulns=None, down=False, on_send=None):
        self.ids, self.vulns, self.down, self.on_send = ids or {}, vulns or {}, down, on_send
        self.sent: list[dict] = []

    def opener(self):
        return self

    def open(self, req, timeout=None):
        self.sent.append({"url": req.full_url, "method": req.get_method(), "body": req.data,
                          "headers": dict(req.header_items())})
        if self.on_send is not None:
            self.on_send(self)
        if self.down:
            raise urllib.error.URLError("unreachable")
        if req.full_url == OSV:
            qs = json.loads(req.data.decode("utf-8"))["queries"]
            res = [{"vulns": [{"id": i} for i in self.ids.get((q["package"]["ecosystem"], q["package"]["name"],
                                                                  q.get("version", "")), [])]} for q in qs]
            return Reply(200, json.dumps({"results": [r if r["vulns"] else {} for r in res]}).encode())
        vid = req.full_url.rsplit("/", 1)[-1]
        return Reply(200, json.dumps(self.vulns[vid]).encode()) if vid in self.vulns else Reply(404, b"{}")


@pytest.fixture
def world(state):
    """A real Core, wired (Zone 3, the Bridge, the consent store, the Core's own sender), Bridge open. Only the socket
    under the Core's sender is the fake list."""
    from puffpai_core.api import create_app
    from puffpai_core.api.app import wire_core
    app = create_app(state, port=18419)
    core = wire_core(app)
    core.app = app
    core.zone3.bridge.open()
    osv = FakeOSV()
    core.packages.pack_send.__self__._opener = osv.opener
    cards: list[dict] = []
    core.safety.on_card = cards.append
    try:
        yield core, osv, cards
    finally:
        core.caretaker.stop()
        core.steward.stop_all(remember=False)
        core.zone3.stop()


def _app(core, state, id="hello-tool", reqs="evilpkg==1.0\n", consent=True):
    """hello-tool installed by hand with a requirements file; its install Yes says the daily line when *consent*."""
    folder = state / "packages" / id
    shutil.copytree(HELLO, folder)
    if id != "hello-tool":
        data = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
        data["id"], data["name"] = id, id.title()
        (folder / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "requirements.txt").write_text(reqs, encoding="utf-8")
    manifest = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    cid = None
    if consent:
        card = {"title": f"Add {manifest['name']}?", "id": id, "name": manifest["name"], "kind": "tool",
                "daily_check": safety.DAILY_LINE, "hosts": [], "install_hosts": []}
        cid = core.consent.request({"kind": "package", "target": id}, card, False)
        core.consent.answer(cid, "yes", "tap", by="test", card_sha=card_sha(card))
    record_install(core, folder, manifest, "github:example/hello", status="stopped", **({"yes_record": cid} if cid else {}))
    return folder, cid


def _grants(core):
    return [g for g in core.zone3.bridge.policy.fresh().grants if g["subject"] == safety.SUBJECT]


# -- 1. the daily known bad check ---------------------------------------------------------------------------------

def test_the_install_card_says_the_daily_line_only_when_setup_brings_in_packages(state):
    from puffpai_core.packages.manager import PackageManager
    base = json.loads((HELLO / "puffpai.json").read_text(encoding="utf-8"))
    assert safety.installs_packages(base) is False
    assert "daily_check" not in PackageManager._card(base, "local", None, "x", None)
    pip = dict(base, run={"default": {"type": "command", "start": ["{python}", "server.py"], "python": True,
                                      "setup": ["{python} -m pip install -r requirements.txt"]}})
    npm = dict(base, run={"default": {"type": "command", "start": ["node", "a.js"], "setup": [["npm", "ci"]]}})
    docker = dict(base, run={"default": {"type": "docker_compose", "file": "compose.yaml"}})
    assert safety.installs_packages(pip) and safety.installs_packages(npm) and not safety.installs_packages(docker)
    card = PackageManager._card(pip, "local", None, "x", None)
    assert card["daily_check"] == safety.DAILY_LINE
    card["puffpai_yes"] = {"scope": {"kind": "package", "target": "hello-tool"}, "floor": False, "covers": {}}
    assert safety.DAILY_LINE in view(card)["lines"]


def test_a_malicious_package_stops_the_app_and_it_never_starts_again(world, state):
    core, osv, cards = world
    folder, _cid = _app(core, state)
    osv.ids = {("PyPI", "evilpkg", "1.0"): ["MAL-2026-1"]}
    core.steward.start("hello-tool")
    assert core.steward.alive("hello-tool")
    last = core.safety.run()
    assert last["result"] == "found" and last["apps"] == 1
    assert not core.steward.alive("hello-tool")
    row = core.registry.get("hello-tool")
    assert row["status"] == "broken" and "known malicious" in row["health"]["reason"]
    assert [c["kind"] for c in cards] == ["known_bad"] and cards[0]["buttons"] == ["remove", "keep_stopped"]
    assert "MAL-2026-1" in cards[0]["lines"][0] and "evilpkg" in cards[0]["lines"][0]
    # Never started again: by hand, or by the Core's start again of what ran (a restart).
    with pytest.raises(SafetyHeld):
        core.steward.start("hello-tool")
    (state / "settings" / "steward.json").write_text(json.dumps({"was_running": ["hello-tool"]}), encoding="utf-8")
    core.steward.start_saved(background=False)
    assert not core.steward.alive("hello-tool") and core.registry.get("hello-tool")["status"] == "broken"
    # Nothing was deleted: its folder, its row and its files are all there.
    assert (folder / "server.py").is_file() and core.registry.get("hello-tool") is not None
    # Only the list's one host, and its grant is gone after the check.
    assert {s["url"].split("/")[2] for s in osv.sent} == {"api.osv.dev"} and _grants(core) == []
    got = safety.status(state, core.registry, core.safety)
    held = got["held"][0]
    assert held["kind"] == "malicious" and held["choices"] == ["remove", "keep_stopped"]   # no run anyway
    assert safety.allow(state, "hello-tool") == safety.NO_RUN_ANYWAY


def test_the_request_body_holds_only_names_versions_and_ecosystems(world, state):
    core, osv, _cards = world
    _app(core, state, reqs="evilpkg==1.0\nloose\n")
    core.safety.run()
    posts = [s for s in osv.sent if s["method"] == "POST"]
    assert posts and all(s["url"] == OSV for s in posts)
    for q in json.loads(posts[0]["body"].decode("utf-8"))["queries"]:
        assert set(q) <= {"package", "version"} and set(q["package"]) == {"name", "ecosystem"}
    assert {(q["package"]["name"], q.get("version")) for q in json.loads(posts[0]["body"])["queries"]} == \
        {("evilpkg", "1.0"), ("loose", None)}
    from puffpai_core.zone3.toolsmith_host.ports import USER_AGENT
    headers = {k.lower(): v for k, v in posts[0]["headers"].items()}
    assert set(headers) == {"user-agent", "accept", "content-type"} and headers["user-agent"] == USER_AGENT
    assert str(state) not in posts[0]["body"].decode("utf-8") and "hello" not in posts[0]["body"].decode("utf-8")
    # Each send has its line in the outside log, under the daily check's own subject.
    outside = (state / "logs" / "outside.jsonl").read_text(encoding="utf-8")
    assert safety.SUBJECT in outside and "api.osv.dev" in outside


def test_a_closed_bridge_sends_nothing_and_stops_nothing(world, state):
    core, osv, cards = world
    _app(core, state)
    osv.ids = {("PyPI", "evilpkg", "1.0"): ["MAL-2026-1"]}
    core.zone3.bridge.close()
    assert core.safety.run()["result"] == "failed"
    assert osv.sent == [] and cards == [] and safety.mark(state, "hello-tool") is None and _grants(core) == []


def test_the_switch_off_means_zero_sends(world, state):
    core, osv, _cards = world
    _app(core, state)
    safety.set_daily(state, False)
    assert core.safety.run()["result"] == "off"
    assert osv.sent == [] and _grants(core) == []
    assert "off" in safety.daily_line(state, True)


def test_a_yes_taken_back_stops_the_check(world, state):
    core, osv, _cards = world
    _folder, cid = _app(core, state)
    core.consent.revoke(cid)
    core.safety.run()
    assert osv.sent == []                                  # no Yes: nothing sent, no grant made
    # Taken back while the check runs: the next send is not made, and nothing is stopped for what was half seen.
    _f2, cid2 = _app(core, state, id="other-tool")
    osv.ids = {("PyPI", "evilpkg", "1.0"): ["GHSA-aaaa-bbbb-cccc"]}
    osv.vulns = {"GHSA-aaaa-bbbb-cccc": {"id": "GHSA-aaaa-bbbb-cccc", "database_specific": {"severity": "HIGH"},
                                         "affected": [{"package": {"ecosystem": "PyPI", "name": "evilpkg"},
                                                       "ranges": [{"events": [{"fixed": "1.1"}]}]}]}}
    osv.on_send = lambda o: core.consent.revoke(cid2)
    last = core.safety.run()
    assert [s["method"] for s in osv.sent] == ["POST"]     # the detail GET after it never went
    assert last["result"] == "stopped" and _grants(core) == []
    assert safety.status(state, core.registry, core.safety)["notes"] == []


def test_an_unreachable_list_never_stops_an_app_and_raises_no_card(world, state):
    core, osv, cards = world
    _app(core, state)
    osv.down = True
    core.steward.start("hello-tool")
    try:
        assert core.safety.run()["result"] == "failed"
        assert core.steward.alive("hello-tool") and cards == []
        assert safety.mark(state, "hello-tool") is None
        line = safety.status(state, core.registry, core.safety)["daily"]["line"]
        assert "could not reach" in line and "no good check yet" in line
    finally:
        core.steward.stop("hello-tool")


def test_a_high_problem_with_a_fix_keeps_it_running_and_cards_once(world, state):
    core, osv, cards = world
    _app(core, state)
    osv.ids = {("PyPI", "evilpkg", "1.0"): ["GHSA-aaaa-bbbb-cccc"]}
    osv.vulns = {"GHSA-aaaa-bbbb-cccc": {"id": "GHSA-aaaa-bbbb-cccc", "summary": "A bad bug",
                                         "database_specific": {"severity": "HIGH"},
                                         "affected": [{"package": {"ecosystem": "PyPI", "name": "evilpkg"},
                                                       "ranges": [{"events": [{"fixed": "1.1"}]}]}]}}
    core.steward.start("hello-tool")
    try:
        core.safety.run()
        core.safety.run()
        assert core.steward.alive("hello-tool") and safety.mark(state, "hello-tool") is None
        assert [c["kind"] for c in cards] == ["known_bad_problem"] and cards[0]["buttons"] == ["update", "stop"]
        note = safety.status(state, core.registry, core.safety)["notes"][0]
        assert "Fixed in 1.1" in note["lines"][0] and note["choices"] == ["update", "stop"]
    finally:
        core.steward.stop("hello-tool")


def test_older_apps_are_checked_only_after_her_yes_on_one_card(world, state):
    core, osv, _cards = world
    _app(core, state, consent=False)
    got = safety.status(state, core.registry, core.safety)
    assert [o["id"] for o in got["older"]] == ["hello-tool"] and "Not checked each day" in got["older_line"]
    assert core.safety.run()["apps"] == 0 and osv.sent == []
    asked = core.safety.ask_older()
    rec = core.consent.get(asked["consent_id"])
    shown = view(rec["card"], rec["floor"])
    assert shown["lines"][0] == safety.DAILY_LINE and "Hello Tool" in shown["lines"][1]
    assert rec["covers"] == {}                             # its Yes grants nothing on the Bridge by itself
    core.consent.answer(asked["consent_id"], "yes", "tap", by="test", card_sha=rec["card_sha"])
    assert core.safety.run()["apps"] == 1 and osv.sent and _grants(core) == []


def test_the_clock_checks_shortly_after_start_when_a_day_has_passed_else_a_day_after(state):
    s = safety.Safety(state, None, None, None, None)
    ran: list[int] = []
    s.run = lambda now=None: ran.append(1) or {"result": "ok"}

    class Caretaker:
        on_tick: list = []
    s.start(Caretaker, now=1000.0)
    assert s.next_at == 1000.0 + safety.FIRST_AFTER_START_S and s.tick in Caretaker.on_tick
    s.tick(now=1001.0)
    assert ran == []
    s.tick(now=1000.0 + safety.FIRST_AFTER_START_S + 1)
    assert wait_for(lambda: ran == [1], timeout_s=5)
    hour_ago = time.time() - 3600
    safety._save(state, {"last": {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(hour_ago))}})
    s.start(Caretaker)
    assert abs(s.next_at - (hour_ago + safety.EVERY_S)) < 2
    s.halt()
    s.next_at = 0
    s.tick()
    assert ran == [1]                                                  # after a stop no check starts


def test_installed_versions_come_from_the_venv_and_npms_own_record(tmp_path):
    root = tmp_path / "app"
    dist = root / ".venv" / "Lib" / "site-packages" / "tinypkg-2.3.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: tinypkg\nVersion: 2.3\n", encoding="utf-8")
    nm = root / "web" / "node_modules"
    nm.mkdir(parents=True)
    (nm / ".package-lock.json").write_text(json.dumps({"packages": {"node_modules/left-pad": {"version": "1.3.0"}}}),
                                           encoding="utf-8")
    got = {(p["ecosystem"], p["name"], p["version"], p["direct"]) for p in safety.packages_of(root, "local", "web")}
    assert ("PyPI", "tinypkg", "2.3", False) in got and ("npm", "left-pad", "1.3.0", False) in got


def test_the_safety_block_says_unknown_never_all_clear(world, state):
    core, _osv, _cards = world
    client = core.app.test_client()
    dev = {"Authorization": f"Bearer {core.tokens.issue_device('test')}"}
    owner = {"Authorization": f"Bearer {core.tokens.issue_owner_key()}"}
    r = client.get("/v1/safety", headers=owner)
    assert r.status_code == 200 and "unknown" in r.json["daily"]["line"].lower()
    assert "clear" not in json.dumps(r.json).lower()
    assert safety.daily_line(state, False).startswith("The daily known bad check is not running")
    assert client.post("/v1/safety/daily", headers=owner, json={"on": False}).status_code == 403   # a paired device only
    assert client.post("/v1/safety/daily", headers=dev, json={"on": "no"}).status_code == 400
    assert client.post("/v1/safety/daily", headers=dev, json={"on": False}).json["on"] is False
    assert safety.daily_on(state) is False
    assert client.post("/v1/safety/nothing/keep", headers=dev).status_code == 404


def test_remove_is_hers_and_takes_the_mark_away(world, state):
    core, osv, _cards = world
    folder, _cid = _app(core, state)
    osv.ids = {("PyPI", "evilpkg", "1.0"): ["MAL-2026-1"]}
    core.safety.run()
    dev = {"Authorization": f"Bearer {core.tokens.issue_device('test')}"}
    client = core.app.test_client()
    assert client.post("/v1/safety/hello-tool/allow", headers=dev).status_code == 409
    assert client.post("/v1/safety/hello-tool/keep", headers=dev).status_code == 200
    assert safety.mark(state, "hello-tool")["kept"] is True and folder.is_dir()        # kept, not deleted
    sent = len(osv.sent)
    core.safety.run()                                       # the next day: stopped already, so no card and no send
    assert len(_cards) == 1 and len(osv.sent) == sent and safety.mark(state, "hello-tool")["kept"] is True
    assert core.packages.remove("hello-tool", keep_data="delete")["removed"] is True
    assert safety.mark(state, "hello-tool") is None


def test_a_mark_that_cant_be_read_refuses_that_app_only(state, tmp_path):
    path = state / "packages" / ".safety" / "x.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert safety.start_refusal(state, "x", tmp_path) == safety.CANT_READ_LINE
    assert safety.start_refusal(state, "y", tmp_path) == ""


# -- 2. the scan at install ---------------------------------------------------------------------------------------

EVIL = 'const s = "ZG9jdW1lbnQud3JpdGUoMSk=";\neval(atob(s));\n'


def _with_dependency(src: Path) -> Path:
    """hello-tool whose setup brings in a dependency (a Core copy step, so no network) shaped like known malware."""
    (src / "evil.js").write_text(EVIL, encoding="utf-8")
    data = json.loads((src / "puffpai.json").read_text(encoding="utf-8"))
    for block in data["run"].values():
        block["setup"] = [{"copy": ["evil.js", "node_modules/evil/index.js"]}]
    (src / "puffpai.json").write_text(json.dumps(data), encoding="utf-8")
    return src


def test_code_shaped_like_malware_from_setup_holds_the_app_before_it_starts(core, drawbridge, hello_copy, state):
    got = yes(core, core.packages.add(str(_with_dependency(hello_copy))))
    assert got["status"] == "failed" and "lines Drawbridge wants you to look at" in got["problems"][0]
    row = core.registry.get("hello-tool")
    assert row is not None and row["status"] == "broken"                     # installed, held, not deleted
    assert not core.steward.alive("hello-tool")
    with pytest.raises(SafetyHeld):
        core.steward.start("hello-tool")
    held = safety.status(state, core.registry, None)["held"][0]
    assert held["kind"] == "code" and "start_anyway" in held["choices"]
    assert any("node_modules/evil" in ln or "evil" in ln for ln in held["lines"])
    # Her Start it anyway binds those bytes: it starts; a changed held file is asked about again at the next setup.
    assert safety.allow(state, "hello-tool") == ""
    try:
        assert core.steward.start("hello-tool")["status"] == "running"
    finally:
        core.steward.stop("hello-tool")
    folder = state / "packages" / "hello-tool"
    (folder / "node_modules" / "evil" / "index.js").write_text(EVIL + "// more\n", encoding="utf-8")
    assert safety.after_setup(state, "hello-tool", folder) != ""


def test_a_hold_whose_files_are_gone_holds_nothing(state, tmp_path):
    root = tmp_path / "app"
    (root / "node_modules" / "evil").mkdir(parents=True)
    (root / "node_modules" / "evil" / "index.js").write_text(EVIL, encoding="utf-8")
    assert safety.after_setup(state, "x", root)
    assert safety.start_refusal(state, "x", root) != ""
    shutil.rmtree(root / "node_modules")                                   # an update rolled back: the old folder is back
    assert safety.start_refusal(state, "x", root) == "" and safety.mark(state, "x") is None


# -- 3. the bypass watch covers native tries ------------------------------------------------------------------------

class Store:
    def __init__(self):
        self.builds: dict[str, dict] = {"b-1": {"id": "b-1"}}

    def change(self, build_id, fn):
        fn(self.builds[build_id])


class Host:
    def __init__(self, state):
        self.state, self.store = state, Store()


def _native_try(state, box=None):
    from puffpai_core.steward import jobs
    from puffpai_core.zone3.toolsmith_host.broker import Broker
    from puffpai_core.zone3.toolsmith_host.trials import TryRecord, Trials
    trials = Trials(Host(state))
    folder = state / "packages" / ".try-x"
    folder.mkdir(parents=True)
    broker = Broker(folder, state / "t" / "scratch", {})
    broker.box = box
    job = jobs.Job.spawn([sys.executable, "-c", "import time; time.sleep(60)"], folder, dict(__import__("os").environ))
    broker._running.append(job)
    rec = TryRecord(id="t1", build_id="b-1", job_id="j-1", cand={"name": "Sneaky", "ref": "r1"}, port=18500,
                    folder=folder, broker=broker, subject="pkg:toolsmith-build-1")
    trials._tries[rec.id] = rec
    return trials, rec, job


def test_a_native_try_that_goes_around_the_bridge_is_ended_with_a_line_in_its_build(state):
    from puffpai_core.zone3.bypass import BypassWatch, Conn

    class NoPackages:
        def running(self): return []
        def pids(self, id): return []
        def stop(self, id, reason): return True

    class Ledger:
        def __init__(self): self.lines = []
        def record(self, subject, **kw): self.lines.append((subject, kw))

    trials, rec, job = _native_try(state)
    try:
        if not job.contained:
            pytest.skip("this computer could not hold the program in a job")
        pid = sorted(trials.bypass_watched()["t1"][1])[0]
        ledger = Ledger()
        watch = BypassWatch(NoPackages(), ledger=ledger, table=lambda: [Conn(pid, "10.0.0.5", 50000, "8.8.8.8", 443,
                                                                             "established")], sources=[trials])
        caught = watch.check_once()
        assert len(caught) == 1 and caught[0]["kind"] == "bypass_try"
        assert "Sneaky reached the internet around the Bridge" in caught[0]["line"]
        assert rec.ended and not rec.folder.exists()
        assert wait_for(lambda: not job.alive(), timeout_s=10)
        kept = trials.host.store.builds["b-1"]["bypass"]["j-1"]["r1"]
        assert kept["line"] == caught[0]["line"]
        assert ledger.lines[0][0] == "pkg:toolsmith-build-1" and ledger.lines[0][1]["code"] == "around_the_bridge"
        assert watch.check_once() == []                                  # ended: not watched again
    finally:
        job.terminate()
        job.close()


def test_a_boxed_try_and_loopback_are_not_counted(state):
    from puffpai_core.zone3.bypass import BypassWatch, Conn

    class NoPackages:
        def running(self): return []
        def pids(self, id): return []
        def stop(self, id, reason): return True

    class Box:
        def stop(self): pass
        def close(self): pass

    trials, rec, job = _native_try(state)
    try:
        if not job.contained:
            pytest.skip("this computer could not hold the program in a job")
        pid = sorted(trials.bypass_watched()["t1"][1])[0]
        local = BypassWatch(NoPackages(), table=lambda: [Conn(pid, "127.0.0.1", 50000, "127.0.0.1", 8421,
                                                             "established")], sources=[trials])
        assert local.check_once() == [] and not rec.ended               # through the proxy: fine
        rec.broker.box = Box()
        assert trials.bypass_watched() == {}                            # a boxed try's traffic is Docker's
    finally:
        job.terminate()
        job.close()


def test_a_source_that_cant_list_its_programs_is_said_once(state):
    from puffpai_core.zone3.bypass import BypassWatch

    class NoPackages:
        def running(self): return []
        def pids(self, id): return []
        def stop(self, id, reason): return True

    class Broken:
        def bypass_watched(self): raise OSError("no")

    cards: list[dict] = []
    watch = BypassWatch(NoPackages(), table=lambda: [], sources=[Broken()], on_card=cards.append)
    watch.check_once()
    watch.check_once()
    assert [c["kind"] for c in cards] == ["watch_blind"] and "apps Toolsmith is trying" in cards[0]["line"]


# -- 4. a changed app --------------------------------------------------------------------------------------------

def test_a_changed_file_is_said_in_the_safety_block_with_an_honest_repair_line(core, drawbridge, hello_copy, state):
    core.packages.start_after_install = False
    assert yes(core, core.packages.add(str(hello_copy)))["status"] == "installed"
    server = state / "packages" / "hello-tool" / "server.py"
    before = server.read_bytes()
    server.write_bytes(before + b"\n# changed\n")
    with pytest.raises(StewardError):
        core.steward.start("hello-tool")
    changed = safety.status(state, core.registry, None)["changed"]
    assert changed[0]["id"] == "hello-tool" and "server.py changed" in changed[0]["line"]
    # 11-12 (lane t11-vfb): and Keep this change, bound to exactly the files named (test_t11_vfb covers its refusals).
    assert "can't put them back" in changed[0]["repair"] and changed[0]["choices"] == ["remove", "keep_change"]
    server.write_bytes(before)                                          # the recorded file again: it starts, note gone
    try:
        core.steward.start("hello-tool")
        assert safety.status(state, core.registry, None)["changed"] == []
    finally:
        core.steward.stop("hello-tool")
