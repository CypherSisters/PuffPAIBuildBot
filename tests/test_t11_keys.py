"""D174: a key reaches exactly the apps whose Yes card named it, with no extra step, and nothing else.

A real Core (``create_app`` + ``wire_core``): the real routes, vault, consent store, Drawbridge, Package Manager and
Steward. Only the program start is a stand-in (``jobs.Job.spawn``): it starts nothing and keeps, per app, which watched
names were in the environment Steward gave it and a hash of each value, never the value. Keys are canaries
(``z1kit.canary_key``); a test compares hashes only, so no assertion can print a key.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import types
from pathlib import Path

import pytest

from conftest import FIXTURES, FakeMachine, wait_for, yes
from puffpai_core.api import create_app
from puffpai_core.api.app import wire_core
from puffpai_core.consent import shown
from puffpai_core.steward import jobs
from puffpai_core.zone1 import archivist as archivist_mod
from z1kit import canary_key, every_byte_under

PIN = "Tq7#mz2Lp!"                                  # a made-up test PIN (tests/z1kit.py), nobody's real one
KEY, NEW_KEY = "DEMO_API_KEY", "DEMO_NEW_KEY"
WATCH = (KEY, NEW_KEY)


def _h(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class _Job:
    contained = True

    def __init__(self) -> None:
        self.proc = types.SimpleNamespace(poll=lambda: None)
        self.up = True

    def alive(self) -> bool:
        return self.up

    def terminate(self) -> bool:
        self.up = False
        return True

    def close(self) -> None:
        pass

    def pids(self) -> list[int]:
        return []


@pytest.fixture
def world(state, monkeypatch):
    seen: dict[str, dict[str, str]] = {}
    starts: dict[str, int] = {}

    def spawn(argv, cwd, env, log=None, stdin=None):
        pid = Path(cwd).name
        seen[pid] = {n: _h(env[n]) for n in WATCH if n in env}     # a hash of each value, never the value
        starts[pid] = starts.get(pid, 0) + 1
        return _Job()
    monkeypatch.setattr(jobs.Job, "spawn", spawn)
    app = create_app(state, port=18419)
    core = wire_core(app)
    core.app = app
    z = app.extensions["puffpai.zone3"]
    dev = {"Authorization": "Bearer " + core.tokens.issue_device("Test laptop")}
    client = app.test_client()
    assert client.post("/v1/vault/setup", json={"pin": PIN}, headers=dev).status_code == 201
    archivist_mod.for_state(state, core.bus).vault.machine = FakeMachine()     # never real DPAPI in a test
    w = types.SimpleNamespace(app=app, core=core, client=client, dev=dev, seen=seen, starts=starts, state=state,
                              a=archivist_mod.for_state(state, core.bus))
    yield w
    core.steward.stop_all(remember=False)
    z.stop()


def _pkg(tmp_path, pid: str, keys: list[str], version: str = "1.0.0") -> Path:
    folder = tmp_path / "src" / pid
    if not folder.exists():
        shutil.copytree(FIXTURES / "hello-tool", folder)
    m = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    m.update(id=pid, name=pid.replace("-", " ").title(), version=version)
    m["needs"] = {"hosts": [], "keys": [{"name": k, "why": "For this test."} for k in keys]}
    (folder / "puffpai.json").write_text(json.dumps(m), encoding="utf-8")
    return folder


def _install(w, folder: Path) -> dict:
    staged = w.core.packages.add(str(folder))
    done = yes(w.core, staged)
    assert done["status"] == "installed", done
    return staged


def _save(w, name: str, value: str):
    return w.client.put(f"/v1/vault/secrets/{name}", json={"value": value}, headers=w.dev)    # the window's {value}


def _got(w, pid: str, name: str, value: str) -> bool:
    return w.seen.get(pid, {}).get(name) == _h(value)


def _has(w, pid: str, name: str) -> bool:
    return name in w.seen.get(pid, {})


def _view(w) -> dict:
    r = w.client.get("/v1/vault/app-keys", headers=w.dev)
    assert r.status_code == 200
    return r.json


def test_a_key_saved_the_way_the_window_saves_it_reaches_the_app_her_yes_named_it_for(world, tmp_path):
    """The dead end: before D174 this key, saved with {value} only, never reached the app (nothing ticked it)."""
    w = world
    key = canary_key()
    assert _save(w, KEY, key).status_code == 201
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    assert w.core.registry.get("keyed-app")["status"] == "running"
    ok = _got(w, "keyed-app", KEY, key)
    assert ok, "the key her Yes card named did not reach the app at its start"
    assert key.encode() not in every_byte_under(Path(w.state))


def test_the_card_names_each_key_and_says_where_it_goes(world, tmp_path):
    w = world
    staged = w.core.packages.add(str(_pkg(tmp_path, "keyed-app", [KEY])))
    lines = shown.view(staged["card"])["lines"]
    assert f"Keys it uses: {KEY}. Each is kept in your vault and given to this app when it starts" in lines
    assert not w.a.app_keys()                                          # nothing allowed before her Yes


def test_an_app_whose_card_did_not_name_the_key_never_gets_it(world, tmp_path):
    w = world
    key = canary_key()
    _save(w, KEY, key)
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    _install(w, _pkg(tmp_path, "other-app", []))
    assert not _has(w, "other-app", KEY)
    assert w.a.inject("other-app", [KEY]) == {}                        # even if it asks by name
    assert w.a.app_keys() == {"keyed-app": {KEY: True}}
    with pytest.raises(archivist_mod.Refused):                         # a switch never adds an app
        w.a.set_app_key("other-app", KEY, True)
    r = w.client.put(f"/v1/vault/app-keys/other-app/{KEY}", json={"on": True}, headers=w.dev)
    assert r.status_code == 409 and w.a.inject("other-app", [KEY]) == {}
    w.a.vault.set_unattended(KEY, True)                                # ticked (D27) still means only paired apps
    w.a.lock()
    assert w.a.inject("other-app", [KEY]) == {}
    ok = w.a.inject("keyed-app", [KEY]).get(KEY) == key
    assert ok, "a ticked key did not reach its paired app before the PIN"


def test_app_first_then_the_key_is_saved_and_the_app_restarts_with_it(world, tmp_path):
    w = world
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    assert not _has(w, "keyed-app", KEY)
    app = [x for x in _view(w)["apps"] if x["id"] == "keyed-app"][0]
    assert app["needs"] == [KEY] and app["waiting_pin"] is False      # "Needs a key: DEMO_API_KEY" on its card
    key = canary_key()
    r = _save(w, KEY, key)
    assert r.status_code == 201 and r.json["restarted"] == ["keyed-app"]
    assert wait_for(lambda: _got(w, "keyed-app", KEY, key), timeout_s=30)
    assert [x for x in _view(w)["apps"] if x["id"] == "keyed-app"][0]["needs"] == []
    assert key not in r.get_data(as_text=True)


def test_removing_the_app_removes_its_pairs(world, tmp_path):
    w = world
    _save(w, KEY, canary_key())
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    assert "keyed-app" in w.a.app_keys()
    assert w.core.packages.remove("keyed-app", keep_data="delete")["removed"] is True
    assert "keyed-app" not in w.a.app_keys() and w.a.inject("keyed-app", [KEY]) == {}


def test_an_update_asking_for_a_new_key_needs_a_new_yes(world, tmp_path):
    from puffpai_core import app_keys
    w = world
    _save(w, KEY, canary_key())
    new = canary_key()
    _save(w, NEW_KEY, new)
    folder = _pkg(tmp_path, "keyed-app", [KEY])
    first = _install(w, folder)
    _pkg(tmp_path, "keyed-app", [KEY, NEW_KEY], version="1.1.0")
    up = w.core.packages.update("keyed-app")
    assert up["what_changed"]["keys"]["added"] == [NEW_KEY]
    assert f"New keys it asks for: {NEW_KEY}. Your Yes lets this app use them too." in shown.view(up["card"])["lines"]
    assert w.a.inject("keyed-app", [NEW_KEY]) == {}                    # before her Yes on the update card
    # an update that keeps the old Yes (a system part's quiet update) adds no new name
    row = dict(w.core.registry.get("keyed-app"), yes_record=first["consent_id"])
    newer = json.loads((folder / "puffpai.json").read_text(encoding="utf-8"))
    assert app_keys.approved(w.core.consent, row, newer) == [KEY]
    assert yes(w.core, up)["status"] == "installed"
    assert w.a.app_keys()["keyed-app"] == {KEY: True, NEW_KEY: True}
    ok = _got(w, "keyed-app", NEW_KEY, new)
    assert ok, "the new key did not reach the app after her Yes on the update card"


def test_a_locked_vault_gives_nothing_and_the_app_waits_for_her_pin(world, tmp_path):
    w = world
    key = canary_key()
    _save(w, KEY, key)
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    assert w.client.post("/v1/vault/lock", headers=w.dev).status_code == 200
    w.core.steward.restart("keyed-app")
    assert not _has(w, "keyed-app", KEY) and "keyed-app" in w.core.steward.waiting_pin
    log = w.core.steward.log_path("keyed-app").read_text(encoding="utf-8")
    assert "Waiting for your PIN: " + KEY in log and key not in log
    view = _view(w)
    assert view["vault"] == "locked" and [x for x in view["apps"] if x["id"] == "keyed-app"][0]["waiting_pin"] is True
    before = w.starts["keyed-app"]
    assert w.client.post("/v1/vault/unlock", json={"method": "pin", "secret": PIN}, headers=w.dev).status_code == 200
    assert wait_for(lambda: w.starts["keyed-app"] > before and _got(w, "keyed-app", KEY, key), timeout_s=30)


def test_her_switch_takes_a_key_away_from_one_app(world, tmp_path):
    w = world
    key = canary_key()
    _save(w, KEY, key)
    _install(w, _pkg(tmp_path, "keyed-app", [KEY]))
    _install(w, _pkg(tmp_path, "second-app", [KEY]))
    used = [k for k in _view(w)["keys"] if k["name"] == KEY][0]
    assert used["saved"] is True and {a["id"] for a in used["apps"] if a["on"]} == {"keyed-app", "second-app"}
    r = w.client.put(f"/v1/vault/app-keys/keyed-app/{KEY}", json={"on": False}, headers=w.dev)
    assert r.status_code == 200 and r.json["restarted"] == ["keyed-app"]
    assert wait_for(lambda: w.starts["keyed-app"] >= 2 and not _has(w, "keyed-app", KEY), timeout_s=30)
    w.core.steward.restart("second-app")
    ok = _got(w, "second-app", KEY, key)
    assert ok, "taking the key from one app took it from another"
    # her choice stays across an unlock: the unlock's check never turns it back on
    w.a.lock()
    assert w.client.post("/v1/vault/unlock", json={"method": "pin", "secret": PIN}, headers=w.dev).status_code == 200
    assert w.a.app_keys()["keyed-app"] == {KEY: False}
    assert w.client.put(f"/v1/vault/app-keys/keyed-app/{KEY}", json={"on": "yes"}, headers=w.dev).status_code == 400
