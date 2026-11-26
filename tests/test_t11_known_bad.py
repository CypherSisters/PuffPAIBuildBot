"""D195: before a try, what a found app pulls in is checked against the public known bad list (lane t11-knownbad).

The files are hostile input: read as data with caps, never run. Only public package names, exact versions and
ecosystems leave, to OSV and the registries, through the Core's own send and the Bridge. A malicious package refuses the
app; a high known problem, a look-alike name, a brand-new package or a list that can't be reached holds it for her Yes on
the job's one hold card; a lower-rated problem is a line on the card only.
"""

import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_i3b_bridge_cards import _fast
from test_toolsmith_main_e2e import MainPorts
from toolsmith_fakes import InlineRunner, Link, flask_transport
from z3helpers import zone
from puffpai_core.consent.shown import KNOWN_BAD_LEAD, view as card_view
from puffpai_core.zone3.bridge import build_target
from puffpai_core.zone3.toolsmith_host import ToolsmithHost, known_bad as kb
from puffpai_core.zone3.toolsmith_host import store

NOW = datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc)
OLD = "2015-01-01T00:00:00Z"
#: A detail only she has: it must never be in anything sent.
HERS = "Marisol Vega 555-12-3456"


def _vuln(vid, eco, name, *, sev="", fixed="", summary="A problem", cwe=(), aliases=()):
    rng = [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}] + ([{"fixed": fixed}] if fixed else [])}]
    return {"id": vid, "summary": summary, "aliases": list(aliases),
            "database_specific": {"severity": sev, "cwe_ids": list(cwe)} if sev or cwe else {},
            "affected": [{"package": {"ecosystem": eco, "name": name}, "ranges": rng}]}


class FakeLists:
    """OSV and the two registries, answering from tables; every send recorded as it would leave."""

    def __init__(self, ids=None, vulns=None, created=None, down=()):
        self.ids = ids or {}                  # (eco, name, version or "") -> [ids]
        self.vulns = vulns or {}              # id -> record
        self.created = created or {}          # (eco, name) -> first release ISO time (missing: OLD; None: not listed)
        self.down = set(down)                 # hosts that can't be reached
        self.sent: list[dict] = []

    def __call__(self, method, url, body, max_bytes):
        host = url.split("/")[2]
        self.sent.append({"method": method, "url": url, "body": body})
        if host in self.down:
            raise OSError("unreachable")
        if url == kb.OSV_BATCH:
            qs = json.loads(body.decode("utf-8"))["queries"]
            res = [{"vulns": [{"id": i, "modified": OLD} for i in self.ids.get(
                (q["package"]["ecosystem"], q["package"]["name"], q.get("version", "")), [])]} for q in qs]
            return 200, json.dumps({"results": [r if r["vulns"] else {} for r in res]}).encode()
        if url.startswith(kb.OSV_VULN):
            vid = url[len(kb.OSV_VULN):]
            return (200, json.dumps(self.vulns[vid]).encode()) if vid in self.vulns else (404, b"{}")
        if host == "pypi.org":
            name = url.split("/")[4]
            when = self.created.get(("PyPI", name), OLD)
            return (404, b"{}") if when is None else \
                (200, json.dumps({"releases": {"1.0": [{"upload_time_iso_8601": when}]}}).encode())
        if host == "registry.npmjs.org":
            name = url.split("/", 3)[3].replace("%2F", "/").replace("%2f", "/")
            when = self.created.get(("npm", name), OLD)
            return (404, b"{}") if when is None else (200, json.dumps({"time": {"created": when}}).encode())
        raise AssertionError(url)


def _app(root: Path, files: dict) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text) if isinstance(text, bytes) else p.write_text(text, encoding="utf-8")
    return root


def _run(folder, lists):
    found = kb.collect(folder)
    return kb.check(found["packages"], send=lists, now=NOW, unread=found["unread"], notes=found["notes"])


def _names(found):
    return {(p["ecosystem"], p["name"], p["version"]) for p in found["packages"]}


# -- 1. the files: hostile input, read as data only --------------------------------------------------------------------

def test_every_declared_file_is_read_as_data(tmp_path):
    app = _app(tmp_path / "app", {
        "requirements.txt": "# a comment\nflask==2.0.1  # pinned\nrequests[socks]>=2.0 ; python_version>'3'\n"
                            "-r more/base.txt\n-e git+https://example.com/x.git#egg=x\nhttps://example.com/y.whl\n"
                            "local @ file:///tmp/z\n--extra-index-url https://download.example.org/simple\n",
        "more/base.txt": "Django===4.2.1\n",
        "pyproject.toml": "[project]\nname='me'\ndependencies=['numpy==1.26.0', 'pandas']\n"
                          "[project.optional-dependencies]\nx=['rich==13.0.0']\n"
                          "[tool.poetry.dependencies]\npython='^3.11'\nclick='8.1.7'\nlocal={path='../x'}\n",
        "setup.cfg": "[options]\ninstall_requires =\n    attrs==23.1.0\n    six\n",
        "package.json": json.dumps({"name": "me", "dependencies": {"lodash": "4.17.15", "left": "npm:left-pad@1.3.0",
                                                                   "mine": "file:../mine", "gh": "user/repo"},
                                    "devDependencies": {"jest": "^29.0.0"}}),
        "package-lock.json": json.dumps({"lockfileVersion": 3, "packages": {
            "": {"name": "me"}, "node_modules/jest": {"version": "29.7.0"},
            "node_modules/@babel/core": {"version": "7.24.0"}, "node_modules/linked": {"link": True}}}),
    })
    found = kb.collect(app)
    got = _names(found)
    for want in [("PyPI", "flask", "2.0.1"), ("PyPI", "requests", ""), ("PyPI", "django", "4.2.1"),
                 ("PyPI", "numpy", "1.26.0"), ("PyPI", "pandas", ""), ("PyPI", "rich", "13.0.0"),
                 ("PyPI", "click", "8.1.7"), ("PyPI", "attrs", "23.1.0"), ("PyPI", "six", ""),
                 ("npm", "lodash", "4.17.15"), ("npm", "left-pad", "1.3.0"), ("npm", "jest", "29.7.0"),
                 ("npm", "@babel/core", "7.24.0")]:
        assert want in got, want
    names = {n for _e, n, _v in got}
    assert not names & {"x", "y", "local", "mine", "gh", "linked", "python", "me"}, names
    assert ("npm", "jest", "") not in got                     # its lock gives the exact version
    jest = next(p for p in found["packages"] if p["name"] == "jest")
    babel = next(p for p in found["packages"] if p["name"] == "@babel/core")
    assert jest["direct"] is True and babel["direct"] is False
    assert any("download.example.org" in n for n in found["notes"])
    assert found["unread"] == []


def test_setup_py_is_never_run_and_says_so(tmp_path):
    marker = tmp_path / "it-ran.txt"
    app = _app(tmp_path / "app", {"setup.py": f"open({str(marker)!r}, 'w').write('ran')\n"
                                              "from setuptools import setup\nsetup(install_requires=['evil'])\n"})
    found = kb.collect(app)
    assert not marker.exists() and found["packages"] == []
    assert found["notes"] == ["Its setup.py was not read: it is code, and reading it would mean running it."]


def test_broken_huge_and_deep_files_are_unread_never_a_crash(tmp_path):
    app = _app(tmp_path / "app", {
        "package.json": "{not json",
        "pyproject.toml": "[project\nname=",
        "setup.cfg": "no section header\n",
        "requirements.txt": "a" * (kb.MAX_FILE_BYTES + 10),
        "web/package.json": "[" * 100000 + "]" * 100000,
        "node_modules/evil/package.json": json.dumps({"dependencies": {"never": "1.0.0"}}),
        "tests/requirements.txt": "never-read==1.0\n",
    })
    found = kb.collect(app)
    unread = {u["file"]: u["why"] for u in found["unread"]}
    assert set(unread) == {"package.json", "pyproject.toml", "setup.cfg", "requirements.txt", "web/package.json"}
    assert unread["requirements.txt"] == "it is too big to read"
    assert found["packages"] == []
    report = kb.check(found["packages"], send=FakeLists(), now=NOW, unread=found["unread"])
    assert report["verdict"] == "hold" and report["count"] == 0
    assert "Could not read package.json (it could not be read), so the packages it names were not checked." in \
        [f["line"] for f in report["findings"]]


def test_an_include_outside_the_folder_and_odd_names_are_dropped(tmp_path):
    (tmp_path / "secret.txt").write_text("outside==9.9.9\n", encoding="utf-8")
    app = _app(tmp_path / "app", {"requirements.txt": "-r ../secret.txt\n-r requirements.txt\nok-name==1.0\n"
                                                      "b" + chr(0xE4) + "d==1.0\n'quoted'==1.0\nname;rm -rf==1\n",
                                  "package.json": json.dumps({"dependencies": {"../up": "1.0.0", "UPPER": "1.0.0",
                                                                               "a b": "1.0.0", "fine": "1.0.0 || 2"}})})
    got = _names(kb.collect(app))
    assert got == {("PyPI", "ok-name", "1.0"), ("PyPI", "name", ""), ("npm", "UPPER", "1.0.0"), ("npm", "fine", "")}


def test_a_linked_file_is_never_followed(tmp_path):
    outside = _app(tmp_path / "outside", {"requirements.txt": "followed==1.0\n"})
    app = tmp_path / "app"
    app.mkdir()
    try:
        (app / "requirements.txt").symlink_to(outside / "requirements.txt")
    except OSError:
        pytest.skip("this computer does not let a test make a link")
    found = kb.collect(app)
    assert found["packages"] == [] and found["unread"][0]["file"] == "requirements.txt"


def test_a_linked_folder_is_never_walked(tmp_path):
    import os
    outside = _app(tmp_path / "outside", {"package.json": json.dumps({"dependencies": {"followed": "1.0.0"}})})
    app = _app(tmp_path / "app", {"index.html": "hi"})
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(outside), str(app / "web"))
        else:
            os.symlink(outside, app / "web", target_is_directory=True)
    except OSError:
        pytest.skip("this account can't make links")
    try:
        assert kb.collect(app)["packages"] == []
    finally:
        (os.rmdir if os.name == "nt" else os.unlink)(app / "web")


# -- 2. the verdicts -----------------------------------------------------------------------------------------------------

def test_a_malicious_package_refuses_the_app_with_its_id(tmp_path):
    app = _app(tmp_path / "app", {"package.json": json.dumps({"dependencies": {"electorn": "^1.0.0"}})})
    lists = FakeLists(ids={("npm", "electorn", ""): ["GHSA-38hx-3542-8fh3", "MAL-2025-19413"]})
    report = _run(app, lists)
    assert report["verdict"] == "refuse"
    line = report["findings"][0]["line"]
    assert line == ("Not used: the package 'electorn' (npm) is on the public list of known malicious packages "
                    "(MAL-2025-19413).")
    assert kb.refusal("Some App", report) == "Some App: " + line


def test_a_github_malware_advisory_on_an_exact_version_refuses_too(tmp_path):
    app = _app(tmp_path / "app", {"package.json": json.dumps({"dependencies": {"crossenv": "1.0.1"}})})
    lists = FakeLists(ids={("npm", "crossenv", "1.0.1"): ["GHSA-c2m4-w5hm-vqjw"]},
                      vulns={"GHSA-c2m4-w5hm-vqjw": _vuln("GHSA-c2m4-w5hm-vqjw", "npm", "crossenv", sev="HIGH",
                                                          cwe=["CWE-506"], summary="crossenv is malware")})
    assert _run(app, lists)["verdict"] == "refuse"


def test_a_high_problem_in_the_exact_version_holds_with_the_fix_and_a_medium_one_warns(tmp_path):
    # 11-12 (lane t11-vfc item 10, the lead's decision, D195): a known problem never holds a try or an install by
    # itself. Every one is kept for the record ("detail"); the card gets ONE warn line for the app.
    app = _app(tmp_path / "app", {"requirements.txt": "jinja2==2.4.1\nmarkupsafe==1.0\n"})
    lists = FakeLists(
        ids={("PyPI", "jinja2", "2.4.1"): ["GHSA-high", "PYSEC-same"], ("PyPI", "markupsafe", "1.0"): ["GHSA-mid"]},
        vulns={"GHSA-high": _vuln("GHSA-high", "PyPI", "Jinja2", sev="HIGH", fixed="2.11.3", summary="Sandbox escape"),
               "PYSEC-same": {**_vuln("PYSEC-same", "PyPI", "jinja2", fixed="2.11.3"), "aliases": ["GHSA-high"]},
               "GHSA-mid": _vuln("GHSA-mid", "PyPI", "markupsafe", sev="MODERATE", fixed="2.0")})
    report = _run(app, lists)
    details = [f for f in report["findings"] if f["level"] == "detail"]
    warns = [f for f in report["findings"] if f["level"] == "warn"]
    assert report["verdict"] == "warn" and kb.hold_keys(report) == []
    assert len(details) == 2                                   # the PyPI copy of the same problem is kept once
    assert details[0]["line"] == "jinja2 2.4.1 has a known high problem (GHSA-high): Sandbox escape. Fixed in 2.11.3."
    assert details[1]["line"] == "markupsafe 1.0 has a known medium problem (GHSA-mid): A problem. Fixed in 2.0."
    assert [w["line"] for w in warns] == [
        "2 of its packages have known problems with fixes (for example jinja2 2.4.1, markupsafe 1.0)."]
    assert kb.card_lines(report) == [warns[0]["line"]]


def test_a_rating_from_the_cvss_vector_alone(tmp_path):
    assert kb.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert kb.cvss3_score("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N") == 7.5
    assert kb.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:C/C:L/I:L/A:N") == 6.4
    v = {"severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}]}
    assert kb.rating(v) == "high" and kb.rating({}) == ""


def test_a_look_alike_name_holds_in_her_words(tmp_path):
    # 11-12 (lane t11-vfc item 11, D195): a look-alike holds while it is young (its first release under
    # ESTABLISHED_DAYS ago); an established package of its own is no look-alike. Young here: 100 days.
    app = _app(tmp_path / "app", {"requirements.txt": "reqeusts==2.0\nrequests==2.31.0\n",
                                  "package.json": json.dumps({"dependencies": {"crossenv": "^1.0.0", "lodash": "^4"}})})
    young = (NOW - timedelta(days=100)).isoformat()
    report = _run(app, FakeLists(created={("PyPI", "reqeusts"): young, ("npm", "crossenv"): young}))
    lines = sorted(f["line"] for f in report["findings"] if f["kind"] == "look_alike")
    assert lines == ["The package 'crossenv' looks like the well known 'cross-env'. This is how fake packages trick people.",
                     "The package 'reqeusts' looks like the well known 'requests'. This is how fake packages trick people."]
    assert report["verdict"] == "hold"
    assert kb.look_alike("PyPI", "requests") == "" and kb.look_alike("npm", "lodash") == ""


def test_a_brand_new_package_holds_with_its_age(tmp_path):
    app = _app(tmp_path / "app", {"package.json": json.dumps({"dependencies": {"tiny-helper-xyz": "1.0.0"}})})
    lists = FakeLists(created={("npm", "tiny-helper-xyz"): (NOW - timedelta(days=3)).isoformat()})
    report = _run(app, lists)
    assert report["verdict"] == "hold"
    assert [f["line"] for f in report["findings"] if f["kind"] == "new"] == [
        "The package 'tiny-helper-xyz' is new: its first release on npm was 3 days ago. Fake packages are often new."]
    old = _run(app, FakeLists(created={("npm", "tiny-helper-xyz"): (NOW - timedelta(days=15)).isoformat()}))
    assert old["verdict"] == "pass" and kb.record_lines(old) == [
        "Checked against the known bad list on 2026-11-12: nothing found."]


def test_an_unreachable_list_holds_and_says_so(tmp_path):
    app = _app(tmp_path / "app", {"requirements.txt": "some-pkg-xyz==1.0\n"})
    report = _run(app, FakeLists(down={"api.osv.dev"}))
    assert report["verdict"] == "hold" and report["osv"] == "unreachable"
    assert kb.UNREACHABLE_LINE in [f["line"] for f in report["findings"]]
    assert kb.record_lines(report)[0] == "On 2026-11-12 the known bad list could not be checked for it."
    # 11-12 (lane t11-vfc item 8, the lead's decision, D195): an age that could not be read is one short warning
    # with a count, never a hold; only the known bad list itself out of reach holds.
    report = _run(app, FakeLists(down={"pypi.org"}))
    assert report["verdict"] == "warn" and report["osv"] == "answered"
    assert "How new 1 of its packages is could not be checked." in [f["line"] for f in report["findings"]]


def test_an_answer_cut_short_or_paged_past_its_limit_holds(tmp_path):
    app = _app(tmp_path / "app", {"requirements.txt": "some-pkg-xyz==1.0\n"})

    def paged(method, url, body, max_bytes):
        if url == kb.OSV_BATCH:
            return 200, json.dumps({"results": [{"vulns": [], "next_page_token": "more"}]}).encode()
        return FakeLists()(method, url, body, max_bytes)
    assert _run(app, paged)["osv"] == "unreachable"

    def huge(method, url, body, max_bytes):
        return 200, b"x" * max_bytes
    assert _run(app, huge)["verdict"] == "hold"


def test_lookups_past_the_time_budget_hold(tmp_path, monkeypatch):
    app = _app(tmp_path / "app", {"requirements.txt": "some-pkg-xyz==1.0\n"})
    monkeypatch.setattr(kb, "BUDGET_S", 0.0)
    lists = FakeLists()
    report = _run(app, lists)
    assert lists.sent == [] and report["verdict"] == "hold" and report["osv"] == "unreachable"


def test_nothing_declared_sends_nothing(tmp_path):
    lists = FakeLists()
    report = _run(_app(tmp_path / "app", {"index.html": "<p>hi</p>"}), lists)
    assert lists.sent == [] and report["verdict"] == "pass" and report["osv"] == "not_needed"
    assert kb.record_lines(report) == [
        "It names no public packages in its files, so nothing was checked against the known bad list."]


def test_exactly_these_bytes_leave(tmp_path):
    app = _app(tmp_path / "app", {"README.md": f"Made for {HERS}.\n",
                                  "requirements.txt": f"# owner: {HERS}\nflask==2.0.1\nunknown-pkg-xyz\n",
                                  "package.json": json.dumps({"name": "x", "description": HERS,
                                                              "dependencies": {"left-pad": "1.3.0"}})})
    lists = FakeLists(ids={("PyPI", "flask", "2.0.1"): ["GHSA-f"]},
                      vulns={"GHSA-f": _vuln("GHSA-f", "PyPI", "flask", sev="LOW")})
    _run(app, lists)
    batch = [s for s in lists.sent if s["url"] == kb.OSV_BATCH]
    assert len(batch) == 1 and batch[0]["method"] == "POST"
    body = json.loads(batch[0]["body"])
    assert list(body) == ["queries"]
    assert sorted(body["queries"], key=json.dumps) == sorted([
        {"package": {"name": "flask", "ecosystem": "PyPI"}, "version": "2.0.1"},
        {"package": {"name": "unknown-pkg-xyz", "ecosystem": "PyPI"}},
        {"package": {"name": "left-pad", "ecosystem": "npm"}, "version": "1.3.0"}], key=json.dumps)
    others = [s for s in lists.sent if s["url"] != kb.OSV_BATCH]
    assert all(s["method"] == "GET" and s["body"] is None for s in others)
    # 11-12 (lane t11-vfc item 8): PyPI's small release feed is asked first (it names only the package); this fake
    # answers it with no dates, so its JSON page follows.
    assert sorted(s["url"] for s in others) == ["https://api.osv.dev/v1/vulns/GHSA-f",      # flask: well known, no age
                                                "https://pypi.org/pypi/unknown-pkg-xyz/json",
                                                "https://pypi.org/rss/project/unknown-pkg-xyz/releases.xml",
                                                "https://registry.npmjs.org/left-pad"]
    everything = json.dumps([[s["url"], (s["body"] or b"").decode()] for s in lists.sent])
    for part in ("Marisol", "Vega", "555", "README", "description", str(tmp_path).replace("\\", "/"), "x\""):
        assert part not in everything, part


# -- 3. the try: the hook, the hold card and her Yes ------------------------------------------------------------------

CANDS = [{"name": "news-board", "full_name": "example/news-board", "runtime": "python", "source": "github"},
         {"name": "hello-page", "full_name": "example/hello-page", "runtime": "node", "source": "github"}]


class ListPorts(MainPorts):
    """The real Core's ports; the download gets dependency files, and the lists answer from :class:`FakeLists`. Every
    send to them is recorded with the subject and phase the Core used."""

    deps: dict = {}
    lists: FakeLists

    def fetch_repo(self, url, dest):
        super().fetch_repo(url, dest)
        _app(Path(dest), self.deps.get(url.split("github.com/", 1)[-1].removesuffix(".git"), {}))
        return ""

    def http_send(self, method, url, *, subject, headers=None, body=None, max_bytes=2_000_000, timeout=60.0,
                  phase="build", opener=None):
        host = url.split("/")[2]
        if host in ("api.osv.dev", "pypi.org", "registry.npmjs.org"):
            self.calls.append({"host": host, "subject": subject, "phase": phase, "headers": dict(headers or {})})
            status, data = self.lists(method, url, body, max_bytes)
            return status, {}, data
        return super().http_send(method, url, subject=subject, headers=headers, body=body, max_bytes=max_bytes,
                                 timeout=timeout, phase=phase, opener=opener)


@pytest.fixture
def kb_core(state):
    from puffpai_core.api import create_app
    from puffpai_core.api.app import wire_core
    _fast(state)
    app = create_app(state)
    core = wire_core(app)
    ports = ListPorts(state, registry=core.registry, checklist=app.extensions.get("puffpai.checklist"),
                      consent=core.consent, bus=core.bus, zone=lambda: app.extensions.get("puffpai.zone3"),
                      packages=core.packages, steward=core.steward, caretaker=core.caretaker)
    ports.calls, ports.lists, ports.deps = [], FakeLists(), {}
    host = ToolsmithHost(state, ports, core.registry, core.tokens, runner=InlineRunner(app), sleep=lambda s: None)
    app.extensions["puffpai_toolsmith"] = host
    try:
        yield app, core, host, ports
    finally:
        host.stop(timeout=10)
        core.steward.stop_all(remember=False)
        core.zone3.stop()


def _build(kb_core):
    app, core, host, _ports = kb_core
    st = host.settings()
    job = {"name": "Daily headlines", "does": "Shows news headlines", "sample_ask": "What are the headlines?"}
    b = host.store.create("daily news", [job], st)
    host.store.set_plan(b["id"], {"jobs": [{**job, "plan": {"candidates": CANDS}}]}, st, "")
    b = host.store.change(b["id"], lambda x: x.update(yes={"given": True, "consent_id": "c_test", "sha": x["plan_sha"]}))
    return b, Link(flask_transport(app, core.tokens.issue_toolsmith(b["id"])), b["id"])


def _try(link, jid, ref, end=True):
    o = link.try_open(jid, ref)
    assert link.try_download(o["try_id"])["ok"]
    got = link.try_check(o["try_id"])
    if end:
        link.try_end(o["try_id"])
    return got, o["try_id"]


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_malicious_dependency_refuses_the_try_before_anything_runs(kb_core, state):
    app, core, host, ports = kb_core
    ports.deps = {"example/news-board": {"requirements.txt": "flask==2.0.1\nevil-pkg-xyz==0.1\n"}}
    ports.lists = FakeLists(ids={("PyPI", "evil-pkg-xyz", "0.1"): ["MAL-2026-1"]})
    b, link = _build(kb_core)
    jid = b["jobs"][0]["id"]
    got, _tid = _try(link, jid, "github:example/news-board")
    assert not got["ok"] and not got.get("held")
    assert got["said"] == ("news-board: Not used: the package 'evil-pkg-xyz' (PyPI) is on the public list of known "
                           "malicious packages (MAL-2026-1).")
    assert not (state / "packages" / "news-board").exists()
    assert [p for p in (state / "packages" / ".staging").iterdir()] == []        # nothing of it is left
    kept = host.store.read(b["id"])["known_bad"][jid]["github:example/news-board"]
    assert kept["verdict"] == "refuse" and "MAL-2026-1" in kept["lines"][0]
    osv = [c for c in ports.calls if c["host"] == "api.osv.dev"]
    assert osv and all(c["subject"] == f"pkg:{build_target(b['id'])}" and c["phase"] == "build" for c in osv)
    assert all(set(c["headers"]) <= {"Accept", "Content-Type"} for c in ports.calls)
    # The next candidate goes on: it names nothing, so nothing is sent for it.
    before = len(ports.calls)
    got, _tid = _try(link, jid, "github:example/hello-page")
    assert got["ok"] and len(ports.calls) == before


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_a_finding_sets_the_app_aside_for_one_card_and_her_yes_tries_it(kb_core, state):
    app, core, host, ports = kb_core
    ref = "github:example/news-board"
    # 11-12 (lane t11-vfc items 10 and 11, D195): a known problem is one warn line, never a hold; the look-alike
    # holds because it is young (100 days).
    ports.deps = {"example/news-board": {"requirements.txt": "reqeusts==2.0\njinja2==2.4.1\n"}}
    ports.lists = FakeLists(ids={("PyPI", "jinja2", "2.4.1"): ["GHSA-high"]},
                            vulns={"GHSA-high": _vuln("GHSA-high", "PyPI", "jinja2", sev="CRITICAL", fixed="2.11.3",
                                                      summary="Sandbox escape")},
                            created={("PyPI", "reqeusts"): (NOW - timedelta(days=100)).isoformat()})
    b, link = _build(kb_core)
    jid = b["jobs"][0]["id"]
    held, _tid = _try(link, jid, ref)
    assert held.get("held") and not held["ok"]
    assert held["said"].startswith("news-board: set aside for now. The package 'reqeusts' looks like the well known "
                                   "'requests'. This is how fake packages trick people. Toolsmith first tries the other "
                                   "apps."), held["said"]
    assert "Sandbox" not in held["said"]                       # a list's own words reach her card, never the model
    assert _try(link, jid, "github:example/hello-page")[0]["ok"]
    card = link.holds_ask(jid)
    assert card["title"] == "Let Toolsmith try news-board? A check of the packages it needs found something"
    rec = core.consent.get(card["consent_id"])
    lines = card_view(rec["card"], False)["lines"]
    joined = "\n".join(lines)
    assert lines[0] == f"For: Daily headlines. {KNOWN_BAD_LEAD}"
    assert "1 of its packages has known problems with fixes (for example jinja2 2.4.1)." in joined
    assert "The package 'reqeusts' looks like the well known 'requests'. This is how fake packages trick people." in joined
    assert "couldn't check" not in joined and "more files than Drawbridge walks" not in joined
    host.trials.tick_holds(b["id"], card["consent_id"], [ref])
    core.consent.answer(card["consent_id"], "yes", card_sha=rec["card_sha"], by="owner")
    assert link.holds_state(jid)["try"] == [ref]
    got, tid = _try(link, jid, ref, end=False)
    assert got["ok"], got                                      # the same findings: her Yes covers them
    try_rec = host.trials.get(b["id"], tid)
    assert kb.record_lines(try_rec.known_bad)[0] == "Checked against the known bad list on " \
        f"{try_rec.known_bad['checked_at'][:10]}. It found:"
    link.try_end(tid)
    # Something new that holds after her card (a known problem no longer holds; the list out of reach does): not
    # covered, so it is not used.
    ports.lists.down.add("api.osv.dev")
    got, _tid = _try(link, jid, ref)
    assert not got["ok"] and got["said"] == ("The known bad check found something that was not on your card, so it was "
                                             "not used.")


@pytest.mark.tries_on                          # D231: this test is about Toolsmith trying apps
def test_an_unreachable_list_holds_never_passes(kb_core, state):
    app, core, host, ports = kb_core
    ports.deps = {"example/news-board": {"package.json": json.dumps({"dependencies": {"some-lib-xyz": "1.0.0"}})}}
    ports.lists = FakeLists(down={"api.osv.dev", "registry.npmjs.org"})
    b, link = _build(kb_core)
    held, _tid = _try(link, b["jobs"][0]["id"], "github:example/news-board")
    assert held.get("held") and kb.UNREACHABLE_LINE in held["said"]
    assert not (state / "packages" / "news-board").exists()


def test_the_real_bridge_refusing_the_send_is_could_not_check(tmp_path, state):
    """The Core's own sender with no grant for the host: the Bridge says no, and the check holds for her Yes."""
    from puffpai_core.zone3.toolsmith_host.ports import Ports
    z = zone(state)
    z.bridge.open()

    class Host:
        ports = Ports(state, zone=z)
        store = type("S", (), {"read": staticmethod(lambda bid: {})})()
    report = kb.check([{"ecosystem": "PyPI", "name": "flask", "version": "2.0.1", "direct": True}],
                      send=kb.core_sender(Host(), "20261112-120000-abcdef"), now=NOW)
    assert report["osv"] == "unreachable" and report["verdict"] == "hold"
    with pytest.raises(PermissionError):
        kb.core_sender(Host(), "20261112-120000-abcdef")("GET", "https://evil.example/x", None, 10)


# -- 4. the Bridge: one exact host, only with her tries Yes, never for the try itself ---------------------------------

def _plan_yes(z, bid):
    card = z.consents.ask("package", build_target(bid), {"build": bid, "plan_sha": "a" * 64,
                                                         "install_hosts": ["github.com", "pypi.org"]},
                          bound={"plan_sha": "a" * 64})
    return z.consents.answer(card["consent_id"], "yes", "tap", by="owner", card_sha=card["card_sha"])


def test_the_bridge_opens_osv_for_the_core_only_with_her_tries_yes(state):
    bid = "20261112-210000-0a0b0c"
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, bid)
    subject = f"pkg:{build_target(bid)}"
    z.bridge.open_build(bid, plan_consent=rec["consent_id"], installs=True)
    assert z.bridge.open_known_bad(bid, rec) is True
    assert z.bridge.allowed(subject, "api.osv.dev", phase="build").verdict == "allow"
    assert z.bridge.allowed(subject, "api.osv.dev", phase="install").verdict != "allow"     # never for the try's programs
    assert z.bridge.allowed(subject, "osv.dev", phase="build").verdict != "allow"           # one exact host
    assert z.bridge.open_known_bad(bid, rec) is True                                       # again: no second grant
    assert len([g for g in z.bridge.posture()["grants"] if g.get("host") == "api.osv.dev"]) == 1
    z.bridge.end_build(bid)
    assert z.bridge.allowed(subject, "api.osv.dev", phase="build").verdict != "allow"
    assert z.bridge.open_known_bad(bid, rec) is False                                      # not running: nothing


def test_no_tries_yes_no_osv(state):
    bid = "20261112-210000-0d0e0f"
    z = zone(state)
    z.bridge.open()
    rec = _plan_yes(z, bid)
    z.bridge.open_build(bid, plan_consent=rec["consent_id"], installs=False)
    assert z.bridge.open_known_bad(bid, rec) is False
    assert z.bridge.allowed(f"pkg:{build_target(bid)}", "api.osv.dev", phase="build").verdict != "allow"
    other = "20261112-210000-111111"                         # another build's Yes never opens it for this one
    z.bridge.open_build(other)
    assert z.bridge.open_known_bad(other, rec) is False
    z.bridge.end_build(other)
    z.bridge.end_build(bid)


# -- 5. what she reads ----------------------------------------------------------------------------------------------

def test_the_tries_card_says_the_lookup(tmp_path):
    jobs = [{"name": "News", "plan": {"candidates": [{"name": "a", "url": "https://github.com/x/a"}]}}]
    lines = store.part_cards(jobs, {"where": "local"})["tries"]["lines"]
    assert kb.TRIES_LINE in lines and "Nothing about you is sent." in kb.TRIES_LINE
    assert lines.index(kb.TRIES_LINE) < next(i for i, ln in enumerate(lines) if ln.startswith("If you say Yes"))


def test_the_install_card_says_what_the_check_found(tmp_path):
    card = {"puffpai_yes": {"scope": {"kind": "package"}}, "name": "a", "kind": "app", "drawbridge": {"line": "passed"},
            "known_bad": ["Checked against the known bad list on 2026-11-12: nothing found."]}
    assert card_view(card, False)["lines"][-1] == "Checked against the known bad list on 2026-11-12: nothing found."


def test_the_shipped_list_says_where_it_came_from():
    data = json.loads((Path(kb.__file__).parent / "data" / "popular_packages.json").read_text(encoding="utf-8"))
    assert "hugovk" in data["about"] and "npm-high-impact" in data["about"] and "2026-11-12" in data["about"]
    assert len(data["pypi"]) == 500 and len(data["npm"]) == 500
    assert "requests" in data["pypi"] and "lodash" in data["npm"]
