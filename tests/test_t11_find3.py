"""Lane t11-find3 (D181): the build's subject travels with every job; a name containing a word is not a match; one
project, one job; store apps, skills and datasets obey the same rule. Real answers, trimmed, from the live check of
11-11 (fixtures/toolsmith/t11_find3_space.json, t11_github_astronomy.json) and the store apps the repo ships. No network."""

import pytest
import json
import re
from pathlib import Path

from toolsmith_fakes import FIXTURES, FakePorts
from puffpai_core.registry import Registry
from puffpai_core.packages.store_apps import store_apps
from puffpai_core.zone3.toolsmith import find
from puffpai_core.zone3.toolsmith_host import interpret, knowledge_readers, store
from puffpai_core.zone3.toolsmith_host import knowledge as kmod

T = FIXTURES / "toolsmith"
REAL = json.loads((T / "t11_find3_space.json").read_text(encoding="utf-8"))
ASTRONOMY = json.loads((T / "t11_github_astronomy.json").read_text(encoding="utf-8"))["items"]

SPACE = ("A space bot that knows everything about space, can show me cool pictures and interactive maps of space, give me "
         "daily updates, and tell me where and when to see constellations at my location")
PRINTER = "A 3D printing bot that manages my printer and finds models for me"
WEDDING = "A wedding planner bot"
GARDEN = "A home garden bot that tells me when to plant and water"


STEPS = "# App\n\n## Quick start\n\n```\nnpm install\nnpm start\n```\n"


def _job(n, name, does="", **more):
    return {"n": n, "name": name, "does": does, "sample_ask": "", "pasted": [], **more}


def _npm_items():
    """The npm answer for "space briefing" as the finder holds a project: its repository, its own words."""
    out = []
    for o in REAL["npm_space_briefing"]["objects"]:
        p = o["package"]
        repo = str((p.get("links") or {}).get("repository") or "")
        full = "/".join(repo.rstrip("/").split("/")[-2:]) if "github.com" in repo else f"npm/{p['name']}"
        out.append({"full_name": full, "name": p["name"], "description": p.get("description") or "",
                    "language": "JavaScript", "stargazers_count": 0, "from": "npm"})
    return out


class _Web(FakePorts):
    def __init__(self, tmp, answers=None, brain=None):
        super().__init__(tmp)
        self.answers, self.brain = dict(answers or {}), brain
        self.http_send_fn = self._send

    def _send(self, method, url, headers, body):
        if "raw.githubusercontent.com" in url and url.endswith("/README.md"):
            return 200, {}, STEPS.encode()
        if "search/repositories" in url:
            q = url.split("q=", 1)[1].split("+in:", 1)[0]
            return 200, {}, json.dumps({"items": list(self.answers.get(q, []))}).encode()
        return 404, {}, b""


def _finder(tmp_path, answers=None, brain=None, goal=SPACE, jobs=(), terms=("astronomy", "space")):
    f = find.Finder(_Web(tmp_path, answers, brain), tmp_path / "c", sleep=lambda _s: None)
    f.awesome = lambda words: []
    f.follow_topic = lambda *a: []
    f.subject = find.build_subject(list(terms), goal)
    f.other = find.other_words(goal, list(jobs), f.subject)
    return f


# ── A: the subject travels with every job ──────────────────────────────────────────────────────────────────

def test_jobs_that_come_back_generic_get_the_subject_in_their_names_and_searches(tmp_path):
    # The lead's live run: qwen3.5:9b turned the space goal into "Image gallery", "Interactive map viewer", ...
    answer = {"subject": ["astronomy", "space"],
              "jobs": [{"name": "Image gallery", "does": "Shows cool pictures", "ask": "Show me a nebula"},
                       {"name": "Interactive map viewer", "does": "An interactive map", "ask": "Where is Orion?"},
                       {"name": "Daily news briefing", "does": "A daily update", "ask": "What happened today?"},
                       {"name": "Constellation finder", "does": "Where and when to look", "ask": "When is Orion up?"}]}
    jobs, problem, _left = interpret.jobs_for_goal(SPACE, lambda s, u: answer, True)
    assert problem is None
    assert [j["name"] for j in jobs] == ["Space image gallery", "Interactive space map viewer", "Daily space news briefing",
                                         "Space constellation finder"]
    assert all(j["subject"] == ["astronomy", "space"] for j in jobs)
    # The finder's own model asks give the job's generic words ("photo gallery"): each search carries the subject.
    f = _finder(tmp_path, brain=lambda s, u: {"queries": ["photo gallery", "astronomy", "image viewer"]})
    js = find.jobs_for(SPACE, jobs)
    got = f.search_words(js, SPACE)
    for n, queries in got.items():
        assert queries and all(find.has_subject(" ".join(q), f.subject) for q in queries), queries
    assert got[0][:2] == [["astronomy", "image"], ["space", "image"]] and ["photo", "gallery"] not in got[0]
    assert got[1][0] == ["astronomy", "map"]


def test_the_split_prompt_asks_for_the_subject_and_its_example_is_about_no_test_goal():
    assert '"subject"' in interpret.SYSTEM and "the owner's own subject" in interpret.SYSTEM
    assert "Daily news briefing" not in interpret.SYSTEM            # the model copied that example word for word
    for word in ("space", "astronom", "print", "wedding", "garden"):
        assert not re.search(rf"{word}", interpret.SYSTEM.lower()), word


def test_with_no_subject_from_the_model_the_goals_own_words_give_it():
    assert find.goal_subject(SPACE) == ["space"]
    assert find.goal_subject(PRINTER) == ["3d printing"]
    assert find.goal_subject(WEDDING) == ["wedding"]
    assert find.goal_subject(GARDEN) == ["garden"]
    assert find.goal_subject("Help me plan meals for the family, with meals I can cook fast") == ["meals"]
    answer = {"jobs": [{"name": "Guest list", "does": "Who is coming", "ask": "Who said yes?"}]}   # no subject at all
    jobs, _p, _l = interpret.jobs_for_goal(WEDDING, lambda s, u: answer, True)
    assert jobs[0]["name"] == "Wedding guest list" and jobs[0]["subject"] == ["wedding"]
    jobs, _p, _l = interpret.jobs_for_goal(GARDEN, None, False)      # no brain: the words split
    assert all(j["subject"] == ["garden"] for j in jobs)
    assert find.build_subject(["", "app", "tracker"], PRINTER) == ["3d printing"]    # kind-of-app words are no subject


# ── B: a name containing a word is not a match ───────────────────────────────────────────────────────────

def test_a_project_whose_only_link_is_a_word_in_its_name_is_not_on_subject_nor_first(tmp_path):
    named = _npm_items()                                          # space-separated-tokens, @fontsource/space-grotesk...
    assert any("space" in i["name"] for i in named)
    star = next(i for i in ASTRONOMY if i["full_name"] == "Stellarium/stellarium")
    spacetime = {"full_name": "clockworklabs/SpacetimeDB", "name": "SpacetimeDB", "language": "Rust",
                 "description": "Multiplayer at the speed of light", "stargazers_count": 20000, "topics": ["database"]}
    job = _job(0, "Space planetarium", "A planetarium that shows the night sky")    # Stellarium's own tag: it fits
    f = _finder(tmp_path, {"astronomy+briefing": [star, spacetime] + named[:4]}, jobs=[job])
    for item in named + [spacetime]:
        assert not f.on_subject(item, job), item["name"]
    assert f.on_subject(star, job)
    plan = f.plan_job(job, [["astronomy", "briefing"]], [], {})
    names = [c["full_name"] for c in plan["candidates"]]
    assert names[0] == "Stellarium/stellarium", names
    assert len(names) == 6 and all(c.get("note") for c in plan["candidates"][1:])        # on the card, lower, labelled
    assert find.not_about_note(f.subject) in {c.get("note") for c in plan["candidates"]}


def test_when_nothing_found_is_about_the_subject_the_job_says_it_will_be_built(tmp_path):
    named = _npm_items()
    job = _job(0, "Daily space news briefing", "A daily update on space news")
    f = _finder(tmp_path, {"astronomy+briefing": named}, jobs=[job])
    plan = f.plan_job(job, [["astronomy", "briefing"]], [], {})
    assert plan["candidates"] == []
    assert plan["notes"][0].startswith("Nothing ready-made about astronomy or space found yet; Toolsmith will build")
    assert {r["name"] for r in plan["look"]} == {i["name"] for i in named}    # on the card, to look at: not dropped
    assert find.nothing_line({**job, "plan": plan}).startswith("Nothing ready-made about astronomy or space")


def _judge(yes_words, best=True, seen=None):
    """A scripted shortlist judge (D181): yes to a row holding one of *yes_words*, the first yes as best."""
    def brain(system, user):
        if system != find.JUDGE_SYSTEM:
            return None
        rows = json.loads(user)["list"]
        if seen is not None:
            seen.append(json.loads(user))
        fits = {str(n): "yes" if any(w in r for w in yes_words) else "no" for n, r in enumerate(rows, 1)}
        first = next((int(k) for k, v in fits.items() if v == "yes"), None)
        return {"fits": fits, "best": first if best else None}
    return brain


DISK = {"full_name": "ex/disk-map", "name": "disk-map", "language": "Go", "stargazers_count": 5000,
        "description": "An interactive map of the space on your disk", "topics": ["astronomy"]}     # mis-tagged
ATLAS = {"full_name": "ex/sky-atlas", "name": "sky-atlas", "language": "Go", "stargazers_count": 40,
         "description": "An interactive map of the night sky and its constellations", "topics": ["astronomy"]}
MAP_JOB = _job(0, "Interactive space map", "An interactive map of space")


def test_a_disk_tool_is_not_the_first_pick_when_the_judge_says_no(tmp_path):
    seen = []
    f = _finder(tmp_path, {"astronomy+map": [DISK, ATLAS]}, _judge(["night sky"], seen=seen), jobs=[MAP_JOB])
    f.goal_text = SPACE
    plan = f.plan_job(MAP_JOB, [["astronomy", "map"]], [], {})
    assert [c["name"] for c in plan["candidates"]] == ["sky-atlas", "disk-map"]      # still on the card, lower
    assert plan["candidates"][1]["note"] == find.BRAIN_DOUBT_NOTE
    assert len(seen) == 1 and seen[0]["goal"] == SPACE and seen[0]["job"] == "Interactive space map"
    assert seen[0]["list"][0].startswith("1. disk-map: An interactive map of the space on your disk (astronomy)")


def test_when_the_judge_says_no_to_every_row_the_job_says_it_will_be_built(tmp_path):
    f = _finder(tmp_path, {"astronomy+map": [DISK, ATLAS]}, _judge([]), jobs=[MAP_JOB])
    f.goal_text = SPACE
    plan = f.plan_job(MAP_JOB, [["astronomy", "map"]], [], {})
    assert plan["candidates"] == [] and {r["name"] for r in plan["look"]} == {"disk-map", "sky-atlas"}
    assert find.nothing_line({**MAP_JOB, "plan": plan}).startswith("Nothing ready-made about astronomy or space found yet")


def test_a_judge_that_never_answers_leaves_the_rule_order(tmp_path):
    import threading
    stuck = threading.Event()
    f = _finder(tmp_path, {"astronomy+map": [DISK, ATLAS]}, lambda s, u: stuck.wait(30) and None, jobs=[MAP_JOB])
    f.goal_text, f.ask_s = SPACE, 0.05
    try:
        plan = f.plan_job(MAP_JOB, [["astronomy", "map"]], [], {})
    finally:
        stuck.set()
    assert [c["name"] for c in plan["candidates"]] == ["disk-map", "sky-atlas"]      # the rule order: stars
    assert not any(c.get("note") == find.BRAIN_DOUBT_NOTE for c in plan["candidates"])
    assert any("did not answer within" in line for line in f.log)


@pytest.mark.tries_on                          # D231: skill ticks and Also popular rows exist only with tries on
def test_an_unjudged_skill_is_never_offered_nor_raised_during_the_build(tmp_path):
    skill = {"name": "hugging-face-paper-publisher", "source": "skills_sh", "description": "Publish research papers",
             "url": "https://skills.sh/ex/papers/hugging-face-paper-publisher"}
    rows = [{"n": 0, "name": "Space pictures", "plan": {"candidates": [], "look": [dict(skill)]}}]
    f = _finder(tmp_path, brain=lambda s, u: None)                                    # no judge answer
    f.goal_text = SPACE
    f.judge_offers(rows)
    assert rows[0]["plan"]["look"] == []                                              # unjudged: not offered
    b = store.Builds(tmp_path / "b")
    job = {"name": "Space pictures", "does": "Cool pictures", "sample_ask": "Show one"}
    built = b.create(SPACE, [job], {"where": "local"})
    got = b.set_plan(built["id"], {"jobs": [{**job, "plan": {"candidates": [], "look": [skill]}}]}, {"where": "local"}, "")
    assert not got["card"].get("skill_offers") and not any("hugging-face" in ln for ln in got["card"]["lines"])
    b.change(built["id"], lambda x: x.update(consent={"id": "c1", "said": ""}))
    b.fix_use(built["id"], "c1")
    assert not b.read(built["id"])["use_fixed"].get("skills")        # the build's skills list (service: use_fixed)


def test_the_tag_the_judge_prefers_builds_the_shelf_and_names_the_group(tmp_path):
    disk = {"full_name": "ex/spacedisk", "name": "spacedisk", "language": "Rust", "stargazers_count": 40000,
            "description": "Find what fills your disk space", "topics": ["space", "disk"]}
    game = {"full_name": "ex/spacegame", "name": "spacegame", "language": "C++", "stargazers_count": 9000,
            "description": "A space trading game", "topics": ["space", "game"]}
    planet = dict(next(i for i in ASTRONOMY if i["full_name"] == "Stellarium/stellarium"))
    web = _Web(tmp_path, {"topic:space": [disk, game], "topic:astronomy": [planet]}, _judge(["skies", "sky"]))
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.subject, f.goal_text = ["space", "astronomy"], SPACE
    f.other, f.field = find.other_words(SPACE, [], f.subject), find.field_words(SPACE, f.subject)
    f.pick_tag()
    assert f.tag_won == "astronomy" and f.popular_term() == "astronomy"
    assert [i["full_name"] for i in f.subject_shelf()] == ["Stellarium/stellarium"]


def test_the_subject_shelf_is_read_once_and_feeds_each_job_only_what_fits_it(tmp_path):
    star = dict(next(i for i in ASTRONOMY if i["full_name"] == "Stellarium/stellarium"))
    pics = {"full_name": "ex/apod-view", "name": "apod-view", "language": "Python", "stargazers_count": 900,
            "description": "Shows the astronomy picture of the day", "topics": ["astronomy"]}
    web = _Web(tmp_path, {"topic:astronomy": [star, pics]})
    f = find.Finder(web, tmp_path / "c", sleep=lambda _s: None)
    f.subject, f.goal_text = find.build_subject(["astronomy", "space"], SPACE), SPACE
    shelf = f.subject_shelf()
    assert {i["full_name"] for i in shelf} == {"Stellarium/stellarium", "ex/apod-view"} and f.subject_shelf() is shelf
    assert sum(1 for u in web.sent if "topic:" in u["url"]) == 2                  # one search a tag, once a build
    assert [i["name"] for i in f.shelf_for(_job(0, "Space pictures"))] == ["apod-view"]
    rows = [{"n": 0, "name": "Space pictures", "plan": {"candidates": [dict(pics)]}}]
    f.look = lambda item: ({"steps": ["npm start"], "runtime": "node", "port": None, "docker_file": ""}, "")
    assert [c["name"] for c in f.popular(rows)] == ["stellarium"]                   # not already a first pick


@pytest.mark.tries_on                          # D231: skill ticks and Also popular rows exist only with tries on
def test_an_also_popular_project_is_unticked_and_built_only_when_ticked(tmp_path):
    b = store.Builds(tmp_path)
    job = {"name": "Space pictures", "does": "Cool pictures", "sample_ask": "Show one"}
    built = b.create(SPACE, [job], {"where": "local"})
    cand = {"full_name": "Stellarium/stellarium", "name": "stellarium", "stars": 10163, "ref": "github:Stellarium/stellarium",
            "description": "Free planetarium for your computer.", "readme_steps": [], "runtime": "", "source": "github"}
    body = {"jobs": [{**job, "plan": {"candidates": []}},
                     {"name": "Also popular for astronomy: stellarium", "does": "Free planetarium", "popular": True,
                      "plan": {"candidates": [cand]}}]}
    got = b.set_plan(built["id"], body, {"where": "local"}, "")
    card = got["card"]
    assert [p["value"] for p in card["popular_offers"]] == ["popular:1"] and card["popular_offers"][0]["ticked"] is False
    assert any(ln.startswith("Also popular for astronomy: stellarium (10,163 stars)") for ln in card["lines"])
    assert "for 1 job " in card["sentence"] and not card.get("jobs_keep")
    b.change(built["id"], lambda x: x.update(consent={"id": "c1", "said": ""}))
    b.fix_use(built["id"], "c1")                                                       # her Yes with nothing ticked
    assert b.read(built["id"])["use_fixed"]["off"] == [f"{built['id']}-1"]
    built2 = b.create(SPACE, [job], {"where": "local"})
    b.set_plan(built2["id"], body, {"where": "local"}, "")
    b.change(built2["id"], lambda x: x.update(consent={"id": "c2", "said": ""}))
    b.set_use(built2["id"], "c2", ["popular:1"], pending=lambda _c: True)
    b.fix_use(built2["id"], "c2")
    assert not b.read(built2["id"])["use_fixed"].get("off")                               # ticked: it is tried too


# ── C: one project, one job ──────────────────────────────────────────────────────────────────────────────

def test_one_project_is_the_first_pick_of_one_job_only():
    news = {"full_name": "ex/worldmonitor", "name": "worldmonitor", "description": "A daily news dashboard for space"}
    other = {"full_name": "ex/sky-db", "name": "sky-db", "description": "A space facts database"}
    pics = {"full_name": "ex/apod-view", "name": "apod-view", "description": "Space pictures of the day"}
    rows = [{"n": 0, "name": "Space facts database", "does": "Facts about space", "plan": {"candidates": [news, other]}},
            {"n": 1, "name": "Daily space news", "does": "A daily news briefing", "plan": {"candidates": [news, pics]}}]
    find.one_first_each(rows, {0: [["space", "database"]], 1: [["space", "news"]]})
    assert rows[1]["plan"]["candidates"][0] is news                # the job it fits best keeps it first
    assert [c["full_name"] for c in rows[0]["plan"]["candidates"]] == ["ex/sky-db", "ex/worldmonitor"]   # lower, kept
    mine = {"full_name": "me/mine", "name": "mine", "description": "x", "source": find.ORIGIN}
    rows = [{"n": 0, "name": "A", "plan": {"candidates": [mine, other]}}, {"n": 1, "name": "B", "plan": {"candidates": [mine, pics]}}]
    find.one_first_each(rows)
    assert rows[0]["plan"]["candidates"][0] is mine and rows[1]["plan"]["candidates"][0] is mine   # hers stay first


# ── D: store apps, skills and datasets obey the same rule ────────────────────────────────────────────────

def test_a_store_app_not_about_the_goal_is_not_offered_and_a_real_one_still_is(tmp_path):
    shop = store_apps(Registry(tmp_path / "r.db"))                 # the store apps the repo ships
    assert {"freshtable", "trivia", "calendar", "alarmflow"} <= {a["id"] for a in shop}
    fresh = next(a for a in shop if a["id"] == "freshtable")
    cases = [(SPACE, _job(0, "Space image gallery", "Shows cool photos and images of space")),
             (GARDEN, _job(0, "Garden watering reminder", "Notifies you with the right amount of water for your plants")),
             (GARDEN, _job(0, "Garden planting calendar", "Tells you when to plant each crop")),
             (WEDDING, _job(0, "Wedding run of show", "A minute by minute schedule for the big day"))]
    for goal, job in cases:
        terms = find.goal_subject(goal)
        other = find.other_words(goal, [job], terms)
        assert find.store_by_words(job, shop, terms, other) == {}, job["name"]
        for app in shop:
            assert not store.about_job(job, app, terms, other), (job["name"], app["id"])
    # Before D181, one shared ordinary word ("photo", "image") offered the pantry app for space pictures.
    assert find.store_by_words(cases[0][1], shop)["package"] == "freshtable"
    meals = "A meal planning bot for our family recipes"
    job = _job(0, "Weekly meal plan", "Plans our dinners from our recipes")
    terms = find.goal_subject(meals)
    assert terms == ["meal"]
    other = find.other_words(meals, [job], terms)
    assert find.store_by_words(job, shop, terms, other)["package"] == "freshtable"
    assert store.about_job(job, fresh, terms, other)


def test_skills_are_on_subject_once_each_and_at_most_three_ticked_by_what_they_do():
    rows = [{"name": n, "source": "skills_sh", "url": f"https://skills.sh/ex/{n}/{n}", "does": d, "judged": True} for n, d in (
        ("sky-tour-guide", "A guided tour of the night sky for astronomy fans"),
        ("star-chart", "Draws a star chart for a place and time"),
        ("sky-tour-guide", "A guided tour of the night sky for astronomy fans"),
        ("apod-reader", "Reads the astronomy picture of the day"),
        ("meteor-alerts", "Says when a meteor shower is up"))]
    jobs = [{"n": 0, "name": "Space sky guide", "does": "", "pasted": [],
             "plan": {"reuse": None, "candidates": [], "look": rows[:3], "not_used": [], "notes": []}},
            {"n": 1, "name": "Space pictures", "does": "", "pasted": [],
             "plan": {"reuse": None, "candidates": [], "look": rows[2:], "not_used": [], "notes": []}}]
    out = store.card(SPACE, jobs, [], {"where": "local"})
    offers = out["skill_offers"]
    assert [o["name"] for o in offers] == ["sky-tour-guide", "star-chart", "apod-reader"]
    assert offers[0]["line"] == "A guided tour of the night sky for astronomy fans: https://skills.sh/ex/sky-tour-guide/sky-tour-guide"
    assert any(ln.startswith("More skills that match, not ticked: meteor-alerts") for ln in out["lines"])
    # The finder's rule for a skill row: its own words, never its name ("recipe-create-meet-space").
    terms = find.build_subject(["astronomy", "space"], SPACE)
    other = find.other_words(SPACE, [], terms)
    meet = {"name": "recipe-create-meet-space", "description": "Create a Google Meet space and share the link"}
    assert not find.subject_evidence(meet, terms, other)
    assert find.subject_evidence({"name": "x", "description": rows[0]["does"]}, terms, other | {"tour"})
    ids = [s["name"] for s in REAL["skills_space_photo"]["skills"]]      # skills.sh: a name, no description
    assert not any(find.subject_evidence({"name": n}, terms, other) for n in ids)


def test_a_dataset_not_about_the_goal_is_not_offered_and_a_real_one_is_said_plainly():
    row = kmod._cfg()["catalogs"]["datagov"]
    found = knowledge_readers.datagov_found(json.dumps(REAL["datagov_celestial"]).encode(), row)
    titles = [x["title"] for x in found]
    assert titles, "the trimmed real answer still reads"
    terms = find.build_subject(["astronomy", "space"], SPACE)
    other = find.other_words(SPACE, [{"name": "Space pictures", "does": "Cool pictures of space"}], terms)
    topics = ["celestial objects", "astronomy photos"]
    assert kmod.best_offers({"datagov": found}, topics, SPACE) != []           # before D181: offered by raw title
    assert kmod.best_offers({"datagov": found}, topics, SPACE, terms, other) == []
    good = [dict(found[0], id=f"apod-{n}", title=f"APOD archive {n}",
                 summary=f"Astronomy pictures of the day and the constellations, set {n}. Each with its caption.")
            for n in range(3)]
    got = kmod.best_offers({"datagov": good + found}, topics, SPACE, terms, other)
    assert len(got) == kmod.DATASETS_MAX == 2
    assert got[0]["title"] == "Astronomy pictures of the day and the constellations, set 0"     # its own words
    assert "Download Astronomy pictures of the day" in got[0]["line"]


# ── D181 addendum: what the build may raise after her Yes ─────────────────────────────────────────────────────

class _BuildLink:
    """The Core link a build uses, as a double: the store's apps, a scripted judge, and every store add asked."""

    def __init__(self, brain):
        self.brain, self.adds = brain, []

    def registry(self):
        return {"rows": [], "store": [{"id": "calendar", "name": "Calendar", "description": "Add an event to the calendar"},
                                      {"id": "skywatch", "name": "Skywatch", "description": "Tonight's planets and stars"}]}

    def brain_json(self, system, user, **limits):
        return self.brain(system, user)

    def store_add(self, jid, pid):
        self.adds.append(pid)
        raise AssertionError("no card may be raised in this test")


def _builder(tmp_path, brain, plan_store=None):
    import threading
    from puffpai_core.zone3.toolsmith import agent
    b = agent.Builder.__new__(agent.Builder)
    b.link, b.cache, b._store_lock = _BuildLink(brain), tmp_path, threading.Lock()
    job = {"id": "j0", "n": 0, "name": "Daily space updates", "plan": {"candidates": [], **({"store": plan_store} if plan_store else {})}}
    b.b = {"goal": SPACE, "jobs": [job]}
    return b


def test_during_the_build_a_store_app_neither_on_the_plan_nor_judged_yes_is_never_raised(tmp_path):
    b = _builder(tmp_path, _judge(["planets"]))
    said = b._add_store("calendar", "Calendar", "j0", None, "")
    assert said.startswith("Calendar was not on the plan you said Yes to") and b.link.adds == []
    assert b._store_allowed() == {"skywatch"}                              # the judge's yes may be raised
    quiet = _builder(tmp_path, lambda s, u: None)                          # no judge answer: only the plan's
    assert quiet._store_allowed() == set()
    planned = _builder(tmp_path, lambda s, u: None, {"package": "calendar", "name": "Calendar", "judged": True})
    assert planned._store_allowed() == {"calendar"}


def test_unticked_popular_rows_are_no_jobs_at_all_and_a_ticked_one_is_named_for_its_project():
    def pop(n, name):
        return {"id": f"b-{n}", "n": n, "name": f"Also popular for astronomy: {name}", "popular": True,
                "plan": {"candidates": [{"name": name}]}, "run": {"state": "planned", "line": ""}}
    real = {"id": "b-0", "n": 0, "name": "Space pictures", "plan": {"candidates": []}, "run": {"state": "planned", "line": ""}}
    rows = [real] + [pop(n, f"p{n}") for n in range(1, 6)]
    kept = store.popular_at_yes(rows, {f"b-{n}" for n in range(1, 6)})
    assert kept == [real]                                                  # zero popular jobs, so zero build lines
    kept = store.popular_at_yes(rows, {f"b-{n}" for n in range(2, 6)})
    assert [j["name"] for j in kept] == ["Space pictures", "Try p1"]


# ── D181, close-out: the late fixes and the lead's store rule ────────────────────────────────────────────────

def test_a_judges_yes_counts_only_when_the_rules_also_put_it_on_the_subject(tmp_path):
    # Live, 11-11: the judge called a "text-space optimizer" a space news app. Its yes alone is no first pick.
    opt = {"full_name": "ex/textspace-opt", "name": "textspace-opt", "language": "Python", "stargazers_count": 19000,
           "description": "A text-space optimizer that trains skills for agents through trajectory updates"}
    job = _job(0, "Daily space updates", "A daily update on space news")
    f = _finder(tmp_path, {"astronomy+updates": [opt]}, _judge(["optimizer"]), jobs=[job])
    f.goal_text = SPACE
    plan = f.plan_job(job, [["astronomy", "updates"]], [], {})
    assert plan["candidates"] == [] and plan["notes"][0].startswith("Nothing ready-made")


def test_a_game_is_never_also_popular_unless_her_goal_names_games(tmp_path):
    game = {"full_name": "ex/star-trader", "name": "star-trader", "language": "C++", "stargazers_count": 9000,
            "description": "Explore the galaxy and trade", "topics": ["astronomy", "2d-game"]}
    star = dict(next(i for i in ASTRONOMY if i["full_name"] == "Stellarium/stellarium"))
    for goal, kept in ((SPACE, ["stellarium"]), ("A bot for space games and the night sky", ["star-trader", "stellarium"])):
        f = _finder(tmp_path, brain=lambda s, u: None, goal=goal)            # no judge: the rule list
        f.goal_text, f.shelf = goal, [game, star]
        f.look = lambda item: ({"steps": ["npm start"], "runtime": "node", "port": None, "docker_file": ""}, "")
        assert [c["name"] for c in f.popular([])] == kept


def test_a_store_app_the_judge_said_no_to_is_never_offered_and_with_no_judge_the_strict_rule_decides(tmp_path):
    shop = store_apps(Registry(tmp_path / "r.db"))
    meals = "A meal planning bot for our family recipes"
    job = {"n": 0, "name": "Weekly meal plan", "does": "Plans our dinners from our recipes", "pasted": []}
    rows = [{**job, "plan": {"candidates": [], "store": {"package": "freshtable", "name": "FreshTable"}}}]
    f = _finder(tmp_path, brain=_judge([]), goal=meals, terms=find.goal_subject(meals))
    f.goal_text, f.store_rows = meals, shop
    f.judge_offers(rows)
    assert "store" not in rows[0]["plan"]                                   # the judge's no
    rows[0]["plan"]["store"] = {"package": "freshtable", "name": "FreshTable"}
    f = _finder(tmp_path, brain=lambda s, u: None, goal=meals, terms=find.goal_subject(meals))
    f.goal_text, f.store_rows = meals, shop
    f.judge_offers(rows)
    offer = rows[0]["plan"]["store"]
    assert offer["judged"] is False                                         # no judge: the strict word rule decides
    terms = find.goal_subject(meals)
    other = find.other_words(meals, [job], terms)
    fresh = next(a for a in shop if a["id"] == "freshtable")
    assert store._store_offer(offer, shop, job, terms, other)["package"] == "freshtable"
    space_job = {"name": "Space image gallery", "does": "Shows cool photos and images of space"}
    terms = find.goal_subject(SPACE)
    assert store._store_offer(dict(offer), [fresh], space_job, terms, find.other_words(SPACE, [space_job], terms)) is None
