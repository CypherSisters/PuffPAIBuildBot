"""X23: the zone's path DENY rules hold straight against the broker, with Toolsmith's own zone check (the port) allowing
everything. A place that waits for her Yes is still the port's to ask about, never refused here."""

from __future__ import annotations

import sys

import pytest

from puffpai_core.zone3 import toolsmith_zone as tz
from toolsmith_fakes import FIXTURES, World, script


def _checked_try(w):
    from toolsmith_fakes import make_venv
    b = w.build_with_yes([{"name": "Hello Page", "full_name": "example/hello-page"}])
    link = w.link(b["id"])
    opened = link.try_open(b["jobs"][0]["id"], "github:example/hello-page")
    assert link.try_download(opened["try_id"])["ok"]
    assert link.try_check(opened["try_id"])["ok"]
    make_venv(link, opened["try_id"])
    return b, link, opened["try_id"], w.host.trials.get(b["id"], opened["try_id"])


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")
def test_the_broker_refuses_a_vault_path_even_behind_a_zone_that_allows_it(tmp_path, state):
    w = World(tmp_path, state)                 # the plain fake zone allows everything
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    vault = state / "vault"
    vault.mkdir(parents=True, exist_ok=True)
    secret = vault / "never-read.txt"
    secret.write_text("not for a try", encoding="utf-8")
    try:
        _b, link, try_id, rec = _checked_try(w)
        said = tz.refused_line(tz.VAULT)
        ran = script(link, try_id, "peek.py", "import sys\nprint(open(sys.argv[1]).read())\n", args=[str(secret)])
        assert not ran["ok"] and "exit" not in ran and ran["said"] == said, ran       # it never started
        for request in ({"program": "python", "args": ["peek.py", str(secret)]},
                        {"program": "python", "args": ["peek.py", str(vault)]},
                        {"program": "python", "args": ["peek.py", "--in=" + str(secret)]}):
            direct = rec.broker.run(request)                                          # the broker alone, no zone
            assert direct.get("refused") and direct["said"] == said, (request, direct)
        assert rec.broker.start({"program": "python", "args": ["peek.py", str(secret)]}, None,
                                rec.logs / "x.log").get("refused")
        # An ordinary argument still runs: the broker refuses only what the zone denies outright.
        ok = script(link, try_id, "hi.py", "print('hi')\n", args=["plain-word"])
        assert ok["ok"], ok
    finally:
        w.host.stop(timeout=10)


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
@pytest.mark.skipif(sys.platform != "win32", reason="job objects are Windows only")
def test_a_place_that_waits_for_her_yes_is_not_refused_by_the_broker(tmp_path, state):
    w = World(tmp_path, state)
    w.ports.fixture_repo = FIXTURES / "toolsmith" / "hello-page"
    outside = tmp_path / "somewhere-else.txt"
    outside.write_text("x", encoding="utf-8")
    try:
        _b, _link, _try_id, rec = _checked_try(w)
        assert tz.check(f"python peek.py {outside}", folder=str(rec.folder), kind="command").verdict == "ask"
        assert link_ok(_link, _try_id, outside)
    finally:
        w.host.stop(timeout=10)


def link_ok(link, try_id, path):
    got = script(link, try_id, "peek.py", "import sys\nprint(len(open(sys.argv[1]).read()))\n", args=[str(path)])
    return got.get("ok") is True
