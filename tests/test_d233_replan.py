"""D233 (fourth round): a re-plan keeps what her build reads and reads nothing new.

The window's "Let it go online and look again" plans an existing build again from its goal, which for a chat build is
the MODEL's job text. Reading subjects (and her GitHub address) are read only from what she typed herself (``words``);
a re-plan names the build it re-plans (``from_build``) and the Core copies that build's ``read_subjects`` unchanged.
"""

from __future__ import annotations

from puffpai_core import wiring
from puffpai_core.zone3.toolsmith_host import knowledge as K
from test_d231_her_repo import HELLO_URL
from test_d231_her_repo_address import _owner, w  # noqa: F401 - the fixture

HER = "connect my ComfyUI, and add books about first aid"
MODEL = "Connect ComfyUI and get image generation books"


def _chat_build(w):
    ask = wiring.chat_toolsmith(w.core, w.app, wait_s=1, every_s=0.01)
    ask(MODEL, {"her_device": True, "her_words": HER, "notify": lambda c: None})
    (b,) = w.host.store.all()
    assert b["goal"] == MODEL and b["read_subjects"] == ["first aid"]
    return b


def test_a_replan_naming_its_build_keeps_her_subjects(w):
    b = _chat_build(w)
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": b["goal"], "from_build": b["id"]}, headers=o)
    nb = w.host.store.read(r.json["id"])
    assert r.status_code == 201 and nb["read_subjects"] == ["first aid"] and K.wanted(nb) is True


def test_a_goal_alone_is_never_read_for_subjects(w):
    """The checker's probe: the old window sent {goal} only; the model's "image generation books" is never read."""
    b = _chat_build(w)
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": b["goal"]}, headers=o)
    nb = w.host.store.read(r.json["id"])
    assert r.status_code == 201 and nb.get("read_subjects") == [] and K.wanted(nb) is False


def test_a_replan_never_adds_a_github_project_from_the_goal(w):
    c, o = _owner(w)
    first = c.post("/v1/toolsmith/plan", json={"goal": "a recipe box", "words": "a recipe box"}, headers=o).json
    for body in ({"goal": f"add {HELLO_URL}"}, {"goal": f"add {HELLO_URL}", "from_build": first["id"]}):
        r = c.post("/v1/toolsmith/plan", json=body, headers=o)
        assert r.status_code == 201 and "repo_add" not in r.json, body
    assert w.cloned == []
    # her typed words still add it
    r = c.post("/v1/toolsmith/plan", json={"goal": f"add {HELLO_URL}", "words": f"add {HELLO_URL}"}, headers=o)
    assert r.status_code == 202 and r.json["ok"] is True and w.cloned == [HELLO_URL]


def test_a_replan_of_an_unknown_build_reads_nothing(w):
    c, o = _owner(w)
    r = c.post("/v1/toolsmith/plan", json={"goal": "add books about knots", "from_build": "20991231-000000-abcdef"},
               headers=o)
    nb = w.host.store.read(r.json["id"])
    assert nb.get("read_subjects") == [] and K.wanted(nb) is False
