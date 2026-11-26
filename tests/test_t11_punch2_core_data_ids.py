"""No package may take the name of a folder the Core keeps in the data folder, and removing one never deletes it."""

import json

import pytest

from conftest import yes
from puffpai_core.packages import manifest as manifest_mod
from puffpai_core.packages.manager import AddError


@pytest.fixture
def quiet(core):
    core.packages.start_after_install = False
    return core


def _id(folder, new_id):
    path = folder / "puffpai.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["id"] = new_id
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def test_the_list_is_the_folders_the_core_really_uses(tmp_path):
    from puffpai_core import owner_files
    from puffpai_core.zone1 import fetched, uploads
    names = {uploads.FOLDER, owner_files.MY_FILES, fetched.root(tmp_path).name}
    assert {n.casefold() for n in names} == set(manifest_mod.CORE_DATA_FOLDERS)


@pytest.mark.parametrize("bad", ["knowledge", "uploads", "Uploads"])
def test_every_kind_is_refused_a_core_data_folder_id(hello_copy, bad):
    data = _id(hello_copy, bad)
    assert data["kind"] != "knowledge"
    line = manifest_mod.CORE_DATA_LINE.format(id=bad)
    assert line in manifest_mod.validate(data)
    assert line not in manifest_mod.validate({**data, "id": "knowledge-two"})


def test_add_refuses_a_core_data_folder_id(quiet, drawbridge, hello_copy, state):
    _id(hello_copy, "uploads")
    with pytest.raises(AddError) as e:
        quiet.packages.add(str(hello_copy))
    assert manifest_mod.CORE_DATA_LINE.format(id="uploads") in e.value.problems
    assert quiet.registry.get("uploads") is None


def test_remove_never_deletes_a_core_data_folder(quiet, drawbridge, hello_copy, state):
    # One installed before the refusal existed: let it in with the list empty, then put the list back.
    real = manifest_mod.CORE_DATA_FOLDERS
    manifest_mod.CORE_DATA_FOLDERS = frozenset()
    try:
        _id(hello_copy, "uploads")
        assert yes(quiet, quiet.packages.add(str(hello_copy)))["status"] == "installed"
    finally:
        manifest_mod.CORE_DATA_FOLDERS = real
    hers = state / "data" / "uploads" / "her-photo.txt"
    hers.write_text("hers", encoding="utf-8")
    out = quiet.packages.remove("uploads", keep_data="delete")
    assert out["removed"] and out["data_kept"]
    assert hers.read_text(encoding="utf-8") == "hers"
    assert quiet.registry.get("uploads") is None
