"""Voice's setup fetches nothing unpinned: every pip line installs only hashed files, and the one source build (srt)
uses the hashed setuptools installed before it, never one pip fetches for a build of its own.

Proven once for real by hand (lane t11-punch2): these exact lines in a new Python 3.11 venv on Windows, ``-v`` showing
no "Installing build dependencies" and every download from a hashed line."""

from __future__ import annotations

import json
import shlex

from conftest import REPO

PKG = REPO / "packages" / "local-voice"


def _pip_lines():
    setup = json.loads((PKG / "puffpai.json").read_text(encoding="utf-8"))["run"]["default"]["setup"]
    return [shlex.split(line) for line in setup if " -m pip " in line]


def _hashed(name):
    lines = [x for x in (PKG / name).read_text(encoding="ascii").splitlines() if x.strip()]
    return lines and all("==" in x and "--hash=sha256:" in x for x in lines)


def test_every_pip_line_installs_only_hashed_files():
    lines = _pip_lines()
    assert lines
    for argv in lines:
        assert "--require-hashes" in argv and "--only-binary=:all:" in argv and "--no-cache-dir" in argv
        assert argv[argv.index("-r") + 1] and _hashed(argv[argv.index("-r") + 1])
        assert not [a for a in argv if a.endswith((".whl", ".tar.gz")) or "==" in a]    # no package named outside a file


def test_a_source_build_never_fetches_its_own_build_tools():
    lines = _pip_lines()
    builds = [i for i, argv in enumerate(lines) if any(a.startswith("--no-binary") for a in argv)]
    assert builds
    for i in builds:
        assert "--no-build-isolation" in lines[i]
        before = [argv[argv.index("-r") + 1] for argv in lines[:i]]
        assert "build-requirements.txt" in before
    pins = (PKG / "build-requirements.txt").read_text(encoding="ascii")
    assert pins.startswith("setuptools==") and "--hash=sha256:" in pins
