"""Setup programs stay off unless the owner says Yes (D194): npm runs no install scripts, pip installs only wheels.

A package's own setup program (npm's ``preinstall``/``install``/``postinstall`` scripts, a ``binding.gyp`` build,
pip building a source distribution through its ``setup.py`` or build backend) runs as the owner the moment it is
installed, before anyone looks. It is the usual way a bad package attacks. So every program the Core starts through
``jobs.Job.spawn`` (a try's commands, a package's setup, start and health) passes :func:`guard` first:

- Each tool is known by what would run (:func:`recognise`, the one reader; ``pins.step_tool`` and :func:`parse` are
  views of it): a program named npm, npx, pnpm, yarn or pip (bare, a Windows wrapper, a venv's ``pip``, Linux's
  script), ``python -m pip`` from any Python, and the file ``node <script>`` or ``python <script-or-folder>`` would
  load, found the way Node and Python find it (a folder's ``package.json`` ``main``, ``__main__.py``, a zip, links,
  Windows' dropped trailing dots and spaces, short names, letter case) and judged by what it is: inside a package
  named npm, npx, pnpm, yarn, corepack or ``@npmcli/...``, or a pip (``__main__.py`` next to ``_internal``). A
  package manager Node loads before the program (``-r``, ``--require``, ``--import``, ``--loader``, ``NODE_OPTIONS``,
  also from an ``--env-file``) is never run. In a Linux Docker box, where the Core can't look at the files, the
  names alone decide. uv, bun, poetry, pipx, pdm, hatch, pipenv and conda are refused: their packages' setup
  programs can't be kept off here. npm's own words are read by npm's own rules (``npm_words``).
- npm (``node <npm-cli.js>``, any copy of that file): ``--ignore-scripts`` right after the script, and
  ``npm_config_ignore_scripts=true`` in the environment, so an ``.npmrc`` in the folder, a variable from outside
  or an npm that a script starts can't turn them back on (npm reads its command line first). A command that names
  one script still runs it (``npm start``, ``npm run build``); its ``pre``/``post`` scripts do not, so run them by
  name. ``npm rebuild <names>`` runs the named packages' setup programs only when the owner said Yes to exactly
  those names (``allow``).
- npx and ``npm exec``/``npm x``: ``--yes=false`` before the package word, so they run only what the app already
  installed, never a fresh download. The one exception is the package managers pnpm and yarn, which npx may fetch
  to install an app that uses them; each gets ``--ignore-scripts`` too (pnpm only on its install commands, where it
  takes it; yarn always), and ``pnpm dlx``/``create`` and ``yarn dlx``/``create`` (a fresh download run at once)
  are refused. ``YARN_IGNORE_SCRIPTS=true`` is in the environment for a yarn a script starts.
- pip (``python -m pip install|download|wheel``): ``--only-binary=:all:`` right after the subcommand, and
  ``PIP_ONLY_BINARY=:all:`` in the environment, so only ready-built wheels install. The app's own folder
  (``pip install .``, ``-e .``) still builds: it is the app being tried, code Drawbridge read; what it pulls in
  comes as wheels. ``--no-binary <names>`` builds the named packages from source only when the owner said Yes to
  exactly those names. ``--no-binary :all:`` and ``--only-binary :none:`` are never run.
- Words that undo this are refused, never quietly dropped: :class:`Refused`, a ``noshell.NoShell``, so every caller
  already says it plainly. npm reads any unambiguous start of an option and any ``no-`` (:func:`npm_option`), so any
  form it reads as ``--ignore-scripts`` off is refused, and so are the options that name what npm runs scripts with
  (:data:`NPM_NEVER`); pip compares ``:all:`` as it compares names (``:ALL:`` is ``:all:``), and builds a source
  archive or link named on its line whatever ``--only-binary`` says (:func:`source_ref`), so those are refused too.

Honest limit (D194): this governs the commands the Core itself starts. Any program that then runs natively
(``node app.js``, ``npm start``, a script its install left, a file Toolsmith wrote) runs as the owner and
can start anything, a package manager with setup programs on included. :data:`GUARD_ENV` is in its environment, so
a package manager it starts without saying otherwise keeps them off, but a flag on that inner line beats it;
nothing on Windows stops it. Only the Docker box (D193, D199) contains it: there the same code reaches only the
app's own folder and the hosts the Bridge allows. A requirement file of a package that was never tried (a store or local package) is pip's to read: a ``--no-binary``
line in it is not seen here (a try refuses such lines, ``toolsmith_host.allowlist``). bun, uv, poetry and the rest
are not run by a try at all.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import noshell, npm_words


class Refused(noshell.NoShell):
    """Not started: it would run a setup program the owner did not allow. ``reason`` is plain words."""


NPM_ENV, YARN_ENV, PIP_ENV = "npm_config_ignore_scripts", "YARN_IGNORE_SCRIPTS", "PIP_ONLY_BINARY"
#: Yarn 2 and later read this one (``enableScripts``); yarn 1 reads :data:`YARN_ENV`.
YARN_BERRY_ENV = "YARN_ENABLE_SCRIPTS"
#: The rule's own variables and their values (:func:`with_defaults`); a Docker box gets the same (``try_box``).
GUARD_ENV = {NPM_ENV: "true", YARN_ENV: "true", YARN_BERRY_ENV: "false", PIP_ENV: ":all:"}
#: Variables that would loosen the rule, or name a program or settings file npm's scripts run with, in any letter
#: case: dropped before ours are set.
_LOOSENERS = frozenset({"npm_config_ignore_scripts", "npm_config_ignore-scripts", "yarn_ignore_scripts",
                        "yarn_enable_scripts", "pip_only_binary", "pip_no_binary", "npm_config_script_shell",
                        "npm_config_script-shell", "npm_config_node_options", "npm_config_node-options"})
LOOSENERS = _LOOSENERS
_NODE = re.compile(r"^(?:\{node\}|node(?:js)?(?:\.exe)?)$")
_PY = re.compile(r"^(?:\{python\}|(?:python|pythonw|pypy|py|pyw)(?:\d+(?:\.\d+)*t?)?(?:\.exe)?)$")
#: The ways npm and npx are named as the program itself (bare on PATH, the Windows wrappers, Linux's script).
_NPM_BARE = re.compile(r"^(npm|npx)(?:\.cmd|\.bat|\.ps1|\.exe)?$")
#: npm's and npx's own script files (``bin/npm-cli.js``; Node also finds ``bin/npm-cli`` with no ending).
_NPM_FILE = re.compile(r"^(npm|npx)-cli(?:\.[cm]?js)?$")
#: pnpm and yarn as the program, or as the script node runs (``pnpm.cjs``, yarn 1's ``yarn.js``, a yarn release).
_PM_BARE = re.compile(r"^(pnpm|pnpx|yarn|yarnpkg)(?:\.cmd|\.bat|\.ps1|\.exe)?$")
_PM_FILE = re.compile(r"^(?:(pnpm|pnpx)\.c?js|(yarn)(?:-[0-9a-z.+-]*)?\.c?js)$")
_PIP_BARE = re.compile(r"^pip(?:\d+(?:\.\d+)*)?(?:\.exe)?$")
#: Package tools whose packages' setup programs BuildBot can't keep off (or could not test here): never run.
_NEVER = re.compile(r"^(uv|uvx|bun|bunx|poetry|pipx|pdm|hatch|pipenv|conda|mamba|micromamba|easy_install(?:-[\d.]+)?)"
                    r"(?:\.exe|\.cmd|\.bat|\.ps1)?$")
NEVER_MODULES = frozenset({"uv", "poetry", "pipx", "pdm", "hatch", "pipenv", "conda", "mamba", "easy_install"})
#: Node options that take the next word as their value (so it is not the script). Those that load code first:
#: :data:`_NODE_PRELOAD`; those that read a settings file of variables (``NODE_OPTIONS`` among them): ``--env-file``.
_NODE_PRELOAD = frozenset({"-r", "--require", "--import", "--loader", "--experimental-loader"})
_NODE_ENV_FILE = frozenset({"--env-file", "--env-file-if-exists"})
_NODE_VALUE = _NODE_PRELOAD | _NODE_ENV_FILE | frozenset({"-C", "--conditions", "--title", "--watch-path",
                                                          "--inspect-port", "--disable-warning", "--input-type"})
_NODE_INLINE = frozenset({"-e", "--eval", "-p", "--print"})
#: Packages whose files are a package manager, by the ``name`` in their ``package.json`` (and their scopes).
PM_PACKAGES = {"npm": "npm", "npx": "npx", "pnpm": "pnpm", "pnpx": "pnpx", "yarn": "yarn", "yarnpkg": "yarn",
               "corepack": "corepack"}
PM_SCOPES = {"@npmcli": "never", "@pnpm": "pnpm", "@yarnpkg": "yarn"}
_READ_MAX = 1 << 20
#: pip's general options that take the next word as their value (before the subcommand).
_PIP_GENERAL_VALUE = frozenset({"--python", "--log", "--log-file", "--local-log", "--proxy", "--retries", "--timeout",
                                "--exists-action", "--trusted-host", "--cert", "--client-cert", "--cache-dir",
                                "--keyring-provider", "--use-feature", "--use-deprecated", "--progress-bar",
                                "--resume-retries"})
PIP_INSTALLS = frozenset({"install", "download", "wheel"})
#: Only where the guard puts npx's and ``npm exec``'s ``--yes=false`` (before the package word): what npm then reads
#: is checked with npm's own rules (``npm_words``), and a line where it would not hold is refused.
_NPM_VALUE = frozenset({"--prefix", "-C", "--workspace", "-w", "--registry", "--cache", "--loglevel", "--tag",
                        "--omit", "--include", "--install-strategy", "--location", "--package", "-p", "--call", "-c",
                        "--userconfig", "--globalconfig", "--script-shell", "--node-options"})
_PNPM_INSTALLS = frozenset({"install", "i", "add", "update", "up", "upgrade", "rebuild", "rb", "import", "fetch",
                            "dedupe", "install-test", "it"})
_FRESH = frozenset({"dlx", "create"})
#: pnpm and yarn options before their command word that take the next word as their value.
_PM_VALUE = frozenset({"--filter", "-F", "--dir", "-C", "--workspace-dir", "--store-dir", "--virtual-store-dir",
                       "--reporter", "--loglevel", "--cwd", "--cache-folder", "--modules-folder", "--global-folder"})
SIBLINGS = ("pnpm", "yarn")
_NPM_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$")
_PIP_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?$")
MAX_NAMES = 50

UNDO_LINE = ("BuildBot keeps the setup programs of packages off ({flag} would turn them on), so this was not run. "
             "To let named packages run theirs, run npm rebuild <their names>; the owner is asked first.")
NO_BINARY_ALL = ("BuildBot installs only ready-built packages (wheels), so {flag} was not run. To build named "
                 "packages from their source code, give --no-binary <their names>; the owner is asked first.")
NOT_ALLOWED = ("{names}: the owner did not say Yes to running {their} own setup program, so this was not run.")
NOT_A_NAME = "{word} is not a package name, so npm rebuild was not run. Name the packages: npm rebuild <names>."
FRESH_LINE = ("{tool} {word} downloads a package and runs it at once, and BuildBot runs only what the app "
              "installed, so it was not run.")
PRELOAD_LINE = ("BuildBot doesn't load a package manager (npm, pnpm, yarn) into another program (-r, --require, "
                "--import, --loader or NODE_OPTIONS), so this was not run.")
PIP_FORM_LINE = "Run pip as python -m pip (BuildBot keeps packages' setup programs off only there), so this was not run."
YES_LINE = ("npm would read a --yes after the package name as its own and download the package, so this was not run. "
            "Put the program's own words after --.")
UNCHECKED_LINE = "BuildBot couldn't check how npm reads this line, so it was not run."
WINDOWS_NAME = ("{word} is a name Windows changes without saying (a dot or space at the end of a part, or a hidden "
                "part of a file after a colon), so this was not run. Write the name as it really is.")


@dataclass(frozen=True)
class Call:
    """What a line runs, by :func:`recognise`: *tool* (``npm``, ``npx``, ``pnpm``, ``pnpx``, ``yarn``, ``pip``,
    ``never`` or ``code``: code written on the line, for the try's allowlist to judge), *head* (``argv[:head]`` is the
    program and what names the tool) and *file*: the real file or folder found by what it is ("" when the name
    decided), *how*: ``preload`` when Node loads it before the program."""
    tool: str
    head: int
    file: str = ""
    how: str = ""


def _base(word: Any) -> str:
    return noshell.windows_name(str(word))


def _parts(word: Any) -> list[str]:
    """A path's parts as Windows reads them: lower case, either slash, trailing dots and spaces dropped, no stream."""
    text = re.sub(r"^(?:\\\\\?\\|//\?/|\\\\\.\\)", "", str(word))
    out = []
    for n, x in enumerate(re.split(r"[\\/]+", text)):
        if not (n == 0 and re.fullmatch(r"[A-Za-z]:", x)):
            x = x.split(":", 1)[0]
        if x not in (".", ".."):
            x = x.rstrip(" .")
        if x:
            out.append(x.lower())
    return out


def _of_pm_package(package: str, file_name: str) -> str:
    """The tool a file inside the package *package* (a ``node_modules`` folder name or ``package.json`` name) is."""
    stem = re.sub(r"\.[cm]?js$", "", file_name.lower())
    scope = package.split("/", 1)[0] if package.startswith("@") else ""
    if scope:
        return PM_SCOPES.get(scope, "")
    tool = PM_PACKAGES.get(package, "")
    if tool == "npm":
        return "npx" if stem.startswith("npx") else "npm"
    if tool == "pnpm":
        return "pnpx" if stem.startswith("pnpx") else "pnpm"
    if tool == "corepack":
        return {"npm": "npm", "npx": "npx", "pnpm": "pnpm", "pnpx": "pnpx", "yarn": "yarn",
                "yarnpkg": "yarn"}.get(stem, "corepack")
    return tool


def _js_tool_by_name(word: str) -> str:
    """The tool a script path is by its words alone (no file read): ``npm-cli.js``, ``pnpm.cjs``, a yarn release, or
    any file under ``node_modules/<npm|npx|pnpm|yarn|corepack|@npmcli/..|@pnpm/..|@yarnpkg/..>``. "" else."""
    parts = _parts(word)
    if not parts:
        return ""
    m = _NPM_FILE.match(parts[-1])
    if m:
        return m.group(1)
    m = _PM_FILE.match(parts[-1])
    if m:
        return "pnpx" if m.group(1) == "pnpx" else ("pnpm" if m.group(1) else "yarn")
    for n, p in enumerate(parts[:-1]):
        if p == "node_modules" and n + 1 < len(parts):
            pkg = parts[n + 1] + ("/" + parts[n + 2] if parts[n + 1].startswith("@") and n + 2 < len(parts) else "")
            tool = _of_pm_package(pkg, parts[-1])
            if tool:
                return tool
    if parts[-1] in PM_PACKAGES:                       # node <...>/npm: the folder (its package.json main)
        return _of_pm_package(parts[-1], "")
    if len(parts) >= 2 and parts[-2] in PM_PACKAGES and parts[-1] == "index.js":     # <...>/npm/index.js
        return _of_pm_package(parts[-2], parts[-1])
    if len(parts) >= 3 and parts[-3] in PM_PACKAGES and parts[-2] == "bin":           # <...>/npm/bin/<file>
        return _of_pm_package(parts[-3], parts[-1])
    return ""


def _package_name(folder: Path) -> str:
    try:
        p = folder / "package.json"
        if not p.is_file() or p.stat().st_size > _READ_MAX:
            return ""
        name = json.loads(p.read_text(encoding="utf-8", errors="replace")).get("name")
        return name.strip().lower() if isinstance(name, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def _js_tool_by_file(path: Path) -> str:
    """The tool the real file or folder *path* is part of: a ``package.json`` named like a package manager at or
    above it. "" else."""
    start = path if path.is_dir() else path.parent
    for folder in [start, *start.parents]:
        name = _package_name(folder)
        tool = _of_pm_package(name, path.name) if name else ""
        if tool:
            return tool
    return ""


def _real(path: Path) -> Path | None:
    try:
        return Path(os.path.realpath(path)) if os.path.lexists(path) or path.exists() else None
    except (OSError, ValueError):
        return None


def _variants(base: Path, word: str) -> list[Path]:
    """*word* from *base* as written, and as Windows opens it (trailing dots and spaces of each part dropped, the
    ``\\\\?\\`` start and a ``:stream`` taken off): both are judged."""
    text = re.sub(r"^(?:\\\\\?\\|//\?/)", "", str(word))
    plain = re.split(r"[\\/]", text)
    fixed = "/".join(p if p in (".", "..") or (n == 0 and re.fullmatch(r"[A-Za-z]:", p)) else
                     p.split(":", 1)[0].rstrip(" .") for n, p in enumerate(plain))
    out = []
    for w in dict.fromkeys([str(word), text, fixed]):
        out.append(Path(w) if os.path.isabs(w) else base / w)
    return out


def _node_loads(word: str, cwd: Path, preload: bool) -> list[Path]:
    """The real files (and folders) Node may load for *word*: the program's script (a path from *cwd*), or a module
    loaded first (a path, a ``file:`` link, or a package name looked up in ``node_modules`` from *cwd* up). Every
    form Node tries: the name as given, with ``.js``, ``.json``, ``.node``, ``.cjs``, ``.mjs``, a folder's
    ``package.json`` ``main`` and ``index.js``."""
    w = str(word)
    if w.lower().startswith("file:"):
        from urllib.request import url2pathname
        w = url2pathname(unquote(urlsplit(w).path))
    is_path = not preload or os.path.isabs(w) or re.match(r"^\.{1,2}(?:[\\/]|$)", w)
    bases = [cwd] if is_path else [d / "node_modules" for d in [cwd, *cwd.parents]]
    found: list[Path] = []
    for base in bases:
        for v in _variants(base, w):
            cands = [v, *[Path(str(v) + e) for e in (".js", ".json", ".node", ".cjs", ".mjs")]]
            if v.is_dir():
                try:
                    main = json.loads((v / "package.json").read_text(encoding="utf-8")).get("main")
                except (OSError, ValueError, AttributeError):
                    main = None
                if isinstance(main, str) and main:
                    m = v / main
                    cands += [m, *[Path(str(m) + e) for e in (".js", ".json", ".node")], m / "index.js"]
                cands += [v / "index.js", v / "index.json", v / "index.node"]
            for c in cands:
                r = _real(c)
                if r is not None and r not in found:
                    found.append(r)
    return found


def _readable(path: Path) -> bool:
    """Can the real file (or folder) *path* be read here? Then what it is decides, never its name."""
    try:
        if path.is_dir():
            os.listdir(path)
            return True
        with open(path, "rb") as fh:
            fh.read(1)
        return True
    except (OSError, ValueError):
        return False


def _js_tool(word: str, cwd: Path | None, preload: bool = False) -> tuple[str, str]:
    """``(tool, real file)`` for a script or module Node would load, by what the file is. ``(tool, "")`` by its name
    alone only when there is no file to read (*cwd* None, nothing there, or it can't be opened): a readable
    ``yarn.js`` that is not part of a package manager is the app's own script."""
    if cwd is not None:
        found = _node_loads(word, Path(cwd), preload)
        for f in found:
            tool = _js_tool_by_file(f)
            if tool:
                return tool, str(f)
        if any(_readable(f) for f in found):
            return "", ""
    tool = _js_tool_by_name(word)
    if not tool and preload:
        first = str(word).replace("\\", "/").split("/")
        pkg = "/".join(first[:2]) if first and first[0].startswith("@") else (first[0] if first else "")
        tool = _of_pm_package(pkg.lower(), first[-1] if first else "")
    return tool, ""


def pip_folder(path: Path | str) -> bool:
    """Is *path* (a folder, a zip, or a file inside a folder) pip itself: a folder with ``__main__`` next to
    ``_internal`` (pip's own layout, under any name), a folder with ``__main__`` holding ``pip/_internal``, a zip
    that holds either, or a file inside such a folder?"""
    p = Path(path)

    def is_pip(d: Path) -> bool:
        main = any((d / f"__main__{e}").exists() for e in (".py", ".pyc", ".pyw")) or (d / "__main__").is_dir()
        return main and ((d / "_internal").is_dir() or (d / "pip" / "_internal").is_dir())
    try:
        if p.is_dir() and is_pip(p):
            return True
        if p.is_file() and zipfile.is_zipfile(p):
            with zipfile.ZipFile(p) as z:
                names = [n.replace("\\", "/").lower() for n in z.namelist()[:200_000]]
            if any(re.search(r"(?:^|/)pip/_internal/", n) for n in names):
                return True
            return any(n.startswith("_internal/") for n in names) and any(n.startswith("__main__") for n in names)
        return any(is_pip(d) for d in p.parents)
    except (OSError, zipfile.BadZipFile, ValueError):
        return True                                    # a file that can't be read as a zip that says it is one


def _pip_by_name(word: str) -> bool:
    parts = _parts(word)
    if not parts:
        return False
    stem = re.sub(r"\.(?:pyz|zip|pyw?|pyc)$", "", parts[-1])
    return bool(_PIP_BARE.match(stem)) or "pip" in parts[:-1] or (stem == "__main__" and "pip" in parts)


def _py_file_tool(word: str, cwd: Path | None) -> tuple[str, str]:
    """``("pip", file)`` when ``python <word>`` would run pip (a pip folder, zip or file, :func:`pip_folder`), else
    ``("", "")`` when the file is there and readable (``pip.py`` that prints is the app's own), else ``("pip", "")``
    when its name says pip (nothing to read), else ``("", "")``."""
    if cwd is not None:
        seen = False
        for v in _variants(Path(cwd), word):
            r = _real(v)
            if r is not None and pip_folder(r):
                return "pip", str(r)
            seen = seen or (r is not None and _readable(r))
        if seen:
            return "", ""
    return ("pip", "") if _pip_by_name(word) else ("", "")


def _site_dirs(python: str, cwd: Path | None) -> list[Path]:
    """Where ``python -m`` looks first for a module: the folder it runs in, then the venv's site-packages when the
    program is a venv's Python (a ``pyvenv.cfg`` one or two folders up)."""
    out = [Path(cwd)] if cwd is not None else []
    exe = Path(python) if os.path.isabs(python) else (Path(cwd) / python if cwd is not None else None)
    for up in ([exe.parent.parent, exe.parent] if exe is not None else []):
        if (up / "pyvenv.cfg").is_file():
            out += [up / "Lib" / "site-packages", *sorted((up / "lib").glob("python*/site-packages"))]
    return out


def _module_tool(module: str, python: str, cwd: Path | None) -> tuple[str, str]:
    """What ``python -m <module>`` runs: ``pip`` for pip itself (``pip``, ``pip.__main__``) or a copy of pip under
    another name found where Python looks first; ``never`` for pip's inner modules and the package tools BuildBot
    doesn't run; ``pip`` for ``ensurepip`` (it installs pip). "" else."""
    low = module.strip().lower()
    top = low.split(".", 1)[0]
    if low in ("pip", "pip.__main__", "ensurepip", "ensurepip.__main__"):
        return "pip", ""
    if top == "pip":
        return "never", ""
    if top in NEVER_MODULES:
        return "never", ""
    if re.fullmatch(r"[a-z_][a-z0-9_.]*", low):
        for base in _site_dirs(python, cwd):
            r = _real(base / module.split(".", 1)[0])
            if r is not None and r.is_dir() and pip_folder(r):
                return "pip", str(r)
    return "", ""


def _node_options_words(env: dict | None, env_files: list[str], cwd: Path | None) -> list[str]:
    """The words of ``NODE_OPTIONS`` Node would read: from *env*, and from each ``--env-file`` (a later file wins,
    and Node takes the file's value over the environment's)."""
    texts = [str(v) for k, v in (env or {}).items() if str(k).upper() == "NODE_OPTIONS"]
    for f in env_files:
        if cwd is None:
            continue
        p = Path(f) if os.path.isabs(f) else Path(cwd) / f
        try:
            text = p.read_text(encoding="utf-8", errors="replace")[:_READ_MAX] if p.is_file() else ""
        except OSError:
            text = ""
        for m in re.finditer(r"(?m)^[ \t]*(?:export[ \t]+)?NODE_OPTIONS[ \t]*=[ \t]*(\"[^\"]*\"|'[^']*'|`[^`]*`|[^\n#]*)",
                             text):
            texts.append(m.group(1).strip().strip("\"'`"))
    words: list[str] = []
    for t in texts:
        words += re.findall(r'"[^"]*"|\S+', t)
    return [w.strip('"') for w in words]


def _node_call(words: list[str], cwd: Path | None, env: dict | None) -> Call | None:
    """``node [options] <script> ...``: inline code is ``code``; a package manager loaded first (``-r``, ``--import``,
    ``NODE_OPTIONS``) is ``never``; a script that is a package manager is that tool, head after it."""
    i, preloads, env_files = 1, [], []
    while i < len(words):
        a = words[i]
        if a == "--":
            i += 1
            break
        if a == "-" or not a.startswith("-"):
            break
        flag, eq, value = a.partition("=")
        if flag in _NODE_INLINE or (not a.startswith("--") and len(a) > 2 and set(a[1:]) & {"e", "p"}
                                    and not eq):
            return Call("code", i)
        if flag in _NODE_VALUE:
            if not eq:
                value = words[i + 1] if i + 1 < len(words) else ""
            if flag in _NODE_PRELOAD:
                preloads.append(value)
            elif flag in _NODE_ENV_FILE:
                env_files.append(value)
            i += 1 if eq else 2
            continue
        i += 1
    opts = _node_options_words(env, env_files, cwd)
    for n, w in enumerate(opts):
        flag, eq, value = w.partition("=")
        if flag in _NODE_PRELOAD:
            preloads.append(value if eq else (opts[n + 1] if n + 1 < len(opts) else ""))
    for p in preloads:
        tool, file = _js_tool(p, cwd, preload=True)
        if tool:
            return Call("never", i, file, "preload")
    if i >= len(words):
        return None
    if words[i] == "-":
        return Call("code", i)
    tool, file = _js_tool(words[i], cwd)
    if tool == "corepack":                          # corepack's own script: the tool it names, else never
        return _corepack(words, i + 1, file) or Call("never", i + 1, file)
    return Call(tool, i + 1, file) if tool else None


def _corepack(words: list[str], at: int, file: str = "") -> Call | None:
    """corepack's own words from *at*: ``corepack pnpm|yarn|npm|npx ...`` runs that tool; ``use``/``up`` install the
    app (never); anything else installs nothing."""
    nxt = _bare(words[at]) if at < len(words) else ""
    if nxt in ("npm", "npx", "pnpm", "pnpx", "yarn"):
        return Call(nxt, at + 1, file)
    return Call("never", at, file) if nxt in ("use", "up") else None


def _python_call(words: list[str], cwd: Path | None) -> Call | None:
    """``python [options] <-m module | -c code | script-or-folder-or-zip> ...``."""
    i = 1
    while i < len(words):
        a = words[i]
        if a == "--":
            i += 1
            break
        if a == "-":
            return Call("code", i)
        if not a.startswith("-"):
            break
        if a.startswith("--"):
            i += 2 if (a == "--check-hash-based-pycs") else 1
            continue
        for j in range(1, len(a)):
            ch = a[j]
            if ch == "c":
                return Call("code", i)
            if ch == "m":
                module, at = (a[j + 1:], i + 1) if a[j + 1:] else (words[i + 1] if i + 1 < len(words) else "", i + 2)
                tool, file = _module_tool(module, words[0], cwd)
                if module.strip().lower().split(".", 1)[0] == "venv" and any(
                        w.startswith("--upgrade-") and "--upgrade-deps".startswith(w) for w in words[at:]):
                    tool = "pip"                        # venv --upgrade-deps runs pip install --upgrade pip setuptools
                return Call(tool, at, file) if tool else None
            if ch in "WX":
                i += 0 if a[j + 1:] else 1
                break
        i += 1
    if i >= len(words):
        return None
    tool, file = _py_file_tool(words[i], cwd)
    return Call(tool, i + 1, file) if tool else None


def recognise(argv: list[str], cwd: Path | str | None = None, env: dict | None = None) -> Call | None:
    """The one reader of "does this line run a package tool" (D194, D196): what would run, not what it is called.

    A program named as a package tool (npm, npx, pnpm, pnpx, yarn, pip, corepack, and the ones never run) is that tool.
    ``node`` and ``python`` (any Python; ``{node}``, ``{python}`` in a package's steps) are judged by the file they would
    load, from *cwd*: what that file IS (:func:`_js_tool_by_file`, :func:`pip_folder`), and by its name when there is
    no file to look at (*cwd* None: a Docker box, a step not yet installed). What Node loads first (``-r``,
    ``--import``, ``--loader``, ``NODE_OPTIONS`` in *env* or an ``--env-file``) counts too. None: no package tool."""
    words = [str(a) for a in argv or []]
    if not words:
        return None
    where = Path(cwd) if cwd is not None else None
    first = _base(words[0])
    if _NODE.match(first):
        return _node_call(words, where, env)
    if re.match(r"^corepack(?:\.cmd|\.bat|\.ps1|\.exe)?$", first):
        return _corepack(words, 1)
    for pattern in (_NPM_BARE, _PM_BARE):
        m = pattern.match(first)
        if m:
            return Call("yarn" if m.group(1) == "yarnpkg" else m.group(1), 1)
    tool = _js_tool_by_name(words[0]) if (_NPM_FILE.match(first) or _PM_FILE.match(first)) else ""
    if tool:
        return Call(tool, 1)
    if _PIP_BARE.match(first):
        return Call("pip", 1)
    if _NEVER.match(first):
        return Call("never", 1)
    if _PY.match(first):
        return _python_call(words, where)
    return None


def parse(argv: list[str], cwd: Path | str | None = None, env: dict | None = None) -> tuple[str, int] | None:
    """``(tool, head)`` when *argv* runs a package tool (:func:`recognise`); None for anything else, code written on
    the line included (a try's allowlist judges that)."""
    call = recognise(argv, cwd, env)
    return (call.tool, call.head) if call is not None and call.tool != "code" else None


def _positions(args: list[str], value_flags: frozenset) -> list[int]:
    """Indexes of the plain words in *args* before ``--`` (an option's value is not one)."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a.startswith("-") and a != "-":
            i += 2 if (a.split("=", 1)[0] in value_flags and "=" not in a) else 1
            continue
        out.append(i)
        i += 1
    return out


def _before_dashes(args: list[str]) -> list[str]:
    return args[:args.index("--")] if "--" in args else list(args)


#: npm options as npm 11.9 reads them (its option list through its own ``abbrev``, read on this PC 11-12): the full
#: name and the shortest start of it npm takes as that option. Any start at least that long counts, in any letter
#: case, with ``_`` for ``-``, any number of leading dashes and any ``no-`` in front (npm strips them all).
NPM_OPTIONS = {"ignore-scripts": "ig", "script-shell": "scr", "node-options": "node-o", "userconfig": "userc",
               "globalconfig": "globalc", "node-gyp": "node-g", "shell": "she", "prefix": "prefi",
               "global": "global", "location": "locat", "call": "cal"}
#: npm options never passed (D194): they name the program or settings npm's scripts run with, or a settings file
#: outside the app (any form, ``--x``, ``--x=v``, ``--x v``, ``--no-x``). ``foreground-scripts`` only shows a script's
#: output, so it stays allowed; ``prefix``, ``global`` and ``location`` are the try's allowlist's (it knows the folder).
NPM_NEVER = ("script-shell", "node-options", "userconfig", "globalconfig", "node-gyp", "shell")
_FALSE_WORDS = frozenset({"false", "0", "no", "off", "null", "n", ""})
NPM_OPTION_LINE = ("BuildBot doesn't pass npm's {name} option ({flag}): it would change the program or settings npm "
                   "runs scripts with, so this was not run.")


def npm_option(word: str) -> tuple[str, bool, str | None]:
    """``(option, negated, value after "=")`` as npm reads an option word: *option* is the full name from
    :data:`NPM_OPTIONS` when the word is one npm takes as it (an abbreviation), else the word's own name.
    ``("", False, None)`` for a word that is not an option."""
    w = str(word)
    if not w.startswith("-") or w == "-" or re.fullmatch(r"-{2,}", w):
        return "", False, None
    name, eq, value = w.lstrip("-").partition("=")
    name = name.lower().replace("_", "-")
    negated = False
    while name.startswith("no-"):
        negated, name = not negated, name[3:]
    for full, shortest in NPM_OPTIONS.items():
        if full.startswith(name) and len(name) >= len(shortest):
            return full, negated, (value if eq else None)
    return name, negated, (value if eq else None)


def _npm_tokens(args: list[str]) -> list[str]:
    """Every word of *args*, and each part of a word with spaces in it (an ``npm exec -c "..."`` line, or a
    script's arguments, read as a nested npm would read them)."""
    out: list[str] = []
    for a in args:
        out += a.split() if any(c.isspace() for c in a) else [a]
    return out


def _undo(args: list[str], cut: int | None = None) -> str:
    """The word that would turn npm's (or pnpm's, yarn's) setup programs back on, or "". ``--ignore-scripts``, or
    any start of it npm reads as it (``--ig``, ``--ignore-scrip``, ``-ignore-script``), may be given only as on:
    alone, ``=true``, or followed by ``true``. *cut*: where npm's own options end (``--``, or npx's package word);
    after it the words are another program's, so only a word with ``ignore-script`` in it counts there (a script
    that runs npm gets them), so a tool's own ``--no-ignore`` is not taken for npm's."""
    toks = _npm_tokens(args[:cut] if cut is not None else args)
    for i, tok in enumerate(toks):
        option, negated, value = npm_option(tok)
        if option == "ignore-scripts":
            nxt = toks[i + 1].strip().lower() if value is None and i + 1 < len(toks) else None
            if nxt in _FALSE_WORDS:
                return f"{tok} {toks[i + 1]}"
            if negated or (value is not None and value.strip().lower() != "true"):
                return tok
            continue
        if "ignore-script" in tok.lower().replace("_", "-"):     # --config.ignore-scripts=false, pnpm's spellings
            return tok
    later = _npm_tokens(args[cut:]) if cut is not None else []
    for i, tok in enumerate(later):
        low = tok.lower().replace("_", "-")
        if "ignore-script" not in low:
            continue
        nxt = later[i + 1].strip().lower() if i + 1 < len(later) else None
        if low.lstrip("-") in ("ignore-scripts", "ignore-scripts=true") and low.startswith("-") \
                and not (low.lstrip("-") == "ignore-scripts" and nxt in _FALSE_WORDS):
            continue
        return tok if not (nxt in _FALSE_WORDS and "=" not in low) else f"{tok} {later[i + 1]}"
    return ""


def _never_option(args: list[str]) -> str:
    """The refusal line for an npm option of :data:`NPM_NEVER` among npm's own words *args* (any form), or ""."""
    for tok in _npm_tokens(args):
        option, _negated, _value = npm_option(tok)
        if option in NPM_NEVER:
            return NPM_OPTION_LINE.format(name=option, flag=tok[:60])
    return ""


def npm_line(tool: str, args: list[str]) -> npm_words.Line:
    """npm's own reading of the words after npm (``npm_words.read``) or npx (``npm_words.read_npx``)."""
    return npm_words.read_npx(args) if tool == "npx" else npm_words.read(args)


def _npm_cut(tool: str, args: list[str]) -> int:
    """Where npm's own options end in *args*: at ``--``, and for npx or ``npm exec`` at the package word."""
    cut = args.index("--") if "--" in args else len(args)
    if tool == "npx" or _sub(tool, args) == "exec":
        pkg, at = _package_of(tool, args)
        if pkg not in SIBLINGS:                    # pnpm and yarn read their own words as options (pnpm abbreviates)
            cut = min(cut, at)
    return cut


def _package_of(tool: str, args: list[str]) -> tuple[str, int]:
    """For npx or ``npm exec``: ``(package name, index of the word after it)``; the name is "" when none is given.
    ``--package``/``-p`` names the package; else the first plain word does. More than one package named reads as
    "" (never the pnpm or yarn exception)."""
    named = []
    for i, a in enumerate(_before_dashes(args)):
        flag = a.split("=", 1)[0]
        if flag in ("--package", "-p"):
            named.append(a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else ""))
    words = _positions(args, _NPM_VALUE)
    if tool == "npm":
        words = words[1:]                          # after the exec / x word
    at = words[0] if words else len(args)
    if len(named) > 1:
        return "", at
    return _bare(named[0] if named else (args[at] if at < len(args) else "")), at


def _bare(spec: str) -> str:
    """A package spec without its version: ``pnpm@9.1.0`` -> ``pnpm``, ``@scope/x@1`` -> ``@scope/x``."""
    s = str(spec or "").strip().lower()
    head, _, _rest = s[1:].partition("@") if s.startswith("@") else s.partition("@")
    return ("@" + head) if s.startswith("@") else head


def _pip_flag(word: str) -> str:
    """``--no-binary`` or ``--only-binary`` when *word* is one of them in a spelling pip reads (any unambiguous
    start of the name: pip 24 takes ``--no-bi`` and even ``--o``, tested 11-12), else ""."""
    name = word.split("=", 1)[0].lower()
    if len(name) >= len("--no-bi") and "--no-binary".startswith(name):
        return "--no-binary"
    if len(name) >= len("--o") and "--only-binary".startswith(name):
        return "--only-binary"
    return ""


def pip_name(value: str) -> str:
    """A ``--no-binary``/``--only-binary`` value as pip compares it (``canonicalize_name``): ``:ALL:`` is ``:all:``."""
    return re.sub(r"[-_.]+", "-", str(value)).lower().strip()


#: A source download pip would build by running its setup program, whatever ``--only-binary`` says (tested with
#: pip 24 on 11-12: a local ``.tar.gz``, and ``name @ file:...tar.gz``, both ran their setup.py).
_ARCHIVE = re.compile(r"(?i)\.(?:tar\.gz|tgz|tar\.bz2|tbz2?|tar\.xz|txz|tar\.lz|tar\.lzma|tlz|tar|zip)$")
_VCS = re.compile(r"(?i)^(?:git|hg|svn|bzr)\+")
_URL = re.compile(r"(?i)^[a-z][a-z0-9+.-]*://")
_NAME_AT = re.compile(r"^\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\])?\s*@\s*(.+)$")
SOURCE_LINE = ("pip would build {what} from its source code, which runs that package's own setup program, so this "
               "was not run. BuildBot builds only the app's own folder; other packages come ready-built (name them, "
               "or give a .whl).")


def windows_path(word: str) -> str:
    """A local path as Windows opens it: a ``file:`` link read as its path, the long-path start (``//?/``), a ``:stream``
    after a part and the dots and spaces at the end of each part taken off (Windows drops them without saying),
    either slash. *word* as it is when it is not a local path."""
    w = str(word or "").strip()
    if w.lower().startswith("file:"):
        from urllib.request import url2pathname
        w = url2pathname(unquote(urlsplit(w).path))
    elif _URL.match(w) or _VCS.match(w):
        return w
    w = re.sub(r"^(?:\\\\\?\\|//\?/)", "", w)
    parts = re.split(r"[\\/]", w)
    return "/".join(x if x in (".", "..") or (n == 0 and re.fullmatch(r"[A-Za-z]:", x)) else
                    x.split(":", 1)[0].rstrip(" .") for n, x in enumerate(parts))


def windows_changes(word: str) -> bool:
    """Would Windows open another name than the one written (a part ending in a dot or a space, a ``:stream``, the
    long-path start ``//?/``), for a word that names a local path or a ``file:`` link? A name like that is refused
    (D194): what is judged must be what opens. A space at the end counts (pip does not strip a command-line word)."""
    w = str(word or "").lstrip()
    if not w or (_URL.match(w) and not w.lower().startswith("file:")) or _VCS.match(w):
        return False
    m = _NAME_AT.match(w.split(";", 1)[0])
    if m:
        return windows_changes(m.group(1).strip())
    plain = w
    if w.lower().startswith("file:"):
        from urllib.request import url2pathname
        plain = url2pathname(unquote(urlsplit(w).path))
    pathy = (bool(re.search(r"[\\/]", plain)) or plain.startswith(".") or w.lower().startswith("file:")
             or bool(_ARCHIVE.search(plain.rstrip(" ."))) or plain.rstrip(" .").lower().endswith(".whl"))
    if not pathy:
        return False
    if re.match(r"^(?:\\\\\?\\|//\?/)", plain):
        return True
    return windows_path(plain).replace("\\", "/") != plain.replace("\\", "/")


def source_ref(spec: str) -> str:
    """The part of one requirement *spec* that pip would build from source whatever ``--only-binary`` says: a
    version-control link (``git+...``), a link that is not a wheel, or a source archive (a path or ``file:`` link
    ending ``.tar.gz``, ``.zip`` ..., judged as Windows opens it: ``x.tar.gz.`` is ``x.tar.gz``). "" for a plain
    name, a wheel, or a folder (the app's own code builds, D194)."""
    s = str(spec or "").strip()
    head = s.split(";", 1)[0].strip()
    m = _NAME_AT.match(head)
    ref = m.group(1).strip() if m else head
    bare = re.split(r"[?#]", ref, maxsplit=1)[0]
    if _VCS.match(ref):
        return ref
    if _URL.match(ref) and not bare.lower().startswith("file:"):
        return "" if bare.lower().endswith(".whl") else ref
    return ref if _ARCHIVE.search(windows_path(bare)) else ""


#: pip options whose value is a file, a folder or an address of another kind (never a requirement to build).
_PIP_PLACE_VALUE = ("--requirement", "--constraint", "--index-url", "--extra-index-url", "--find-links", "--report",
                    "--log", "--log-file", "--local-log", "--cache-dir", "--target", "--root", "--prefix", "--src",
                    "--dest", "--wheel-dir", "--cert", "--client-cert", "--python", "--progress-bar", "--platform",
                    "--python-version", "--implementation", "--abi", "--upgrade-strategy", "--root-user-action",
                    "--config-settings", "--global-option", "--exists-action", "--timeout", "--retries", "--proxy",
                    "--keyring-provider", "--use-feature", "--use-deprecated", "--trusted-host", "--no-binary",
                    "--only-binary", "--hash", "--format", "--resume-retries")
_PIP_SHORT_PLACE = frozenset("rcifdwtC")


def _pip_refs(args: list[str]):
    """Each word of a pip command that pip may read as a requirement: its plain words and ``-e`` values; every other
    word too unless it is the value of an option of another kind."""
    i, plain = 0, False
    while i < len(args):
        a = args[i]
        if plain or not a.startswith("-") or a == "-":
            yield a
            i += 1
            continue
        if a == "--":
            plain, i = True, i + 1
            continue
        if a.startswith("--"):
            name = a.split("=", 1)[0].lower()
            full = name if name in _PIP_PLACE_VALUE else next(
                (o for o in _PIP_PLACE_VALUE if o.startswith(name) and len(name) > 3), name)
            if "--editable".startswith(name) and len(name) > 3:
                yield a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
                i += 1 if "=" in a else 2
                continue
            i += 2 if (full in _PIP_PLACE_VALUE and "=" not in a) else 1
            continue
        flag = a[1:2]
        if flag == "e":
            yield (a[2:] if len(a) > 2 else (args[i + 1] if i + 1 < len(args) else "")).lstrip("=")
            i += 1 if len(a) > 2 else 2
            continue
        i += 2 if (flag in _PIP_SHORT_PLACE and len(a) == 2) else 1


def _pip_sources(args: list[str]) -> str:
    """The first source download in a pip command's words (:func:`source_ref` of each :func:`_pip_refs` word)."""
    return next((got for got in (source_ref(a) for a in _pip_refs(args)) if got), "")


def _pip_values(args: list[str]) -> list[tuple[str, str, list[str]]]:
    """``(as typed, flag, values)`` for each ``--no-binary``/``--only-binary`` before ``--``."""
    out = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        flag = _pip_flag(a) if a.startswith("--") else ""
        if flag:
            value = a.split("=", 1)[1] if "=" in a else (args[i + 1] if i + 1 < len(args) else "")
            out.append((a.split("=", 1)[0], flag, [v.strip() for v in value.split(",") if v.strip()]))
            i += 1 if "=" in a else 2
            continue
        i += 1
    return out


def canon(eco: str, name: str) -> str:
    """A package name as the owner's Yes keeps it: npm's as written (lower case), pip's normalised (PEP 503)."""
    n = str(name or "").strip().lower()
    return re.sub(r"[-_.]+", "-", n) if eco == "pip" else n


def refusal(argv: list[str], cwd: Path | str | None = None, env: dict | None = None) -> str:
    """Why *argv* is never run, whoever asks: a word that turns setup programs back on, ``--no-binary :all:``,
    ``--only-binary :none:``, a fresh download run at once, a package manager loaded into another program, a name
    Windows would change. "" when nothing in it does. *cwd*, *env*: as :func:`recognise`."""
    call = recognise(argv, cwd, env)
    if call is None or call.tool == "code":
        return ""
    words = [str(a) for a in argv]
    if call.tool == "never":
        if call.how == "preload":
            return PRELOAD_LINE
        first = _base(words[0])
        named = words[call.head - 1] if (_PY.match(first) or _NODE.match(first)) else words[0]
        if _PY.match(first) and named.strip().lower().split(".", 1)[0] == "pip":
            return PIP_FORM_LINE
        return NEVER_LINE.format(name=(_base(named).split(".")[0] or "that program")[:40])
    return args_refusal(call.tool, words[call.head:])


SETUP_PY_LINE = ("BuildBot doesn't run setup.py itself: it would fetch and build what the app needs outside pip's "
                 "rules. Install the app with python -m pip install . (its own code builds; what it needs comes "
                 "only as ready-built packages).")
PM_SCRIPT_LINE = ("BuildBot doesn't run {name} from the app's node_modules: the setup programs of what it installs "
                  "would not stay off. Use npm, or npx pnpm or npx yarn (BuildBot keeps their setup programs off).")


def script_refusal(interpreter: str, script: str) -> str:
    """Why a try's ``python <script>``  is not run for its name (D194): ``setup.py`` (setuptools fetches and builds
    dependencies around pip). A package manager run as a script is found by what the file is (:func:`recognise`).
    "" else."""
    parts = _parts(script)
    if interpreter == "python" and parts and parts[-1] == "setup.py":
        return SETUP_PY_LINE
    return ""


NEVER_LINE = ("BuildBot can't keep the setup programs of packages off with {name}, so it doesn't run it. Use "
              "python -m pip or npm (or npx pnpm, npx yarn).")
PNPX_LINE = ("pnpx downloads a package and runs it at once, and BuildBot runs only what the app installed, so it was "
             "not run.")


def args_refusal(tool: str, args: list[str]) -> str:
    """:func:`refusal` for the words after the tool (:func:`parse`'s *tool*: ``npm``, ``npx``, ``pnpm``, ``pnpx``,
    ``yarn``, ``pip`` or ``never``)."""
    args = [str(a) for a in args]
    if tool == "never":
        return NEVER_LINE.format(name="that program")
    if tool == "pnpx":
        return PNPX_LINE
    if tool == "pip":
        for typed, flag, values in _pip_values(args):
            names = [pip_name(v) for v in values]
            if (flag == "--no-binary" and ":all:" in names) or (flag == "--only-binary" and ":none:" in names):
                return NO_BINARY_ALL.format(flag=f"{typed} {','.join(values)}".strip())
        words = _positions(args, _PIP_GENERAL_VALUE)
        if words and args[words[0]].lower() in PIP_INSTALLS:
            rest = args[words[0] + 1:]
            odd = next((w for w in _pip_refs(rest) if windows_changes(w)), "")
            if odd:
                return WINDOWS_NAME.format(word=odd[:80])
            got = _pip_sources(rest)
            if got:
                return SOURCE_LINE.format(what=got[:120])
        return ""
    if tool in SIBLINGS:
        cut = args.index("--") if "--" in args else len(args)
        undo = _undo(args, cut)
        if undo:
            return UNDO_LINE.format(flag=undo)
        words = _positions(args, _PM_VALUE)
        cmd = args[words[0]].lower() if words else ""
        return FRESH_LINE.format(tool=tool, word=cmd) if cmd in _FRESH else ""
    cut = _npm_cut(tool, args)
    undo = _undo(args, cut)
    if undo:
        return UNDO_LINE.format(flag=undo)
    never = _never_option(args[:cut])
    if never:
        return never
    line = npm_line(tool, args)
    if tool == "npx" or line.command == "exec":
        pkg, at = _package_of(tool, args)
        if pkg in SIBLINGS:
            words = _positions(args[at + 1:], _PM_VALUE)
            cmd = args[at + 1 + words[0]].lower() if words else ""
            if cmd in _FRESH:
                return FRESH_LINE.format(tool=pkg, word=cmd)
    if tool == "npm" and line.command == "rebuild":
        for w in line.args:
            if not _NPM_NAME.match(_bare(w)):
                return NOT_A_NAME.format(word=w[:80])
    if npm_words.kind(line) in ("install", "fetch_run"):
        odd = next((w for w in line.args if windows_changes(w)), "")
        if odd:
            return WINDOWS_NAME.format(word=odd[:80])
    return ""


def _sub(tool: str, args: list[str]) -> str:
    """npm's command (as npm reads it: aliases, abbreviations, options anywhere), "" for npx and the others."""
    return npm_words.read(args).command if tool == "npm" else ""


def wants(argv: list[str], cwd: Path | str | None = None, env: dict | None = None) -> dict[str, list[str]]:
    """The packages *argv* asks to run their own setup program: ``{"npm": names}`` for ``npm rebuild <names>``,
    ``{"pip": names}`` for pip's ``--no-binary <names>``; ``{}`` for none."""
    call = parse(argv, cwd, env)
    if call is None:
        return {}
    tool, head = call
    args = [str(a) for a in argv[head:]]
    if tool == "pip":
        names = [canon("pip", v) for _t, flag, values in _pip_values(args) if flag == "--no-binary"
                 for v in values if not pip_name(v).startswith(":")]
        return {"pip": list(dict.fromkeys(names))} if names else {}
    if tool == "npm" and _sub(tool, args) == "rebuild":
        names = [canon("npm", _bare(w)) for w in npm_words.read(args).args]
        return {"npm": list(dict.fromkeys(names))} if names else {}
    return {}


def named_packages(argv: list[str], cwd: Path | str | None = None, env: dict | None = None) -> list[tuple[str, str]]:
    """``(ecosystem, spec)`` for each package an install command names on its own line (D195: looked up before it runs):
    pip's requirements after ``install``/``download``/``wheel``; npm's typed names for every command of the
    ``install`` class (``npm_words.CLASSES``: install and its aliases, install-test, update) and the packages a
    ``fetch_run`` line runs (npx, ``npm exec``, ``npm init <x>`` as ``create-<x>``); ``pnpm add``/``yarn add`` names
    (also through npx). Paths, links and option values are not names. ``[]`` for anything else (``npm ci`` installs
    only its lock, read before the try)."""
    call = parse(argv, cwd, env)
    if call is None:
        return []
    tool, head = call
    args = [str(a) for a in argv[head:]]
    out: list[tuple[str, str]] = []
    if tool == "pip":
        words = _positions(args, _PIP_GENERAL_VALUE)
        if not words or args[words[0]].lower() not in PIP_INSTALLS:
            return []
        rest, i = args[words[0] + 1:], 0
        while i < len(rest):
            a = rest[i]
            if a == "--":
                out += [("pip", w) for w in rest[i + 1:]]
                break
            if a.startswith("-") and a != "-":
                name = a.split("=", 1)[0].lower()
                full = name if name in _PIP_PLACE_VALUE else next(
                    (o for o in _PIP_PLACE_VALUE + ("--editable",) if o.startswith(name) and len(name) > 3), name)
                long_value = a.startswith("--") and "=" not in a and (full in _PIP_PLACE_VALUE or full == "--editable")
                short_value = not a.startswith("--") and len(a) == 2 and (a[1] in _PIP_SHORT_PLACE or a[1] == "e")
                i += 2 if (long_value or short_value) else 1
                continue
            out.append(("pip", a))
            i += 1
    elif tool in ("npm", "npx"):
        line = npm_line(tool, args)
        kind = npm_words.kind(line)
        if kind == "install":
            out += [("npm", w) for w in line.args]
        elif kind == "fetch_run":
            specs = npm_words.fetched(line)
            out += [("npm", s) for s in specs]
            if line.command == "exec" and len(specs) == 1 and _bare(specs[0]) in SIBLINGS:
                rest = line.args if line.opts.get("package") else line.args[1:]
                out += [("npm", w) for w in _pm_adds(rest)]
    elif tool in SIBLINGS:
        out += [("npm", w) for w in _pm_adds(args)]
    return out[:MAX_NAMES]


def _pm_adds(args: list[str]) -> list[str]:
    words = _positions(args, _PM_VALUE)
    if not words or args[words[0]].lower() not in ("add", "install", "i", "update", "up", "upgrade"):
        return []
    return [args[i] for i in words[1:]]


def allowed(value: Any) -> dict[str, list[str]]:
    """``{"npm": [...], "pip": [...]}`` from a manifest's ``setup_programs`` or a Yes record, checked: only names
    that read as package names, at most :data:`MAX_NAMES` each. Anything else counts as none (fail closed)."""
    out: dict[str, list[str]] = {}
    if not isinstance(value, dict):
        return out
    for eco, pattern in (("npm", _NPM_NAME), ("pip", _PIP_NAME)):
        names = value.get(eco)
        if not isinstance(names, list):
            continue
        kept = [canon(eco, n) for n in names[:MAX_NAMES] if isinstance(n, str) and pattern.match(canon(eco, n))]
        if kept:
            out[eco] = list(dict.fromkeys(kept))
    return out


def with_defaults(env: dict | None) -> dict:
    """A copy of *env* with the rule's variables set last: setup programs off, wheels only."""
    out = {k: v for k, v in (env or {}).items() if str(k).lower() not in _LOOSENERS}
    out.update(GUARD_ENV)
    return out


def box_env(env: dict | None) -> dict[str, str]:
    """The rule's variables for a program in a Docker box (``try_box.Box.env_for``), from the environment
    :func:`guard` gave that program: the same values the program itself runs with (``npm_config_ignore_scripts``
    is ``false`` only for an ``npm rebuild`` of names she said Yes to), so an npm, yarn or pip that a script starts
    in the box keeps them. A name missing from *env* gets the rule's own value."""
    got = env or {}
    out = dict(GUARD_ENV)
    if str(got.get(NPM_ENV, "")).strip().lower() == "false":
        out[NPM_ENV] = "false"
    return out


def guard(argv: list[str], env: dict | None, allow: Any = None,
          cwd: Path | str | None = None) -> tuple[list[str], dict]:
    """``(argv, env)`` as the Core starts them (see the module's words), or :class:`Refused`. *allow*: the names
    the owner said Yes to (:func:`allowed`), for this try or this package's install. *cwd*: the folder it runs in,
    where the files ``node`` or ``python`` would load are looked at (:func:`recognise`); None judges by names."""
    given = dict(env or {})
    env = with_defaults(env)
    argv = [str(a) for a in argv or []]
    call = parse(argv, cwd, given)
    if call is None:
        return argv, env
    why = refusal(argv, cwd, given)
    if why:
        raise Refused(why)
    tool, head = call
    args = argv[head:]
    asked = wants(argv, cwd, given)
    ok = allowed(allow)
    for eco, names in asked.items():
        missing = [n for n in names if n not in ok.get(eco, [])]
        if missing:
            raise Refused(NOT_ALLOWED.format(names=", ".join(missing[:10]),
                                             their="its" if len(missing) == 1 else "their"))
    if tool == "pip":
        words = _positions(args, _PIP_GENERAL_VALUE)
        if words and args[words[0]].lower() in PIP_INSTALLS:
            at = words[0] + 1
            args = args[:at] + ["--only-binary=:all:"] + args[at:]
        return argv[:head] + args, env
    if tool in SIBLINGS:                               # pnpm or yarn as the program itself (or through corepack)
        return argv[:head] + _pm_rule(tool, args), env
    if asked:                                          # npm rebuild <names>, every name allowed: their scripts run
        env[NPM_ENV] = "false"
        return argv[:head] + ["--ignore-scripts=false"] + args, env
    line = npm_line(tool, args)
    fetch = tool == "npx" or npm_words.kind(line) == "fetch_run"
    specs = npm_words.fetched(line) if fetch else []
    sibling = (line.command == "exec" and len(specs) == 1 and _bare(specs[0]) in SIBLINGS
               and _bare(specs[0]) == _package_of(tool, args)[0])
    if fetch:
        args = _fetch_rule(tool, args, sibling)
    out = ["--ignore-scripts", *args]
    final = npm_line(tool, out)                        # npm's own reading of what will run: the rule holds, or no run
    if final.last("ignore-scripts") is not True:
        raise Refused(UNCHECKED_LINE)
    if fetch and not sibling and final.last("yes") is not False:
        raise Refused(YES_LINE)
    return argv[:head] + out, env


def _fetch_rule(tool: str, args: list[str], sibling: bool = False) -> list[str]:
    """npx / ``npm exec`` / ``npm init <x>``: ``--yes=false`` before the package word (only what the app installed
    runs), except for pnpm and yarn run by npx or ``npm exec`` (*sibling*: npm's own reading names that one package),
    which get their own ``--ignore-scripts`` instead."""
    pkg, at = _package_of(tool, args)
    if sibling and (pkg == "yarn" or (pkg == "pnpm" and _positions(args[at + 1:], _PM_VALUE))) and at < len(args):
        return args[:at + 1] + _pm_rule(pkg, args[at + 1:])
    stop = args.index("--") if "--" in args and args.index("--") < at else at
    return args[:stop] + ["--yes=false"] + args[stop:]


def _pm_rule(pm: str, args: list[str]) -> list[str]:
    """pnpm's or yarn's own words with its ``--ignore-scripts``: yarn always, first; pnpm right after its command
    word when that is an install command (the only ones that take it; pnpm run, exec...: the env holds)."""
    if pm == "yarn":
        return ["--ignore-scripts", *args]
    words = _positions(args, _PM_VALUE)
    if words and args[words[0]].lower() in _PNPM_INSTALLS:
        cut = words[0] + 1
        return args[:cut] + ["--ignore-scripts"] + args[cut:]
    return list(args)


# -- what the try is told, and what her card says -----------------------------------------------------------

_NO_WHEEL = re.compile(r"No matching distribution found for ([A-Za-z0-9][A-Za-z0-9._-]*)")
_NPX_CANCELED = "npx canceled due to missing packages"


def skipped_npm(folder: Path | str) -> list[str]:
    """The packages under *folder*'s ``node_modules`` that have a setup program npm did not run (npm's own lock
    records ``hasInstallScript``), sorted; the app itself is not one (its scripts run by name)."""
    names: set[str] = set()
    for lock in (Path(folder) / "node_modules" / ".package-lock.json", Path(folder) / "package-lock.json"):
        try:
            if not lock.is_file() or lock.stat().st_size > 50_000_000:
                continue
            data = json.loads(lock.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key, row in (data.get("packages") or {}).items() if isinstance(data, dict) else ():
            if key and isinstance(row, dict) and row.get("hasInstallScript") is True and "node_modules/" in key:
                names.add(key.rsplit("node_modules/", 1)[-1])
        if names:
            break
    return sorted(n for n in names if _NPM_NAME.match(n))


def told(argv: list[str], got: dict, cwd: Path | str) -> str:
    """One line for Toolsmith after a command ran: which packages' setup programs did not run, which package has no
    wheel, or why npx did not fetch. "" when there is nothing to say."""
    call = parse(argv, cwd)
    if call is None or not isinstance(got, dict):
        return ""
    tool, head = call
    args = [str(a) for a in argv[head:]]
    output = str(got.get("output") or "")
    if tool == "pip":
        missing = sorted(set(_NO_WHEEL.findall(output)))[:10]
        if not missing or "exit" not in got or got.get("exit") == 0:
            return ""
        return (f"BuildBot installs only ready-built packages (wheels). If {', '.join(missing)} has none for this "
                "computer, it can be built from its source code here: run the same command with --no-binary "
                f"{','.join(missing)} (every one it needs, at once: the owner is asked once for this app; a source build "
                "runs that package's setup program).")
    if _NPX_CANCELED in output:
        return ("npx runs only programs the app already installed, never a fresh download. Install it with npm "
                "install <name> first (its setup program stays off), then run it with npx.")
    sub = _sub(tool, args)
    if tool == "npm" and sub in ("install", "i", "in", "ins", "inst", "insta", "instal", "isnt", "isnta", "isntal",
                                 "isntall", "add", "ci", "clean-install", "ic", "install-clean", "isntall-clean",
                                 "update", "up", "upgrade", "udpate", "rebuild", "rb", "dedupe", "ddp",
                                 "install-test", "it", "install-ci-test", "cit"):
        names = skipped_npm(cwd)
        if not names or wants(argv):
            return ""
        shown = ", ".join(names[:20]) + (f" and {len(names) - 20} more" if len(names) > 20 else "")
        return (f"These packages have a setup program that BuildBot did not run (it runs none unless the owner says "
                f"Yes): {shown}. If the app fails because one of them did not run, run npm rebuild with the names of all "
                "the ones it needs, in one command: the owner is asked once for this app.")
    return ""


def card(app: str, asked: dict[str, list[str]]) -> dict:
    """The words of the try's one card for setup programs (the consent card shows ``lines`` as they are)."""
    names = [*asked.get("npm", []), *asked.get("pip", [])]
    shown = ", ".join(names)
    lines = [f"For: {app}, while Toolsmith tries it.",
             f"These packages want to run their own setup program on this computer: {shown}. A setup program can do "
             "anything you can do."]
    if asked.get("pip"):
        lines.append(f"For {', '.join(asked['pip'])}, that means building it from its source code here, because "
                     "no ready-built copy fits this computer.")
    lines += ["Yes: only these packages run their setup program, only in this try. If the app is added, its install "
              "runs the same ones, and its card says you allowed them.",
              "No: they do not run, and Toolsmith moves on to the next app.",
              "Nothing runs before you answer. This card closes after 10 minutes with no answer, like a No."]
    named = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    their = "their" if len(names) != 1 else "its"
    return {"title": f"{app}: let {named} run {their} own setup program on this computer?"[:160],
            "name": app, "try_setup_programs": True, "setup_programs": {k: list(v) for k, v in asked.items() if v},
            "lines": lines}


def install_line(programs: Any, allowed_in_try: bool) -> str:
    """The line on a package's install card for the setup programs its install runs ("" for none)."""
    ok = allowed(programs)
    names = [*ok.get("npm", []), *ok.get("pip", [])]
    if not names:
        return ""
    if allowed_in_try:
        return f"You allowed these setup programs in its try: {', '.join(names)}. Its install runs the same ones."
    return (f"Setup programs: these packages run their own setup program on this computer when it installs: "
            f"{', '.join(names)}. A setup program can do anything you can do.")


def yes_record(consent: Any, plan: Any, plan_target: str) -> dict[str, list[str]]:
    """The setup programs she allowed in this app's try, read from the consent store itself: ``plan["setup_programs"]``
    (the Core's record, ``{consent_id, npm, pip}``) names a live Yes on that try's own card, raised for this build
    (its target ``<plan_target>.scripts-<try>``), for exactly these names. ``{}`` for anything else."""
    rec = plan.get("setup_programs") if isinstance(plan, dict) else None
    if not isinstance(rec, dict) or not plan_target:
        return {}
    try:
        got = consent.granted(str(rec.get("consent_id") or ""))
    except Exception:  # noqa: BLE001 - a store that can't answer covers nothing
        return {}
    shown = got.get("card") if isinstance(got, dict) else None
    scope = got.get("scope") if isinstance(got, dict) and isinstance(got.get("scope"), dict) else {}
    if not isinstance(shown, dict) or shown.get("try_setup_programs") is not True or scope.get("kind") != "package" \
            or not str(scope.get("target") or "").startswith(plan_target + ".scripts-"):
        return {}
    yes = allowed(shown.get("setup_programs"))
    return yes if yes and yes == allowed(rec) else {}


def not_allowed(programs: Any, yes: Any) -> list[str]:
    """The names in *programs* (a manifest's ``setup_programs``) that *yes* (:func:`yes_record`) does not cover."""
    want, have = allowed(programs), allowed(yes)
    return [n for eco in ("npm", "pip") for n in want.get(eco, []) if n not in have.get(eco, [])]


def of_manifest(manifest: Any) -> dict[str, list[str]]:
    """The setup programs a manifest's run block for this computer allows (``setup_programs``), checked."""
    from .steward import run_block
    block = run_block(manifest) if isinstance(manifest, dict) else None
    return allowed((block or {}).get("setup_programs")) if isinstance(block, dict) else {}


def with_programs(manifest: dict, programs: Any) -> dict:
    """*manifest* with ``setup_programs`` in each command run block set to *programs* (the Core's own record of her
    Yes), and taken out where there are none: a ``setup_programs`` Toolsmith wrote never counts."""
    out = json.loads(json.dumps(manifest))
    ok = allowed(programs)
    for block in (out.get("run") or {}).values() if isinstance(out.get("run"), dict) else ():
        if not isinstance(block, dict) or block.get("type") != "command":
            continue
        block.pop("setup_programs", None)
        if ok:
            block["setup_programs"] = {k: list(v) for k, v in ok.items()}
    return out


__all__ = ["GUARD_ENV", "MAX_NAMES", "NPM_ENV", "NPM_NEVER", "NPM_OPTIONS", "PIP_ENV", "PIP_INSTALLS", "Refused",
           "SIBLINGS", "YARN_BERRY_ENV", "YARN_ENV", "allowed", "box_env", "canon", "card", "guard", "install_line",
           "npm_option", "of_manifest", "parse", "pip_name", "refusal", "skipped_npm", "source_ref", "told", "wants",
           "with_defaults", "with_programs"]
