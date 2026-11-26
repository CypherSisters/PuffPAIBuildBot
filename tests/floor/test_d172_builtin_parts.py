"""D172 and X10: the parts shipped inside BuildBot's own packages folder are installed with it, with no card (running the
installer is the owner's consent for those). Anything else still raises her card, and nothing in the Core makes an
answered consent without her answer route."""

import os
import re
import shutil
import subprocess

import pytest

from conftest import REPO
from puffpai_core.api import create_app
from puffpai_core.api.app import wire_core
from puffpai_core.packages import manager as manager_mod
from puffpai_core.packages.manager import INSTALLER_YES, NotSystemPart, SYSTEM_PARTS

CORE = REPO / "core" / "puffpai_core"


@pytest.fixture
def core(state):
    return wire_core(create_app(state))


def _pending(core, staged):
    return (core.consent.get(staged["consent_id"]) or {}).get("status") == "pending"


def test_the_built_in_parts_raise_no_card_and_touch_no_consent(core):
    before = core.consent.list()
    got = core.packages.add_system_parts()
    assert [r["status"] for r in got] == ["installed"] * len(SYSTEM_PARTS), got
    assert core.consent.list() == before
    assert all(core.registry.get(pid)["yes_record"] == INSTALLER_YES for pid in SYSTEM_PARTS)


def test_a_third_party_package_with_a_built_in_id_raises_a_card(core, tmp_path):
    other = tmp_path / "elsewhere" / "desktop"
    shutil.copytree(REPO / "packages" / "desktop", other)
    assert _pending(core, core.packages.add(str(other)))
    with pytest.raises(NotSystemPart):                          # and the narrow path is not reachable by its id
        core.packages._install_system_part("freshtable")
    assert core.registry.get("desktop") is None


def _link(link, target):
    if os.name == "nt":
        got = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=30)
        return got.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


def test_a_link_to_the_built_in_folder_raises_a_card(core, tmp_path, monkeypatch):
    base = tmp_path / "packages"
    base.mkdir()
    if not _link(base / "desktop", REPO / "packages" / "desktop"):
        pytest.skip("this computer can't make a link here")
    from puffpai_core import desktop
    monkeypatch.setattr(desktop, "builtin_dir", lambda: base)
    with pytest.raises(NotSystemPart):
        core.packages._install_system_part("desktop")
    got = {r["id"]: r for r in core.packages.add_system_parts()}
    assert got["desktop"]["status"] == "card" and _pending(core, got["desktop"])
    assert core.registry.get("desktop") is None


def test_a_built_in_folder_holding_another_id_raises_a_card(core, tmp_path, monkeypatch):
    base = tmp_path / "packages"
    shutil.copytree(REPO / "packages" / "desktop", base / "desktop")
    text = (base / "desktop" / "puffpai.json").read_text(encoding="utf-8").replace('"id": "desktop"', '"id": "not-desktop"')
    (base / "desktop" / "puffpai.json").write_text(text, encoding="utf-8")
    from puffpai_core import desktop
    monkeypatch.setattr(desktop, "builtin_dir", lambda: base)
    with pytest.raises(NotSystemPart):
        core.packages._install_system_part("desktop")
    got = {r["id"]: r for r in core.packages.add_system_parts()}
    assert got["desktop"]["status"] == "card" and _pending(core, got["desktop"])
    assert core.registry.get("desktop") is None and core.registry.get("not-desktop") is None


def test_the_built_in_path_never_calls_the_consent_store():
    src = (CORE / "packages" / "manager.py").read_text(encoding="utf-8")
    body = src[src.index("    def _install_system_part"):src.index("    def update_builtin")]
    assert "self.consent" not in body and ".answer(" not in body and "self.add(" not in body


def test_no_core_code_answers_a_card_for_the_owner():
    """Every consent answer in the Core: her answer routes, her typed Yes in the terminal, a refusal, or the plan Yes
    she gave covering an app on that plan (lane I2a). None says Yes as the Core or as BuildBot."""
    hits = []
    for path in CORE.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.answer\(", line) and "consent" in line:
                hits.append((path.relative_to(CORE).as_posix(), n, line.strip()))
    for where, _n, line in hits:
        assert "by=\"core" not in line and "by='core" not in line and "part of BuildBot" not in line, (where, line)
    assert not hasattr(manager_mod, "SYSTEM_PART_BY")
