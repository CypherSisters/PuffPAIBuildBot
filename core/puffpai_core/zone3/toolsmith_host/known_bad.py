r"""Known bad packages (D195): before a try, what a found app will pull in is checked against public lists.

**What is read.** The declared dependencies in the download's own files, as data, never by running anything:
``requirements*.txt`` (and the files they include with ``-r``/``-c``), ``pyproject.toml``, ``setup.cfg``,
``package.json`` and ``package-lock.json``/``npm-shrinkwrap.json``, at the top of the app's folder and one folder down
(never ``node_modules``, tests, docs or examples, never through a link). ``setup.py`` is code and is never read or
run. Each file has a size cap; a name or version that is not a plain one is dropped. Declared and locked only: what pip
or npm would resolve beyond these files (the full tree) is not seen here, nor what an install step downloads.

**What is sent.** Only public package names, exact versions and their ecosystem (``PyPI``, ``npm``): to OSV
(``api.osv.dev``, which carries the OpenSSF malicious packages list, ids ``MAL-``, and the PyPI, npm and GitHub
advisories), then one known problem by its id; and a package's own page on its registry (``pypi.org``,
``registry.npmjs.org``) for how new it is. Nothing about the owner, the bot, the job or her files. Every send is the
Core's own, through the Bridge (:func:`core_sender`); the caller's ``send`` does the rest in tests and in a later
recheck of installed apps.

**Verdicts** (:func:`check`): ``refuse`` (a package on the malicious list), ``hold`` (her Yes first: a look-alike of a
much used name first released 2 years ago or less, a package first released under 14 days ago, or a list that could not
be reached or a file that could not be read), ``warn`` (a line on the card only: ONE line for every known problem of
the app's packages, a look-alike whose age could not be read, ONE line counting the ages that could not be read) or
``pass``. A known problem never holds (the lead's decision 11-12, D195); each one is kept as a ``detail`` finding for
the record and D198.

Public API (also for the later daily recheck): :func:`collect`, :func:`check`, :func:`for_try`, :func:`core_sender`,
and for the try's hold path :func:`hold_keys`, :func:`covered`, :func:`refusal`, :func:`job_line`, :func:`card_lines`,
:func:`record_lines`.
"""

from __future__ import annotations

import configparser
import json
import math
import os
import re
import stat
import time
import tomllib
import urllib.parse
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Any, Callable, Iterable

OSV_BATCH = "https://api.osv.dev/v1/querybatch"
OSV_VULN = "https://api.osv.dev/v1/vulns/"
PYPI_JSON = "https://pypi.org/pypi/{name}/json"
#: PyPI's feed of a project's newest 40 releases (about 11 KB): when it holds fewer, its oldest is the first release.
PYPI_RSS = "https://pypi.org/rss/project/{name}/releases.xml"
RSS_ITEMS = 40
NPM_DOC = "https://registry.npmjs.org/{name}"
NEW_DAYS = 14
#: A look-alike name whose first release is older than this is an established package of its own, not a trick.
ESTABLISHED_DAYS = 730
MAX_FILE_BYTES = 1_000_000
MAX_LOCK_BYTES = 8_000_000
MAX_FILES = 50
MAX_PACKAGES = 3000
BATCH = 500
PAGES = 3
MAX_DETAILS = 100
MAX_AGE_LOOKUPS = 40
OSV_REPLY_BYTES = 4_000_000
VULN_REPLY_BYTES = 1_000_000
REGISTRY_REPLY_BYTES = 6_000_000
TIMEOUT_S = 20.0
#: All the lookups of one check together: past it, what is left counts as "could not be looked up" (her Yes).
BUDGET_S = 120.0

#: The words on the tries card (D189) and in the docs. True for what :func:`for_try` sends.
TRIES_LINE = ("Before a try, the names of the public packages it needs are checked against a public list of known bad "
              "packages (osv.dev), and how new they are (PyPI, npm). Nothing about you is sent.")
UNREACHABLE_LINE = "Could not check the known bad list (osv.dev), so the packages it needs were not checked."
NOT_RUN_LINE = "The known bad check could not run, so the packages it needs were not checked."

Send = Callable[[str, str, "bytes | None", int], "tuple[int, bytes]"]

_PYPI_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")
_NPM_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]{0,60}/)?[A-Za-z0-9_~][A-Za-z0-9._~-]{0,180}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+!_-]{0,63}$")
_NPM_EXACT = re.compile(r"^[=v]?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]{1,60})?)$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{1,63}$")
_REQ = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]{0,200}\])?\s*((?:[<>=!~(;].*)?)$")
_PY_EXACT = re.compile(r"^={2,3}\s*([A-Za-z0-9][A-Za-z0-9.+!_-]{0,63})\s*$")
_REQ_FILE = re.compile(r"^requirements[A-Za-z0-9._-]{0,60}\.txt$", re.I)
_SKIP_DIRS = frozenset({"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "test", "tests",
                        "__tests__", "fixtures", "testdata", "examples", "example", "docs", "doc", ".github"})
_LOCKS = ("package-lock.json", "npm-shrinkwrap.json")
_SAFE_TEXT = re.compile(r"[^A-Za-z0-9 .,:;()'/_+-]")
_REPARSE_POINT = 0x400


# -- reading the files: hostile input, data only ------------------------------------------------------------------

def _is_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _read(path: Path, cap: int) -> str:
    """The file's text, at most *cap* bytes, or :class:`ValueError` (too big, not a plain file, can't be read)."""
    if not os.path.lexists(path):
        raise ValueError("it is not there")
    if _is_link(path) or not path.is_file():
        raise ValueError("it is a link or not a plain file")
    with open(path, "rb") as fh:
        raw = fh.read(cap + 1)
    if len(raw) > cap:
        raise ValueError("it is too big to read")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _pypi_norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pkg(eco: str, name: Any, spec: Any, rel: str, direct: bool = True) -> dict | None:
    """One package as kept and sent, or None when its name is not a plain one. ``version`` only when exact."""
    name, spec = str(name or "").strip(), " ".join(str(spec or "").split())[:200]
    if eco == "PyPI":
        if not _PYPI_NAME.match(name):
            return None
        m = _PY_EXACT.match(spec.split(";", 1)[0].strip())
        version = m.group(1) if m and "*" not in m.group(1) else ""
        name = _pypi_norm(name)
    else:
        if not _NPM_NAME.match(name) or len(name) > 214:     # npm's names keep their case: JSONStream is not jsonstream
            return None
        m = _NPM_EXACT.match(spec)
        version = m.group(1) if m else ""
    if version and not _VERSION.match(version):
        version = ""
    return {"ecosystem": eco, "name": name, "version": version, "spec": spec, "file": rel, "direct": direct}


def _requirements(root: Path, rel: str, out: list, notes: list, unread: list, seen: set, depth: int = 0) -> None:
    if rel in seen or depth > 3:
        return
    seen.add(rel)
    try:
        text = _read(root / rel, MAX_FILE_BYTES)
    except (OSError, ValueError) as exc:
        unread.append({"file": rel, "why": str(exc) if isinstance(exc, ValueError) else "it could not be read"})
        return
    text = re.sub(r"\\\r?\n", " ", text)
    for raw in text.splitlines()[:5000]:
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line:
            continue
        if line.startswith("-"):
            opt, _, arg = line.partition(" ")
            opt, arg = opt.split("=", 1) if "=" in opt and not arg else (opt, arg.strip())
            if opt in ("-r", "--requirement", "-c", "--constraint") and arg:
                inc = (Path(rel).parent / arg.strip()).as_posix()
                try:
                    inside = os.path.commonpath([os.path.realpath(root), os.path.realpath(root / inc)]) \
                        == os.path.realpath(root)
                except ValueError:
                    inside = False
                if inside and "://" not in arg:
                    _requirements(root, os.path.normpath(inc).replace("\\", "/"), out, notes, unread, seen, depth + 1)
            elif opt in ("-e", "--editable") and arg.strip() not in ("", ".", "./"):
                _unchecked(out, arg, rel)
            elif opt in ("-i", "--index-url", "--extra-index-url", "-f", "--find-links"):
                host = urllib.parse.urlsplit(arg.strip()).hostname or ""
                if host and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
                    notes.append(f"{rel} names another place to get packages ({host}). Only the places on the plan "
                                 "are open while it installs.")
            continue
        m = _REQ.match(line)
        if not m or "://" in line or re.search(r"\s@\s|^[^;]*@", line):
            if line not in (".", "./"):                # the app's own folder is not a dependency
                _unchecked(out, line, rel)             # a path, an address or ``name @ url``: not from PyPI
            continue
        p = _pkg("PyPI", m.group(1), m.group(2), rel)
        if p:
            out.append(p)


def _unchecked(out: list, spec: Any, rel: str, name: Any = "") -> None:
    """A dependency the files name that comes from somewhere other than PyPI or npm's registry (a git address, a link, a
    file path): no public list can name it, so the card says it was not checked. Kept as ``{"unchecked": words}`` in
    *out* (:func:`collect` takes them out): its plain name when it has one, else what the file says, cut."""
    shown = str(name or "").strip()
    if not shown:
        head = str(spec or "").split(";", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9@][A-Za-z0-9._/-]{0,80})\s*(?:\[[^\]]*\])?\s*@\s*\S", head)
        shown = m.group(1) if m else head
    shown = _text(shown, 60)
    if shown:
        out.append({"unchecked": f"{shown} ({_text(rel, 60)})"})


def _pep508(items: Any, rel: str, out: list) -> None:
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, str):
            continue
        if "://" not in item and "@" not in item.split(";", 1)[0]:
            m = _REQ.match(item.strip())
            p = _pkg("PyPI", m.group(1), m.group(2), rel) if m else None
            if p:
                out.append(p)
        else:
            _unchecked(out, item, rel)


def _pyproject(text: str, rel: str, out: list) -> None:
    data = tomllib.loads(text)
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    _pep508(project.get("dependencies"), rel, out)
    for extra in (project.get("optional-dependencies") or {}).values() if isinstance(
            project.get("optional-dependencies"), dict) else []:
        _pep508(extra, rel, out)
    groups = data.get("dependency-groups")
    for group in groups.values() if isinstance(groups, dict) else []:
        _pep508([g for g in group if isinstance(g, str)] if isinstance(group, list) else [], rel, out)
    build = data.get("build-system") if isinstance(data.get("build-system"), dict) else {}
    _pep508(build.get("requires"), rel, out)
    tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    pdm = tool.get("pdm") if isinstance(tool.get("pdm"), dict) else {}
    for group in (pdm.get("dev-dependencies") or {}).values() if isinstance(pdm.get("dev-dependencies"), dict) else []:
        _pep508(group, rel, out)                       # [tool.pdm.dev-dependencies]
    uv = tool.get("uv") if isinstance(tool.get("uv"), dict) else {}
    for key in ("dev-dependencies", "constraint-dependencies", "override-dependencies"):
        _pep508(uv.get(key), rel, out)                 # [tool.uv]
    for name, src in (uv.get("sources") or {}).items() if isinstance(uv.get("sources"), dict) else []:
        if isinstance(src, dict) and any(k in src for k in ("git", "path", "url")):
            _unchecked(out, "", rel, name)             # [tool.uv.sources]: from git, a path or a link
    hatch = tool.get("hatch") if isinstance(tool.get("hatch"), dict) else {}
    envs = (hatch.get("envs") or {}) if isinstance(hatch.get("envs"), dict) else {}
    for env in envs.values():
        if isinstance(env, dict):
            _pep508(env.get("dependencies"), rel, out)
            _pep508(env.get("extra-dependencies"), rel, out)
    poetry = tool.get("poetry") or {}
    if not isinstance(poetry, dict):
        return
    tables = [poetry.get("dependencies"), poetry.get("dev-dependencies")]
    tables += [g.get("dependencies") for g in (poetry.get("group") or {}).values()
               if isinstance(g, dict)] if isinstance(poetry.get("group"), dict) else []
    for table in tables:
        for name, spec in (table.items() if isinstance(table, dict) else []):
            if str(name).lower() == "python":
                continue
            if isinstance(spec, dict) and not spec.get("version"):
                if any(k in spec for k in ("git", "path", "url", "file")):
                    _unchecked(out, "", rel, name)     # a path, a git address: not from PyPI
                continue
            spec = spec.get("version") if isinstance(spec, dict) else spec
            spec = f"=={spec}" if isinstance(spec, str) and re.fullmatch(r"\d[\w.+!-]*", spec) else spec
            p = _pkg("PyPI", name, spec, rel)
            if p:
                out.append(p)


def _setup_cfg(text: str, rel: str, out: list) -> None:
    cfg = configparser.RawConfigParser(strict=False, interpolation=None)
    cfg.read_string(text)
    blocks = [cfg.get("options", "install_requires", fallback="")]
    if cfg.has_section("options.extras_require"):
        blocks += [v for _k, v in cfg.items("options.extras_require")]
    _pep508([ln.strip() for b in blocks for ln in str(b).splitlines() if ln.strip()], rel, out)


def _package_json(text: str, rel: str, out: list) -> None:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("it is not a list of settings")
    for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        table = data.get(key)
        for name, spec in (table.items() if isinstance(table, dict) else []):
            spec = str(spec) if isinstance(spec, (str, int, float)) else ""
            if spec.startswith("npm:"):                # an alias: the real package is named after "npm:"
                real, _, spec = spec[4:].rpartition("@") if spec[4:].rfind("@") > 0 else (spec[4:], "", "")
                name = real
            if re.match(r"^(?:[a-z+]+:|\.{0,2}/|~/|[\w.-]+/[\w.-]+(?:#.*)?$)", spec):
                if not spec.startswith(("workspace:", "link:", "catalog:")):
                    _unchecked(out, "", rel, name)     # git, file, a link to an archive, a GitHub "user/repo"
                continue                               # a workspace's own package: read from its own folder
            p = _pkg("npm", name, spec, rel)
            if p:
                out.append(p)


def _lock(text: str, rel: str, out: list) -> None:
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("it is not a list of settings")
    packages = data.get("packages")
    if isinstance(packages, dict):                     # lockfile v2 and v3
        for key, row in packages.items():
            if not key or "node_modules/" not in key or not isinstance(row, dict) or row.get("link"):
                continue
            if str(row.get("resolved") or "").startswith(("file:", "git")):
                _unchecked(out, "", rel, key.rsplit("node_modules/", 1)[1])
                continue
            p = _pkg("npm", key.rsplit("node_modules/", 1)[1], str(row.get("version") or ""), rel, direct=False)
            if p:
                out.append(p)
        return

    def walk(deps: Any, depth: int) -> None:          # lockfile v1
        if not isinstance(deps, dict) or depth > 64:
            return
        for name, row in deps.items():
            if isinstance(row, dict):
                p = _pkg("npm", name, str(row.get("version") or ""), rel, direct=False)
                if p:
                    out.append(p)
                walk(row.get("dependencies"), depth + 1)
    walk(data.get("dependencies"), 0)


def _pipfile(text: str, rel: str, out: list) -> None:
    """Pipenv's ``Pipfile`` (TOML): ``[packages]`` and ``[dev-packages]``, a name to ``"*"``, ``"==1.0"`` or a table."""
    data = tomllib.loads(text)
    for key in ("packages", "dev-packages"):
        table = data.get(key)
        for name, spec in (table.items() if isinstance(table, dict) else []):
            if isinstance(spec, dict):
                if any(k in spec for k in ("git", "path", "file", "hg", "svn", "bzr")):
                    _unchecked(out, "", rel, name)
                    continue
                spec = spec.get("version") or ""
            p = _pkg("PyPI", name, "" if spec == "*" else spec, rel)
            if p:
                out.append(p)


def _pipfile_lock(text: str, rel: str, out: list) -> None:
    """``Pipfile.lock`` (JSON): ``default`` and ``develop``, a name to ``{"version": "==1.0", ...}``."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("it is not a list of settings")
    for key in ("default", "develop"):
        table = data.get(key)
        for name, row in (table.items() if isinstance(table, dict) else []):
            if not isinstance(row, dict):
                continue
            if any(k in row for k in ("git", "path", "file", "hg", "svn", "bzr")):
                _unchecked(out, "", rel, name)
                continue
            p = _pkg("PyPI", name, str(row.get("version") or ""), rel, direct=False)
            if p:
                out.append(p)


def _toml_lock(text: str, rel: str, out: list) -> None:
    """``poetry.lock``, ``uv.lock``, ``pdm.lock`` (TOML): each ``[[package]]`` row's name and exact version. A row from
    git, a folder, a file or a link is not from PyPI; the app's own folder (uv's ``editable``/``virtual``) is skipped."""
    data = tomllib.loads(text)
    for row in data.get("package") or [] if isinstance(data.get("package"), list) else []:
        if not isinstance(row, dict):
            continue
        src = row.get("source")
        if isinstance(src, dict):
            if "editable" in src or "virtual" in src:
                continue                               # uv: the app itself
            if src.get("type") in ("git", "directory", "file", "url") or any(k in src for k in ("git", "path", "url",
                                                                                                "directory")):
                _unchecked(out, "", rel, row.get("name"))
                continue
        p = _pkg("PyPI", row.get("name"), f"=={row.get('version') or ''}" if row.get("version") else "", rel,
                 direct=False)
        if p:
            out.append(p)


_YARN_ENTRY = re.compile(r'^"?((?:@[^@/\s"]+/)?[^@\s",]+)@')


def _yarn_lock(text: str, rel: str, out: list) -> None:
    """``yarn.lock``, yarn 1's own format or yarn 2's YAML, read line by line as data: each entry's name (from its
    first key) and its ``version``. An entry from git, a file, a link or a patch is not npm's; a workspace's own
    entry is skipped."""
    name, source, version = "", "", ""
    entries: list[tuple[str, str, str]] = []
    for line in text.splitlines()[:400_000]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            if name:
                entries.append((name, version, source))
            key = line.rstrip(":").strip()
            if key.startswith("__metadata"):
                name, version, source = "", "", ""
                continue
            first = key.split(",", 1)[0].strip().strip('"')
            m = _YARN_ENTRY.match(first)
            name, version = (m.group(1), "") if m else ("", "")
            source = first[len(m.group(1)) + 1:] if m else ""
            continue
        s = line.strip()
        vm = re.match(r'^version:?\s+"?([^"\s]+)"?$', s)
        if vm and name:
            version = vm.group(1)
        rm = re.match(r'^(?:resolved|resolution):?\s+"?([^"\s]+)"?$', s)
        if rm and name:
            source = source + " " + rm.group(1)
    if name:
        entries.append((name, version, source))
    for name, version, source in entries:
        if re.search(r"@?(?:workspace|portal|link):", source):
            continue                                   # the app's own packages
        if re.search(r"(?:^|[\s@])(?:git\+|git:|github:|file:|patch:|exec:|https?://(?!registry\.(?:yarnpkg\.com|"
                     r"npmjs\.org)))", source):
            _unchecked(out, "", rel, name)
            continue
        p = _pkg("npm", name, version, rel, direct=False)
        if p:
            out.append(p)


def _pnpm_lock(text: str, rel: str, out: list) -> None:
    """``pnpm-lock.yaml`` (lock versions 5 to 9), read line by line as data: each key under ``packages:``
    (``/name/1.0.0``, ``/name@1.0.0(peer@2)``, ``name@1.0.0``), its name and exact version. A key that is not a plain
    name and version (a tarball, git, a file) is not npm's."""
    inside = False
    for line in text.splitlines()[:400_000]:
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")):
            inside = line.rstrip() == "packages:"
            continue
        if not inside or not re.match(r"^  \S", line) or not line.rstrip().endswith(":"):
            continue
        key = line.strip()[:-1].strip().strip("'\"")
        key = re.sub(r"\(.*$", "", key).lstrip("/")
        m = re.match(r"^((?:@[^@/]+/)?[^@/]+)[@/](\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?)(?:_.*)?$", key)
        if m:
            p = _pkg("npm", m.group(1), m.group(2), rel, direct=False)
            if p:
                out.append(p)
            continue
        named = re.match(r"^((?:@[^@/]+/)?[^@/(]+)", key)
        _unchecked(out, "", rel, named.group(1) if named else key)


#: Lock files of npm's ecosystem that are not read here (bun's), said on the card.
_NOT_READ = {"bun.lockb": "bun", "bun.lock": "bun"}


def _workspace_globs(root: Path, notes: list) -> list[str]:
    """The folders a monorepo names for its own packages (``package.json`` ``workspaces``, ``pnpm-workspace.yaml``,
    ``[tool.uv.workspace] members``): plain relative patterns only, inside the folder."""
    pats: list[str] = []
    try:
        data = json.loads(_read(root / "package.json", MAX_FILE_BYTES)) if (root / "package.json").is_file() else {}
        ws = data.get("workspaces") if isinstance(data, dict) else None
        ws = ws.get("packages") if isinstance(ws, dict) else ws
        pats += [w for w in ws or [] if isinstance(w, str)] if isinstance(ws, list) else []
    except (OSError, ValueError):
        pass
    try:
        if (root / "pnpm-workspace.yaml").is_file():
            inside = False
            for line in _read(root / "pnpm-workspace.yaml", MAX_FILE_BYTES).splitlines()[:2000]:
                if not line.startswith((" ", "\t", "-")):
                    inside = line.strip() == "packages:"
                    continue
                m = re.match(r"^\s*-\s*['\"]?([^'\"#]+?)['\"]?\s*(?:#.*)?$", line)
                if inside and m:
                    pats.append(m.group(1))
    except (OSError, ValueError):
        pass
    try:
        if (root / "pyproject.toml").is_file():
            t = tomllib.loads(_read(root / "pyproject.toml", MAX_FILE_BYTES))
            mem = (((t.get("tool") or {}).get("uv") or {}).get("workspace") or {}).get("members") \
                if isinstance(t.get("tool"), dict) else None
            pats += [m for m in mem or [] if isinstance(m, str)] if isinstance(mem, list) else []
    except (OSError, ValueError, AttributeError):
        pass
    ok = []
    for p in pats[:50]:
        p = p.strip().replace("\\", "/").rstrip("/")
        if not p or p.startswith(("/", "!")) or ".." in p.split("/") or re.match(r"^[A-Za-z]:", p) or len(p) > 200:
            continue
        ok.append(p)
    return ok


def _members(root: Path, pats: list[str]) -> list[str]:
    """The folders the workspace patterns name, inside *root*, never through a link or into a skipped folder; at most
    100, each at most 6 folders down."""
    found: list[str] = []
    for pat in pats:
        try:
            matches = sorted(root.glob(pat))[:200]
        except (ValueError, OSError, NotImplementedError):
            continue
        for m in matches:
            try:
                rel = m.relative_to(root).as_posix()
            except ValueError:
                continue
            parts = rel.split("/")
            if len(parts) > 6 or any(x.lower() in _SKIP_DIRS or x.startswith(".") for x in parts):
                continue
            if any(_is_link(root.joinpath(*parts[:i + 1])) for i in range(len(parts))) or not m.is_dir():
                continue
            if rel not in found:
                found.append(rel)
            if len(found) >= 100:
                return found
    return found


def collect(folder: Path | str) -> dict:
    """What a download will pull in, read from its own files without running anything. ``{"packages": [{ecosystem,
    name, version, spec, file, direct}], "files": [rel], "unread": [{file, why}], "notes": [line]}``. ``version`` is
    set only when the files fix one exact version; ``direct`` is False for a package only a lock file names."""
    root = Path(folder)
    out: list[dict] = []
    notes: list[str] = []
    unread: list[dict] = []
    files: list[str] = []
    places = [""]
    try:
        for child in sorted(root.iterdir(), key=lambda p: p.name)[:400]:
            if child.name.lower() not in _SKIP_DIRS and not child.name.startswith(".") and not _is_link(child) \
                    and child.is_dir():
                places.append(child.name)
    except OSError:
        unread.append({"file": ".", "why": "its folder could not be read"})
    places += [m for m in _members(root, _workspace_globs(root, notes)) if m not in places]   # a monorepo's own
    seen: set[str] = set()
    setup_py = False
    for place in places:
        base = root / place if place else root
        try:
            names = sorted(p.name for p in base.iterdir())[:2000]
        except OSError:
            continue
        for name in names:
            rel = f"{place}/{name}" if place else name
            low = name.lower()
            kind = ("req" if _REQ_FILE.match(name) else "pyproject" if low == "pyproject.toml" else
                    "cfg" if low == "setup.cfg" else "pkg" if low == "package.json" else
                    "lock" if low in _LOCKS else "setup.py" if low == "setup.py" else
                    "pipfile" if name == "Pipfile" else "pipfile_lock" if name == "Pipfile.lock" else
                    "toml_lock" if low in ("poetry.lock", "uv.lock", "pdm.lock") else
                    "yarn" if low == "yarn.lock" else "pnpm" if low == "pnpm-lock.yaml" else
                    "not_read" if low in _NOT_READ else "")
            if not kind:
                continue
            if kind == "setup.py":
                setup_py = True
                continue
            if kind == "not_read":
                notes.append(f"Its {_text(rel, 60)} ({_NOT_READ[low]}'s own lock file) was not read, so the packages it "
                             "locks were not checked against the known bad list.")
                continue
            if len(files) >= MAX_FILES:
                unread.append({"file": rel, "why": "there are too many such files"})
                continue
            files.append(rel)
            if kind == "req":
                _requirements(root, rel, out, notes, unread, seen)
                continue
            big = kind in ("lock", "pipfile_lock", "toml_lock", "yarn", "pnpm")
            try:
                text = _read(root / rel, MAX_LOCK_BYTES if big else MAX_FILE_BYTES)
                {"pyproject": _pyproject, "cfg": _setup_cfg, "pkg": _package_json, "lock": _lock, "pipfile": _pipfile,
                 "pipfile_lock": _pipfile_lock, "toml_lock": _toml_lock, "yarn": _yarn_lock,
                 "pnpm": _pnpm_lock}[kind](text, rel, out)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError, configparser.Error,
                    tomllib.TOMLDecodeError) as exc:
                why = str(exc) if type(exc) is ValueError and str(exc).startswith("it ") else "it could not be read"
                unread.append({"file": rel, "why": why})
    if setup_py and not any(f.endswith(("pyproject.toml", "setup.cfg")) or _REQ_FILE.match(f.rsplit("/", 1)[-1])
                            for f in files):
        notes.append("Its setup.py was not read: it is code, and reading it would mean running it.")
    unchecked = list(dict.fromkeys(u["unchecked"] for u in out if "unchecked" in u))
    if unchecked:
        shown = ", ".join(unchecked[:8]) + (f" and {len(unchecked) - 8} more" if len(unchecked) > 8 else "")
        notes.append(f"These were not checked against the known bad list: {shown}. Each comes from a git address, a "
                     "link or a file path, so no public list names it.")
    return {"packages": _merge([p for p in out if "unchecked" not in p]), "files": files, "unread": unread,
            "notes": list(dict.fromkeys(notes))[:10], "unchecked": unchecked[:200]}


def _merge(found: list[dict]) -> list[dict]:
    """One row per package and version. A name with an exact version somewhere (its lock file) drops its row with no
    version; ``direct`` stays True when any file declares it."""
    direct = {(p["ecosystem"], p["name"]) for p in found if p["direct"]}
    versioned = {(p["ecosystem"], p["name"]) for p in found if p["version"]}
    rows: dict[tuple, dict] = {}
    for p in found:
        key = (p["ecosystem"], p["name"])
        if not p["version"] and key in versioned:
            continue
        row = rows.setdefault((*key, p["version"]), dict(p))
        row["direct"] = key in direct
    return list(rows.values())[:MAX_PACKAGES]


# -- the look-alike and the age checks ------------------------------------------------------------------------------

_POPULAR: dict[str, list[str]] | None = None


def popular() -> dict[str, list[str]]:
    """The shipped list of much used names (``data/popular_packages.json``: where it came from and its date are in
    its ``about``). ``{"PyPI": [...], "npm": [...]}``."""
    global _POPULAR
    if _POPULAR is None:
        data = json.loads(resources.files(__package__).joinpath("data", "popular_packages.json")
                          .read_text(encoding="utf-8"))
        _POPULAR = {"PyPI": [_pypi_norm(n) for n in data.get("pypi") or []],
                    "npm": [str(n) for n in data.get("npm") or []]}
    return _POPULAR


def _distance(a: str, b: str, limit: int) -> int:
    """Edit distance with a swap of two neighbours as one edit (optimal string alignment); ``limit + 1`` past *limit*."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def look_alike(ecosystem: str, name: str) -> str:
    """The much used name *name* could be mistaken for, or "" (it is that name, or like none). Confusable, not merely
    near (D195, 11-12): the same letters with other separators (``crossenv``, ``cross_env``), the same words in another
    order, or ONE edit of a name of 5 letters or more: a letter changed, dropped, added (``requessts``) or two
    neighbours swapped (``reqeusts``). A name that adds a word of two or more letters to a much used one
    (``pyinstaller``, ``pytest-cov``, ``react-dom``) is not a look-alike: it is another package. Whether a look-alike
    holds also depends on its age (:func:`check`: an established one does not)."""
    names = popular().get(ecosystem) or []
    if name in names or len(name) < 4:
        return ""
    words = sorted(w for w in re.split(r"[-_.]+", name) if w)
    flat = re.sub(r"[-_.]+", "", name)
    for p in names:
        if len(p) < 4:
            continue
        if re.sub(r"[-_.]+", "", p) == flat or (len(words) > 1 and sorted(w for w in re.split(r"[-_.]+", p) if w) == words):
            return p
        if len(p) >= 5 and abs(len(name) - len(p)) <= 1 and _distance(name, p, 1) <= 1:
            return p
    return ""


def _first_release(eco: str, data: dict) -> datetime | None:
    if eco == "npm":
        when = [((data.get("time") or {}) if isinstance(data.get("time"), dict) else {}).get("created")]
    else:
        when = [f.get("upload_time_iso_8601") for files in (data.get("releases") or {}).values()
                if isinstance(files, list) for f in files if isinstance(f, dict)] \
            if isinstance(data.get("releases"), dict) else []
    got = []
    for w in when:
        try:
            got.append(datetime.fromisoformat(str(w).replace("Z", "+00:00")))
        except (TypeError, ValueError):
            continue
    got = [g if g.tzinfo else g.replace(tzinfo=timezone.utc) for g in got]
    return min(got) if got else None


# -- OSV ---------------------------------------------------------------------------------------------------------

class Unreachable(Exception):
    """A list could not be reached or did not answer in full. Never its own words: they are not shown."""


def _call(send: Send, method: str, url: str, body: bytes | None, cap: int) -> tuple[int, bytes]:
    try:
        status, data = send(method, url, body, cap + 1)
    except Exception as exc:  # noqa: BLE001 - refused, closed, unreachable, too slow: all are "could not check"
        raise Unreachable(type(exc).__name__) from None
    if len(data) > cap:
        raise Unreachable("too big")
    return int(status), data


def _query(p: dict) -> dict:
    """Exactly what OSV is sent for one package: its name, its ecosystem and, when exact, its version."""
    q: dict[str, Any] = {"package": {"name": p["name"], "ecosystem": p["ecosystem"]}}
    if p["version"]:
        q["version"] = p["version"]
    return q


def _osv_ids(send: Send, packages: list[dict]) -> list[list[str]]:
    """The known problem ids OSV has for each package (for its exact version, or any version when none is fixed)."""
    out: list[list[str]] = []
    for at in range(0, len(packages), BATCH):
        chunk = packages[at:at + BATCH]
        got: list[list[str]] = [[] for _ in chunk]
        todo = {i: "" for i in range(len(chunk))}
        for _page in range(PAGES):
            order = sorted(todo)
            queries = [{**_query(chunk[i]), **({"page_token": todo[i]} if todo[i] else {})} for i in order]
            status, data = _call(send, "POST", OSV_BATCH, json.dumps({"queries": queries}).encode("utf-8"),
                                 OSV_REPLY_BYTES)
            if status != 200:
                raise Unreachable(f"status {status}")
            try:
                results = json.loads(data.decode("utf-8")).get("results")
            except (ValueError, AttributeError, UnicodeDecodeError):
                raise Unreachable("not json") from None
            if not isinstance(results, list) or len(results) != len(order):
                raise Unreachable("wrong shape")
            todo = {}
            for i, r in zip(order, results):
                r = r if isinstance(r, dict) else {}
                got[i] += [str(v["id"]) for v in r.get("vulns") or [] if isinstance(v, dict) and _ID.match(str(v.get("id")))]
                if r.get("next_page_token"):
                    todo[i] = str(r["next_page_token"])[:4096]
            if not todo:
                break
        if todo:
            raise Unreachable("not in full")
        out += got
    return out


def _roundup(x: float) -> float:
    n = round(x * 100000)
    return n / 100000.0 if n % 10000 == 0 else (math.floor(n / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> float | None:
    """The CVSS 3.0/3.1 base score of *vector*, or None when it is not one."""
    m = dict(part.split(":", 1) for part in str(vector).split("/")[1:] if ":" in part)
    if not str(vector).startswith("CVSS:3"):
        return None
    try:
        av = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[m["AV"]]
        ac = {"L": 0.77, "H": 0.44}[m["AC"]]
        changed = {"U": False, "C": True}[m["S"]]
        pr = {"N": 0.85, "L": 0.68 if changed else 0.62, "H": 0.5 if changed else 0.27}[m["PR"]]
        ui = {"N": 0.85, "R": 0.62}[m["UI"]]
        c, i, a = ({"H": 0.56, "L": 0.22, "N": 0.0}[m[k]] for k in ("C", "I", "A"))
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
    if impact <= 0:
        return 0.0
    base = (1.08 if changed else 1.0) * (impact + 8.22 * av * ac * pr * ui)
    return _roundup(min(base, 10.0))


def rating(vuln: dict, eco: str = "", name: str = "") -> str:
    """``critical`` | ``high`` | ``medium`` | ``low`` | "" (not rated), from the advisory's own rating, else its CVSS
    3 score."""
    words = {"CRITICAL": "critical", "HIGH": "high", "MODERATE": "medium", "MEDIUM": "medium", "LOW": "low"}
    db = vuln.get("database_specific") if isinstance(vuln.get("database_specific"), dict) else {}
    said = words.get(str(db.get("severity") or "").upper())
    for aff in vuln.get("affected") or [] if not said else []:
        es = aff.get("ecosystem_specific") if isinstance(aff, dict) and isinstance(aff.get("ecosystem_specific"), dict) else {}
        said = said or words.get(str(es.get("severity") or "").upper())
    if said:
        return said
    scores = [cvss3_score(s.get("score")) for s in vuln.get("severity") or [] if isinstance(s, dict)]
    best = max([s for s in scores if s is not None], default=None)
    if best is None:
        return ""
    return "critical" if best >= 9 else "high" if best >= 7 else "medium" if best >= 4 else "low" if best > 0 else ""


def _malicious(vuln: dict) -> bool:
    db = vuln.get("database_specific") if isinstance(vuln.get("database_specific"), dict) else {}
    return str(vuln.get("id") or "").startswith("MAL-") \
        or any(str(a).startswith("MAL-") for a in vuln.get("aliases") or []) \
        or "CWE-506" in [str(c) for c in db.get("cwe_ids") or []]


def _fixed(vuln: dict, eco: str, name: str) -> list[str]:
    out: list[str] = []
    for aff in vuln.get("affected") or []:
        pkg = aff.get("package") if isinstance(aff, dict) and isinstance(aff.get("package"), dict) else {}
        theirs = _pypi_norm(str(pkg.get("name") or "")) if eco == "PyPI" else str(pkg.get("name") or "")
        if pkg.get("ecosystem") != eco or theirs != name:
            continue
        for rng in aff.get("ranges") or []:
            for ev in (rng.get("events") or []) if isinstance(rng, dict) else []:
                f = str(ev.get("fixed") or "") if isinstance(ev, dict) else ""
                if f and _VERSION.match(f) and f not in out:
                    out.append(f)
    return out


def _text(value: Any, limit: int = 120) -> str:
    """Words from a list's answer, made safe to show: plain characters only, one line, cut."""
    s = " ".join(_SAFE_TEXT.sub(" ", str(value or "")).split())
    return s if len(s) <= limit else s[:limit - 3].rstrip() + "..."


# -- the check -------------------------------------------------------------------------------------------------------

def _finding(level: str, kind: str, line: str, p: dict | None = None, vid: str = "", **more: Any) -> dict:
    p = p or {}
    key = ":".join([kind, str(p.get("ecosystem") or ""), str(p.get("name") or ""), str(p.get("version") or ""), vid])
    return {"level": level, "kind": kind, "ecosystem": p.get("ecosystem") or "", "name": p.get("name") or "",
            "version": p.get("version") or "", "id": vid, "line": line, "key": key, **more}


def _now(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def check(packages: Iterable[dict], *, send: Send, now: datetime | None = None, unread: Iterable[dict] = (),
          notes: Iterable[str] = ()) -> dict:
    """Check *packages* (rows of :func:`collect`) with *send* (``send(method, url, body, max_bytes) -> (status,
    bytes)``; anything it raises is "could not check"). Usable without a try (a later recheck of installed apps).

    ``{"checked_at", "count", "verdict": refuse | hold | warn | pass, "findings": [{level, kind, ecosystem, name,
    version, id, line, key, ...}], "osv": answered | unreachable | not_needed}``. Nothing is sent for no packages."""
    pkgs = [p for p in packages if isinstance(p, dict) and p.get("ecosystem") in ("PyPI", "npm")][:MAX_PACKAGES]
    when = _now(now)
    deadline, given = time.monotonic() + BUDGET_S, send

    def send(method: str, url: str, body: bytes | None, max_bytes: int) -> tuple[int, bytes]:
        if time.monotonic() >= deadline:
            raise TimeoutError("out of time")
        return given(method, url, body, max_bytes)
    findings: list[dict] = []
    for u in unread:
        findings.append(_finding("hold", "unread", f"Could not read {_text(u.get('file'), 80)} ({_text(u.get('why'), 60)}), "
                                 "so the packages it names were not checked.", vid=_text(u.get("file"), 80)))
    for n in notes:
        findings.append(_finding("warn", "note", _text(n, 200), vid=_text(n, 60)))
    osv = "not_needed"
    if pkgs:
        try:
            ids = _osv_ids(send, pkgs)
            osv = "answered"
        except Unreachable:
            ids, osv = [], "unreachable"
            findings.append(_finding("hold", "unreachable", UNREACHABLE_LINE, vid="osv"))
        findings += _vulns(send, pkgs, ids)
        if osv == "answered":
            loose = [p for p in pkgs if not p["version"]]
            if loose:
                findings.append(_finding("warn", "loose", f"{len(loose)} of the packages it needs "
                                         f"{'has' if len(loose) == 1 else 'have'} no exact version in its files, so for "
                                         f"{'that one' if len(loose) == 1 else 'those'} only the malicious list was checked.",
                                         vid=str(len(loose))))
        findings += _ages(send, pkgs, when)
    order = {"refuse": 0, "hold": 1, "warn": 2}
    findings.sort(key=lambda f: order.get(f["level"], 3))
    shown = [f for f in findings if f["level"] in order]          # "detail": kept for the record, never a verdict
    verdict = shown[0]["level"] if shown else "pass"
    return {"checked_at": when.isoformat(timespec="seconds").replace("+00:00", "Z"), "count": len(pkgs),
            "verdict": verdict, "findings": findings, "osv": osv}


def _vulns(send: Send, pkgs: list[dict], ids: list[list[str]]) -> list[dict]:
    out: list[dict] = []
    skipped_err: set[str] = set()
    skipped_cap: set[str] = set()
    cache: dict[str, dict | None] = {}             # one lookup per id, however many packages share it

    def lookup(vid: str) -> dict | None:
        if vid not in cache:
            if len(cache) >= MAX_DETAILS:
                skipped_cap.add(vid)
                return None
            try:
                status, data = _call(send, "GET", OSV_VULN + urllib.parse.quote(vid, safe=""), None, VULN_REPLY_BYTES)
                got = json.loads(data.decode("utf-8")) if status == 200 else None
            except (Unreachable, ValueError, UnicodeDecodeError):
                got = None
            cache[vid] = got if isinstance(got, dict) else None
        return cache[vid]
    for p, these in zip(pkgs, ids):
        seen: set[str] = set()
        for vid in [v for v in these if v.startswith("MAL-")]:
            out.append(_finding("refuse", "malicious", f"Not used: the package '{p['name']}' ({p['ecosystem']}) is on the "
                                f"public list of known malicious packages ({vid}).", p, vid))
            seen.add(vid)
        if not p["version"]:
            continue                                   # any version: only the malicious list says something sure
        details: list[dict] = []
        for vid in [v for v in these if v not in seen]:
            vuln = lookup(vid)
            if vuln is None:
                if vid not in skipped_cap:
                    skipped_err.add(vid)
                continue
            details.append({**vuln, "id": vid})
        # The same problem under two ids (a PyPI advisory and GitHub's): the rated one speaks for both.
        details.sort(key=lambda v: rating(v, p["ecosystem"], p["name"]) == "")
        for v in details:
            names = {v["id"], *(str(a) for a in v.get("aliases") or [])}
            if names & seen:
                continue
            seen |= names
            if _malicious(v):
                out.append(_finding("refuse", "malicious", f"Not used: the package '{p['name']}' {p['version']} "
                                    f"({p['ecosystem']}) is on a public list of known malicious packages ({v['id']}).",
                                    p, v["id"]))
                continue
            rate = rating(v, p["ecosystem"], p["name"])
            fixed = _fixed(v, p["ecosystem"], p["name"])
            what = _text(v.get("summary") or v.get("details") or "a known problem")
            fix = f" Fixed in {', '.join(fixed[:3])}." if fixed else " No fixed version is listed."
            said = f"{p['name']} {p['version']} has a known {rate or 'unrated'} problem ({v['id']}): {what}.{fix}"
            # Lead's decision 11-12 (D195): a known problem never holds a try or an install by itself. Each one is
            # kept for the record and D198's recheck ("detail"); the card gets one line for the app (below).
            out.append(_finding("detail", "vulnerable", said, p, v["id"], rating=rate, fixed=fixed[:3],
                                summary=what))
    rows = [f for f in out if f["kind"] == "vulnerable"]
    if rows:
        out.append(_finding("warn", "vulnerable_summary", problems_line(rows), vid=str(len(rows))))
    if skipped_err:
        out.append(_finding("hold", "unreachable", f"{len(skipped_err)} known problems with the packages it needs could "
                            "not be looked up, so they were not checked.", vid="details"))
    if skipped_cap:
        out.append(_finding("warn", "details_cut", f"{len(skipped_cap)} more known problems were not looked up one by "
                            "one (too many).", vid="details_cut"))
    return out


def problems_line(rows: list[dict]) -> str:
    """One line for every known problem of an app's packages (D195): how many packages, two of them, and whether a
    fixed version is listed. The full list stays in the build's record."""
    pkgs: dict[tuple, bool] = {}
    for f in rows:
        k = (f.get("name"), f.get("version"))
        pkgs[k] = pkgs.get(k, False) or bool(f.get("fixed"))
    n = len(pkgs)
    shown = ", ".join(f"{_text(a, 60)} {_text(b, 30)}".strip() for a, b in list(pkgs)[:2])
    unfixed = sum(1 for v in pkgs.values() if not v)
    head = f"{n} of its packages {'has' if n == 1 else 'have'} known problems"
    if not unfixed:
        return f"{head} with fixes (for example {shown})."
    return f"{head} (for example {shown}); for {unfixed} of them no fixed version is listed."


def _rss_dates(data: bytes) -> list[datetime]:
    from email.utils import parsedate_to_datetime
    out = []
    for m in re.finditer(rb"<pubDate>([^<]{1,64})</pubDate>", data):
        try:
            d = parsedate_to_datetime(m.group(1).decode("ascii", "replace"))
        except (TypeError, ValueError, IndexError):
            continue
        out.append(d if d.tzinfo else d.replace(tzinfo=timezone.utc))
    return out


def _age_of(send: Send, p: dict, when: datetime, need: int = NEW_DAYS) -> tuple[str, datetime | None]:
    """``(how, first release)``: ``read`` with the date (for PyPI, from its small release feed when that is enough: it
    lists every release, or its oldest is already past *need* days: then the first is older still, which is all that
    is asked), ``missing`` (not on the registry),
    ``cant`` (a reply too big, broken or not there), or :class:`Unreachable` when the registry can't be reached."""
    eco = p["ecosystem"]
    if eco == "PyPI":
        status, data = _call(send, "GET", PYPI_RSS.format(name=urllib.parse.quote(p["name"], safe="")), None, 200_000)
        if status == 404:
            return "missing", None
        dates = _rss_dates(data) if status == 200 else []
        if dates and (len(dates) < RSS_ITEMS or (when - min(dates)).days > need):
            return "read", min(dates)
        url = PYPI_JSON.format(name=urllib.parse.quote(p["name"], safe=""))
    else:
        url = NPM_DOC.format(name=urllib.parse.quote(p["name"], safe="@"))
    try:
        status, data = _call(send, "GET", url, None, REGISTRY_REPLY_BYTES)
    except Unreachable as exc:
        if str(exc) == "too big":                  # a very long history: this one can't be read, the registry is up
            return "cant", None
        raise
    if status == 404:
        return "missing", None
    try:
        first = _first_release(eco, json.loads(data.decode("utf-8"))) if status == 200 else None
    except (ValueError, UnicodeDecodeError, AttributeError):
        first = None
    return ("read", first) if first is not None else ("cant", None)


def _ages(send: Send, pkgs: list[dict], when: datetime) -> list[dict]:
    """How new the packages the app names itself are (a much used name is never looked up: it is not new), and the
    look-alikes among them (:func:`look_alike`), judged with their age (D195, 11-12): a look-alike holds when it is
    younger than :data:`ESTABLISHED_DAYS`, says one line when its age could not be read, and says nothing when it is
    established. A package first released under :data:`NEW_DAYS` days ago holds. Ages that could not be read are one
    short warning with a count, never a hold."""
    out: list[dict] = []
    names: dict[tuple, dict] = {}
    for p in pkgs:
        if p["direct"] and p["name"] not in (popular().get(p["ecosystem"]) or []):
            names.setdefault((p["ecosystem"], p["name"]), p)
    likes = {k: look_alike(k[0], k[1]) for k in names}
    todo = sorted(names.values(), key=lambda q: not likes[(q["ecosystem"], q["name"])])   # look-alikes first
    cant: list[dict] = []
    down = False
    for n, p in enumerate(todo):
        like = likes[(p["ecosystem"], p["name"])]
        where = "PyPI" if p["ecosystem"] == "PyPI" else "npm"
        if n >= MAX_AGE_LOOKUPS or down:
            how, first = "cant", None
        else:
            try:
                how, first = _age_of(send, p, when, ESTABLISHED_DAYS if like else NEW_DAYS)
            except Unreachable:
                down, how, first = True, "cant", None
        if how == "missing":
            out.append(_finding("warn", "not_listed", f"The package '{p['name']}' is not on {where}.", {**p, "version": ""}))
            continue
        if how == "cant":
            cant.append(p)
            if like:
                out.append(_finding("warn", "look_alike", f"The package '{p['name']}' looks like the well known '{like}', "
                                    "and how old it is could not be checked.", {**p, "version": ""}, like, like=like))
            continue
        days = max(0, (when - first).days)
        if like and days <= ESTABLISHED_DAYS:
            out.append(_finding("hold", "look_alike", f"The package '{p['name']}' looks like the well known '{like}'. "
                                "This is how fake packages trick people.", {**p, "version": ""}, like, like=like,
                                days=days))
        if days < NEW_DAYS:
            ago = "today" if days == 0 else "1 day ago" if days == 1 else f"{days} days ago"
            out.append(_finding("hold", "new", f"The package '{p['name']}' is new: its first release on {where} was {ago}. "
                                "Fake packages are often new.", {**p, "version": ""}, first.date().isoformat(), days=days))
    if cant:
        n = len(cant)
        out.append(_finding("warn", "age_unknown", f"How new {n} of its packages {'is' if n == 1 else 'are'} could not "
                            "be checked.", vid="registry:" + ",".join(sorted(c["name"] for c in cant))[:200],
                            names=[c["name"] for c in cant][:200]))
    return out


# -- what a try says and keeps (Trials) -----------------------------------------------------------------------------

def hold_keys(report: dict | None) -> list[str]:
    """The keys of what holds *report* for her Yes (what her Yes on the hold card covers)."""
    return sorted(f["key"] for f in (report or {}).get("findings") or [] if f.get("level") == "hold")


def covered(report: dict | None, keys: Iterable[str] | None) -> bool:
    """Every hold of *report* was on the card she said Yes to (*keys*): nothing new turned up since."""
    return set(hold_keys(report)) <= {str(k) for k in keys or []}


def refusal(name: str, report: dict) -> str:
    """The build's line for a refused app: its name, the package and the list's id. No words from the list itself."""
    bad = [f for f in report.get("findings") or [] if f.get("level") == "refuse"]
    more = f" ({len(bad) - 1} more of its packages are on that list too.)" if len(bad) > 1 else ""
    return f"{_text(name, 80)}: {bad[0]['line']}{more}" if bad else f"{_text(name, 80)}: not used."


def card_lines(report: dict | None) -> list[str]:
    """What the hold card says for one app: each hold, then each warning, at most 12 lines."""
    rows = [f for f in (report or {}).get("findings") or [] if f.get("level") in ("hold", "warn")]
    lines = [f["line"] for f in rows[:12]]
    if len(rows) > 12:
        lines.append(f"And {len(rows) - 12} more.")
    return lines


def job_line(name: str, report: dict, alone: bool = False) -> str:
    """The job's line when an app is set aside for what the check found (no list's own words, at most 300)."""
    holds = [f for f in report.get("findings") or [] if f.get("level") == "hold"]
    first = holds[0]["line"] if holds and holds[0]["kind"] in ("look_alike", "new", "unreachable") else \
        "A check of the packages it needs found a known problem." if holds else ""
    more = f" ({len(holds) - 1} more on its card.)" if len(holds) > 1 else ""
    ask = ("Let Toolsmith try it anyway? Nothing from it runs unless you say Yes." if alone else
           "Toolsmith first tries the other apps. Nothing from it runs unless you say Yes later.")
    return f"{_text(name, 60)}: set aside for now. {first}{more} {ask}"[:300]


def record_lines(report: dict | None) -> list[str]:
    """What the install card says about the check, in true words."""
    if not report:
        return []
    day = str(report.get("checked_at") or "")[:10]
    if not report.get("count") and not report.get("findings"):
        return ["It names no public packages in its files, so nothing was checked against the known bad list."]
    if report.get("osv") != "answered":
        return [f"On {day} the known bad list could not be checked for it."] + card_lines(report)[:6]
    rows = [f for f in report.get("findings") or [] if f.get("level") in ("hold", "warn")]
    if not rows:
        return [f"Checked against the known bad list on {day}: nothing found."]
    return [f"Checked against the known bad list on {day}. It found:"] + card_lines(report)[:8]


# -- the Core's sends: through the Bridge -------------------------------------------------------------------------

def _plan_record(host: Any, build_id: str) -> dict | None:
    """Her live plan Yes for this build, or None. Can't tell: None."""
    try:
        b = host.store.read(build_id) or {}
        cid = str((b.get("consent") or {}).get("id") or "")
        if not cid or host._yes_ok(b, cid) or host._consent_status(cid) != "granted":
            return None
        rec = host.ports.consent_record(cid)
    except Exception:  # noqa: BLE001 - can't tell is no Yes
        return None
    return rec if isinstance(rec, dict) else None


def core_sender(host: Any, build_id: str) -> Send:
    """``send`` for :func:`check` during a build: the Core's own send (``Ports.http_send``) through the Bridge. OSV under
    this build's subject in the build phase, after ``Bridge.open_known_bad`` names its one host from her plan Yes (only
    while her tries Yes holds its install hosts open); the registries under Toolsmith's search, whose hosts they are
    already. The generic User-Agent, no other header that says who asks. Any other host: refused."""
    from ..policy import KNOWN_BAD_HOSTS, SEARCH_HOSTS
    from .store import bridge_target
    ports = host.ports
    opened: list[bool] = []

    def send(method: str, url: str, body: bytes | None, max_bytes: int) -> tuple[int, bytes]:
        target = urllib.parse.urlsplit(url).hostname or ""
        headers = {"Accept": "application/json"}
        if target in KNOWN_BAD_HOSTS:
            if not opened:
                opened.append(True)
                rec = _plan_record(host, build_id)
                z = ports.zone3() if callable(getattr(ports, "zone3", None)) else None
                fn = getattr(getattr(z, "bridge", None), "open_known_bad", None)
                if rec is not None and callable(fn):
                    fn(build_id, rec)
            subject = f"pkg:{bridge_target(build_id)}"
            if body is not None:
                headers["Content-Type"] = "application/json"
        elif target in ("pypi.org", "registry.npmjs.org") and target in SEARCH_HOSTS:
            subject = "toolsmith:search"
        else:
            raise PermissionError("not a host of the known bad check")
        status, _h, data = ports.http_send(method, url, subject=subject, headers=headers, body=body,
                                           max_bytes=max_bytes, timeout=TIMEOUT_S, phase="build")
        return int(status), bytes(data)
    return send


def for_try(host: Any, build_id: str, folder: Path | str, cand: dict | None = None,
            now: datetime | None = None) -> dict:
    """:func:`collect` then :func:`check` for one try's download, with the Core's sender. Never raises: a check that
    can't run holds for her Yes (never a silent pass, never a silent block)."""
    try:
        found = collect(folder)
        report = check(found["packages"], send=core_sender(host, build_id), now=now, unread=found["unread"],
                       notes=found["notes"])
        report["files"] = found["files"]
    except Exception:  # noqa: BLE001 - fail closed: her Yes, with the plain words
        report = {"checked_at": _now(now).isoformat(timespec="seconds").replace("+00:00", "Z"), "count": 0,
                  "verdict": "hold", "osv": "unreachable", "files": [],
                  "findings": [_finding("hold", "unreachable", NOT_RUN_LINE, vid="check")]}
    c = cand if isinstance(cand, dict) else {}
    commit = str(c.get("commit") or "")
    report["repo"] = {"url": str(c.get("url") or "")[:300],
                      "commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else ""}   # kept, never sent
    return report


# -- names typed on a try's install command ---------------------------------------------------------------------------

TYPED_FILE = "its install command"
TYPED_NOT_RUN = ("Not run: {line} A package named on an install command is looked up first, and the owner can't be "
                 "asked in the middle of a try. Use the package the app's own files name, or another app.")


def typed_packages(argv: list[str]) -> list[dict]:
    """The public packages an install command names on its own line (``pip install somepkg``, ``npm install x@1.2.3``,
    ``npx somepkg``), as :func:`collect` rows (``direct``: typed by Toolsmith's model, so look-alikes count). A path, a
    link, git or a file is not one (the guard and the allowlist judge those)."""
    from ...steward import install_scripts
    out: list[dict] = []
    for eco, spec in install_scripts.named_packages(argv):
        s = str(spec or "").strip()
        if not s or s.startswith((".", "/", "\\", "~")) or re.search(r"[\\:]|://|\.(?:whl|tgz|tar\.gz|zip)$", s, re.I):
            continue
        if eco == "pip":
            m = _REQ.match(s)
            p = _pkg("PyPI", m.group(1), m.group(2), TYPED_FILE) if m and "@" not in s.split(";", 1)[0] else None
        else:
            if s.startswith("npm:") or ("/" in s and not s.startswith("@")):
                continue                               # an alias or a GitHub "user/repo": not a registry name
            name, _, version = s[1:].partition("@") if s.startswith("@") else s.partition("@")
            name = ("@" + name) if s.startswith("@") else name
            p = _pkg("npm", name, version, TYPED_FILE)
        if p:
            out.append(p)
    return _merge(out)


def typed_refusal(host: Any, rec: Any, argv: list[str], *, send: Send | None = None,
                  now: datetime | None = None) -> str:
    """D195 for names typed on a try's install command, before it runs: "" = it may run; else why it is not run.
    A package on the malicious list refuses the command, as it refuses an app; what would hold an app for her Yes (a
    high or unrated known problem in the exact version, a look-alike of a much used name, a package under 14 days old,
    a list that could not be reached) refuses it too, since no card can be shown in the middle of a try; a line-only
    finding lets it run. Each name is asked once per try (``rec.known_bad_typed``)."""
    pkgs = typed_packages(argv)
    if not pkgs:
        return ""
    cache = getattr(rec, "known_bad_typed", None)
    if not isinstance(cache, dict):
        cache = {}
        try:
            rec.known_bad_typed = cache
        except AttributeError:
            pass
    keys = [(p["ecosystem"], p["name"], p["version"]) for p in pkgs]
    todo = [p for p, k in zip(pkgs, keys) if k not in cache]
    if todo:
        try:
            report = check(todo, send=send or core_sender(host, rec.build_id), now=now)
        except Exception:  # noqa: BLE001 - fail closed: not run, with the plain words
            report = {"findings": [_finding("hold", "unreachable", NOT_RUN_LINE, vid="check")]}
        found = report.get("findings") or []
        for p, k in zip(todo, [(p["ecosystem"], p["name"], p["version"]) for p in todo]):
            mine = [f for f in found if f.get("level") in ("refuse", "hold")
                    and (f.get("name") == p["name"] or not f.get("name"))]
            mine.sort(key=lambda f: f.get("level") != "refuse")
            cache[k] = mine[0]["line"] if mine else ""
    for k in keys:
        if cache.get(k):
            return TYPED_NOT_RUN.format(line=cache[k])[:600]
    return ""


__all__ = ["NEW_DAYS", "TRIES_LINE", "UNREACHABLE_LINE", "Unreachable", "card_lines", "check", "collect",
           "typed_packages", "typed_refusal",
           "core_sender", "covered", "cvss3_score", "for_try", "hold_keys", "job_line", "look_alike", "popular",
           "rating", "record_lines", "refusal"]
