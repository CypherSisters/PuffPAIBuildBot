"""D192: Toolsmith's own process imports nothing from the Core's side of the wall.

Toolsmith runs as ``python -I -m puffpai_core.zone3.toolsmith`` (``toolsmith_host.process``). It reaches the Core only
over its token routes. Two checks:
- every module of the package, imported in a fresh ``-I`` Python, leaves no ``toolsmith_host``, vault, consent or
  Core API module in ``sys.modules``;
- no import statement anywhere in the package, also those inside a function (which load only when called), names
  ``toolsmith_host``, the vault, consent or the Core API.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import puffpai_core
from puffpai_core.zone3 import toolsmith as toolsmith_pkg

CORE = Path(puffpai_core.__file__).resolve().parent.parent
PKG = Path(toolsmith_pkg.__file__).resolve().parent
FORBIDDEN = ("puffpai_core.zone3.toolsmith_host", "puffpai_core.zone1.vault", "puffpai_core.consent", "puffpai_core.api")

PROBE = r"""
import json, pkgutil, sys
sys.path.insert(0, sys.argv[1])
import puffpai_core.zone3.toolsmith as ts
names = ["puffpai_core.zone3.toolsmith." + m.name for m in pkgutil.iter_modules(ts.__path__)]
import importlib
for n in names:
    importlib.import_module(n)
print(json.dumps({"imported": names, "modules": sorted(sys.modules)}))
"""


def test_importing_every_toolsmith_module_loads_nothing_from_the_core_side(tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    out = subprocess.run([sys.executable, "-I", str(probe), str(CORE)], capture_output=True, text=True, timeout=120,
                         cwd=str(tmp_path))
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert "puffpai_core.zone3.toolsmith.agent" in got["imported"] and "puffpai_core.zone3.toolsmith.__main__" in got["imported"]
    bad = [m for m in got["modules"] if any(m == f or m.startswith(f + ".") for f in FORBIDDEN)]
    assert bad == [], bad


def _absolute(module: str, level: int, here: str) -> str:
    if not level:
        return module
    base = here.split(".")[: len(here.split(".")) - level]
    return ".".join(base + ([module] if module else []))


def test_no_import_in_the_package_names_the_core_side():
    found = []
    for path in sorted(PKG.rglob("*.py")):
        here = "puffpai_core.zone3.toolsmith." + path.stem if path.stem != "__init__" else "puffpai_core.zone3.toolsmith._"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = _absolute(node.module or "", node.level, here)
                names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            for n in names:
                if any(n == f or n.startswith(f + ".") for f in FORBIDDEN):
                    found.append(f"{path.name}:{node.lineno} {n}")
    assert found == [], found
