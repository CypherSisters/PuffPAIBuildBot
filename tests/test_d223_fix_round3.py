"""D223 third fix round: the one name rule (``names.name_problem``) reads joined words, case turns and look-alike digits,
refuses port talk and words that coax her answer; and a card that shows a name a PACKAGE chose says the port first and
the name as the package's word.

Values only: no server, no port is dialled.
"""

from __future__ import annotations

import json

import pytest

from conftest import HELLO, REPO
from puffpai_core import names
from puffpai_core.consent import card_view
from puffpai_core.consent.shown import local_lines
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.packages.manager import PackageManager, what_changed

PID = "comfy-link"

#: Names an independent check found the round 2 rule still accepted.
REFUSED = ["BuildBotCore", "PuffPAICore", "Brain", "0llama", "Core2", "OllamaAPI", "Ollama2", "BuildB0t", "Bu1ldBot",
           "Build Bot", "Build-Bot", "Toolsmith2", "Br1dge", "C0re", "Vau1t", "CoreAPI", "port8421", "8420 API",
           "Ports 1 to 65535", "AllPorts", "all ports", "Safe to allow", "Nothing at all", "Approve this", "Read only",
           "Trusted"]
#: More of the same kinds: each look-alike digit, all capitals, a digit kept inside a word, proxy, the other coaxing words.
REFUSED_MORE = ["VAU1T", "C0RE", "Br1dg3", "Pr0xy", "Proxy", "5afe", "0K", "Okay", "Yes", "Harmless", "Secure App",
                "Official", "Verified", "Allowed", "Approved", "Trust", "Bu1ldB0t", "T00lsm1th", "Dr4wbr1dg3",
                "Puff Puff", "Ollama_Server", "my-puffpai", "MyBrain", "Office 365", "1234"]
#: A later check: a capital I read as l, digits 8 6 9, one letter in another case, plurals and more coaxing words.
REFUSED_LATER = ["OIIama", "OIlama", "OlIama", "0IIama", "BuiIdBot", "BuiId-Bot", "TooIsmith", "VauIt", "BraIn",
                 "BrIdge", "8uildBot", "BuildB8t", "6uildbot", "oK", "yEs", "sAFE", "cores", "vaults", "brains",
                 "bridges", "puffs", "proxies", "trustworthy", "safest", "safely", "safety", "secured", "authorized",
                 "permitted", "accepted", "legit", "benign", "risk", "harm", "sure", "fine", "yep", "yeah", "approval",
                 "officially"]
#: Real programs: a word that only contains one of ours, or a short number, passes.
KEPT = ["Vaultwarden", "Brainstorm", "Score Keeper", "Cambridge", "ComfyUI", "Stable Diffusion 3", "Word", "LM Studio",
        "Home Assistant", "Jellyfin", "Plex", "n8n", "Stable Diffusion", "C++", "Home-Assistant_2", "Coreline",
        "Comfy1", "Illustrator", "InDesign", "IINA", "Immich", "Ignition", "GIMP", "Blender", "Obsidian", "Audacity",
        "Krita", "Inkscape", "Paperless", "Syncthing"]


def with_name(name: str, *, reach: bool = False) -> dict:
    data = json.loads((HELLO / "puffpai.json").read_text(encoding="utf-8"))
    data.update(id=PID, name="Comfy Link")
    data["needs"] = {"hosts": []}
    if reach:
        data["reach"] = {"way": "files", "what": name}
    else:
        data["needs"]["local_services"] = [{"name": name, "port": 9000}]
    return data


# -- part 1: the rule ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", REFUSED + REFUSED_MORE + REFUSED_LATER)
def test_the_rule_refuses_it(name):
    assert names.name_problem(name), name


@pytest.mark.parametrize("name", REFUSED + REFUSED_MORE + REFUSED_LATER)
@pytest.mark.parametrize("where", ["local_services", "reach.what"])
def test_the_manifest_refuses_it_in_both_places(name, where):
    assert manifest_mod.validate(with_name(name, reach=where == "reach.what")), (where, name)


@pytest.mark.parametrize("name", KEPT)
def test_a_real_programs_name_passes(name):
    assert names.name_problem(name) == "", name


@pytest.mark.parametrize("name", KEPT)
@pytest.mark.parametrize("where", ["local_services", "reach.what"])
def test_the_manifest_keeps_a_real_programs_name(name, where):
    assert manifest_mod.validate(with_name(name, reach=where == "reach.what")) == [], (where, name)


@pytest.mark.parametrize("name, why", [
    ("Build-Bot", "it names a part of BuildBot"), ("Brain", "it names a part of BuildBot"),
    ("C0re", "it names a part of BuildBot"), ("port8421", "it reads like a port, not a program's name"),
    ("8420 API", "it reads like a port, not a program's name"), ("AllPorts", "it reads like a port, not a program's name"),
    ("Safe to allow", "it reads like advice on your answer, not a program's name"),
    ("Read only", "it reads like advice on your answer, not a program's name")])
def test_the_reason_is_plain(name, why):
    assert names.name_problem(name) == why


def test_the_words_it_reads():
    assert names.words_of("CoreAPI") == ["core", "api"]
    assert "core" in names.words_of("Core2") and "c0re" in names.words_of("C0re")
    assert names.words_of("ComfyUI") == ["comfy", "ui"]
    assert names.words_of("APIServer")[:2] == ["api", "server"]


def test_the_shape_limits_still_hold():
    for bad in ("", "x" * 41, "Comfy  UI", " ComfyUI", "Comfy.UI", "Comfy\tUI", "Соre", "0", "42"):
        assert names.name_problem(bad), ascii(bad)
    assert names.name_problem("x" * 40) == ""


def test_the_built_in_package_and_the_connector_templates_still_validate():
    data = json.loads((REPO / "packages" / "comfyui" / "puffpai.json").read_text(encoding="utf-8"))
    assert manifest_mod.local_service_problems(data) == []
    for way in ("web-api", "files", "command"):
        data = json.loads((REPO / "templates" / f"connector-{way}" / "puffpai.json").read_text(encoding="utf-8"))
        assert manifest_mod.local_service_problems(data) == [], way


# -- part 2: whose word the name is -------------------------------------------------------------------------------------

LINE = 'It will talk to a program on this computer at port 9000. This package calls it "ComfyUI".'


def test_the_install_card_says_the_port_first_and_the_name_as_the_packages_word():
    card = PackageManager._card(with_name("ComfyUI"), "local:x", None, "t", None)
    assert local_lines(card) == [LINE]
    card["drawbridge"] = {"line": "ok"}
    lines = card_view(card)["lines"]
    assert LINE in lines
    assert not any("talk to \"ComfyUI\"" in x for x in lines)               # never the old order


def test_the_update_card_says_the_same():
    new = with_name("ComfyUI")
    new["needs"]["local_services"].append({"name": "Stand-in", "port": 9001})
    changed = what_changed(with_name("ComfyUI"), new)
    assert changed["local_services"]["added"] == ['port 9001 (this package calls it "Stand-in")']
    lines = local_lines(PackageManager._card(new, "local:x", None, "t", PID, changed))
    assert lines[-1] == ('New programs on this computer it asks to talk to: port 9001 (this package calls it '
                         '"Stand-in"). Your Yes lets it talk to them too.')


def test_the_plan_card_says_the_same():
    from puffpai_core.packages.plan_cover import difference
    envelope = {"jobs": [{"name": "j", "candidates": ["github:a/b"]}], "install_hosts": [], "plan_hosts": []}
    m = {**with_name("ComfyUI"), "origin": "adopted:https://github.com/a/b", "kind": "app", "abilities": {}}
    out = difference(m, envelope, "github:a/b", {"verdict": "allow"})
    assert ('It talks to programs on this computer your plan did not list: port 9000 (this package calls it '
            '"ComfyUI").') in out


def test_shown_and_claimed_are_the_one_way():
    assert names.shown("ComfyUI") == '"ComfyUI"'
    assert names.claimed("ComfyUI", 8188) == 'port 8188 (this package calls it "ComfyUI")'
