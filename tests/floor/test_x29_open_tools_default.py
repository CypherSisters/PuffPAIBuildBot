"""X29 (D173) on the default path (D231, tries off): the model may call only Toolsmith's fixed tools and the tools she
granted on the plan she said Yes to. With tries off nothing is tried, so no tool of hers is offered or granted: the plan
card has no tool ticks and the envelope lends none, Toolsmith's process can't name one for the model, and a call to one
is refused with nothing run. The tries-on half of the promise is ``test_x29_toolsmith_open_tools.py``."""

import pytest

from open_tools_kit import Kit
from puffpai_core.zone3.toolsmith import recommend
from puffpai_core.zone3.toolsmith.errors import Refused
from puffpai_core.zone3.toolsmith_host import settings as settings_mod


@pytest.fixture
def kit(tmp_path, state):
    k = Kit(tmp_path, state)
    k.add("newsfeed", tools=[("top_headlines", "Today's top news headlines")])
    k.add("calendar", data_dir="data/calendar", tools=[("list_events", "Events on your calendar")])
    return k


def test_no_tool_of_hers_is_offered_granted_or_callable_with_tries_off(kit, state):
    assert recommend.tries_on(settings_mod.read(state)) is False
    b, _cid = kit.plan()
    assert not (b.get("card") or {}).get("tool_offers") and not (b.get("envelope") or {}).get("tools")
    assert not any("Toolsmith may also use these" in ln for ln in (b.get("card") or {}).get("lines") or [])

    def yes(x):                                          # as if she said Yes to it: still nothing is granted
        x["yes"] = {"given": True, "consent_id": "c_test", "sha": x["plan_sha"]}
    kit.host.store.change(b["id"], yes)
    for name in ("newsfeed__top_headlines", "calendar__list_events", "search_knowledge"):
        with pytest.raises(Refused):
            kit.host.agent_tool_call(b["id"], {"name": name, "args": {}})
    with pytest.raises(Refused):
        kit.host.agent_model(b["id"], {"system": "s", "messages": [], "tools": [{"name": "newsfeed__top_headlines"}]})
    assert kit.calls == []
