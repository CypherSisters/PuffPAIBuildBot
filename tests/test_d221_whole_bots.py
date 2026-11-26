"""D221: a whole PuffPAI bot (this product or a sibling persona) is never offered as an app, on any path a found
project reaches a plan card or a try: GitHub search and her own list (plan_job), the subject shelf, rows to look at,
the cloud model's own finds (scout rows, the Core's found_add) and the Core's plan check. A real app from the same
owner and a look-alike name from another owner are kept."""

import json
from types import SimpleNamespace

import pytest

from toolsmith_fakes import FakePorts
from puffpai_core.zone3.toolsmith import find
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith.scout import Search
from puffpai_core.zone3.toolsmith_host import store
from puffpai_core.zone3.toolsmith_host.service import ToolsmithHost

RAW = "https://raw.githubusercontent.com/"
README = "# {n}\nA home assistant bot.\n## Quick start\n```bash\nnpm install\nnpm start\n```\n"
BOT = "CypherSisters/HomeBotBuild"
BOT2 = "cyphersisters/homebotfounders"           # any case
APP = "CypherSisters/puffpai-packages"           # a real app repo of the same owner
LOOKALIKE = "someone/HomeBotBuild"               # the same name, another owner


def _item(full, **kw):
    return {"full_name": full, "name": full.split("/")[1], "description": "A home assistant bot for your home",
            "stargazers_count": 500, "language": "Python", "topics": ["home-automation"], "archived": False,
            "fork": False, "default_branch": "main", "license": {"spdx_id": "MIT"}, **kw}


@pytest.fixture
def ports(tmp_path):
    items = [_item(BOT), _item(BOT2), _item(APP), _item(LOOKALIKE)]
    web = {"https://api.github.com/search/repositories?*": (200, json.dumps({"total_count": 4, "items": items}))}
    for full in (BOT, BOT2, APP, LOOKALIKE):
        web[RAW + f"{full}/main/README.md"] = (200, README.format(n=full))
    return FakePorts(tmp_path, web=web)


def _job():
    return {"n": 0, "name": "home assistant bot", "does": "Runs my home", "sample_ask": "Is the light on?", "pasted": []}


def test_the_list_is_data_and_names_the_bots():
    assert {BOT.lower(), BOT2, "cyphersisters/buildbotv2", "cyphersisters/puffpaibuildbot"} <= find.WHOLE_BOTS
    assert APP.lower() not in find.WHOLE_BOTS and "cyphersisters/puffpai-store" not in find.WHOLE_BOTS
    assert find.whole_bot({"full_name": "CYPHERSISTERS/HOMEBOTBUILD"})
    assert not find.whole_bot({"full_name": LOOKALIKE})
    assert not find.whole_bot({"full_name": BOT, "host": "codeberg.org"})   # another place's owner is someone else
    assert find.not_an_app(_item(BOT)) == find.WHOLE_BOT_WHY
    assert find.not_an_app(_item(APP)) == "" and find.not_an_app(_item(LOOKALIKE)) == ""


def test_plan_job_drops_the_bots_quietly_and_keeps_the_rest(ports, tmp_path):
    f = find.Finder(ports, tmp_path / "cache")
    plan = f.plan_job(_job(), [["home", "assistant"]], [], {})
    names = {c["full_name"].lower() for c in plan["candidates"]}
    assert APP.lower() in names and LOOKALIKE.lower() in names
    assert BOT.lower() not in names and BOT2 not in names
    said = json.dumps(plan).lower()
    assert "cyphersisters/homebot" not in said                         # nothing on the card names it, not used either
    assert find.WHOLE_BOT_WHY.lower() not in said


def test_her_own_list_drops_the_bots(ports, tmp_path):
    f = find.Finder(ports, tmp_path / "cache")
    f._own = [_item(BOT, mine=False), _item(APP, mine=True)]           # her starred and own projects (D135)
    hers = f.hers_for(_job(), [["home", "assistant"]])
    assert {i["full_name"] for i in hers} == {BOT, APP}                # found ...
    plan = f.plan_job(_job(), [["home", "assistant"]], [], {})
    names = {c["full_name"] for c in plan["candidates"]}
    assert APP in names and BOT not in names                           # ... and never on the card


def test_only_bots_found_says_the_usual_nothing_found(tmp_path):
    web = {"https://api.github.com/search/repositories?*": (200, json.dumps({"items": [_item(BOT)]})),
           RAW + f"{BOT}/main/README.md": (200, README.format(n=BOT))}
    f = find.Finder(FakePorts(tmp_path, web=web), tmp_path / "cache")
    plan = f.plan_job(_job(), [["home", "assistant"]], [], {})
    assert plan["candidates"] == [] and plan["not_used"] == [] and "look" not in plan
    line = find.nothing_line({**_job(), "plan": plan})
    assert line == "Nothing found yet. Paste a GitHub address for this job."


def test_a_row_to_look_at_on_a_bot_page_is_dropped(ports, tmp_path):
    f = find.Finder(ports, tmp_path / "cache")
    rows = [{"look": True, "name": "HomeBot", "url": f"https://github.com/{BOT}", "source": "brave",
             "description": "home assistant"},
            {"look": True, "name": "packages", "url": f"https://github.com/{APP}", "source": "brave",
             "description": "home assistant"}]
    f.rows = {"brave": {}}
    f.round = SimpleNamespace(wait=lambda *a: None, take=lambda n: list(rows), whole_rows=lambda: [])
    f.from_files = True
    f.other_places(_job(), [["home", "assistant"]], 0.0)
    assert [r["url"] for r in f.looks] == [f"https://github.com/{APP}"]


def test_the_subject_shelf_drops_the_bots(ports, tmp_path):
    f = find.Finder(ports, tmp_path / "cache")
    f.subject = ["home"]
    f.subject_tags = lambda: ["home-automation"]
    shelf = {str(i["full_name"]).lower() for i in f.subject_shelf()}
    assert BOT.lower() not in shelf and BOT2 not in shelf


def test_the_cloud_models_finds_cannot_reach_a_try():
    # The model sees no row for a bot (scout) ...
    me = SimpleNamespace(seen={})
    assert Search._row(me, _item(BOT)) is None
    assert Search._row(me, _item(APP))["url"] == f"https://github.com/{APP}"
    # ... and naming one anyway is refused by the Core (found_add), any case, any address form.
    for url in (f"https://github.com/{BOT}", f"git@github.com:{BOT2}.git", f"https://github.com/{BOT}/tree/main"):
        with pytest.raises(Refused, match="whole PuffPAI bot"):
            ToolsmithHost._found_cand({"url": url, "known": False})
    assert ToolsmithHost._found_cand({"url": f"https://github.com/{APP}", "known": False})["full_name"] == APP
    assert ToolsmithHost._found_cand({"url": f"https://github.com/{LOOKALIKE}", "known": False})["full_name"] == LOOKALIKE


def test_the_core_never_keeps_a_bot_on_a_plan_but_keeps_her_own_paste():
    base = {"name": "x", "runtime": "python", "source": "github"}
    assert store._candidate({**base, "full_name": BOT}) is None
    assert store._candidate({**base, "full_name": APP})["full_name"] == APP
    assert store._candidate({**base, "full_name": LOOKALIKE})["full_name"] == LOOKALIKE
    assert store._candidate({**base, "full_name": BOT, "source": "pasted"})["full_name"] == BOT   # her own pick
