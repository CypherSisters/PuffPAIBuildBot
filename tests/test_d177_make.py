"""D177: when nothing ready-made passes for a job, the build makes the app, on a local and a cloud build alike. Agree
first, tests that fail first, small pieces, done only when it runs, a kept folder for Check again, a step budget, and
short words with a digit in app searches. Fake model, fake Core link; the Core's own check runs for real where said."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from puffpai_core.zone3.toolsmith import agent, assemble, find, make, scout
from puffpai_core.zone3.toolsmith.names import mixed_word_ok
from puffpai_core.zone3.toolsmith_host import knowledge

JOB = {"id": "j1", "n": 1, "name": "Tip helper", "does": "work out the tip on a bill", "plan": {"candidates": []}}
AGREED = {"does": "Works out the tip on a bill.", "does_not": "It does not pay, and it does not use the internet.",
          "tools": [{"name": "tip", "says": "Work out the tip for a bill and a percent.", "changes": False,
                     "ask": "what is a 20 percent tip on 50", "args": {"bill": 50, "percent": 20}}]}
TOOLS_PY = "def tip(bill, percent):\n    return {'tip': round(float(bill) * float(percent) / 100, 2)}\n"
PRE = "test_tip (__main__.T.test_tip) ... FAIL\ntest_token (__main__.T.test_token) ... ok\n"
GOOD = "test_tip (__main__.T.test_tip) ... ok\ntest_token (__main__.T.test_token) ... ok\n"


def call(name, args=None, n=1):
    return {"content": [{"type": "tool_use", "id": f"c{n}", "name": name, "input": args or {}}], "stop": "tool_use"}


class Link:
    """The Core, as far as a make reaches it. Every run, check and status is recorded."""

    def __init__(self, outputs=(), check=None, kept=None):
        self.files: dict[str, str] = {}
        self.outputs = list(outputs)
        self.check = check if check is not None else {"ok": True, "level": 2, "said": ""}
        self.kept_got = dict(kept or {})
        self.runs, self.status, self.kept, self.ended, self.checks = [], [], [], [], []
        self.found = 0
        self.added = None

    def try_resume(self, jid):
        return dict(self.kept_got)

    def found_add(self, jid, facts):
        self.found += 1
        return {"cand": {"ref": "made-1", "name": "Tip helper", "source": "made", "description": facts["what"]}}

    def try_open(self, jid, ref):
        return {"try_id": "t1", "port": 5001}

    def try_download(self, tid):
        return {"ok": True}

    def try_check(self, tid):
        return {"ok": True, "folder": "C:/made/tip-helper", "pkg_id": "tip-helper", "port": 5001}

    def try_write(self, tid, path, text):
        self.files[path] = text
        return {"ok": True}

    def try_fs(self, tid, op, path="", **_):
        if op == "read":
            return {"ok": path in self.files, "said": self.files.get(path, "")}
        if op == "delete":
            self.files.pop(path, None)
        return {"ok": True, "said": ""}

    def try_run(self, tid, req):
        self.runs.append(req)
        if req["args"][:1] == ["-m"]:
            return {"ok": True, "said": "The Core made .venv."}
        out = self.outputs.pop(0) if self.outputs else ""
        return {"ok": bool(out) and "FAIL" not in out and "ERROR" not in out, "said": "", "output": out, "exit": 0}

    def try_made_check(self, tid, manifest, calls):
        self.checks.append((manifest, calls))
        answers = self.check.get("answers") or {c[0]: {"ok": True, "text": '{"tip": 10.0}'} for c in calls}
        return {**self.check, "answers": answers}

    def try_keep(self, tid):
        self.kept.append(tid)
        return {"ok": True}

    def try_end(self, tid, remove=True):
        self.ended.append(tid)
        return {"ok": True}

    def try_add(self, tid, built_with, manifest=None):
        self.added = manifest
        return {"ok": True}

    def registry(self):
        return {"rows": []}

    def brain_json(self, system, user):
        raise RuntimeError("no local brain in this test")

    def job_status(self, jid, **fields):
        self.status.append(fields)
        return {}


class Hooks:
    label = ""

    def __init__(self):
        self.said = []

    def say(self, line):
        self.said.append(line)

    def now(self, line):
        pass

    def status(self, *a, **k):
        pass

    def stopped(self):
        return False

    def next_wanted(self):
        return False

    def wait_vault(self):
        return False

    def wait_for(self, ready, limit_s):
        return ready()


class Models:
    def __init__(self, script):
        self.cloud = {"company": "Acme"} if script is not None else None
        self.script = list(script or [])
        self.turns = []

    def make_turn(self, system, messages, tools, job=""):
        self.turns.append((messages, [t["name"] for t in tools]))
        return self.script.pop(0) if self.script else {"content": [{"type": "text", "text": "thinking"}], "stop": "end"}

    def used(self, local_only):
        return "Acme:m1" if self.cloud else "local"


class Builder:
    shell, os_name = "PowerShell", "Windows"

    def __init__(self, link, script=None, steps=12):
        self.link = link
        self.settings = {"where": "cloud" if script is not None else "local",
                         "budgets": {"adopt_steps": 20, "adopt_minutes": 12, "reads_per_try": 15, "repeats_to_end": 3,
                                     "failed_per_job": 2, "make_steps": steps},
                         "timing": {"poll_s": 0}}
        self.b = {"goal": "split the bill when we eat out"}
        self.info = {"tries_found": True}
        self.models = Models(script)
        self.statuses, self.proved = [], []

    def _status(self, jid, state, line="", **more):
        self.statuses.append((state, line))

    def _prove_service(self, job, pkg, manifest, hooks, chosen=False, made=None):
        self.proved.append((pkg, manifest, made))


def cloud_script(*code):
    return [call("agree", AGREED), call("write_tests", {"text": "import unittest\n# tests\n"}), *code]


def run(link, script=None, steps=12):
    b, tried = Builder(link, script, steps), []
    ok = make.Make(b, dict(JOB), Hooks(), {"try": None}, tried).run()
    return ok, b, tried


# -- agree first, tests first, done means it runs -----------------------------------------------------------------

def test_the_agreed_list_is_saved_with_the_try_and_reaches_the_made_apps_card_data():
    link = Link(outputs=[PRE, GOOD])
    ok, b, _tried = run(link, cloud_script(call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish")))
    assert ok
    spec = json.loads(link.files["spec.json"])
    assert spec["agreed"]["tools"][0]["name"] == "tip" and spec["agreed"]["by"] == "model"
    pkg, manifest, made = b.proved[0]
    assert made["agreed"]["tools"][0]["name"] == "tip" and any("What it does" in x for x in made["lines"])
    assert made["proof"]["asks"][0]["ok"] and made["proof"]["check"]["level"] == 2
    # The card is the app's own install card: its manifest carries the list (one definition, nothing else).
    kept = assemble.check_agreed(AGREED)[0]["tools"][0]          # as the Core keeps it: plain words
    assert link.added["abilities"]["tools"] == {"tip": kept["says"]}
    assert link.added["abilities"]["examples"] == {"tip": ["what is a 20 percent tip on 50"]}
    assert link.added["abilities"]["changes"] == [] and "does not pay" in link.added["description"]
    assert link.checks[0][1] == [["tip", {"bill": 50, "percent": 20}]]


def test_tests_come_before_code_and_one_that_passes_on_the_template_does_not_count():
    link = Link(outputs=[PRE, GOOD])
    ok, b, _ = run(link, cloud_script(call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish")))
    assert ok
    order = [n for _m, names in b.models.turns for n in names]
    assert order[:2] == ["agree", "write_tests"]    # agree, then tests, then code
    assert link.runs[0]["args"] == ["-m", "venv", ".venv"] and link.runs[1]["args"] == ["tests/harness.py"]
    told = json.dumps(b.models.turns[2][0])
    assert "These tests count: __main__.T.test_tip." in told and "test_token" not in told.split("These tests count")[1][:60]


def test_a_test_that_broke_after_the_template_still_blocks_done():
    late = "test_tip (__main__.T.test_tip) ... ok\ntest_token (__main__.T.test_token) ... FAIL\n"
    link = Link(outputs=[PRE, late, late])
    ok, _b, tried = run(link, cloud_script(call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish")), steps=5)
    assert not ok and "make these tests pass: __main__.T.test_token" in tried[-1]["why"]


def test_tests_that_all_pass_on_the_template_prove_nothing():
    link = Link(outputs=[GOOD, GOOD])
    ok, b, tried = run(link, cloud_script(call("write_tests", {"text": "x = 1\n"}, n=3)))
    assert not ok and "template does not already do" in tried[-1]["why"]


def test_code_before_tests_is_never_offered_and_the_tests_can_not_be_rewritten_later():
    link = Link(outputs=[PRE, GOOD])
    ok, b, _ = run(link, cloud_script(call("write_file", {"path": make.TEST_FILE, "text": "pass"}),
                                      call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish")))
    assert ok and link.files[make.TEST_FILE].startswith("import unittest")
    assert b.models.turns[1][1] == ["write_tests"]


@pytest.mark.parametrize("check", [
    {"ok": False, "level": 1, "said": "item 3: its health check did not pass"},
    {"ok": True, "level": 2, "said": "", "answers": {"tip": {"ok": False, "text": "That tool stopped with an error."}}},
])
def test_done_is_refused_when_the_check_fails_or_a_sample_ask_errors_even_if_the_model_says_finished(check):
    link = Link(outputs=[PRE, GOOD, GOOD, GOOD], check=check)
    ok, b, tried = run(link, cloud_script(call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish", n=2),
                                          call("finish", n=3), call("give_up", {"reason": "I am sure it works"})), steps=6)
    assert not ok and link.added is None and not b.proved
    line = tried[-1]["why"]
    assert line.startswith("not done yet") and "What is left" in line and make.KEPT_LINE in line
    result = link.status[-1]["result"]
    assert result["proof"]["result"] == "not_yet" and result["made"]["kept"] and result["made"]["left"]


def test_a_failed_make_keeps_its_folder_and_check_again_goes_on_from_there():
    link = Link(outputs=[PRE, GOOD], check={"ok": False, "level": 1, "said": "item 2: it does not start"})
    ok, _b, _ = run(link, cloud_script(call("write_file", {"path": "tools.py", "text": TOOLS_PY}), call("finish")), steps=4)
    assert not ok and link.kept == ["t1"] and not link.ended       # kept, not removed
    files = dict(link.files)
    again = Link(outputs=[GOOD], kept={"try_id": "t1", "port": 5001, "pkg_id": "tip-helper", "folder": "C:/made/tip-helper",
                                       "ref": "made-1", "name": "Tip helper"})
    again.files = files
    ok, b, _ = run(again, [call("write_file", {"path": "app.py", "text": files["app.py"]}), call("finish")])
    assert ok and again.found == 0                                   # no new app, no new folder
    assert b.models.turns[0][1] == ["write_file", "read_file", "run_tests", "finish", "give_up"]
    assert again.files[make.TEST_FILE] == files[make.TEST_FILE]       # the same tests, still counted


def test_the_make_budget_stops_a_runaway_make_and_says_so():
    endless = [call("write_file", {"path": "page.js", "text": "x".rjust(50)}, n=i) for i in range(2, 30)]
    link = Link(outputs=[PRE])
    ok, b, tried = run(link, cloud_script(*endless), steps=5)
    assert not ok and len(b.models.turns) == 5
    assert make.SPENT_LINE.format(n=5) in tried[-1]["why"]


def test_each_step_sends_only_the_task_and_the_last_step():
    link = Link(outputs=[PRE, GOOD])
    writes = [call("write_file", {"path": f"f{i}.py", "text": "y = 1\n" * 200}, n=i) for i in range(2, 6)]
    ok, b, _ = run(link, cloud_script(*writes, call("finish", n=9)))
    assert ok
    for messages, _names in b.models.turns:
        assert len(messages) <= 3 and messages[0]["role"] == "user"


def test_a_local_build_makes_the_template_app_and_proves_it_the_same_way():
    link = Link()
    ok, b, _ = run(link, None)
    assert ok and b.models.turns == [] and link.checks
    made = b.proved[0][2]
    assert made["agreed"]["by"] == "template" and len(made["proof"]["asks"]) == 4


def test_the_harness_summary_line_wins_over_a_long_traceback():
    out = "x" * 9000 + "\nMADE_TESTS " + json.dumps({"test_app.T.test_tip": "ERROR", "test_app.T.test_ok": "ok"}) + "\n"
    assert make.parse_tests(out) == {"test_app.T.test_tip": "ERROR", "test_app.T.test_ok": "ok"}
    assert make.TEST_RUN["args"] == ["tests/harness.py"]


# -- one definition: the manifest's tools and the server's tools/list ----------------------------------------------

def test_manifest_and_server_tools_come_from_one_definition_and_the_core_calls_each_sample_ask(tmp_path):
    from puffpai_core.zone3.toolsmith_host.trials import Trials, TryRecord
    folder = tmp_path / "state" / "packages" / "tip-helper"
    made = assemble.make_app("split the bill", {"name": "Tip helper", "does": "work out the tip"}, folder=folder,
                             package_id="tip-helper")
    spec = {**made.spec, "agreed": AGREED}
    (folder / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (folder / "tools.py").write_text(TOOLS_PY, encoding="utf-8")
    (folder / "puffpai.json").unlink()
    manifest = assemble.manifest_for(spec, "tip-helper")

    class Host:
        state = tmp_path / "state"
    rec = TryRecord(id="t1", build_id="b1", job_id="j1", cand={"ref": "m", "name": "Tip helper", "source": "made"},
                    port=0, folder=folder, pkg_id="tip-helper")
    got = Trials(Host()).made_check(rec, manifest, [["tip", {"bill": 50, "percent": 20}]])
    assert got["ok"] and got["level"] >= 2, got["said"]
    assert got["answers"]["tip"]["ok"] and "10.0" in got["answers"]["tip"]["text"]
    bad = Trials(Host()).made_check(rec, {**manifest, "origin": "adopted:https://github.com/x/y"}, [])
    assert not bad["ok"]
    # The manifest names exactly the server's tools, with the same sentences (check item 11 passed above too).
    assert manifest["abilities"]["tools"] == {"tip": AGREED["tools"][0]["says"]}
    assert not list((tmp_path / "state" / "packages" / ".staging").glob("check-*"))


def test_an_agreed_list_with_a_secret_or_a_bad_name_is_sent_back():
    _a, problems = assemble.check_agreed({**AGREED, "tools": [{"name": "Bad Name", "says": "x", "ask": "", "args": {}}]})
    assert problems
    _a, problems = assemble.check_agreed({**AGREED, "tools": [{**AGREED["tools"][0], "name": "save_password",
                                                               "says": "Save the password for the bank."}]})
    assert any("vault" in p for p in problems)


# -- the cloud conversation: the code starts the make ----------------------------------------------------------------

class SearchBuilder:
    def __init__(self, replies, plan):
        self.link = Link()
        self.settings = {"budgets": {"failed_per_job": 2}}
        self.b = {"goal": "a 3d printer manager"}
        self.info = {"tries_found": True}
        self.models = type("M", (), {"cloud": {"company": "Acme"}})()
        self.made, self.statuses = [], []
        self.replies = list(replies)
        self.job = {**JOB, "plan": plan}

    def _make_app(self, job, hooks, current, tried):
        self.made.append(job["id"])
        return True

    def may_make(self):
        return True

    def enough(self, tried):
        return agent.ENOUGH_LINE.format(n=len(tried)) if len(tried) >= 2 else ""

    def _try_one(self, job, cand, label, hooks, current, tried, chosen=False):
        tried.append({"name": cand["name"], "ref": cand["ref"], "why": "it did not start"})
        return "failed"

    def _status(self, jid, state, line="", **more):
        self.statuses.append((jid, state, line))

    def _ask_holds(self, *a):
        return []

    tried_text = staticmethod(agent.tried_line)


def search(monkeypatch, replies, plan=None):
    plan = plan or {"candidates": []}
    b = SearchBuilder(replies, plan)
    hooks = Hooks()
    hooks.models = type("M", (), {"find_turn": lambda self, s, m, t: b.replies.pop(0) if b.replies else
                                  {"content": [{"type": "text", "text": "..."}], "stop": "end"}, "company": "Acme"})()
    monkeypatch.setattr(scout.Search, "task", lambda self: "the task")
    s = scout.Search(b, [b.job], {"j1": hooks}, {"try": None})
    return s, b


def test_on_a_cloud_build_a_job_with_nothing_found_gets_a_make_started_by_the_code(monkeypatch):
    s, b = search(monkeypatch, [call("state_needs", {"needs": ["a tip helper"]}), call("finish", {"reason": "nothing fits"}, 2)])
    assert s.run() and b.made == ["j1"]
    assert not any(state == "nothing_found" for _j, state, _l in b.statuses)


def test_told_making_is_next_and_the_model_does_not_start_it_the_core_does(monkeypatch):
    plan = {"candidates": [{"ref": "a", "name": "A", "url": "https://github.com/x/a"},
                           {"ref": "b", "name": "B", "url": "https://github.com/x/b"}]}
    replies = [call("state_needs", {"needs": ["x"]}), call("try_app", {"url_or_ref": "a", "covers": ["j1"]}, 2),
               call("try_app", {"url_or_ref": "b", "covers": ["j1"]}, 3),
               {"content": [{"type": "text", "text": "Let me think."}], "stop": "end"}]
    s, b = search(monkeypatch, replies, plan)
    assert s.run() and b.made == ["j1"]
    told = [m for m in s.messages if m["role"] == "user" and any("next step: call build_app" in str(x.get("content"))
                                                                  for x in m["content"])]
    assert told


def test_the_model_starting_the_make_itself_makes_once(monkeypatch):
    s, b = search(monkeypatch, [call("state_needs", {"needs": ["x"]}),
                                call("build_app", {"kind": "app", "what": "a tip helper", "covers": ["j1"]}, 2)])
    assert s.run() and b.made == ["j1"]


# -- the digits rule (a privacy screen: both directions) --------------------------------------------------------------

@pytest.mark.parametrize("word", ["3d", "4k", "mp3", "h264", "2fa", "x265"])
def test_short_mixed_words_pass(word):
    assert mixed_word_ok(word)
    assert knowledge.topic_problem(f"{word} manager", mixed=True) == ""


@pytest.mark.parametrize("words", ["555 1234", "555-1234", "call 5551234", "221b baker street", "12 main street",
                                   "2026-11-11", "may12 party", "11 11 2026", "10.0.0.1", "1234567890", "4111111111111111",
                                   "a1234 unit", "sw1a 1aa", "12a elm"])
def test_numbers_addresses_dates_and_long_numbers_are_still_refused(words):
    assert knowledge.topic_problem(words, mixed=True) != ""


def test_knowledge_topics_stay_letters_only_and_the_finder_keeps_3d():
    assert knowledge.topic_problem("3d printer", mixed=False) != ""
    assert knowledge.clean_topics(["3d printer manager"], lambda t: t, household=[], mixed=True) == ["3d printer manager"]
    assert knowledge.clean_topics(["3d printer manager"], lambda t: t, household=[]) == []
    assert find.query_words("3d printer manager") == ["3d", "printer", "manager"]
    assert find.query_words("call 555-1234 on 2026-11-11") == ["call"]
