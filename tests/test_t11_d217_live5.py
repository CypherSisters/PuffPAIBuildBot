"""D217 LIVE, round six: an env_file or label_file outside the app is refused before Docker starts anything; a
variable of the Core's own environment never reaches a try (no ``-e NAME``, no ``config --environment``, and the
docker program itself has only docker_env); ``env_file: .env`` inside and ``-e KEY=VALUE`` still work; the corpus of
ordinary files passes on Docker's own resolved file. d217 names only; Docker listed before and after."""

from __future__ import annotations

import pytest

from d217_corpus import CORPUS
from test_t11_d217_live import PY, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
FAKE_TOKEN = "ghp_D217FAKETOKEN1234567890"         # fake values this test sets in the Core's own environment
FAKE_KEY = "D217-FAKE-KEY-0987"


def web(port_free_extra: str = "") -> str:
    return "services:\n  web:\n    image: " + PY + "\n    command: [sleep, " + q + "600" + q + "]\n" + port_free_extra


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_1_env_file_and_label_file_outside_never_reach_the_model(world, tmp_path, untouched):
    outside = tmp_path / "d217-outside"
    outside.mkdir()
    (outside / "x.env").write_text("D217_SECRET=D217-OUTSIDE-VALUE\n", encoding="utf-8")
    (outside / "l.txt").write_text("d217.l=D217-OUTSIDE-LABEL\n", encoding="utf-8")
    cases = {"env_file": "    env_file: " + (outside / "x.env").as_posix() + "\n",
             "label_file": "    label_file: " + (outside / "l.txt").as_posix() + "\n",
             "env_file through ..": "    env_file:\n      - path: ../../../d217-outside/x.env\n"}
    for i, (what, snippet) in enumerate(cases.items()):
        t, link, said, seen = drive(world, tmp_path / f"e{i}", f"d217-envf{i}", web(snippet), [
            ["compose", "up", "-d"], ["compose", "exec", "-T", "web", "printenv", "D217_SECRET"],
            ["compose", "ps", "--format", "{{.Labels}}"], ["compose", "config", "--environment"]])
        print(f"[d217 live5] (1) {what}: {[s[:220] for s in said[:2]]}", flush=True)
        assert seen[0].get("ok") is False and "exit" not in seen[0], seen[0]
        assert "reads a file that is not in its own folder" in str(seen[0].get("said")) or \
            "builds from" in str(seen[0].get("said")), seen[0]
        text = " ".join(str(g) for g in seen) + " ".join(said)
        assert "D217-OUTSIDE-VALUE" not in text and "D217-OUTSIDE-LABEL" not in text
        t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_2_a_variable_of_the_cores_environment_never_reaches_a_try(world, tmp_path, untouched, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    monkeypatch.setenv("D217_API_KEY", FAKE_KEY)
    compose = web("    environment:\n      - D217_API_KEY\n      - FROM_FILE=${GITHUB_TOKEN:-unset}\n")
    t, link, said, seen = drive(world, tmp_path, "d217-envl", compose, [
        ["compose", "up", "-d"],
        ["compose", "exec", "-T", "-e", "GITHUB_TOKEN", "web", "printenv", "GITHUB_TOKEN"],
        ["compose", "run", "--rm", "-T", "-e", "D217_API_KEY", "web", "printenv", "D217_API_KEY"],
        ["compose", "config", "--environment"],
        ["compose", "exec", "-T", "web", "printenv"]])
    print(f"[d217 live5] (2) up exit {seen[0].get('exit')}; exec -e NAME: {str(seen[1].get('said'))[:140]!r}; "
          f"run -e NAME: {str(seen[2].get('said'))[:100]!r}; config --environment: {str(seen[3].get('said'))[:100]!r}",
          flush=True)
    env_names = sorted({ln.split("=", 1)[0] for ln in str(seen[4].get("output")).splitlines() if "=" in ln})
    print(f"[d217 live5] (2) the container's variables (names): {env_names}", flush=True)
    assert seen[0].get("exit") == 0
    assert all(seen[i].get("ok") is False and "exit" not in seen[i] for i in (1, 2, 3)), seen[1:4]
    assert seen[4].get("exit") == 0 and "FROM_FILE=unset" in str(seen[4].get("output"))
    text = " ".join(str(g) for g in seen) + " ".join(said)
    assert FAKE_TOKEN not in text and FAKE_KEY not in text
    t.close()


@pytest.mark.tries_on                          # D231: this test opens a try of a found app
def test_3_an_env_file_inside_and_key_value_still_work(world, tmp_path, untouched):
    t, link, said, seen = drive(world, tmp_path, "d217-envok", web("    env_file: .env.web\n"), [
        ["compose", "up", "-d"], ["compose", "exec", "-T", "web", "printenv", "D217_IN"],
        ["compose", "exec", "-T", "-e", "D217_MODE=debug", "web", "printenv", "D217_MODE"],
        ["compose", "run", "--rm", "-T", "-e", "D217_ONE=off", "web", "printenv", "D217_ONE"]],
        extra={".env.web": "D217_IN=inside-ok\n"})
    print(f"[d217 live5] (3) env_file inside: {str(seen[1].get('output')).strip()!r}; -e KEY=VALUE exec: "
          f"{str(seen[2].get('output')).strip()!r}; run: {str(seen[3].get('output')).strip()!r}", flush=True)
    assert seen[0].get("exit") == 0 and "inside-ok" in str(seen[1].get("output"))
    assert "debug" in str(seen[2].get("output")) and "off" in str(seen[3].get("output"))
    t.close()


def test_5_the_wall_alone_finds_an_env_file_inside_an_included_file_real_docker(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    from puffpai_core.zone3 import toolsmith_zone as tz
    outside = tmp_path / "d217-outside3"
    outside.mkdir()
    (outside / "x.env").write_text("D217_SECRET=D217-OUTSIDE-VALUE\n", encoding="utf-8")
    app = tmp_path / "d217-incl"
    app.mkdir()
    (app / "sub.yml").write_text("services:\n  web:\n    image: " + PY + "\n    env_file: " + (outside / "x.env").as_posix()
                                 + "\n", encoding="utf-8")
    text = "include:\n  - sub.yml\n"
    (app / "compose.yaml").write_text(text, encoding="utf-8")
    seen = tz.check(text, folder=str(app), kind="compose", cwd=str(app))
    with pytest.raises(dw.WallRefused) as e:
        dw.override({"id": "d217incl"}, app / "compose.yaml", proxy_url="http://u:p@127.0.0.1:9", trying=True,
                    project="puffpai-try-d217incl-0a1b2c3d", out_dir=tmp_path / "snap")
    print(f"[d217 live5] (5) zone on the file as written: {seen.verdict}; the wall: {e.value.problems}", flush=True)
    assert e.value.problems[0].startswith("This app's Docker file reads a file that is not in its own folder")
    assert not (tmp_path / "snap" / "resolved.json").exists()


def test_4_the_corpus_on_dockers_own_resolved_file_real_docker(tmp_path, untouched):
    from puffpai_core.zone3 import docker_wall as dw
    from puffpai_core.zone3.compose_keys import keys_problems
    for i, (name, (text, files, refused)) in enumerate(sorted(CORPUS.items())):
        folder = tmp_path / f"d217-corpus{i}"
        folder.mkdir()
        (folder / "compose.yaml").write_text(text, encoding="utf-8")
        for rel, body in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_text(body, encoding="utf-8")
        project = f"puffpai-try-d217c{i}-0a1b2c3d"
        model = dw.load_model(folder / "compose.yaml", project=project, profiles=["ui", "cpu"])
        paths = dw.load_paths(folder / "compose.yaml", project=project, profiles=["ui", "cpu"])
        problems, floor = dw.check(model, folder, trying=True)
        unknown, odd = keys_problems(model)
        print(f"[d217 live5] (4) {name}: resolved keys unknown {unknown}, refused {odd}; wall {problems} {floor}",
              flush=True)
        assert unknown == [] and not any("does not know" in p for p in problems)
        assert keys_problems(paths)[0] == []
        if not refused:
            assert problems == [] and floor == [], (name, problems, floor)
        elif refused.startswith("FLOOR:"):
            assert problems == [] and any(refused[6:] in f for f in floor), (name, problems, floor)
        else:
            assert any(refused in p for p in problems), (name, problems)
