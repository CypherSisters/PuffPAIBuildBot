"""D227 (the owner's test 12: "my buildbot still wasnt actually indexing any of the materails that we had downloaded. or at
least it said it wasnt"): when a knowledge fetch ends an index pass starts by itself, in the background, one at a time;
the Knowledge page and chat say the same numbers, name what could not be read with its reason, and say plainly when
search by meaning has no model. No network: recorded answers (``test_i11_knowledge``) and stand-in model servers."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from puffpai_core.zone1 import fetched, folders, meaning
from puffpai_core.zone1.folders import Library, index_view
from test_i11_knowledge import wizard_plans, GOAL, real_core, _two_article_sources  # noqa: F401
from toolsmith_fakes import answer_parts

META = {"url": "https://en.wikipedia.org/wiki/Pergola", "revision": 1, "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/", "credit": "Text from Wikipedia.",
        "title": "Pergola", "topic": "garden design", "fetched_at": "2026-11-15T10:00:00+00:00", "source": "wikipedia"}


class _NoServer:
    """The model server is off: never this computer's real Ollama."""

    def models(self):
        raise OSError("connection refused")


class _Server:
    def __init__(self, names=()):
        self.names = list(names)

    def models(self):
        return [{"name": n} for n in self.names]


@pytest.fixture(autouse=True)
def _no_model_server(monkeypatch):
    from puffpai_core.zone2 import models
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: _NoServer())
    monkeypatch.setattr(meaning, "provider", lambda state: None)       # search by words only: no vectors job


def _wait(cond, s=20.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _idle(state):
    return _wait(lambda: not index_view(state)["running"] and not folders.SCAN_LOCK.locked())


def _fetch(app, core, host):
    """Her Yes on a plan with knowledge, and the build run to its end (2 articles and 1 book per topic, 2 topics)."""
    app.extensions["puffpai.zone3"].bridge.open()
    wizard_plans(host)                         # D233: the knowledge leg of the setup wizard's own build
    b = host.plan(GOAL, [{"name": "Vendor list", "does": "Keeps wedding vendors"}])
    cid = b["consent"]["id"]
    answer_parts(core.consent, host, b["id"], "no")
    core.consent.answer(cid, "yes", "tap", by="owner", card_sha=core.consent.get(cid)["card_sha"])
    return host.start(b["id"], cid)["knowledge_run"]


def _device(app, core):
    return {"Authorization": f"Bearer {core.tokens.issue_device('laptop')}"}


# -- 1. a fetch that ends starts a pass, with no search ----------------------------------------------------------------
def test_a_fetch_that_ends_starts_an_index_pass_with_no_search(real_core, state, monkeypatch):
    app, core, host, ports, web = real_core
    monkeypatch.setattr(type(ports), "knowledge_index", lambda self, path: "the vault keeper is not here yet")
    passes = []
    real_scan = Library.scan
    monkeypatch.setattr(Library, "scan", lambda self: passes.append(1) or real_scan(self))
    run = _fetch(app, core, host)
    assert len(run["items"]) == 6 and not any(i["indexed"] for i in run["items"])     # not read in as they came
    assert _wait(lambda: passes) and _idle(state)
    v = index_view(state)
    assert v["files"] == 6 and v["made_of"]["fetched"] == 6 and v["not_read"] == 0
    assert v["last_finished"] and v["last_new"] == 6                     # that pass read them
    # One pass, the fetch's own: nothing here searched through chat's scanning search (the build's own library check
    # uses Library.search, which only reads the index).
    assert len(passes) == 1


def test_a_fetch_read_in_as_it_came_is_searchable_at_its_end_and_the_pass_finds_nothing_new(real_core, state):
    app, core, host, ports, web = real_core
    run = _fetch(app, core, host)
    assert all(i["indexed"] for i in run["items"])
    assert _wait(lambda: index_view(state)["last_finished"]) and _idle(state)
    v = index_view(state)
    assert (v["files"], v["made_of"]["fetched"], v["last_new"]) == (6, 6, 0)


# -- 2. while it runs, and after: the page route and chat say the same numbers ----------------------------------------------
def test_while_a_pass_runs_the_page_and_chat_say_how_far_and_after_it_the_counts_include_them(core, state, monkeypatch):
    from puffpai_core.api.groups.knowledge import index_said
    from puffpai_core.wiring import knowledge_search
    for k in range(3):
        fetched.save(state, "wikipedia", f"pergola-{k}", f"Pergola {k}. Arbors frame the aisle.", dict(META, title=f"Pergola {k}"))
    gate, held = threading.Event(), threading.Event()
    real = Library.scan_file

    def slow(self, p):
        if p.name.startswith("pergola-1"):
            held.set()
            gate.wait(20)
        return real(self, p)
    monkeypatch.setattr(Library, "scan_file", slow)
    client, device = core.app.test_client(), _device(core.app, core)
    first = client.get("/v1/knowledge/index", headers=device).json        # the first look after start asks for a pass
    assert first["running"] is True
    assert held.wait(20)
    page = client.get("/v1/knowledge/index", headers=device).json
    assert page["running"] is True and page["of"] == 3 and page["done"] == 1 and page["files"] == 1
    said = knowledge_search(core).status()
    assert said.startswith("Indexing now: 1 of 3 files checked. 1 file can be searched so far.")
    assert said == index_said(page)
    gate.set()
    assert _idle(state)
    page = client.get("/v1/knowledge/index", headers=device).json
    assert page["running"] is False and page["files"] == 3 and page["made_of"]["fetched"] == 3
    said = knowledge_search(core).status()
    assert said == index_said(page)
    assert said.startswith("Indexing is done for now. 3 files can be searched. That is 3 from books and downloads your bot fetched.")


def test_chat_search_knowledge_carries_the_same_status_as_the_page(core, state):
    from puffpai_core.api.groups.knowledge import index_said
    fetched.save(state, "wikipedia", "pergola", "Pergolas and arbors frame the aisle.", META)
    client, device = core.app.test_client(), _device(core.app, core)
    client.get("/v1/knowledge/index", headers=device)
    assert _idle(state)
    owner = {"Authorization": f"Bearer {core.tokens.issue_owner_key()}"}
    r = client.post("/v1/chat/tool", json={"tool": "search_knowledge", "args": {"query": "pergolas"}}, headers=owner)
    assert r.status_code == 200, r.json
    page = client.get("/v1/knowledge/index", headers=device).json
    got = r.json if "indexed" in r.json else r.json.get("result", r.json)
    assert got["indexed"] == index_said(page) and "1 file can be searched" in got["indexed"]


# -- 3. a file that cannot be read is named, with its reason ----------------------------------------------------------------
def test_a_file_that_cannot_be_read_is_counted_and_named_with_its_reason(core, state):
    from puffpai_core.api.groups.knowledge import index_said
    data = state / "data" / "My files"
    data.mkdir(parents=True)
    (data / "notes.txt").write_text("Plant the roses in March.", encoding="utf-8")
    (data / "photo.txt").write_bytes(b"\x89PNG\x00\x00\x00binary" * 50)
    client, device = core.app.test_client(), _device(core.app, core)
    client.get("/v1/knowledge/index", headers=device)
    assert _idle(state)
    page = client.get("/v1/knowledge/index", headers=device).json
    assert page["files"] == 1 and page["not_read"] == 1
    assert page["not_read_files"] == [{"name": "photo.txt", "reason": "This looks like a binary file, so it wasn't indexed."}]
    said = index_said(page)
    assert "1 file could not be read, so it is not searchable (photo.txt: This looks like a binary file, so it wasn't indexed)." in said


# -- 4. search by meaning with no model: one plain line, never "0 indexed" -------------------------------------------------------
@pytest.mark.parametrize("server, line", [
    (_Server(["qwen3.5:9b"]), "Search by meaning: on, but qwen3-embedding:0.6b is not on this computer, so search finds words only."),
    (_NoServer(), "The rest are read after the model server is running again, the next time you search."),
])
def test_no_embedding_model_says_so_in_one_plain_line_and_words_are_still_indexed(core, state, monkeypatch, server, line):
    from puffpai_core.api.groups.knowledge import index_said, index_status
    from puffpai_core.zone2 import embedder, models
    embedder.save(state, on=True)
    monkeypatch.setattr(models, "runtime", lambda state_dir=None: server)
    fetched.save(state, "wikipedia", "pergola", "Pergolas and arbors frame the aisle.", META)
    index_status(state)
    assert _idle(state)
    said = index_said(index_status(state))
    assert "1 file can be searched" in said and said.endswith(line)


# -- 5. two fetches ending close together: one pass at a time, the second remembered -----------------------------------------
def test_passes_asked_for_close_together_never_overlap_and_the_last_ask_is_kept(state, monkeypatch):
    now, most, runs = [0], [0], []
    lock = threading.Lock()
    first_in = threading.Event()
    go = threading.Event()

    def scan(self):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        runs.append(1)
        first_in.set()
        go.wait(20)
        with lock:
            now[0] -= 1
        return {}
    monkeypatch.setattr(Library, "scan", scan)
    lib = Library(None, state)
    lib.scan_soon()
    assert first_in.wait(20)
    assert index_view(state)["running"] is True
    lib.scan_soon()                                      # a second fetch ends while the first pass runs
    lib.scan_soon()                                      # and a third: one more pass covers both
    go.set()
    assert _wait(lambda: str(state) not in folders._PASSES)
    assert runs == [1, 1] and most[0] == 1
    assert index_view(state)["running"] is False


def test_the_fetch_end_asks_for_a_pass_through_the_port_and_a_missing_port_is_no_harm(monkeypatch):
    from puffpai_core.zone3.toolsmith_host import knowledge as kmod
    asked = []

    class Host:
        ports = type("P", (), {"knowledge_index_all": lambda self: asked.append(1)})()
    kmod.Fetcher(Host())._index_all()
    assert asked == [1]

    class Bare:
        ports = object()
    kmod.Fetcher(Bare())._index_all()                     # an older Ports: nothing, and no error


# -- 6. after a restart: the first status read picks up what was fetched and not read -------------------------------------------
def test_after_a_restart_the_first_status_read_picks_up_unread_fetched_files_and_later_reads_only_read(core, state, monkeypatch):
    for k in range(2):
        fetched.save(state, "wikipedia", f"arbor-{k}", f"Arbor {k}. Roses climb it.", dict(META, title=f"Arbor {k}"))
    assert index_view(state)["files"] == 0                # fetched while the Core was stopped: not read yet
    asked = []
    real = Library.scan_soon
    monkeypatch.setattr(Library, "scan_soon", lambda self: asked.append(1) or real(self))
    client, device = core.app.test_client(), _device(core.app, core)
    client.get("/v1/knowledge/index", headers=device)
    assert _idle(state)
    page = client.get("/v1/knowledge/index", headers=device).json
    assert page["files"] == 2 and page["made_of"]["fetched"] == 2
    client.get("/v1/knowledge/index", headers=device)
    assert asked == [1]                                   # only the first look asks


def test_the_route_still_answers_only_her_devices(core):
    client = core.app.test_client()
    assert client.get("/v1/knowledge/index").status_code == 401
    package = {"Authorization": f"Bearer {core.tokens.issue_package_token('x')}"}
    assert client.get("/v1/knowledge/index", headers=package).status_code == 403
    assert str(Path(core.state)) not in folders._LOOKED   # a refused read asks for nothing
