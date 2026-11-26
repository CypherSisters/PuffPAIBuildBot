"""Lane t11-find: the finder searches the way a person searches GitHub. Every query of every job of a many-part goal
reaches GitHub; junk never takes a real result's place; the topic a job's own finds share is searched next (as a person
clicks a topic tag); among projects with every word of a query, stars lead; every place the search Yes names is asked.
Real GitHub answers, trimmed, from the live check of 2026-11-11 (fixtures/toolsmith/t11_*.json). No network."""

import json
import time

from toolsmith_fakes import FIXTURES, FakePorts
from puffpai_core.zone3.toolsmith import find

T = FIXTURES / "toolsmith"
SPACE_MAP = json.loads((T / "t11_github_space_map.json").read_text(encoding="utf-8"))["items"]
ASTRONOMY = json.loads((T / "t11_github_astronomy.json").read_text(encoding="utf-8"))["items"]


class _Web(FakePorts):
    """GitHub's search answers by its q words (*answers*: "word+word" -> items); every address asked is kept."""

    def __init__(self, tmp, answers=None):
        super().__init__(tmp)
        self.urls, self.answers = [], dict(answers or {})
        self.http_send_fn = self._send

    def _send(self, method, url, headers, body):
        self.urls.append(url)
        if "search/repositories" in url:
            q = url.split("q=", 1)[1].split("+in:", 1)[0]
            return 200, {}, json.dumps({"items": list(self.answers.get(q, []))}).encode()
        return 404, {}, b""

    def searched(self):
        return [u.split("q=", 1)[1].split("+in:", 1)[0] for u in self.urls if "search/repositories" in u]


def _job(n, name, does=""):
    return {"n": n, "name": name, "does": does, "sample_ask": "", "pasted": []}


def test_every_query_of_every_job_of_a_five_part_goal_reaches_github(tmp_path):
    # Before: 10 searches a build over 5 jobs gave each job 2, so a job's 3rd query never reached GitHub.
    web = _Web(tmp_path)
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    jobs = [_job(n, name) for n, name in enumerate(["Garden planner", "Plant pictures", "Watering reminders",
                                                    "Frost alerts", "Seed swap"])]
    phrases = {n: [[w, "alpha"], [w, "beta"], [w, "gamma"]] for n, w in enumerate(["garden", "plant", "water", "frost", "seed"])}
    for i, j in enumerate(jobs):
        f.jobs_left = len(jobs) - i
        f.search_job(j, phrases[j["n"]])
    sent = web.searched()
    for n, words in phrases.items():
        for q in words:
            assert "+".join(q) in sent, (q, sent)


def test_junk_never_takes_a_real_results_place(tmp_path):
    stuffed = [{"full_name": f"spam/s{n}", "name": f"s{n}", "description": "word " * 300, "language": "HTML",
                "stargazers_count": 300 - n} for n in range(6)]
    real = [{"full_name": f"ex/real{n}", "name": f"real{n}", "description": "A sky map you host.", "language": "Go",
             "stargazers_count": 50 - n} for n in range(4)]
    web = _Web(tmp_path, {"sky+map": stuffed + real})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    f.follow_topic = lambda *a: []
    got = {i["full_name"] for i in f.search_job(_job(0, "Sky map"), [["sky", "map"]])}
    assert {f"ex/real{n}" for n in range(4)} <= got                  # the 6 stuffed ones came first, sorted by stars
    assert {f"spam/s{n}" for n in range(6)} <= got                   # still there, so the card says why not used
    assert all(find.not_an_app(i) for i in stuffed)


def test_the_topic_a_jobs_finds_share_is_searched_next_and_ranks_its_finds(tmp_path):
    # Real answers: "space map" finds projects tagged "astronomy"; "astronomy" finds the field's best-known ones.
    web = _Web(tmp_path, {"space+map": SPACE_MAP, "astronomy": ASTRONOMY})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    job = _job(0, "Interactive Space Maps", "Shows interactive maps to explore locations in space")
    pool = f.search_job(job, [["space", "map"]])
    assert web.searched()[:2] == ["space+map", "astronomy"]
    names = [i["full_name"] for i in pool]
    assert "Stellarium/stellarium" in names and "CelestiaProject/Celestia" in names
    ranked = [i["full_name"] for i in f.rank(job, [i for i in pool if not find.not_an_app(i)], [["space", "map"]])]
    assert ranked.index("Stellarium/stellarium") < find.RANK_MAX     # its README is read


def test_a_topic_that_only_says_how_it_is_built_is_never_followed(tmp_path):
    items = [{"full_name": f"ex/kite{n}", "name": f"kite{n}", "description": "A kite flying log.", "language": "Python",
              "stargazers_count": 40, "topics": ["python", "cli", "self-hosted", "kite", "docker"]} for n in range(3)]
    f = find.Finder(_Web(tmp_path), tmp_path / "c")
    f.seen = items
    assert f.follow_topic(_job(0, "Kite log"), [["kite", "log"]], [["kite", "log"]]) == []
    f.seen = [dict(i, topics=i["topics"] + ["paragliding"]) for i in items]
    f.goal_words = {find.stem("paragliding")}                        # D175: a topic the goal's words name
    assert f.follow_topic(_job(0, "Kite log"), [["kite", "log"]], [["kite", "log"]]) == ["paragliding"]
    f.seen = [dict(i, description="Something else.", name="x") for i in f.seen]     # not about the job: not counted
    assert f.follow_topic(_job(0, "Kite log"), [["kite", "log"]], [["kite", "log"]]) == []


def test_a_well_starred_project_with_every_word_outranks_an_obscure_one_named_for_them():
    now = time.time()
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 30 * 86400))
    q = [["sky", "map"]]
    obscure = {"full_name": "a/skymap-tool", "name": "skymap-tool", "description": "A sky map.", "stargazers_count": 30,
               "language": "Go", "pushed_at": recent}
    best = {"full_name": "b/planetarium", "name": "planetarium", "description": "An interactive sky map in your browser.",
            "stargazers_count": 10000, "language": "C++", "pushed_at": recent}
    assert find.score(best, q, now) > find.score(obscure, q, now)
    listed = {"full_name": "c/printhost", "name": "printhost", "description": "A sky map server.", "listed": True}
    assert find.score(listed, q, now) > find.score(obscure, q, now)   # a curated list's row is not a 0-star one


def test_every_place_the_search_yes_names_is_asked_for_every_job(tmp_path):
    web = _Web(tmp_path)
    shelves = find.sources()["shelves"]
    web.allowed_hosts |= {r["host"] for r in shelves.values()}       # her search Yes names every place
    f = find.Finder(web, tmp_path / "c", places={r["host"] for r in shelves.values()})
    try:
        f.start_places([_job(0, "Sky map"), _job(1, "Star news")], {0: [["sky", "map"]], 1: [["star", "news"]]})
        f.round.wait([0, 1, "whole"], 10)
        assert set(f.round.asked) == set(f.rows) == set(shelves)
        for rid, row in shelves.items():
            if not row.get("list"):                  # a list is read whole, once, and sends no words
                for words in (("sky", "map"), ("star", "news")):
                    assert any(row["host"] in u and any(w in u for w in words) for u in web.urls), (rid, words)
    finally:
        f.round.finish()


# ── lane t11-find2 (D175): before her Yes only junk drops a project; every brain ask has a time limit ──

STEPS = "# App\n\n## Quick start\n\n```\nnpm install\nnpm start\n```\n"


class _Readmes(_Web):
    """_Web plus READMEs by owner/repo (*readmes*: "owner/repo" -> text); every other file is a 404."""

    def __init__(self, tmp, answers=None, readmes=None):
        super().__init__(tmp, answers)
        self.readmes = dict(readmes or {})

    def _send(self, method, url, headers, body):
        if "raw.githubusercontent.com" in url and url.endswith("/README.md"):
            full = "/".join(url.split("raw.githubusercontent.com/", 1)[1].split("/")[:2])
            if full in self.readmes:
                self.urls.append(url)
                return 200, {}, self.readmes[full].encode()
        return super()._send(method, url, headers, body)


def _repo(full, desc, stars, language="C++", **more):
    return {"full_name": full, "name": full.split("/")[1], "description": desc, "stargazers_count": stars,
            "language": language, **more}


def _plan(tmp_path, items, readmes, brain=None, job=None, phrases=(("sky", "map"),)):
    web = _Readmes(tmp_path, {"+".join(phrases[0]): items}, readmes)
    web.brain = brain
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    f.follow_topic = lambda *a: []
    return f.plan_job(job or _job(0, "Sky map", "Shows an interactive map of the night sky"),
                      [list(p) for p in phrases], [], {}), web


def test_a_well_starred_project_the_readme_check_doubts_stays_on_the_card_lower_and_labelled(tmp_path):
    # Before (lane t11-find's live check): Stellarium's README gives no run steps, so it went under "Not used".
    star = _repo("Stellarium/stellarium", "Free open source planetarium: a sky map in 3D.", 10161)
    small = _repo("ex/skymap-web", "A sky map web app.", 40, "JavaScript")
    plan, _web = _plan(tmp_path, [star, small], {"Stellarium/stellarium": "Stellarium shows the sky.",
                                                 "ex/skymap-web": STEPS})
    names = [c["name"] for c in plan["candidates"]]
    assert names == ["skymap-web", "stellarium"]                   # on the card, lower
    assert plan["candidates"][1]["note"] == find.NO_STEPS_NOTE
    assert "note" not in plan["candidates"][0]
    assert not any(n["name"] == "stellarium" for n in plan["not_used"]) and plan["code"] == []


def test_the_brains_no_moves_a_project_down_and_never_removes_it(tmp_path):
    a = _repo("ex/ticket-sky", "A sky map of ticket sales.", 900, "Go")
    b = _repo("ex/starmap", "An interactive sky map.", 50, "Go")
    asked = []

    def brain(system, user):
        asked.append(system.split("\n", 1)[0])
        if system == find.FITS_SYSTEM:
            return {"fits": "ticket" not in user}
        return None                                            # the rank ask: no answer, the score's order
    plan, _web = _plan(tmp_path, [a, b], {"ex/ticket-sky": STEPS, "ex/starmap": STEPS}, brain)
    assert [c["name"] for c in plan["candidates"]] == ["starmap", "ticket-sky"]
    assert plan["candidates"][1]["note"] == find.BRAIN_DOUBT_NOTE
    assert not plan["not_used"]
    assert asked.count("TASK=fits_job") == 2


def test_only_junk_is_removed_before_her_yes(tmp_path):
    later = "2025-06-01T00:00:00Z"
    junk = {
        "ex/old-sky": _repo("ex/old-sky", "A sky map.", 500, archived=True),
        "ex/nolicense-sky": _repo("ex/nolicense-sky", "A sky map.", 500, license=None),
        "ex/stuffed-sky": _repo("ex/stuffed-sky", "sky map " * 200, 500),
        "ex/copy-sky": _repo("ex/copy-sky", "A sky map.", 500, fork=True, created_at=later, pushed_at=later),
        "ex/empty-sky": _repo("ex/empty-sky", "A sky map.", 500, size=0),
        "ex/free-sky-map-star-map-planetarium-astronomy-app-download-best": _repo(
            "ex/free-sky-map-star-map-planetarium-astronomy-app-download-best", "A sky map.", 500),
    }
    kept = [_repo("ex/phone-sky", "A sky map for your phone.", 400, "Kotlin"),
            _repo("ex/changed-copy-sky", "A sky map.", 300, fork=True, created_at="2024-01-01T00:00:00Z",
                  pushed_at=later, license={"spdx_id": "MIT"}),
            _repo("ex/tide-tables", "Tide tables for sailors.", 200, "Go")]       # off the job's subject
    plan, _web = _plan(tmp_path, list(junk.values()) + kept, {r["full_name"]: STEPS for r in kept})
    gone = {n["ref"].split(":", 1)[1]: n["why"] for n in plan["not_used"]}
    assert set(gone) == set(junk), gone
    assert all(find.not_an_app(r) for r in junk.values()) and not any(find.not_an_app(r) for r in kept)
    notes = {c["name"]: c.get("note") for c in plan["candidates"]}
    assert notes == {"changed-copy-sky": None, "phone-sky": find.PHONE_NOTE, "tide-tables": find.OFF_SUBJECT_NOTE}
    assert [c["name"] for c in plan["candidates"]][0] == "changed-copy-sky"


def test_a_model_ask_that_never_answers_falls_back_within_the_time_limit(tmp_path):
    import threading
    stuck = threading.Event()
    web = _Web(tmp_path)
    web.brain = lambda system, user: stuck.wait(30) and None     # never answers while the test runs
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.ask_s = 0.05
    try:
        began = time.monotonic()
        got = f.search_words([_job(0, "World news dashboard"), _job(1, "Seed swap")], "a home garden bot")
        pool = [_repo(f"ex/r{n}", "World news.", 10 * n, "Go") for n in range(3)]
        ranked = f.rank(_job(0, "World news dashboard"), pool, [["world", "news"]])
        took = time.monotonic() - began
    finally:
        stuck.set()
    assert got == {0: find.name_queries("World news dashboard"), 1: find.name_queries("Seed swap")}
    assert [i["full_name"] for i in ranked] == ["ex/r2", "ex/r1", "ex/r0"]        # the order without the brain
    assert took < 2.0
    said = [line for line in f.log if "did not answer within" in line]
    assert said and len(said) <= find.ASK_MISSES                 # after the misses, the brain is not asked again


def test_a_tag_that_names_a_kind_of_program_is_never_followed(tmp_path):
    items = [{"full_name": f"ex/sky{n}", "name": f"sky{n}", "description": "A sky viewer.", "language": "C",
              "stargazers_count": 40, "topics": ["screensaver", "wallpaper", "cli"]} for n in range(4)]
    f = find.Finder(_Web(tmp_path), tmp_path / "c")
    f.seen = items
    assert f.follow_topic(_job(0, "Sky viewer"), [["sky", "viewer"]], [["sky", "viewer"]]) == []
    f.seen = [dict(i, topics=i["topics"] + ["planetarium"]) for i in items]
    assert f.follow_topic(_job(0, "Sky viewer"), [["sky", "viewer"]], [["sky", "viewer"]]) == ["planetarium"]


def test_a_tag_unrelated_to_the_job_or_goal_is_followed_only_when_the_build_shares_it_most(tmp_path):
    def seen(tag, n=3):
        return [{"full_name": f"ex/{tag}{i}", "name": f"kite{i}", "description": "A kite log.", "language": "Go",
                 "stargazers_count": 40, "topics": [tag]} for i in range(n)]
    f = find.Finder(_Web(tmp_path), tmp_path / "c")
    f.goal_words = {find.stem(w) for w in ("kite", "flying")}
    f.seen = seen("knitting", 4)                                # the first job: its top tag is the build's top one
    assert f.follow_topic(_job(0, "Kite log"), [["kite", "log"]], [["kite", "log"]]) == ["knitting"]
    f.seen = seen("paragliding")                                # another job: the build shares "knitting" more
    assert f.follow_topic(_job(1, "Kite map"), [["kite", "map"]], [["kite", "map"]]) == []
    f.goal_words |= {find.stem("paragliding")}                  # a goal word: related, so followed
    assert f.follow_topic(_job(1, "Kite map"), [["kite", "map"]], [["kite", "map"]]) == ["paragliding"]


def test_a_job_that_finds_nothing_retries_once_with_the_builds_shared_tag(tmp_path):
    tagged = [{"full_name": f"ex/sky{n}", "name": f"sky{n}", "description": "A sky map.", "language": "Go",
               "stargazers_count": 40 + n, "topics": ["astronomy"]} for n in range(3)]
    web = _Web(tmp_path, {"sky+map": tagged})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    f.search_job(_job(0, "Sky map"), [["sky", "map"]])
    got = f.search_job(_job(1, "Daily briefing"), [["daily", "briefing"]])
    assert got == [] and web.searched().count("astronomy+briefing") == 1


# ── D175: the build's subject leads the card; the finder's asks carry an answer-length limit ──

def test_on_the_space_map_job_the_planetarium_outranks_the_disk_tool(tmp_path):
    # Real answers: "space map" finds a disk-space treemap tool; the topic its on-subject finds share finds Stellarium.
    web = _Readmes(tmp_path, {"space+map": SPACE_MAP, "astronomy": ASTRONOMY})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    job = _job(0, "Interactive Space Maps", "Shows interactive maps to explore locations in space")
    f.search_words([job], "a space bot that shows maps of space and where to see constellations")
    names = [c["full_name"] for c in f.plan_job(job, [["space", "map"]], [], {})["candidates"]]
    assert names[0] == "Stellarium/stellarium", names
    if "Prithvi-Web/TreeMap-Disk-Visualizer" in names:
        assert names.index("Stellarium/stellarium") < names.index("Prithvi-Web/TreeMap-Disk-Visualizer")


def test_on_a_printer_job_the_printer_app_outranks_unrelated_firmware(tmp_path):
    items = [_repo("ex/tasmota", "Alternative firmware for ESP8266 with local control over MQTT.", 24978, "C",
                   topics=["firmware", "esp8266", "iot"]),
             _repo("ex/keyboard-fw", "Open-source keyboard firmware.", 20806, "C", topics=["firmware", "keyboard"]),
             _repo("ex/marlin", "Firmware for RepRap 3D printers.", 17658, "C++", topics=["firmware", "3d-printer"]),
             _repo("ex/octoprint", "The snappy web interface for your 3D printer.", 9192, "Python",
                   topics=["3d-printer", "octoprint"])]
    web = _Readmes(tmp_path, {"printer": items})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    job = _job(0, "Printer Control", "Manages my 3D printer and its print queue")
    f.search_words([job], "a 3D printing bot that manages my printer and finds models")
    names = [c["name"] for c in f.plan_job(job, [["printer"]], [], {})["candidates"]]
    assert names[0] == "octoprint", names                       # on subject, and a page a person runs
    assert names.index("marlin") < names.index("tasmota") and names.index("marlin") < names.index("keyboard-fw")


def test_the_finders_ask_carries_an_answer_length_limit_and_thinking_off(tmp_path):
    sent = []

    class Link(_Web):
        def brain_json(self, system, user, **limits):
            sent.append(limits)
            return None
    f = find.Finder(Link(tmp_path), tmp_path / "c")
    f.search_words([_job(0, "Seed swap")], "a home garden bot")
    assert sent == [find.ASK_LIMITS] and find.ASK_LIMITS == {"max_tokens": 200, "think": False}
