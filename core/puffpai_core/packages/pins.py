"""Pins (D196): what a try ran is what gets installed, and what starts is what was installed.

Three parts, one module, small hooks in the files that use them.

1. **The commit a try cloned** (:func:`head_commit`). ``broker.fetch_repo`` clones the default branch with
   ``--depth 1``; the Core reads the commit from the clone's own ``.git`` files (no git program runs in a
   download) before ``.git`` is removed, and keeps it on the try. A found app is never cloned again at install:
   the Package Manager copies the try folder itself, and its tree hash binds the Yes to those files (X24). So no
   later HEAD can be installed. The commit is a record for her card ("from <url> at <first 12>").

2. **The dependency lock, from what the try really installed** (:func:`take`, :class:`Replay`). Every
   ``pip install`` of the try's own Python gets ``--report <scratch>/pip-report-<n>.json`` from the Core
   (:func:`with_report`; pip writes the name, version and sha256 of each archive it really used). At add, the
   Core matches every distribution in the try's ``.venv`` to a report entry: one with no record of its archive
   stops the add. For npm the lock is the ``package-lock.json`` npm wrote in the try, and it must agree with
   npm's own record of what it put in ``node_modules`` (``node_modules/.package-lock.json``); every part needs
   an ``integrity``. The Core writes ``.buildbot/pins.json`` (Toolsmith can't write ``.buildbot``), so the tree
   hash and Drawbridge's verdict cover it. At setup Steward replays an adopted or made app's install steps
   from the lock only, by a closed rule (:class:`Replay`, one reader of package steps: :func:`step_tool`): pip
   ``{python} -m pip install --require-hashes --no-deps -r <lock>`` with options the Core chooses, npm ``npm ci``,
   npx offline; any other step that can fetch packages is refused, and such an app is never added
   (:func:`check_steps`). A file whose hash differs stops the install: :data:`PIN_MISMATCH`, and nothing stays
   installed. Never an unpinned fallback. A lock taken on another kind of computer is refused at setup, never re-resolved
   (:data:`OTHER_COMPUTER`). D199: a try in a Docker box gives its lock from pip's reports taken out of the box
   (``try_box``), the record says ``"box": true``, and that app is set up and run in the same kind of box
   (``zone3.box_app``), where its replay is checked against the box's own platform; on this computer itself that
   lock is refused as before.

3. **The start check** (:func:`record`, :func:`check_start`). After every setup, the sha256 of every watched
   file in the package's own folder is recorded in ``<bot>/packages/.started/<id>.json``. Before each start,
   a watched file changed, added or removed (or a new link) marks it broken with the file's name, and it does
   not start. The rule is closed (:func:`is_code`): everything is watched but the ``.venv``, ``node_modules``
   and ``__pycache__`` folders (any depth; the first two are what the lock made, and Steward points Python's
   byte-code cache outside the package, ``PYTHONPYCACHEPREFIX``), the Docker wall's file the Core rewrites at
   each start, and true data by suffix (:data:`DATA_SUFFIXES`; ``.json`` but :data:`CODE_JSON`). A record the
   Registry says was made (``start_record``) and is gone refuses the start. Every start hashes every watched
   file (no size-and-time shortcut).

Honest limits (said in D196): a file inside ``.venv`` or ``node_modules`` changed after setup is not noticed
at start; a running app can change its code and run it before its next start; anything that runs as the owner
can also rewrite the record itself. This is a tripwire for a changed app, not a wall against a program that
already runs as her.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from . import fsutil

SCHEMA = "puffpai-pins/1"
FILE = Path(".buildbot") / "pins.json"
PIN_MISMATCH = "The files on the internet are not the ones that were tried. Nothing was installed."
NO_RECORD = "It has no record of the exact files that were tried, so nothing was installed."
OTHER_COMPUTER = ("It was tried on another kind of computer ({where}), so its Python parts there are not the files "
                  "this computer needs. Nothing was installed.")
_HEX = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_NAME = re.compile(r"[a-z0-9-]+")                     # a canonical distribution name (canon)
_VERSION = re.compile(r"[A-Za-z0-9.+!_-]+")
_SSRI = re.compile(r"^(sha512|sha384|sha256|sha1)-[A-Za-z0-9+/=]+$")
#: npm's commands (as npm reads them, ``steward.npm_words``) replayed as ``npm ci``, and those that fetch nothing
#: themselves (they run what is installed): an adopted app's step runs as it is. "" is a line with no command.
_NPM_INSTALL = frozenset({"install", "ci", "update"})
_NPM_LOCAL = frozenset({"run", "test", "rebuild", ""})
#: npm options that take the next word as their value (the replay's own walk over an install step's options).
_NPM_VALUE = frozenset({"--omit", "--include", "--install-strategy", "--registry", "--cache", "--loglevel",
                        "--prefix", "-C", "-w", "--workspace", "--userconfig", "--globalconfig", "--tag", "--location",
                        "--package", "--call", "-c", "--script-shell", "--node-options"})
#: Programs that download packages or code by themselves (by name, in any folder). An adopted or made app's setup never
#: runs one: its try could only run pip, npm and npx, and those are replayed from the lock (D196).
_FETCHERS = frozenset({"pnpm", "pnpx", "yarn", "yarnpkg", "bun", "bunx", "corepack", "deno", "uv", "uvx", "pipx",
                       "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "mamba", "micromamba", "easy_install",
                       "gem", "bundle", "bundler", "cargo", "go", "composer", "git", "docker", "docker-compose",
                       "podman", "curl", "wget", "nuget", "dotnet", "winget", "choco", "scoop", "brew", "apt",
                       "apt-get"})
#: pip's options with no value (general ones and install's), long form.
_PIP_NOVALUE = frozenset({
    "--help", "--debug", "--isolated", "--require-virtualenv", "--verbose", "--version", "--quiet", "--no-input",
    "--no-color", "--no-cache-dir", "--disable-pip-version-check", "--no-python-version-warning", "--upgrade",
    "--force-reinstall", "--ignore-installed", "--ignore-requires-python", "--no-deps", "--pre", "--user",
    "--no-warn-script-location", "--no-warn-conflicts", "--compile", "--no-compile", "--no-build-isolation",
    "--use-pep517", "--no-use-pep517", "--check-build-dependencies", "--break-system-packages", "--require-hashes",
    "--no-clean", "--dry-run", "--no-index", "--prefer-binary"})
#: pip's options that take a value (general ones and install's), long form.
_PIP_VALUE = frozenset({
    "--requirement", "--constraint", "--editable", "--target", "--platform", "--python-version",
    "--implementation", "--abi", "--root", "--prefix", "--src", "--upgrade-strategy", "--config-settings",
    "--global-option", "--no-binary", "--only-binary", "--progress-bar", "--root-user-action", "--report",
    "--index-url", "--extra-index-url", "--find-links", "--proxy", "--retries", "--timeout", "--exists-action",
    "--trusted-host", "--cert", "--client-cert", "--cache-dir", "--log", "--log-file", "--local-log", "--python",
    "--keyring-provider", "--use-feature", "--use-deprecated", "--resume-retries", "--dest", "--wheel-dir", "--group"})
#: pip's one-letter options, as their long names.
_PIP_SHORT = {"q": "--quiet", "v": "--verbose", "V": "--version", "h": "--help", "U": "--upgrade",
              "I": "--ignore-installed", "r": "--requirement", "c": "--constraint", "e": "--editable",
              "f": "--find-links", "i": "--index-url", "t": "--target", "d": "--dest", "w": "--wheel-dir",
              "C": "--config-settings"}
#: The only options of an adopted app's own pip install step the replay keeps (D196). Each only narrows what pip may
#: build or take; none says where files come from or go. Everything else in the step is the Core's choice.
_PIP_KEEP = frozenset({"--no-binary", "--only-binary", "--no-build-isolation"})
_PIP_KEEP_VALUE = re.compile(r"^[A-Za-z0-9._:,-]+$")
#: The only options of an adopted app's own npm install step kept for its ``npm ci`` (each only narrows it).
_NPM_KEEP = frozenset({"--omit", "--include", "--legacy-peer-deps", "--no-audit", "--no-fund", "--ignore-scripts",
                       "--production"})
_NPM_KEEP_VALUE = frozenset({"dev", "optional", "peer"})
#: npx and ``npm exec`` options before the package word that the replay replaces with its own.
_NPX_DROP = frozenset({"-y", "--yes", "--no", "--yes=false", "--yes=true", "--no-install", "-q", "--quiet", "--silent"})
_NPX_NEVER = frozenset({"npm", "npx", "pnpm", "yarn", "corepack", "bun"})

FETCHES = ("Its setup step {words} can download packages, and this app is installed only from the exact files its try "
           "used, so nothing was installed.")
UNREADABLE = ("Its setup step {words} has an option BuildBot can't read ({word}), so nothing was installed.")
INLINE = "Its setup step {words} runs code written on its command line, so nothing was installed."
NO_OWN_PYTHON = ("Its setup installs Python parts but it has no Python of its own, so nothing was installed.")


class PinsError(ValueError):
    """An add or setup that can't be pinned. ``str(exc)`` is plain words for her card."""


class PinMismatch(PinsError):
    """The files fetched at setup are not the ones the try used: the install stops, nothing stays."""


def canon(name: str) -> str:
    """A Python distribution name as pip compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", str(name or "")).lower()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(fsutil.long_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _inside(path: Path, root: Path) -> str | None:
    """*path* as ``a/b`` inside *root* (both resolved), else None."""
    try:
        rel = Path(os.path.realpath(path)).relative_to(Path(os.path.realpath(root)))
    except (ValueError, OSError):
        return None
    return rel.as_posix() if rel.parts else "."


# -- 1. the commit a try cloned ---------------------------------------------------------------------------------

def head_commit(clone: Path) -> str:
    """The commit a fresh clone checked out, read from its ``.git`` files (``HEAD``, then the ref it names, loose
    or in ``packed-refs``); no git program runs. "" when it can't be read."""
    git = Path(clone) / ".git"
    try:
        if fsutil.is_link(git) or not git.is_dir():
            return ""
        head = (git / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head.startswith("ref:"):
            return head.lower() if _HEX.match(head.lower()) else ""
        ref = head[4:].strip()
        if not ref.startswith("refs/") or ".." in ref.split("/"):
            return ""
        loose = git / ref
        if loose.is_file() and not fsutil.is_link(loose):
            sha = loose.read_text(encoding="utf-8", errors="replace").strip().lower()
            return sha if _HEX.match(sha) else ""
        packed = git / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split(" ", 1)
                if len(parts) == 2 and parts[1] == ref and _HEX.match(parts[0].lower()):
                    return parts[0].lower()
    except OSError:
        return ""
    return ""


# -- 2. the dependency lock ------------------------------------------------------------------------------------

def _base(word: Any) -> str:
    """A program word's own name: no folder, lower case, no Windows ending (``C:\\x\\NPM.cmd`` -> ``npm``)."""
    name = re.split(r"[\\/]", str(word))[-1].lower()
    for end in (".exe", ".cmd", ".bat", ".ps1", ".com"):
        if name.endswith(end):
            return name[:-len(end)]
    return name


def step_tool(parts: list[str], cwd: Path | str | None = None) -> tuple[str, int] | None:
    """The one reader of "is this setup step a package tool, and where do its own words start" (D196): a view of
    ``steward.install_scripts.recognise``, the same reader the guard uses (D194), so the two never disagree.

    ``(tool, at)``: *tool* is ``pip``, ``npm``, ``npx``, ``fetch`` (another program or Python module that downloads
    packages: pnpm, yarn, uv, bun, a copy of pip run as ``-m pip._internal``, and every name in :data:`_FETCHERS`) or
    ``code`` (code written on the command line); ``parts[at:]`` are the tool's own words. None: no package tool (the
    app's own script, ``node app.js``). *cwd*: the folder the step runs in, where the file ``{node}``/``{python}``
    would load is looked at; None judges by names. Nothing is run."""
    from ..steward import install_scripts
    words = [str(p) for p in parts or []]
    if not words:
        return None
    if _base(words[0]) in _FETCHERS:
        return "fetch", 1
    call = install_scripts.recognise(words, cwd)
    if call is None:
        return None
    return {"pip": "pip", "npm": "npm", "npx": "npx", "code": "code"}.get(call.tool, "fetch"), call.head


def _pip_words(args: list[str]) -> list[tuple[str, str, str | None, int]]:
    """pip's own words as ``(kind, word, value, index)``: ``opt`` (a known option, its long name and value), ``arg`` (a
    plain word: the subcommand, a requirement or a path) or ``bad`` (an option pip may read but BuildBot can't, such as
    a shortened long name: a step holding one is refused, never guessed)."""
    out: list[tuple[str, str, str | None, int]] = []
    i = 0
    while i < len(args):
        a = str(args[i])
        if a.startswith("--") and len(a) > 2:
            name, eq, value = a.partition("=")
            if name in _PIP_NOVALUE and not eq:
                out.append(("opt", name, None, i))
            elif name in _PIP_VALUE and eq:
                out.append(("opt", name, value, i))
            elif name in _PIP_VALUE and i + 1 < len(args):
                out.append(("opt", name, str(args[i + 1]), i))
                i += 1
            else:
                out.append(("bad", a, None, i))
        elif a.startswith("-") and len(a) > 1 and a != "--":
            for j in range(1, len(a)):
                name = _PIP_SHORT.get(a[j])
                if name is None:
                    out.append(("bad", a, None, i))
                    break
                if name in _PIP_VALUE:
                    if a[j + 1:]:
                        out.append(("opt", name, a[j + 1:], i))
                    elif i + 1 < len(args):
                        out.append(("opt", name, str(args[i + 1]), i))
                        i += 1
                    else:
                        out.append(("bad", a, None, i))
                    break
                out.append(("opt", name, None, i))
        elif a in ("--", "-"):
            out.append(("bad", a, None, i))
        else:
            out.append(("arg", a, None, i))
        i += 1
    return out


def _pip_sub(args: list[str]) -> tuple[str, list[tuple[str, str, str | None, int]], str]:
    """``(subcommand, its words, the word BuildBot can't read or "")`` for pip's own words."""
    words = _pip_words(args)
    for n, (kind, word, _v, _i) in enumerate(words):
        if kind == "bad":
            return "", [], word
        if kind == "arg":
            return word.lower(), words[n + 1:], next((w for k, w, _x, _y in words[n + 1:] if k == "bad"), "")
    return "", [], ""


def pip_install_at(parts: list[str]) -> int | None:
    """The index of pip's ``install`` word in *parts* (any form :func:`step_tool` reads, pip's general options before
    it), else None."""
    tool = step_tool(parts)
    if tool is None or tool[0] != "pip":
        return None
    words = [str(p) for p in parts]
    sub, _rest, bad = _pip_sub(words[tool[1]:])
    if sub != "install" or bad:
        return None
    return next(tool[1] + i for k, w, _v, i in _pip_words(words[tool[1]:]) if k == "arg")


def _npm_words(args: list[str]) -> tuple[str, int, list[str]]:
    """``(npm's command, the index of the word it was typed as in *args*, -1 for none, every option word)``, as npm
    itself reads the words (``steward.npm_words``: aliases, abbreviations, options anywhere, ``--`` ends options)."""
    from ..steward import npm_words
    words = [str(a) for a in args]
    line = npm_words.read(words)
    at = next((i for i, w in enumerate(words) if line.typed and w == line.typed
               and npm_words.read(words[:i + 1]).typed == w), -1)
    return line.command, at, [w for w in words if w.startswith("-")]


def npm_install(parts: list[str]) -> bool:
    """*parts* is an npm step whose command is an install (any of npm's words for one)."""
    tool = step_tool(parts)
    return tool is not None and tool[0] == "npm" and _npm_words([str(p) for p in parts[tool[1]:]])[0] in _NPM_INSTALL


def fetches(parts: list[str]) -> bool:
    """Can this setup step bring in packages (pip, npm, npx, or another downloader)? Then an adopted app's replay
    rewrites or refuses it, and its card says the daily known bad check line (D198)."""
    tool = step_tool(parts)
    if tool is None:
        return False
    if tool[0] == "npm":
        return _npm_words([str(p) for p in parts[tool[1]:]])[0] not in _NPM_LOCAL
    return tool[0] != "code"


def with_report(argv: list[str], own_python: Path, scratch: Path) -> list[str]:
    """*argv* with ``--report <scratch>/pip-report-<n>.json`` at its end when it is the try's own Python running
    ``pip install`` (the Core's addition, after every check; the try's own ``--report`` is overridden, pip takes the
    last). Anything else: *argv* as it is."""
    try:
        ours = os.path.normcase(os.path.realpath(argv[0])) == os.path.normcase(os.path.realpath(own_python))
    except (OSError, ValueError, TypeError, IndexError):
        return list(argv)
    if not ours or pip_install_at(["{python}", *argv[1:]]) is None:
        return list(argv)
    Path(scratch).mkdir(parents=True, exist_ok=True)
    return [*argv, "--report", str(Path(scratch) / f"pip-report-{time.time_ns()}.json")]


def _site_packages(venv: Path) -> Path | None:
    for cand in [venv / "Lib" / "site-packages", *sorted((venv / "lib").glob("python*/site-packages"))]:
        if cand.is_dir() and not fsutil.is_link(cand):
            return cand
    return None


def _installed(venv: Path) -> dict[str, str]:
    """``{canonical name: version}`` of every distribution in the venv, from its metadata files only (nothing of it
    is imported)."""
    from importlib.metadata import distributions
    site = _site_packages(venv)
    if site is None:
        return {}
    out: dict[str, str] = {}
    for dist in distributions(path=[str(site)]):
        name, version = dist.metadata.get("Name"), dist.version
        if name and version:
            out[canon(name)] = str(version)
    return out


def _bundled() -> dict[str, str]:
    """What ``python -m venv`` puts in a new venv by itself (pip, and setuptools on 3.11): Python's own bundled
    wheels, the same ones Steward's own ``.venv`` gets. Read from their file names."""
    try:
        import ensurepip
        folder = Path(ensurepip.__file__).parent / "_bundled"
        names = [p.name for p in folder.glob("*.whl")]
    except (ImportError, OSError):
        return {}
    out = {}
    for n in names:
        parts = n.split("-")
        if len(parts) >= 2:
            out[canon(parts[0])] = parts[1]
    return out


def _archive_sha(info: dict) -> str:
    hashes = info.get("hashes") if isinstance(info.get("hashes"), dict) else {}
    sha = str(hashes.get("sha256") or "")
    if not sha and str(info.get("hash") or "").startswith("sha256="):
        sha = str(info["hash"])[7:]
    sha = sha.lower()
    return sha if _SHA256.match(sha) else ""


#: D199: a file the lock names inside the app, as the replay writes it into a requirements line: plain path words
#: only (no space, no option, no ``..``), so a report written by code the try ran can't add a word to that line.
_SAFE_REL = re.compile(r"^[A-Za-z0-9_+@][A-Za-z0-9._+@-]*(?:/[A-Za-z0-9_+@][A-Za-z0-9._+@-]*)*$")
BOX_ROOT = "/app"                                   # the app's folder inside its Docker box (try_box.WORK)


def _safe_rel(rel: Any) -> bool:
    return isinstance(rel, str) and bool(_SAFE_REL.match(rel)) and ".." not in rel.split("/")


def _file_url(url: str, folder: Path | None = None) -> Path | None:
    """The path a ``file:`` URL in pip's report names. *folder* (D199, a report from a Docker box): the URL names a
    path in the box, and only one under ``/app`` counts, as that path inside *folder*."""
    parts = urlsplit(url)
    if parts.scheme != "file" or (parts.netloc and parts.netloc.lower() != "localhost"):
        return None
    path = unquote(parts.path)
    if folder is None:
        return Path(url2pathname(path))
    if path == BOX_ROOT:
        return Path(folder)
    if not path.startswith(BOX_ROOT + "/") or "\\" in path or "\x00" in path:
        return None
    rel = path[len(BOX_ROOT) + 1:].strip("/")
    if not rel or ".." in rel.split("/"):
        return None
    return Path(folder) / rel


def pip_lock(folder: Path, scratch: Path, box: bool = False) -> dict:
    """The pip lock for the try in *folder*: ``{"platform": {...}, "packages": [...]}``. Every distribution in its
    ``.venv`` (but Python's own bundled pip and setuptools, unchanged) needs a report entry for exactly that version:
    an archive with its sha256, or a folder inside the app (its own code, covered by the tree hash). Raises
    :class:`PinsError` with plain words otherwise. *box* (D199): the reports came out of a Docker box, so their paths
    are the box's (``/app/...``).

    A report is data written by the try's own pip, so by code the try ran: it can only name what the try itself
    chose, and its entries are checked here (a name and version pip compares, a sha256, a path inside the app in plain
    path words) and again at the replay (``Replay._requirements``)."""
    where_of = (lambda url: _file_url(url, folder)) if box else _file_url
    venv = Path(folder) / ".venv"
    if not venv.is_dir() or fsutil.is_link(venv):
        raise PinsError("It has no Python parts of its own to record (no .venv), so it was not installed.")
    seen: dict[tuple[str, str], dict] = {}
    env: dict = {}
    for report in sorted(Path(scratch).glob("pip-report-*.json")):
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        env = data.get("environment") if isinstance(data.get("environment"), dict) else env
        for item in data.get("install") or []:
            md = item.get("metadata") if isinstance(item, dict) else None
            info = item.get("download_info") if isinstance(item, dict) else None
            if not isinstance(md, dict) or not isinstance(info, dict) or not md.get("name") or not md.get("version"):
                continue
            name, version = canon(md["name"]), str(md["version"])
            if not _NAME.fullmatch(name) or not _VERSION.fullmatch(version):
                continue                                        # words a requirements line can't hold: refused below
            entry: dict[str, Any] = {"name": name, "version": version}
            if isinstance(info.get("dir_info"), dict):
                where = where_of(str(info.get("url") or ""))
                rel = _inside(where, folder) if where is not None else None
                if rel is None:
                    continue                                    # a folder outside the app: no entry, refused below
                entry.update(local=rel, editable=bool(info["dir_info"].get("editable")))
            elif isinstance(info.get("archive_info"), dict) and _archive_sha(info["archive_info"]):
                entry["sha256"] = _archive_sha(info["archive_info"])
                url = str(info.get("url") or "")
                if item.get("is_direct") and urlsplit(url).scheme == "file":   # given by its path: only one in the app
                    where = where_of(url)
                    rel = _inside(where, folder) if where is not None else None
                    if rel is None or not _safe_rel(rel):
                        continue                                # outside, or odd path words: refused below
                    entry["path"] = rel
            else:
                continue                                        # no hash pip vouched for: refused below
            seen[(name, version)] = entry
    bundled = _bundled()
    packages, missing = [], []
    for name, version in sorted(_installed(venv).items()):
        entry = seen.get((name, version))
        if entry is not None:
            packages.append(entry)
        elif bundled.get(name) != version:
            missing.append(f"{name} {version}")
    if missing:
        raise PinsError(f"Its Python parts {', '.join(missing[:5])} have no record of the exact files the try used, "
                        "so it was not installed.")
    keys = ("sys_platform", "platform_machine", "python_version", "implementation_name")
    platform = {k: str(env.get(k) or "") for k in keys} if env else here()
    return {"platform": platform, "packages": packages}


def here() -> dict:
    """This computer, in the words of pip's report (what a lock taken here says)."""
    import platform as _p
    return {"sys_platform": sys.platform, "platform_machine": _p.machine(),
            "python_version": ".".join(map(str, sys.version_info[:2])), "implementation_name": sys.implementation.name}


def _npm_entries(lock: dict) -> dict[str, dict]:
    pk = lock.get("packages") if isinstance(lock.get("packages"), dict) else None
    if pk is None:
        raise PinsError("Its package-lock.json was not written by this computer's npm in the try, so it was not "
                        "installed.")
    return {k: v for k, v in pk.items() if k and isinstance(v, dict)}


def npm_lock(folder: Path, cwd: str) -> dict:
    """The npm lock for the install steps that run in *cwd* (inside *folder*): ``{"cwd", "lock", "sha256",
    "packages"}``. The lock npm wrote must agree with npm's own record of ``node_modules``, and every part it
    installs from the internet needs an ``integrity``. Raises :class:`PinsError` otherwise."""
    base = Path(folder) / cwd if cwd else Path(folder)
    lock_path = next((base / n for n in ("npm-shrinkwrap.json", "package-lock.json") if (base / n).is_file()), None)
    hidden = base / "node_modules" / ".package-lock.json"
    if lock_path is None or fsutil.is_link(lock_path) or not hidden.is_file():
        raise PinsError("Its Node parts have no lock file from npm in the try, so it was not installed.")
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        made = json.loads(hidden.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PinsError("Its package-lock.json could not be read, so it was not installed.") from None
    entries, there = _npm_entries(lock), _npm_entries(made)
    for key, e in entries.items():
        if e.get("link") is True or e.get("inBundle") is True:
            continue                                            # its own folder, or inside a part that has one
        if key not in there:
            continue                                            # not installed here (another computer's optional part)
        if not _SSRI.match(str(e.get("integrity") or "").split(" ")[0]):
            raise PinsError(f"Its Node part {key.split('node_modules/')[-1]} has no fingerprint in its lock, so it "
                            "was not installed.")
        got = there[key]
        if got.get("version") != e.get("version") or got.get("integrity") != e.get("integrity"):
            raise PinsError(f"Its package-lock.json does not say what npm put in node_modules "
                            f"({key.split('node_modules/')[-1]}), so it was not installed.")
    rel = _inside(lock_path, folder)
    if rel is None:
        raise PinsError("Its package-lock.json is not inside the app, so it was not installed.")
    return {"cwd": cwd, "lock": rel, "sha256": _sha256_file(lock_path), "packages": len(entries)}


def take(folder: Path, scratch: Path, block: dict | None, url: str = "", commit: str = "", box: bool = False) -> dict:
    """The whole pins record for a try about to be added: its origin, and a lock for each kind of install step
    its run block replays. *box* (D199): the try ran in a Docker box, so the record says ``"box": true`` and the app
    is installed to run in one (``zone3.box_app``). Raises :class:`PinsError`."""
    out: dict[str, Any] = {"schema": SCHEMA, "origin": {"url": str(url or ""), "commit": str(commit or "")}}
    if box:
        out["box"] = True
    if not isinstance(block, dict) or block.get("type") != "command":
        return out
    steps = _argv_steps(block)
    if any(pip_install_at(s) is not None for s in steps):
        out["pip"] = pip_lock(folder, scratch, box=box)
    if any(npm_install(s) for s in steps):
        out["npm"] = [npm_lock(folder, cwd_of(block))]
    why = check_steps(block, out, folder)        # every step that can fetch is replayed from this lock, or none is added
    if why:
        raise PinsError(why)
    return out


def _argv_steps(block: dict) -> list[list[str]]:
    """The run block's setup steps that run a program, as argument lists (a command line split as Steward splits it)."""
    from ..steward.steward import setup_argv
    return [p for p in (setup_argv(s) for s in block.get("setup") or []) if p]


def check_steps(block: Any, record: dict | None, folder: Path) -> str:
    """"" when every setup step of an adopted or made app that can fetch packages replays from *record* alone (D196);
    else the plain reason for the first that can't. What her card's "pinned" sentence stands on: the Package Manager
    refuses the add when this is not "", so that sentence is never shown for an app it is not true for. Nothing is run
    or written; the platform is checked at the replay itself (a Docker box's lock is replayed in the box)."""
    if not isinstance(block, dict) or block.get("type") != "command":
        return ""
    replay = Replay(folder, record, True, Path(folder), dry=True)
    try:
        for parts in _argv_steps(block):
            replay.steps(parts, cwd_of(block), python=block.get("python") is True)
    except PinsError as exc:
        return str(exc)
    return ""


def cwd_of(block: dict) -> str:
    """A run block's ``cwd`` as the lock names it (``web/app``, "" for the package folder)."""
    return str(block.get("cwd") or "").replace("\\", "/").strip("/")


def write(folder: Path, pins: dict) -> str:
    """Write ``.buildbot/pins.json`` (its folder made by the Core already): "" or why not, in plain words."""
    target = Path(folder) / FILE
    try:
        if fsutil.is_link(target.parent) or (os.path.lexists(target) and (fsutil.is_link(target) or target.is_dir())):
            return "Its .buildbot folder holds a link or a folder named pins.json, so it was not installed."
        if target.exists():
            os.chmod(target, 0o600)
        target.write_text(json.dumps(pins, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        return "Its record of the tried files could not be written, so it was not installed."
    return ""


def pinned_origin(origin: Any) -> bool:
    """An origin whose installs replay a try: an adopted app or one Toolsmith made."""
    return isinstance(origin, str) and (origin.startswith("adopted:") or origin == "made")


def read(folder: Path, origin: Any) -> dict | None:
    """The pins record of an adopted or made app (None for any other origin: a pins.json any other package ships
    is never read). Raises :class:`PinsError` when there is one that can't be read."""
    if not pinned_origin(origin):
        return None
    path = Path(folder) / FILE
    if not os.path.lexists(path):
        return None
    try:
        if fsutil.is_link(path):
            raise OSError
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PinsError("Its record of the tried files can't be read, so nothing was installed.") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise PinsError("Its record of the tried files can't be read, so nothing was installed.")
    return data


def card(pins: dict | None) -> dict | None:
    """What her install card says about the pins (covered by the card's fingerprint), or None."""
    if not isinstance(pins, dict):
        return None
    origin = pins.get("origin") if isinstance(pins.get("origin"), dict) else {}
    pip = (pins.get("pip") or {}).get("packages") if isinstance(pins.get("pip"), dict) else None
    npm = pins.get("npm") if isinstance(pins.get("npm"), list) else None
    return {"url": str(origin.get("url") or ""), "commit": str(origin.get("commit") or ""),
            "pip": len(pip) if isinstance(pip, list) else None,
            "npm": sum(int(x.get("packages") or 0) for x in npm if isinstance(x, dict)) if npm is not None else None,
            **({"box": True} if boxed(pins) else {})}


def boxed(pins: dict | None) -> bool:
    """D199: the record says the app was tried in a Docker box, so it runs in one."""
    return isinstance(pins, dict) and pins.get("box") is True


def _said(parts: list[str]) -> str:
    """A setup step as her card or the install's line says it (cut short)."""
    text = " ".join(str(p) for p in parts)
    return text if len(text) <= 120 else text[:117] + "..."


class Replay:
    """An adopted or made app's install steps, replayed from its pins at setup (Steward). Other packages pass
    through unchanged. Use :meth:`steps` for each setup step, :meth:`mismatch` after a failed one, and
    :meth:`close` at the end.

    The rule for an adopted or made app is closed (D196): every step that can fetch packages is either rewritten to
    install from the lock only, with options the Core chooses (nothing from the step that says where files come from
    or go: no ``--target``, ``--prefix``, ``--root``, ``--python``, index, find-links, trusted host, proxy, constraint,
    ``--registry``, ``--prefix`` or config file is kept), or refused with plain words. There is no pass-through: a pip
    subcommand other than ``install``, an option BuildBot can't read, another downloader (:data:`_FETCHERS`) and
    Python code on the command line are refused. Steps that fetch nothing (the app's own script, ``npm run``) run as
    they are."""

    def __init__(self, folder: Path, pins: dict | None, strict: bool, temp: Path, box: dict | None = None,
                 dry: bool = False) -> None:
        self.folder, self.pins, self.strict, self.temp = Path(folder), pins, strict, Path(temp)
        self.box = box                          # D199: replayed in a Docker box: {"platform": {...}} of that box
        self.dry = dry                          # check only (:func:`check_steps`): no file written, no platform asked
        self.lockfile: Path | None = None
        self._pip_done = False
        self._npm_done: set[str] = set()
        self.pinned_step = False                # the step just handed out came from the lock

    @classmethod
    def of(cls, folder: Path, origin: Any, temp: Path, box: dict | None = None) -> "Replay":
        return cls(folder, read(folder, origin), pinned_origin(origin), temp, box)

    def steps(self, parts: list[str], cwd: str = "", python: bool | None = None) -> list[list[str]]:
        """What to run for one setup step (argument words, before placeholders are filled). *python*: does the app
        have its own Python (its run block's ``"python": true``)? False refuses a pip step (it would install into
        another Python); None (a Docker box, whose own Python is the box's) does not ask."""
        parts = [str(p) for p in parts]
        self.pinned_step = False
        tool = step_tool(parts, self.folder / cwd) if self.strict else None
        if tool is None:
            return [parts]
        kind, at = tool
        if kind == "code":
            raise PinsError(INLINE.format(words=_said(parts)))
        if kind == "fetch":
            raise PinsError(FETCHES.format(words=_said(parts)))
        if kind == "pip":
            sub, words, bad = _pip_sub(parts[at:])
            if bad:
                raise PinsError(UNREADABLE.format(words=_said(parts), word=bad[:60]))
            if sub != "install":
                raise PinsError(FETCHES.format(words=_said(parts)))
            if python is False:
                raise PinsError(NO_OWN_PYTHON)
            return self._pip(words, cwd, parts)
        # The program only: ``npm`` (``npx``) as named, or ``node <npm-cli.js>`` with no Node options kept.
        head = [parts[0]] if _base(parts[0]) in ("npm", "npx") else [parts[0], parts[at - 1]]
        if kind == "npx":
            return [self._npx(head, parts[at:], parts)]
        command, where, _options = _npm_words(parts[at:])
        if command in _NPM_INSTALL:
            return self._npm(head, parts[at:], cwd)
        if command in ("exec", "x"):
            return [self._npx([*head, "exec"], parts[at + where + 1:], parts, exec_=True)]
        if command in _NPM_LOCAL:
            return [parts]
        raise PinsError(FETCHES.format(words=_said(parts)))

    def _npx(self, head: list[str], args: list[str], parts: list[str], exec_: bool = False) -> list[str]:
        """npx (or ``npm exec``) of a part the app already installed: never a download. Its own options before the
        package go; the Core's ``--offline --yes=false`` take their place (npm may not fetch, and asks nothing). Only a
        plain package name with no version, never npm, pnpm, yarn, corepack or bun; its program's own words stay."""
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] == "--":
                i += 1
                break
            if args[i].lower() not in _NPX_DROP:
                raise PinsError(FETCHES.format(words=_said(parts)))
            i += 1
        name = args[i] if i < len(args) else ""
        if not re.fullmatch(r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*", name) or name in _NPX_NEVER:
            raise PinsError(FETCHES.format(words=_said(parts)))
        return [*head, "--offline", "--yes=false", *(["--"] if exec_ else []), name, *args[i + 1:]]

    def _pip(self, words: list[tuple[str, str, str | None, int]], cwd: str, parts: list[str]) -> list[list[str]]:
        lock = (self.pins or {}).get("pip")
        if not isinstance(lock, dict):
            raise PinsError(NO_RECORD)
        where = lock.get("platform") if isinstance(lock.get("platform"), dict) else {}
        # D199: a lock taken in a Docker box is replayed in the same kind of box, never on this computer itself.
        now = self.box["platform"] if self.box is not None else here()
        if not self.dry and (any(str(where.get(k) or "").lower() != str(now[k]).lower()
                                 for k in ("sys_platform", "python_version"))
                             or str(where.get("platform_machine") or "").lower() != str(now["platform_machine"]).lower()):
            what = " ".join(x for x in (str(where.get("sys_platform") or "?"), str(where.get("platform_machine") or ""))
                            if x)
            raise PinsError(OTHER_COMPUTER.format(where=what))
        kept: list[str] = []
        local: list[tuple[str, bool]] = []
        for kind, word, value, _i in words:
            if kind == "opt" and word == "--editable":
                local.append((str(value or ""), True))
            elif kind == "opt" and word in _PIP_KEEP:
                if value is not None and not _PIP_KEEP_VALUE.match(value):
                    raise PinsError(UNREADABLE.format(words=_said(parts), word=f"{word} {value}"[:60]))
                kept += [word] + ([value] if value is not None else [])
            elif kind == "arg" and (word.startswith((".", "/", "\\")) or "/" in word or "\\" in word
                                    or word.endswith((".whl", ".zip", ".tar.gz"))):
                local.append((word, False))
            # Anything else goes: requirement names and files (the lock replaces them), and every other option.
        head = ["{python}", "-m", "pip", "install"]       # the Core's own, whatever program or flags the step named
        out: list[list[str]] = []
        if not self._pip_done:
            self._pip_done = True
            text = self._requirements(lock)
            if text and not self.dry:
                self.temp.mkdir(parents=True, exist_ok=True)
                self.lockfile = self.temp / f".pins-{secrets.token_hex(4)}.txt"
                self.lockfile.write_text(text, encoding="utf-8")
                out.append([*head, *kept, "--require-hashes", "--no-deps", "-r", str(self.lockfile)])
        archives = {str(e.get("path")) for e in lock.get("packages") or [] if isinstance(e, dict) and e.get("path")}
        for target, editable in local:
            where = self.folder / cwd / target
            rel = None if (target.startswith(("-", "{")) or "@" in target or "://" in target
                           or re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:", target)) else _inside(where, self.folder)
            if rel is None:
                raise PinsError(f"Its setup installs {target[:80]}, which is not inside the app, so nothing was "
                                "installed.")
            if where.is_dir():                   # the app's own code (its tree hash covers it): no deps fetched
                out.append([*head, *kept, "--no-deps", *(["-e"] if editable else []), target])
            elif rel not in archives:            # an archive in the app is installed by the lock, with its hash
                raise PinsError(NO_RECORD)
        self.pinned_step = True
        return out

    def _requirements(self, lock: dict) -> str:
        lines = []
        for e in lock.get("packages") or []:
            if not isinstance(e, dict) or not e.get("sha256"):
                continue                                         # a folder of the app's own: installed by its step
            if not _SHA256.match(str(e["sha256"])) or not re.fullmatch(r"[a-z0-9-]+", str(e.get("name") or "")) \
                    or not re.fullmatch(r"[A-Za-z0-9.+!_-]+", str(e.get("version") or "")):
                raise PinsError("Its record of the tried files can't be read, so nothing was installed.")
            if e.get("path"):
                path = self.folder / str(e["path"])
                if _inside(path, self.folder) is None or not _safe_rel(str(e["path"])):
                    raise PinsError("Its record of the tried files names a file outside the app, so nothing was "
                                    "installed.")
                where = f"{BOX_ROOT}/{e['path']}" if self.box is not None else str(path)
                lines.append(f"{where} --hash=sha256:{e['sha256']}")
            else:
                lines.append(f"{e['name']}=={e['version']} --hash=sha256:{e['sha256']}")
        return "\n".join(lines) + ("\n" if lines else "")

    def _npm(self, head: list[str], args: list[str], cwd: str) -> list[list[str]]:
        locks = [x for x in (self.pins or {}).get("npm") or [] if isinstance(x, dict) and x.get("cwd") == cwd]
        if not locks:
            raise PinsError(NO_RECORD)
        lock = locks[0]
        path = self.folder / str(lock.get("lock") or "")
        if _inside(path, self.folder) is None or not path.is_file() or _sha256_file(path) != lock.get("sha256"):
            raise PinsError("Its package-lock.json is not the one the try used, so nothing was installed.")
        self.pinned_step = True
        if cwd in self._npm_done:
            return []
        self._npm_done.add(cwd)
        # Only options that narrow npm ci are kept, as typed; package names, --registry, --prefix, a config file and
        # every other option go (the folder is the run block's own cwd, the lock says where each part comes from).
        kept: list[str] = []
        i = 0
        while i < len(args):
            word = str(args[i])
            name, eq, value = word.partition("=")
            if name in _NPM_KEEP and name in ("--omit", "--include"):
                if not eq and i + 1 < len(args) and str(args[i + 1]) in _NPM_KEEP_VALUE:
                    kept += [word, str(args[i + 1])]
                    i += 1
                elif eq and value in _NPM_KEEP_VALUE:
                    kept.append(word)
            elif name in _NPM_KEEP and (not eq or (name == "--ignore-scripts" and value == "true")):
                kept.append(word)
            elif not eq and word in _NPM_VALUE:
                i += 1                                  # an option's value is not a word of its own
            i += 1
        return [[*head, "ci", *kept]]

    def mismatch(self, log: Path, since: int) -> bool:
        """After a failed pinned step: did pip or npm refuse a file whose fingerprint differs? (Its log from
        *since*.)"""
        if not self.pinned_step:
            return False
        try:
            with open(log, "rb") as fh:
                fh.seek(max(0, since))
                text = fh.read(4_000_000).decode("utf-8", "replace")
        except OSError:
            return False
        return ("DO NOT MATCH THE HASHES" in text or "EINTEGRITY" in text
                or "integrity checksum failed" in text.lower())

    def close(self) -> None:
        if self.lockfile is not None:
            try:
                self.lockfile.unlink()
            except OSError:
                pass
            self.lockfile = None


# -- 3. the start check ------------------------------------------------------------------------------------------

#: Folders left out of the start check, at any depth (any letter case). Nothing else is.
START_SKIP = frozenset({".venv", "node_modules", "__pycache__"})
#: The closed rule (D196): in a package's own tree EVERY file is watched but these. File suffixes that are data and
#: nothing else: no interpreter or tool here loads them as code (pictures but ``.svg``, fonts, sound and video,
#: databases and their journals, logs, plain text, model weights that are not pickles). ``.json`` is data too, but
#: for :data:`CODE_JSON`. Templates (``.ejs``, ``.j2``, ``.mako``...), ``.svg``, ``.env`` and every dot file,
#: ``.yaml``/``.toml``/``.ini`` settings, pickles and any suffix not named here are watched.
DATA_SUFFIXES = frozenset("""db sqlite sqlite3 db-journal db-wal db-shm sqlite-journal sqlite-wal sqlite-shm
sqlite3-journal log png jpg jpeg gif webp bmp ico tif tiff avif heic heif woff woff2 ttf otf eot mp3 wav ogg oga flac
m4a aac opus mid midi mp4 webm mkv mov avi m4v txt md csv tsv pdf onnx safetensors gguf""".split())
#: ``.json`` files that npm, Node, TypeScript, Deno, a bundler or the Core read to decide what runs: watched.
CODE_JSON = frozenset({"package.json", "package-lock.json", "npm-shrinkwrap.json", "jsconfig.json", "deno.json",
                       "nodemon.json", "babel.config.json", ".babelrc.json", "composer.json", "importmap.json",
                       "import_map.json", "puffpai.json", "bower.json", "lerna.json", "nx.json", "turbo.json",
                       "angular.json", "nest-cli.json", "vercel.json", "now.json", "app.json"})
#: Files a computer itself drops into any folder it shows (never read by an app).
_SYSTEM_DATA = frozenset({".ds_store", "desktop.ini", "thumbs.db"})
#: File names that are code by what they do (what npm, pip, Docker or the Core reads to decide what runs): their
#: suffix (``.txt`` of requirements, a ``.json``) would otherwise make them data.
CODE_NAMES = CODE_JSON
_CODE_PREFIX = ("requirements", "constraints", "tsconfig")
_SKIP = frozenset(n.casefold() for n in START_SKIP)
_CORE_REWRITES = frozenset({".buildbot/compose.puffpai.yml"})


def is_code(rel: str) -> bool:
    """Is the file at *rel* (``a/b`` inside a package) watched by the start check? Closed (D196): yes, unless it is
    the wall file the Core rewrites at each start, or data by its suffix (:data:`DATA_SUFFIXES`, ``.json`` but
    :data:`CODE_JSON`, a log's rotated name like ``app.log.1``). Everything in ``.buildbot`` and every name pip reads
    (``requirements*.txt``, ``constraints*.txt``) is watched whatever its suffix."""
    rel = rel.replace("\\", "/")
    low = rel.casefold()
    if low in _CORE_REWRITES:
        return False
    if low.startswith(".buildbot/"):
        return True
    name = low.rsplit("/", 1)[-1].rstrip(" .")
    if name in CODE_JSON or (name.startswith(_CODE_PREFIX) and not name.endswith(".md")):
        return True
    if name in _SYSTEM_DATA:
        return False
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem:                    # "run", "Makefile", ".env", ".npmrc": watched
        return True
    if suffix == "json" or suffix in DATA_SUFFIXES:   # the final suffix only: "x.log.js" and "x.png.py" are code
        return False
    # A rotated log is data: the final suffix is its turn (a number or a date), right after ".log", maybe compressed
    # ("app.log.1", "app.log.2026-11-12", "app.log.3.gz"). Nothing else with ".log." in its name is.
    return not re.fullmatch(r".+\.log\.(?:\d{1,6}|\d{4}-?\d{2}-?\d{2}(?:[._-]\d{1,6})?)(?:\.(?:gz|bz2|xz|zip))?", name)


def code_files(folder: Path) -> dict[str, str]:
    """``{rel: sha256}`` of every code file in *folder*, and ``{rel: "link"}`` for every link or junction (never
    followed), outside :data:`START_SKIP`."""
    root = Path(fsutil.long_path(folder))
    out: dict[str, str] = {}
    for here_, dirs, files in os.walk(root):
        keep = []
        for d in dirs:
            full = Path(here_) / d
            rel = full.relative_to(root).as_posix()
            if d.casefold() in _SKIP:
                continue
            if fsutil.is_link(full):
                out[rel] = "link"
                continue
            keep.append(d)
        dirs[:] = keep
        for f in files:
            full = Path(here_) / f
            rel = full.relative_to(root).as_posix()
            if fsutil.is_link(full):
                out[rel] = "link"
            elif is_code(rel):
                out[rel] = _sha256_file(full)
    return out


def _record_path(state: Path, id: str) -> Path:
    return Path(state) / "packages" / ".started" / f"{id}.json"


def record(state: Path, id: str, folder: Path) -> None:
    """After setup: the code files as they are now are what may start."""
    path = _record_path(state, id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"files": code_files(folder)}, sort_keys=True), encoding="utf-8")


def saved(state: Path, id: str) -> str | None:
    """The record as it is (an update keeps it to put back if the update rolls back)."""
    try:
        return _record_path(state, id).read_text(encoding="utf-8")
    except OSError:
        return None


def put_back(state: Path, id: str, text: str | None) -> None:
    path = _record_path(state, id)
    try:
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
    except OSError:
        pass


def pycache_dir(state: Path, id: str) -> Path:
    """Where Python's byte-code cache of *id*'s processes goes (``PYTHONPYCACHEPREFIX``, set by Steward)."""
    return Path(state) / "cache" / "pycache" / id


def forget(state: Path, id: str) -> None:
    """At remove: its start record and its byte-code cache go too."""
    put_back(state, id, None)
    fsutil.remove_folder(pycache_dir(state, id), Path(state) / "cache" / "pycache")


CANT_READ_RECORD = ("The record of its installed files can't be read, so it was not started. Remove it and add it "
                    "again.")
#: D196: the Registry row says a record was made after its setup (``start_record``), and it is gone.
RECORD_MISSING = ("The record of its installed files is missing, so it was not started: BuildBot can't tell what "
                  "changed. Remove it and add it again, or update it.")
_SHOWN = 5                                      # changed files named on the card; the rest by count


def check_start(state: Path, id: str, folder: Path, expected: bool = False) -> dict:
    """The start check, in full: ``{"why", "recorded_now", "files", "keep"}``. *why* is "" when it may start.
    *files* is every watched file that differs from the record, ``{rel: its sha256 now, "link", or "gone"}`` (what
    "Keep this change" binds to); *keep* says whether she may keep the change (never for a changed ``.buildbot`` file,
    a record that can't be read, or one that is missing). *expected* (the Registry's ``start_record``): a record was
    made after its setup, so a missing one refuses the start rather than recording the files now. A package installed
    before D196 (nothing expected, no record) is recorded now and may start (said in its log by the caller)."""
    try:
        before = json.loads(_record_path(state, id).read_text(encoding="utf-8"))["files"]
        if not isinstance(before, dict):
            raise ValueError
    except FileNotFoundError:
        if expected:
            return {"why": RECORD_MISSING, "recorded_now": False, "files": {}, "keep": False}
        try:
            record(state, id, folder)
        except OSError:
            pass
        return {"why": "", "recorded_now": True, "files": {}, "keep": False}
    except (OSError, ValueError, KeyError, TypeError):
        return {"why": CANT_READ_RECORD, "recorded_now": False, "files": {}, "keep": False}
    now = code_files(folder)
    files = {rel: now.get(rel, "gone") for rel in sorted(set(before) | set(now)) if before.get(rel) != now.get(rel)}
    if not files:
        return {"why": "", "recorded_now": False, "files": {}, "keep": False}
    first = next(iter(files))
    what = "was added" if first not in before else "was removed" if first not in now else "changed"
    more = len(files) - 1
    why = (f"Its file {first[:200]} {what} since it was installed"
           + (f" (and {more} more file{'s' if more != 1 else ''}: {', '.join(r[:80] for r in list(files)[1:_SHOWN])}"
              f"{', ...' if more >= _SHOWN else ''})" if more else "")
           + ", so it was not started. Keep this change if you made it, or remove it and add it again, or update it.")
    keep = not any(r.casefold().startswith(".buildbot/") for r in files)
    return {"why": why, "recorded_now": False, "files": files, "keep": keep}


def start_check(state: Path, id: str, folder: Path, expected: bool = False) -> tuple[str, bool]:
    """``(why it must not start, "" when it may; recorded_now)``: :func:`check_start` in short."""
    got = check_start(state, id, folder, expected)
    return got["why"], got["recorded_now"]


__all__ = ["BOX_ROOT", "boxed",
           "CODE_JSON", "CODE_NAMES", "DATA_SUFFIXES", "FILE", "NO_RECORD", "OTHER_COMPUTER", "PIN_MISMATCH",
           "PinMismatch", "PinsError", "RECORD_MISSING", "Replay", "START_SKIP", "card", "check_start", "check_steps",
           "code_files", "fetches", "forget", "head_commit", "here", "is_code", "npm_install", "npm_lock",
           "pinned_origin", "pip_install_at", "pip_lock", "put_back", "read", "record", "saved", "start_check",
           "step_tool", "take", "with_report", "write"]
