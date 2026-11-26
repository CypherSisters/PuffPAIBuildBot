"""``puffpai new provider labels|bridge <id>`` and ``puffpai check --floor <folder>`` (D185)."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

#: The example each sort starts from: a copy of the built-in example package, with its own id and name.
EXAMPLES = {"labels": "example-labels", "bridge": "example-blocklist"}
NEW_ID = r"[a-z][a-z0-9-]{1,39}"


def new(sort: str | None, id: str | None, here: Path | None = None) -> int:
    from ..wizard.terminal import cli_command
    if sort not in EXAMPLES or not id:
        print("puffpai new provider labels <id>   a Zone 1 labels provider (marks words from a list as private)")
        print("puffpai new provider bridge <id>   a Zone 3 bridge provider (flags places from a block list)")
        print("Other zone providers are not built yet: docs/04_DEVELOPERS.md, quick start 10.")
        return 2
    if not re.fullmatch(NEW_ID, id):
        print("A package's id is lower case letters, digits and dashes, starting with a letter.")
        return 2
    source = Path(__file__).resolve().parents[3] / "packages" / EXAMPLES[sort]
    dest = (here or Path.cwd()) / id
    if dest.exists():
        print(f"{dest} is already there. Nothing was written.")
        return 1
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    path = dest / "puffpai.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    name = id.replace("-", " ").title()
    manifest.update(id=id, name=name, author="you", version="0.1.0")
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Started {name} ({sort} provider) in {dest}.")
    print("Edit it, then check its floor suite and add it (it stays off until you turn it on):")
    print(f"  {cli_command('check', '--floor', str(dest))}")
    print(f"  {cli_command('add', str(dest))}")
    return 0


def check_floor(folder: str) -> int:
    from .floor import check_folder
    report = check_folder(folder)
    for line in report.lines():
        print(line)
    return 0 if report.passed else 1


__all__ = ["EXAMPLES", "check_floor", "new"]
