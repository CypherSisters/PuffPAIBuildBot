"""Steward: runs packages (01 "Steward, in detail"; 02 "How the Core runs a package").

- **No shell.** ``setup`` commands and the ``start`` command run as a program
  with arguments, in the package's folder. A ``setup`` entry is one command
  line, split into arguments (quotes group); placeholders are filled per argument.
  On Windows ``npm`` and ``npx`` (bare, or their ``.cmd`` next to ``node.exe``)
  run as ``node.exe <npm-cli.js>``, and any other ``.cmd`` or ``.bat`` program is
  refused with a plain reason: Windows starts those through ``cmd.exe``
  (``steward.noshell``, D60). Health commands go the same way.
- **Setup programs off (D194):** every program starts through ``jobs.Job.spawn``, so npm runs no package's install
  scripts and pip installs only wheels (``steward.install_scripts``). A setup step runs the setup programs of the
  packages the run block's ``setup_programs`` names (its install card says so), and no others.
- **Placeholders:** ``{port}``, ``{python}``, ``{node}`` (a real ``node.exe``), ``{data}``, ``{pkg}``.
  ``{python}`` is the package's own ``.venv`` Python when its run block says
  ``"python": true`` (Steward makes the venv from the Core's base interpreter
  before ``setup``); otherwise it is the Core's own interpreter.
- **Environment:** the computer's own (``PATH``, ``SystemRoot``) without any
  ``PUFFPAI_*`` or proxy variable it had, plus ``PUFFPAI_PORT``,
  ``PUFFPAI_DATA``, ``PUFFPAI_API``, ``PUFFPAI_TOKEN`` (a new one each start;
  the old one stops working), the package's keys (lent by Archivist,
  ``seams.lease_for_start``, lane L3; none while that is not built), and
  ``HTTP_PROXY`` / ``HTTPS_PROXY`` = the Bridge proxy. With the Core's Zone 3
  wired (``proxy_env``, lane L4's ``Zone3.package_env``) each start (and each
  setup, phase ``install``) gets a fresh proxy credential for that package;
  without it (a bare ``create_app``, nothing wired), 127.0.0.1:9, where nothing
  listens: no Bridge proxy means no way out, and nothing goes to whatever else
  may listen on 8421.
  Walled processes (``reads: raw`` providers and ``zone3.toolsmith-model``
  adapters, X13, X29) get no token, no keys and no proxy variables when they run;
  their setup alone gets the proxy, for the install hosts her card named (D190).
  A walled command process gets ``PUFFPAI_CALLER_KEY`` instead, new each start: the
  key the Core sends when it calls it (``caller``); it opens nothing on the Core API.
- **Every process in its own job object**, made kill-on-close, with no console
  window; Stop ends the whole job (D18). One log per package,
  ``<state>\\logs\\<id>.log``.
- **Ports** from 18420-18999 (``steward.ports``).
- ``docker_compose`` runs only behind the Docker wall (D30): the override comes
  from ``zone3.docker_wall.override(manifest)``; without it the package does
  not start. ``static`` packages are served by the Core (``/pkg/<id>/...``).
- **A Docker app is built while it installs, never at start (D183).** ``setup`` builds its
  images from the checked tree (after the tree-hash check, X24) and downloads the rest, in the
  ``install`` phase, so the ``docker`` program's sign-in token requests use the install grants
  her Yes made. Docker Desktop downloads the parts themselves outside the Bridge (the card says
  so). ``start`` checks every part is here, then starts with no build and no download
  (``up --no-build --pull never``); a missing part is said plainly, with Repair.
- On Core start, ``start_saved`` starts again every package that was running
  (``settings\\steward.json`` ``start_again``, default on); on Core stop,
  ``stop_all`` stops them all (D18).
- **Setup runs only what was checked (X24).** For a copied or cloned package
  (not a linked folder): no ``.venv``, ``node_modules``, ``__pycache__`` or
  ``.git`` may be in its folder when setup starts (the Package Manager deleted
  them from staging before the Drawbridge check; they are made by setup); the
  folder's tree hash must still be the one Drawbridge checked; Steward always
  makes the ``.venv`` itself; and a setup step whose program is inside the
  package folder must be Steward's own ``{python}`` or a file of the checked
  tree. Anything else refuses setup.
- **For the Bridge's bypass watch (lane L4):** ``running() -> [id]``,
  ``pids(id) -> [int]`` (every process in the package's job object, the real
  interpreter behind a venv launcher included) and ``stop(id, reason)``
  (``reason`` is plain words for its log, never a status). On Windows a
  program that could not be put in a job object is stopped and not started.
- **It runs the manifest she said Yes to** (lane I2a part D). The Package Manager records the sha256 of
  the package's manifest file in its Registry row (``manifest_sha``) at her install Yes (an update
  records the new one only through its own Yes). ``manifest`` refuses a file that no longer has it
  (:class:`ManifestChanged`); ``start`` then marks the row ``broken`` with a plain reason and starts
  nothing. Built-in packages are checked the same way.
- **Safety holds (D198, ``packages.safety``).** After setup, what it brought in is scanned with Drawbridge's
  code-risk rules; a finding holds it (:class:`SafetyHeld`). Before every start a safety mark (that hold, or a
  package on the known bad list found by the daily check) refuses it, marked broken with the reason, and its health
  command never runs. Never deleted. A known bad hold ends only by Remove or an update that passes a fresh check.
- **git stays inside the package** (``steward.gitfence``): every program gets
  ``GIT_CEILING_DIRECTORIES`` at the package folder's parent, and none of the Core's ``GIT_DIR``-style
  settings.
- **An app tried in a Docker box runs in one** (D199, ``zone3.box_app``): its setup (the pinned replay), its start
  and its health command run in a box with the try's limits, never as her; without Docker it does not start.
- **Stop ends its key leases** (D41): ``seams.end_holder`` asks Archivist
  (lane L3) to end every lease held by ``pkg:<id>``; with no Archivist the
  log says so.

Steward never reads package data or the vault, and it never sets health
(Caretaker does).
"""

from __future__ import annotations

import json
import re
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import seams
from ..packages import fsutil, pins, safety
from ..packages import manifest as manifest_mod
from ..packages.installs import Installs
from ..registry import Registry
from ..slots import RAW_READER_SLOTS
from ..zone3 import box_app
from . import gitfence, install_scripts, jobs, noshell, ports

if TYPE_CHECKING:
    from ..api.auth import TokenStore

PROXY = "http://127.0.0.1:9"                 # unwired: nowhere (wiring.NO_PROXY_URL); the real proxy comes from proxy_env
#: D183: what the owner reads when a Docker app's parts are not all here at start (the raw names go in its log).
PARTS_MISSING = "This app's files are not all here. Open the Bridge and press Repair."
PARTS_NOT_MADE = ("Its parts could not be downloaded and put together while it was being set up. "
                  "Press Logs for the details.")
PARTS_REFUSED = ("To set this app up, Docker needed {host}, which was not on the card you said Yes to, so the Bridge "
                 "did not allow it. Press Logs for the details.")
DOCKER_DID_NOT_START = "It did not start: Docker could not start it. Press Logs for the details."
_TOKEN_REFUSED = re.compile(r'Get "https://([A-Za-z0-9.-]+)[/:?"][^\n]*?": Forbidden')
SETUP_TIMEOUT_S = 15 * 60
VENV_TIMEOUT_S = 5 * 60
_STRIP_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "FTP_PROXY")
_NOT_COMMUNITY = ("core", "store:verified", "local:", "made")


class StewardError(RuntimeError):
    """A start, stop or setup that could not be done. The message is plain words."""


#: Said when a package's manifest file is not the one she said Yes to (lane I2a part D).
MANIFEST_CHANGED = manifest_mod.MANIFEST_CHANGED
MANIFEST_UNRECORDED = manifest_mod.MANIFEST_UNRECORDED


class ManifestChanged(StewardError):
    """The package's manifest file no longer has the sha256 recorded at her install Yes."""


class FilesChanged(ManifestChanged):
    """D196: a code file of the package changed, was added or removed since its setup (``pins.start_check``). Marked
    broken with the file's name, like a changed manifest, and not started."""


class SafetyHeld(ManifestChanged):
    """D198: a safety check holds it (``packages.safety``): a package on the known bad list, or code shaped like known
    malware that its setup brought in. Marked broken with the reason, never started; never deleted."""


class SetupStepFailed(StewardError):
    """D246: one of its own setup steps ran and ended with an error or ran out of time (``puffpai check`` tells
    this apart from a stop by a safety check)."""


class PinRefused(StewardError):
    """D196: an adopted or made app's install could not run from what its try really installed (a file whose hash
    differs, no record, another kind of computer). The Package Manager removes what was placed: nothing stays."""


@dataclass
class Running:
    id: str
    kind: str                         # command | docker_compose | static
    port: int | None
    token: str | None
    started_at: float
    job: jobs.Job | None = None
    compose: list[str] = field(default_factory=list)
    caller: str | None = None         # a walled process: the key the Core sends it (``Steward.caller``)
    box: Any = None                   # D199: its Docker box (``zone3.box_app``), when it runs in one


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_block(manifest: dict) -> dict | None:
    """The run block for this computer: ``windows`` (or ``mac`` / ``linux``), else ``default``."""
    run = manifest.get("run") or {}
    here = "windows" if os.name == "nt" else ("mac" if sys.platform == "darwin" else "linux")
    return run.get(here) or run.get("default")


def base_python() -> str:
    """The Core's base interpreter (not its venv's launcher), for making package venvs."""
    return getattr(sys, "_base_executable", None) or sys.executable


def venv_python(folder: Path) -> Path:
    return folder / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def fill(text: str, values: dict[str, str]) -> str:
    for name, value in values.items():
        text = text.replace("{" + name + "}", value)
    return text


def split_command(line: str) -> list[str]:
    """One setup command line as arguments: spaces split, quotes group, backslashes stay."""
    out = []
    for part in shlex.split(line, posix=False):
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "\"'":
            part = part[1:-1]
        out.append(part)
    return out


#: Names a run block's ``env`` may never set (D51): the Core's own, the Bridge's, and system settings that
#: change which programs run or how.
_BLOCK_ENV_NEVER = re.compile(r"(?i)^(?:PUFFPAI_.*|PIP_.*|.*_?PROXY|NODE_USE_ENV_PROXY|NPM_CONFIG_.*PROXY|PATH|PATHEXT|COMSPEC|"
                              r"SYSTEMROOT|WINDIR|PYTHONPATH|PYTHONHOME|PYTHONSTARTUP|PYTHONPYCACHEPREFIX|NODE_OPTIONS|NODE_PATH|"
                              r"LD_PRELOAD|LD_LIBRARY_PATH|DYLD_.*)$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def block_env(block: dict, values: dict[str, str]) -> dict[str, str]:
    """A command run block's own ``env`` (D51), placeholders filled; names it may not set are left out."""
    out = {}
    for name, value in (block.get("env") or {}).items() if isinstance(block.get("env"), dict) else []:
        if isinstance(name, str) and _ENV_NAME.match(name) and not _BLOCK_ENV_NEVER.match(name) \
                and isinstance(value, (str, int, float)):
            out[name] = fill(str(value), values)
    return out


def block_cwd(folder: Path, block: dict) -> Path:
    """The folder start and argument-list setup steps run in (D51 ``cwd``): inside the package, or an error."""
    rel = str(block.get("cwd") or "").replace("\\", "/").strip("/")
    if not rel:
        return folder
    where = (folder / rel).resolve()
    root = folder.resolve()
    if where != root and root not in where.parents or not where.is_dir() or fsutil.is_link(folder / rel):
        raise StewardError(f"Its run block names a folder ({rel}) that is not inside it.")
    return where


def setup_argv(item: Any) -> list[str] | None:
    """One setup item as arguments (a command line or an argument list, D51); None for a Core file step."""
    if isinstance(item, str):
        return split_command(item)
    if isinstance(item, list):
        return [str(x) for x in item]
    return None


def no_proxy(core_api: str, port: int | None) -> str:
    """D223: ``NO_PROXY`` for a package: the Core's API port and its own port on this computer, each as
    ``127.0.0.1:<port>`` and ``localhost:<port>``, and nothing else. Honest: this is advice to HTTP clients, and they
    read it differently. Python's ``urllib`` reads the port; Python's ``requests`` ignores an entry with a port for an
    address, so its calls to ``127.0.0.1`` go to the Bridge, which refuses the Core's port (the built-in packages call
    the Core with proxies off, ``ProxyHandler({})``). Other clients: not verified. A program that ignores it is the
    bypass watch's to catch."""
    from urllib.parse import urlsplit
    ports: list[int] = []
    try:
        core = urlsplit(str(core_api or "")).port
    except ValueError:
        core = None
    for p in (core, port):
        if isinstance(p, int) and 0 < p < 65536 and p not in ports:
            ports.append(p)
    return ",".join(f"{h}:{p}" for p in ports for h in ("127.0.0.1", "localhost"))


def walled(manifest: dict) -> bool:
    """A raw reader or a Toolsmith model adapter: no token, no keys, no proxy (X13, X29)."""
    if manifest.get("kind") != "provider":
        return False
    slots = {p.get("slot") for p in manifest.get("provides", [])}
    return manifest.get("reads") == "raw" or bool(slots & RAW_READER_SLOTS) or "zone3.toolsmith-model" in slots


def community(origin: str) -> bool:
    return not any(origin == o or (o.endswith(":") and origin.startswith(o)) for o in _NOT_COMMUNITY)


class Steward:
    def __init__(self, state: Path | str, registry: Registry, tokens: "TokenStore", installs: Installs,
                 core_api: str = "http://127.0.0.1:8420", bus=None) -> None:
        self.state = Path(state)
        self.bus = bus
        self.registry = registry
        self.tokens = tokens
        self.installs = installs
        self.core_api = core_api
        self.logs = self.state / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self._running: dict[str, Running] = {}
        self._lock = threading.RLock()
        self.on_start: list = []                 # fn(id) after each good start (Caretaker listens)
        self.on_broken: list = []                # fn(id, reason): a start refused for a changed manifest
        self.proxy_env = None                    # fn(id, phase) -> proxy variables (lane L4's Zone3.package_env)
        self.proxy_revoke = None                 # fn(id): its Bridge proxy credential stops working (D183, at stop)
        self.docker_wall_kw = None               # fn(id) -> extra arguments for the Docker wall (the proxy's port)
        self.waiting_pin: set[str] = set()       # started with keys held back by a locked vault (D174)
        self.fresh_check = None                  # fn(id, folder) -> (ok, why): D198 (b), the daily check's own

    # -- what is where ------------------------------------------------------
    def folder(self, id: str) -> Path:
        folder = self.installs.folder(id)
        if folder is None or not folder.is_dir():
            raise StewardError(f"The files of {id!r} are not where they were installed.")
        return folder

    def manifest(self, id: str) -> dict:
        """The manifest Steward runs: for an adopted app (its Registry origin) only the one the Core wrote
        (``.buildbot/puffpai.json``), never a ``puffpai.json`` the downloaded project shipped.

        Only while the file still has the sha256 recorded in the Registry row at her install Yes
        (``manifest_sha``); else :class:`ManifestChanged`. A row with no sha recorded counts as changed."""
        row = self.registry.get(id) if self.registry is not None else None
        if row is None:
            raise StewardError(f"Nothing installed with id {id!r}.")
        try:
            return manifest_mod.installed(row, self.folder(id))      # the Core's one reader (lane I2a)
        except manifest_mod.NotAsApproved as exc:
            raise ManifestChanged(exc.problems[0] if exc.problems else MANIFEST_CHANGED) from None

    def read_manifest(self, id: str) -> dict | None:
        """The same manifest for every part of the Core that only looks (the brain's tool table and its MCP
        client, read_app, pages, ``ui.open``, Caretaker, Drawbridge's scope): the manifest, or None. A file
        that is not the one she said Yes to makes the row broken (with its reason, and stopped if it ran),
        so nothing it names is started or offered."""
        return manifest_mod.read_installed(self.registry, self.installs, id, broken=self._changed_since_yes)

    def _changed_since_yes(self, id: str, reason: str) -> None:
        row = self.registry.get(id)
        if row is None or row.get("status") == "broken":
            return
        with self._lock:
            if id in self._running:
                self.stop(id, "its settings file changed since the owner's Yes", status=None)
        self._manifest_broken(id, reason)

    def _manifest_broken(self, id: str, reason: str) -> None:
        """Mark *id* broken with *reason* (Caretaker's ``mark_broken`` when it listens), nothing else."""
        self.say(id, f"not started: {reason}")
        if self.on_broken:
            for fn in list(self.on_broken):
                fn(id, reason)
        elif self.registry.get(id) is not None:
            self.registry.update(id, status="broken")

    def data_dir(self, id: str) -> Path:
        path = self.state / "data" / id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def log_path(self, id: str) -> Path:
        return self.logs / f"{id}.log"

    def say(self, id: str, line: str) -> None:
        with open(self.log_path(id), "a", encoding="utf-8") as f:
            f.write(f"[{_now()}] puffpai: {line}\n")

    #: D217: a stand-in for Docker in tests (``compose_volumes.run`` when None).
    docker_runner: Any = None

    def docker_name_taken(self, id: str, app: str, done: str) -> str:
        """D217: an installed app never joins a Docker project it does not own. Read-only, and run before ANY compose
        call with ``puffpai-<id>``: ``""`` when only this app (or nothing) uses that name; else the plain reason (and
        what uses it goes to the app's log). No Docker program here: ``""`` (compose can't run either). Docker silent:
        refused, since nothing shows the name is free."""
        from ..zone3 import compose_volumes
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker")
        if not docker:
            return ""
        from .. import install_id
        got = compose_volumes.foreign_items(self.docker_runner or compose_volumes.run, docker, id, self.state.name,
                                            install_id.get(self.state), compose_volumes.Adoptions(self.state).of(id))
        if got is None:
            return compose_volumes.SILENT.format(id=id, app=app, done=done)
        if got:
            self.say(id, "the Docker name puffpai-{} is used by something that is not provably this app: {}".format(
                id, ", ".join(f"{i['kind']} {i['name']}" for i in got))[:600])
            # D217 (item 5): an INSTALLED app whose items carry no BuildBot label at all (installed before D191) can't
            # be told from someone else's project: said as it is, with the way to give them to it
            if self.registry.get(id) is not None and not any(i["buildbot"] for i in got):
                return compose_volumes.CANT_TELL.format(id=id, app=app)
            return compose_volumes.TAKEN.format(id=id, app=app, done=done)
        return ""

    def stop_own_containers(self, id: str) -> bool:
        """D217 (item 5): when ``puffpai-<id>`` is not this app's alone, its compose ``down`` never runs; the RUNNING
        containers that are provably this app's (BuildBot's labels for it) still stop, each by its ID. True when none
        of them is left running."""
        from ..zone3 import compose_volumes
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker")
        if not docker:
            return False
        from .. import install_id
        run = self.docker_runner or compose_volumes.run
        ids = compose_volumes.own_containers(run, docker, id, self.state.name, install_id.get(self.state))
        for cid in ids:
            try:
                run([docker, "stop", "-t", "10", cid], timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass
        if ids:
            self.say(id, f"stopped its own containers only: {', '.join(ids)}")
        return not compose_volumes.own_containers(run, docker, id, self.state.name, install_id.get(self.state))

    def values(self, id: str, folder: Path, block: dict, port: int | None) -> dict[str, str]:
        python = venv_python(folder) if block.get("python") else Path(sys.executable)
        return {"port": str(port or ""), "python": str(python), "node": noshell.node_exe() or "node",
                "data": str(self.data_dir(id)), "pkg": str(folder)}

    def given(self, id: str, manifest: dict, port: int | None, token: str | None, keys: dict[str, str],
              phase: str = "run") -> dict:
        """The values BuildBot itself gives an app (D217, round six: the only ones its docker processes get, besides
        the system variables docker needs): its data folder, the Core's address, its port, its token and the keys she
        paired with it (not walled), and the Bridge proxy (issued here, once per call)."""
        env = {"PUFFPAI_DATA": str(self.data_dir(id)), "PUFFPAI_API": self.core_api,
               "PIP_REQUIRE_VIRTUALENV": "1",        # pip never installs into the owner's own Python
               # D196: Python's byte-code cache lives outside the package, so a .pyc in its own __pycache__
               # (left out of the start check) is never read in place of the checked .py.
               "PYTHONPYCACHEPREFIX": str(pins.pycache_dir(self.state, id))}
        if port:
            env["PUFFPAI_PORT"] = str(port)
        if not walled(manifest):
            if token:
                env["PUFFPAI_TOKEN"] = token
            env.update(keys)
        # A walled process gets the Bridge proxy only for its install (its setup: the hosts her card named, 02
        # "Environment"); when it runs, none (X13). Without it, its pip would go straight out, around the Bridge.
        if not walled(manifest) or phase == "install":
            if self.proxy_env is not None:
                env.update(self.proxy_env(id, phase))
            else:
                env.update({"HTTP_PROXY": PROXY, "HTTPS_PROXY": PROXY, "http_proxy": PROXY, "https_proxy": PROXY})
            # D223: past the proxy only to the Core's API and its own port, never all of this computer: a program
            # here she said Yes to goes through the Bridge (and its log) like any other place.
            skip = no_proxy(self.core_api, port)
            env.update(NO_PROXY=skip, no_proxy=skip)
        return env

    def with_base(self, id: str, given: dict) -> dict:
        """A program's environment as before: the Core's own (less ``PUFFPAI_*`` and :data:`_STRIP_ENV`), then
        *given*, then git fenced to the package's folder."""
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith("PUFFPAI_") and k.upper() not in _STRIP_ENV}
        env.update(given)
        # Last, so nothing above can change it: git never looks above the package's folder (gitfence).
        return gitfence.fence(env, self.installs.folder(id) or self.state / "packages" / id)

    def env(self, id: str, manifest: dict, port: int | None, token: str | None, keys: dict[str, str],
            phase: str = "run") -> dict:
        return self.with_base(id, self.given(id, manifest, port, token, keys, phase))

    def docker_env(self, id: str, manifest: dict, port: int | None, phase: str = "run", *,
                   given: dict | None = None) -> dict:
        """D217 (round six): the environment of every ``docker`` process for an installed compose app (its build,
        downloads, wall check, start, stop): ``compose_volumes.docker_env``, so only the system variables docker needs,
        plus what :meth:`given` gives the app (*given*, when the start already made it: the proxy is issued once).
        Never another of her variables: a found app's file could put ``${X}`` of any of them into its containers or
        build args, and from there out through the Bridge to a host on its card."""
        from ..zone3.compose_volumes import docker_env
        return docker_env(given if given is not None else self.given(id, manifest, port, None, {}, phase))

    # -- install-time -------------------------------------------------------
    def _linked(self, id: str) -> bool:
        return bool((self.installs.get(id) or {}).get("link"))

    def setup(self, id: str, expect_tree: str | None = None) -> None:
        """Make the venv (``"python": true``) and run each ``setup`` command, in the package's final folder.

        *expect_tree* is the tree hash Drawbridge checked: setup refuses when the folder no longer
        has it (X24). Pass None only for a package that was never checked (none today).

        D196: an adopted or made app's install steps run from its pins only (``packages.pins.Replay``), and once
        setup is done its code files are recorded for the start check (not a linked folder: hers to edit)."""
        self._setup(id, expect_tree)
        if not self._linked(id):
            try:
                pins.record(self.state, id, self.folder(id))
            except OSError as exc:
                raise StewardError(f"Its code files could not be recorded for the check at each start "
                                   f"({type(exc).__name__}), so it was not started.") from None
            if self.registry.get(id) is not None:
                self.registry.update(id, start_record=True)   # D196: from now on a missing record refuses its start
        row = self.registry.get(id) or {}
        try:
            cwd = pins.cwd_of(run_block(self.manifest(id)) or {})
        except StewardError:
            cwd = ""
        # D198: a held app's hold is decided here, from a set of reasons; a known bad one only goes by way (b).
        try:
            held = safety.after_setup(self.state, id, self.folder(id), lambda line: self.say(id, line),
                                      origin=row.get("origin"), cwd=cwd, name=str(row.get("name") or id),
                                      recheck=self.fresh_check, doing=lambda line: self._doing(id, line))
        finally:
            self._doing(id, None)
        if held:
            raise SafetyHeld(held)

    def _doing(self, id: str, line: str | None) -> None:
        """What a setup is doing now, on the app's status line (its row's ``doing``; health stays Caretaker's probe);
        None when it is done."""
        row = self.registry.get(id)
        if row is not None and (line or row.get("doing")):
            self.registry.update(id, doing=line)

    def _setup(self, id: str, expect_tree: str | None) -> None:
        folder = self.folder(id)
        linked = self._linked(id)
        if not linked:
            found = fsutil.regenerated(folder)
            if found:
                raise StewardError("Files appeared in its folder after its check (" + ", ".join(found[:5])
                                   + "), so setup did not run. Add it again.")
        if expect_tree is not None and fsutil.tree_hash(folder) != expect_tree:
            raise StewardError("Its files changed after its check, so setup did not run. Add it again.")
        manifest = self.manifest(id)
        block = run_block(manifest)
        if block and block.get("type") == "docker_compose":
            self._docker_parts(id, folder, manifest, block)
            return
        if not block or block.get("type") != "command":
            return
        log = self.log_path(id)
        env = self.env(id, manifest, None, None, {}, phase="install")
        if block.get("python") and (not linked or not venv_python(folder).is_file()):
            self.say(id, "making its own Python (.venv)")
            argv = [base_python(), "-m", "venv"] + ([] if linked else ["--clear"]) + [str(folder / ".venv")]
            code = jobs.run(argv, folder, env, log, VENV_TIMEOUT_S)
            if code != 0:
                raise StewardError(f"Its own Python (.venv) could not be made (exit {code}). See its log.")
        if box_app.wanted(self, id, folder):            # D199: tried in a Docker box, so set up in one
            box_app.setup(self, id, folder, manifest, block, env, log)
            return
        values = self.values(id, folder, block, None)
        env.update(block_env(block, values))
        cwd = block_cwd(folder, block)
        try:
            replay = pins.Replay.of(folder, (self.registry.get(id) or {}).get("origin"), self.logs)
        except pins.PinsError as exc:
            raise PinRefused(str(exc)) from None
        try:
            for i, line in enumerate(block.get("setup", []), 1):
                parts = setup_argv(line)
                if parts is None:                          # a Core file step (D51): {"copy": [a, b]} or {"venv": true}
                    self._file_step(id, folder, block, line, i, env, log)
                    continue
                try:
                    steps = replay.steps(parts, pins.cwd_of(block))   # D196: from the lock, for an adopted app
                except pins.PinsError as exc:
                    raise PinRefused(str(exc)) from None
                for parts in steps:
                    self._setup_step(id, i, line, parts, values, folder, block, linked, cwd, env, log, replay)
        finally:
            replay.close()

    def _setup_step(self, id: str, i: int, line: Any, parts: list[str], values: dict, folder: Path, block: dict,
                    linked: bool, cwd: Path, env: dict, log: Path, replay: "pins.Replay") -> None:
        try:
            argv = noshell.resolve([fill(part, values) for part in parts])
        except noshell.NoShell as exc:
            raise StewardError(f"Setup step {i} ({line}) was not run: {exc.reason}") from None
        if not linked:
            problem = _setup_program_problem(argv, folder, values, block)
            if problem:
                raise StewardError(f"Setup step {i} ({line}) {problem}, so setup did not run.")
        self.say(id, f"setup step {i}: {' '.join(argv)}")
        since = log.stat().st_size if log.is_file() else 0
        # D194: packages' setup programs stay off, except the ones its card named (setup_programs).
        allow = install_scripts.allowed(block.get("setup_programs"))
        try:
            code = jobs.run(argv, cwd, env, log, SETUP_TIMEOUT_S, **({"allow": allow} if allow else {}))
        except noshell.NoShell as exc:
            raise StewardError(f"Setup step {i} ({line}) was not run: {exc.reason}") from None
        if code != 0:
            if replay.mismatch(log, since):
                raise PinRefused(pins.PIN_MISMATCH)
            why = "it ran out of time" if code == -1 else f"exit {code}"
            raise SetupStepFailed(f"Setup step {i} ({line}) failed ({why}). See its log.")

    def _docker_parts(self, id: str, folder: Path, manifest: dict, block: dict) -> None:
        """D183: build and download a Docker app's parts while it installs, from the tree just checked (X24), in the
        ``install`` phase. A wall file left from an earlier start goes first, so no Bridge credential is in what is
        built. The Bridge's own gate is downloaded here too. Raw Docker words go to its log only."""
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker")
        if not docker:
            raise StewardError("Docker is not installed on this computer.")
        taken = self.docker_name_taken(id, str(manifest.get("name") or id), "set up")      # D217: before any compose call
        if taken:
            raise StewardError(taken)
        stale = folder / ".buildbot" / "compose.puffpai.yml"
        if stale.is_file() and not fsutil.is_link(stale):
            stale.unlink()
        env = self.docker_env(id, manifest, ports.free_port(self.state), phase="install")   # D217 (round six)
        log = self.log_path(id)
        self._build_stays_inside(id, folder, manifest, block, env)       # D217: before anything is built
        base = [docker, "compose", "-p", f"puffpai-{id}", "-f", block["file"]]
        self.say(id, "setting up: Docker builds and downloads its parts")
        from ..zone3.docker_wall import GATE_IMAGE as gate      # the Bridge's own gate, pinned by digest
        labelled = self._build_labels(id, folder, block, env, stale)
        # D217 (round nine): the install fetches every image it builds from (FROM, --from, mount from=, a
        # docker-image:// context) from its registry, so nothing already on this computer is built into the app
        steps = [base + (["-f", stale.relative_to(folder).as_posix()] if labelled else []) + ["build", "--pull"],
                 base + ["pull", "--ignore-buildable"]]
        if not self._have_images(docker, [gate], folder, env):
            steps.append([docker, "pull", gate])
        try:
            for argv in steps:
                code = jobs.run(argv, folder, env, log, SETUP_TIMEOUT_S)
                if code != 0:
                    self.say(id, f"{' '.join(argv[1:])[:120]} failed (exit {code})")
                    host = self._refused_host(id)
                    raise StewardError(PARTS_REFUSED.format(host=host) if host else PARTS_NOT_MADE)
        finally:
            if labelled and stale.is_file() and not fsutil.is_link(stale):
                stale.unlink()                                  # only labels; the wall writes its own at start

    def _build_stays_inside(self, id: str, folder: Path, manifest: dict, block: dict, env: dict) -> None:
        """D217 (round five): an installed app's build reads only its own folder (its context, its other contexts, its
        Dockerfile, a local cache), downloads no context itself, and gets no secrets, ssh, entitlements or privileges;
        judged on Docker's own resolved file before anything is built (the wall judges the same at each start)."""
        from ..zone3 import compose_volumes, docker_wall
        try:
            model = docker_wall.load_model(folder / block["file"], env=env, project=f"puffpai-{id}")
        except Exception as exc:  # noqa: BLE001 - unreadable: nothing is built
            raise StewardError(f"Its compose file could not be read, so nothing of it was built: {exc}") from None
        far, odd = compose_volumes.build_reaches(model, folder)
        app = str(manifest.get("name") or id)
        from ..zone3.compose_keys import build_refusals
        found = build_refusals(model, folder, inside=compose_volumes._inside, trying=False)  # D217 (rounds 9, 12)
        if found:
            raise StewardError(found[0].replace("it was not started", f"{app} was not set up"))
        from ..zone3.compose_keys import UNKNOWN_APP, keys_problems
        unknown, refused = keys_problems(model)            # D217 (round six): the closed list, before any build
        if unknown:
            raise StewardError(UNKNOWN_APP.format(what="; ".join(unknown)[:300]).replace(
                "it was not started", f"{app} was not set up"))
        from ..zone3.compose_keys import FILE_OUTSIDE_APP, POWER_APP, caps_refused, chain_outside, vm_sources
        odd = list(dict.fromkeys(refused + vm_sources(model) + odd))
        chain = chain_outside(folder, inside=compose_volumes._inside, start=folder / block["file"])
        if chain:                                          # D217 (round seven): include and extends chains too
            raise StewardError(FILE_OUTSIDE_APP.format(what="; ".join(chain)[:300]).replace(
                "it was not started", f"{app} was not set up"))
        powers = caps_refused(model)
        if powers:
            raise StewardError(POWER_APP.format(what="; ".join(powers)[:300]).replace(
                "it was not started", f"{app} was not set up"))
        if far:
            raise StewardError(compose_volumes.BUILD_OUTSIDE_APP.format(what="; ".join(far)[:300]).replace(
                "it was not started", f"{app} was not set up"))
        if odd:
            raise StewardError(compose_volumes.REACHES_APP.format(what="; ".join(odd)[:300]).replace(
                "it was not started", f"{app} was not set up"))
        # D217 (round seven): BuildBot names every image it builds (puffpai-<id>-<service>) and never overwrites one
        # it did not build for this app
        from .. import install_id
        run = self.docker_runner or compose_volumes.run
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker") or "docker"
        for name, svc in sorted((model.get("services") or {}).items()):
            if not isinstance(svc, dict) or not svc.get("build"):
                continue
            image = docker_wall.built_image(f"puffpai-{id}", name)
            who = compose_volumes.image_owner(run, docker, image, self.state.name, id, install_id.get(self.state),
                                              trying=False)
            if who not in ("absent", "ours"):
                raise StewardError(compose_volumes.IMAGE_TAKEN_APP.format(name=image[:80], app=app, done="set up")
                                   if who != "unknown" else compose_volumes.IMAGE_UNKNOWN.format(name=image[:80]))

    def _build_labels(self, id: str, folder: Path, block: dict, env: dict, path: Path) -> bool:
        """D191: write the labels-only file (``docker_wall.build_labels``) where the wall file goes, so the images this
        install builds say they are BuildBot's. False when the app builds nothing or its compose file can't be read
        (then the build runs as before, unlabelled, and the log says so)."""
        from ..zone3 import docker_wall
        try:
            model = docker_wall.load_model(folder / block["file"], env=env)
            from .. import install_id
            text = docker_wall.build_labels(id, model, bot=self.state.name, install=install_id.get(self.state))   # D212
        except Exception as exc:  # noqa: BLE001 - D217 (round seven): never built unnamed, so nothing is built
            raise StewardError(f"Its images could not be given BuildBot's names, so nothing of it was built: {exc}"[:300]) \
                from None
        if not text:
            return False                                      # it builds nothing
        if any(os.path.lexists(p) and fsutil.is_link(p) for p in (path, path.parent)):
            raise StewardError("Its folder has a link where BuildBot writes its Docker names, so nothing of it was "
                               "built.")                      # never written through a link, never built unnamed
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return True

    def _refused_host(self, id: str) -> str:
        """The place the Bridge refused for Docker's sign-in request, read from the end of its log, or ""."""
        try:
            with open(self.log_path(id), encoding="utf-8", errors="replace") as f:
                tail = f.read()[-20000:]
        except OSError:
            return ""
        found = _TOKEN_REFUSED.findall(tail)
        return found[-1] if found else ""

    @staticmethod
    def _have_images(docker: str, names: list[str], folder: Path, env: dict) -> bool:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        for name in names:
            try:
                r = subprocess.run([docker, "image", "inspect", "--format", "{{.Id}}", name], cwd=str(folder), env=env,
                                   capture_output=True, text=True, timeout=60, creationflags=flags)
            except (OSError, subprocess.SubprocessError):
                return False
            if r.returncode != 0:
                return False
        return True

    def _missing_parts(self, compose: list[str], folder: Path, env: dict) -> list[str] | None:
        """D183: the images this start needs that are not on this computer; None when they can't be listed (then
        the start itself, with no build and no download, fails closed)."""
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            r = subprocess.run(compose + ["config", "--images"], cwd=str(folder), env=env, capture_output=True,
                               text=True, timeout=60, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0:
            return None
        names = [n.strip() for n in r.stdout.splitlines() if n.strip()]
        return [n for n in names if not self._have_images(compose[0], [n], folder, env)]

    def _file_step(self, id: str, folder: Path, block: dict, item: Any, i: int, env: dict, log: Path) -> None:
        """``{"venv": true}`` (its own .venv, made once) or ``{"copy": [from, to]}`` inside the package (D51).
        A copy never replaces a file that is already there (her own settings stay hers)."""
        if isinstance(item, dict) and item.get("venv") is True:
            if venv_python(folder).is_file():
                return
            self.say(id, f"setup step {i}: making its own Python (.venv)")
            code = jobs.run([base_python(), "-m", "venv", str(folder / ".venv")], folder, env, log, VENV_TIMEOUT_S)
            if code != 0:
                raise StewardError(f"Setup step {i}: its own Python (.venv) could not be made (exit {code}).")
            return
        pair = item.get("copy") if isinstance(item, dict) else None
        if not (isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and x for x in pair)):
            raise StewardError(f"Setup step {i} is not a step the Core knows, so setup did not run.")
        root = folder.resolve()
        src, dst = (folder / pair[0]).resolve(), (folder / pair[1]).resolve()
        for x in (src, dst):
            if x == root or root not in x.parents:
                raise StewardError(f"Setup step {i} copies outside its own folder, so setup did not run.")
        if fsutil.is_link(folder / pair[0]) or not src.is_file():
            raise StewardError(f"Setup step {i}: {pair[0]} is not a file in its folder, so setup did not run.")
        if dst.exists():
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        self.say(id, f"setup step {i}: copied {pair[0]} to {pair[1]}")

    # -- start / stop -------------------------------------------------------
    def start(self, id: str) -> dict:
        with self._lock:
            row = self.registry.get(id)
            if row is None:
                raise StewardError(f"Nothing installed with id {id!r}.")
            if self.alive(id):
                return row
            self._running.pop(id, None)
            folder = self.folder(id)
            try:
                manifest = self.manifest(id)
            except ManifestChanged as exc:
                self._manifest_broken(id, str(exc))
                raise
            block = run_block(manifest)
            if block is None:
                return row                                    # nothing to run (skill, avatar, knowledge)
            if not self._linked(id):                          # D196: only the files its setup left
                expected = row.get("start_record") is True
                got = pins.check_start(self.state, id, folder, expected=expected)
                if got["recorded_now"]:
                    self.say(id, "its code files were recorded now (it was installed before BuildBot checked them "
                                 "at each start)")
                if got["why"]:
                    # D198: said in the Safety block, with Keep this change when she may keep it
                    safety.note_changed(self.state, id, got["why"], got["files"] if got["keep"] else None)
                    self._manifest_broken(id, got["why"])
                    raise FilesChanged(got["why"])
                if not expected and pins.saved(self.state, id) is not None:
                    self.registry.update(id, start_record=True)   # recorded (now or before): from now on it must be
            held = safety.start_refusal(self.state, id, folder)       # D198: a safety check holds it
            if held:
                self._manifest_broken(id, held)
                raise SafetyHeld(held)
            if block["type"] == "static":
                self._running[id] = Running(id, "static", None, None, time.time())
                return self.registry.update(id, status="running", port=None)
            if block["type"] == "command" and not block.get("start"):
                # D124: only an MCP server over stdio: nothing stays running, and the Core starts it on demand with
                # its token, so the row runs while the token lives.
                token = self.tokens.issue_package_token(id)
                if box_app.wanted(self, id, folder):      # D199: its box is up, for the Core to start it in
                    try:
                        self._running[id] = box_app.start(self, id, row, folder, manifest, block,
                                                         self.env(id, manifest, None, token, {}), None, token, {})
                    except StewardError:
                        self.tokens.revoke_package(id)
                        raise
                else:
                    self._running[id] = Running(id, "stdio", None, token, time.time())
                row = self.registry.update(id, status="running", port=None)
                for fn in list(self.on_start):
                    fn(id)
                return self.registry.get(id) or row
            if walled(manifest) and community(row["origin"]) and id not in self._turned_on():
                raise StewardError(f"{row['name']} can see everything it reads and is not walled off. "
                                   "It stays off until you turn it on.")
            others = [r.port for r in self._running.values() if r.port]
            port = ports.free_port(self.state, avoid=others, prefer=row.get("port"))
            token = None if walled(manifest) else self.tokens.issue_package_token(id)
            keys = self._keys(id, manifest)
            given = self.given(id, manifest, port, token, keys)
            env = self.with_base(id, given)
            values = self.values(id, folder, block, port)
            # D190: a walled process has no token, so the Core proves itself to it with a key of its own, new each
            # start. It opens nothing on the Core API.
            caller = secrets.token_urlsafe(32) if walled(manifest) and block["type"] == "command" else None
            if block["type"] == "docker_compose":
                # D217 (round six): compose sees only docker_env: BuildBot's own values, never the rest of hers
                running = self._compose_up(id, folder, manifest, block, self.docker_env(id, manifest, port, given=given),
                                           port, token)
            elif box_app.wanted(self, id, folder):        # D199: in its Docker box, never as a program here
                try:
                    running = box_app.start(self, id, row, folder, manifest, block, env, port, token, keys)
                except StewardError:
                    self.tokens.revoke_package(id)
                    raise
            else:
                env.update(block_env(block, values))       # D51: e.g. PORT={port}, HOST=127.0.0.1
                if caller:
                    env["PUFFPAI_CALLER_KEY"] = caller
                try:
                    argv = noshell.resolve([fill(part, values) for part in block["start"]])
                    cwd = block_cwd(folder, block)
                except noshell.NoShell as exc:
                    self.tokens.revoke_package(id)
                    raise StewardError(f"{row['name']} was not started: {exc.reason}") from None
                except StewardError:
                    self.tokens.revoke_package(id)
                    raise
                self.say(id, f"start on port {port}: {' '.join(argv)}")
                try:
                    job = jobs.Job.spawn(argv, cwd, env, self.log_path(id))
                except OSError as exc:
                    self.tokens.revoke_package(id)
                    raise StewardError(f"{row['name']} could not start: {exc.strerror or exc}.") from None
                if not job.contained:
                    job.terminate()                    # its own handle only (it never ran: jobs._contain)
                    job.close()
                    self.tokens.revoke_package(id)
                    why = (f"{row['name']} could not be held in a job of its own, so it was stopped before "
                           "it ran (BuildBot could not stop or watch all of it).")
                    self.registry.set_health(id, False, why)
                    self.registry.update(id, status="broken")
                    raise StewardError(why)
                running = Running(id, "command", port, token, time.time(), job=job, caller=caller)
            self._running[id] = running
            row = self.registry.update(id, status="running", port=port)
        time.sleep(0.5)
        if running.job is not None and not running.job.alive():
            code = running.job.proc.poll()
            self.stop(id, status="broken")
            raise StewardError(f"{row['name']} stopped right after it started (exit {code}). See its log.")
        for fn in list(self.on_start):
            fn(id)
        return self.registry.get(id) or row

    def _keys(self, id: str, manifest: dict) -> dict[str, str]:
        names = [k["name"] for k in (manifest.get("needs") or {}).get("keys", []) if k.get("hand") != "per_action"]
        if not names or walled(manifest):
            return {}
        try:
            got = seams.lease_for_start(self.state, id, names, self.bus)
        except Exception:
            self.say(id, "keys not added: the vault did not lend them")
            return {}
        if got is None:
            self.say(id, "keys not added: the vault is not built yet")
            return {}
        # D174: Archivist gives only the keys this app is paired with. One held back while the vault is locked waits
        # for her PIN: said in its log, and the unlock restarts it (app_keys.wire). Names only, never a value.
        held = [k for k in names if k not in got]
        self.waiting_pin.discard(id)
        if held:
            try:
                a = seams.archivist(self.state, self.bus)
                locked = a is not None and not a.is_open()
            except Exception:  # noqa: BLE001 - can't tell: say nothing more than which keys it did not get
                locked = False
            if locked:
                self.waiting_pin.add(id)
                self.say(id, "Waiting for your PIN: " + ", ".join(held) + " given once you unlock your vault")
            else:
                self.say(id, "keys not given (not saved, or not allowed for this app): " + ", ".join(held))
        return {k: str(v) for k, v in got.items() if k in names}

    def _compose_up(self, id: str, folder: Path, manifest: dict, block: dict, env: dict, port: int,
                    token: str | None) -> Running:
        taken = self.docker_name_taken(id, str(manifest.get("name") or id), "started")    # D217: before any compose call
        from ..zone3.compose_volumes import clean_env
        env = clean_env(env)                     # D217: no COMPOSE_* / DOCKER_HOST / DOCKER_CONTEXT reach compose
        if taken:
            self.tokens.revoke_package(id)
            raise StewardError(taken)
        override = seams.find(seams.DOCKER_OVERRIDE)
        if override is None:
            self.tokens.revoke_package(id)
            raise StewardError("Docker apps run only behind the Docker wall, which is not built yet.")
        try:
            # Lane L4's wall reads the app's own compose file and writes the override itself (D30).
            extra = dict(self.docker_wall_kw(id)) if self.docker_wall_kw is not None else {}
            extra.setdefault("bot", self.state.name)      # D191: which bot, in its Docker labels only
            from .. import install_id
            extra.setdefault("install", install_id.get(self.state))   # D212: this bot's own id, on every label set
            cred = env.get("HTTPS_PROXY") or ""
            if "@" in cred:
                extra.setdefault("proxy_url", cred)        # this start's own proxy credential (proxy_env)
            # The app's compose file is read with this start's values (${PUFFPAI_PORT} and the rest),
            # so the published page port is the one Steward picked.
            # D217 (item 4): checked as the project it runs as, and what was checked kept in the Core's own folder
            # (<bot>\docker\<id>), which compose then runs from: never the app's files again until the next check.
            snap = self.state / "docker" / id
            shutil.rmtree(snap, ignore_errors=True)      # never a copy from an earlier start
            out = override(manifest, folder / block["file"], package_dir=folder, env=env, project=f"puffpai-{id}",
                           out_dir=snap, **extra)
        except Exception as exc:  # noqa: BLE001 - the wall refused or could not read the app: it does not start
            self.tokens.revoke_package(id)
            raise StewardError(f"The Docker wall did not let this app start: {exc}") from None
        path = folder / ".buildbot" / "compose.puffpai.yml"
        if isinstance(out, dict):                  # a wall that returns the document instead
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(out, indent=2), encoding="utf-8")   # JSON is valid YAML
        else:
            path = Path(out)
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker")     # the program, never a wrapper
        if not docker:
            raise StewardError("Docker is not installed on this computer.")
        if isinstance(out, dict) or not (snap / "resolved.json").is_file():
            compose = [docker, "compose", "-p", f"puffpai-{id}", "-f", block["file"], "-f", str(path)]
        else:
            from ..zone3.docker_wall import run_args
            compose = [docker, "compose", *run_args(f"puffpai-{id}", folder, snap)]
        wrong = self._built_not_ours(id, snap, str(manifest.get("name") or id))
        if wrong:
            self.tokens.revoke_package(id)
            raise StewardError(wrong)
        missing = self._missing_parts(compose, folder, env)
        if missing:
            self.say(id, "not started: these images are not on this computer: " + ", ".join(missing[:10]))
            self.tokens.revoke_package(id)
            raise StewardError(PARTS_MISSING)
        # D183: nothing is built or downloaded at start; its parts were made while it installed.
        self.say(id, f"docker compose up on port {port} (no build, no download)")
        from ..zone3.toolsmith_host.trials import _gateway_note
        note = _gateway_note(snap)                      # D217 (round nine): said in its log
        if note:
            self.say(id, note)
        code = jobs.run(compose + ["up", "-d", "--no-build", "--pull", "never"], folder, env, self.log_path(id),
                        SETUP_TIMEOUT_S)
        if code != 0:
            self.say(id, f"docker compose up failed (exit {code})")
            self.tokens.revoke_package(id)
            raise StewardError(DOCKER_DID_NOT_START)
        if extra.get("host_gateway"):              # plain Linux Docker: a firewall can stop the gate reaching the proxy
            self._gate_reaches_proxy(id, compose, folder, env, int(extra["host_proxy_port"]))
        return Running(id, "docker_compose", port, token, time.time(), compose=compose)

    def _built_not_ours(self, id: str, snap: Path, app: str) -> str:
        """D217 (round seven): each image the app builds is ``puffpai-<id>-<service>`` and, when it is here, carries
        BuildBot's labels for this bot, app and install id (else something replaced it: never run). "" when all is well;
        an image not here is left to the missing-parts check."""
        from ..zone3 import compose_volumes, docker_wall
        from .. import install_id
        try:
            model = json.loads((snap / "resolved.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""                                         # no snapshot (a wall that returns a document): as before
        run = self.docker_runner or compose_volumes.run
        docker = shutil.which("docker.exe" if jobs.IS_WINDOWS else "docker") or "docker"
        for name, svc in sorted((model.get("services") or {}).items()):
            if not isinstance(svc, dict) or not svc.get("build"):
                continue
            image = docker_wall.built_image(f"puffpai-{id}", name)
            who = compose_volumes.image_owner(run, docker, image, self.state.name, id, install_id.get(self.state),
                                              trying=False)
            if who == "unknown":
                return compose_volumes.IMAGE_UNKNOWN.format(name=image[:80])
            if who in ("theirs", "pulled"):
                return compose_volumes.IMAGE_TAKEN_APP.format(name=image[:80], app=app, done="started")
        return ""

    def _gate_reaches_proxy(self, id: str, compose: list[str], folder: Path, env: dict, proxy_port: int) -> None:
        """Say so plainly, and do not leave the app up, when the wall did not hold or its gate can't reach the proxy.
        Fails closed."""
        check = seams.find(seams.DOCKER_GATE_PROBLEM)
        problem = (check(lambda args: jobs.run(compose + args, folder, env, self.log_path(id), 30), proxy_port, id)
                   if check is not None else "The Docker wall's check of its gate is not built, so this app was stopped.")
        if problem:
            jobs.run(compose + ["down", "-t", "1"], folder, env, self.log_path(id), 300)
            self.tokens.revoke_package(id)
            raise StewardError(f"{problem} This app was stopped.")

    def alive(self, id: str) -> bool:
        r = self._running.get(id)
        if r is None:
            return False
        if r.job is not None:
            return r.job.alive()
        return True

    def hold(self, id: str, job: jobs.Job) -> None:
        """A zone provider's program the Core started itself (D185, ``zone_providers``): kept with the rest, so
        ``pids``, ``running`` (the bypass watch), ``stop`` and ``stop_all`` reach it like any package's."""
        with self._lock:
            self._running[id] = Running(id, "provider", None, None, time.time(), job=job)

    def running(self) -> list[str]:
        """The ids of the packages running now (for the bypass watch, lane L4)."""
        return sorted(id for id in list(self._running) if self.alive(id))

    def info(self, id: str) -> Running | None:
        return self._running.get(id)

    def token(self, id: str) -> str | None:
        r = self._running.get(id)
        return r.token if r else None

    def caller(self, id: str) -> tuple[int, str] | None:
        """``(port, key)`` for the Core to call a walled process it runs now (D190: the voice slots), else None."""
        r = self._running.get(id)
        if r is None or not r.caller or not r.port or not self.alive(id):
            return None
        return r.port, r.caller

    def pids(self, id: str) -> list[int]:
        r = self._running.get(id)
        return r.job.pids() if r and r.job else []

    def stop(self, id: str, reason: str | None = None, *, status: str | None = "stopped") -> bool:
        """Stop *id* and everything it started. True when nothing of it is left running.

        *reason* is plain words for its log (the bypass watch passes one); *status* is the
        Registry status to set afterwards (None leaves it to the caller)."""
        with self._lock:
            r = self._running.pop(id, None)
            clean = True
            if r is not None and r.job is not None:
                clean = r.job.terminate()
                r.job.close()
                self.say(id, ("stopped" if clean else "stop: something is still running")
                          + (f" ({reason})" if reason else ""))
            elif r is not None and r.kind == "docker_compose":
                # D217: never a compose down on a name something else uses now (it would stop that one's containers)
                taken = self.docker_name_taken(id, str((self.registry.get(id) or {}).get("name") or id), "stopped")
                if taken:
                    self.say(id, taken)
                    clean = self.stop_own_containers(id)  # D217 (item 5): never left running
                else:
                    from ..zone3.compose_volumes import docker_env
                    clean = jobs.run(r.compose + ["down"], self.folder(id), docker_env(), self.log_path(id), 300) == 0
            if r is not None and r.box is not None:
                box_app.stop(r)                  # D199: its containers, networks and volume go
            self.tokens.revoke_package(id)
            self._end_leases(id)
            if self.proxy_revoke is not None:    # D183: last, after any compose down (self.env issues a fresh one)
                try:
                    self.proxy_revoke(id)
                except Exception:  # noqa: BLE001 - a stop never fails on this; its next start replaces it anyway
                    self.say(id, "its Bridge credential could not be ended; its next start replaces it")
            if status and self.registry.get(id) is not None:
                self.registry.update(id, status=status)
            return clean

    def _end_leases(self, id: str) -> None:
        """D41: the package stopped, so every key lease it holds ends (Archivist, lane L3)."""
        try:
            ended = seams.end_holder(self.state, id, self.bus)
        except Exception as exc:  # a failing Archivist never stops a stop
            self.say(id, f"key leases: Archivist could not end them ({type(exc).__name__})")
            return
        if ended is None:
            self.say(id, "key leases: none to end (the vault is not built yet)")
        elif ended:
            self.say(id, f"key leases ended: {ended}")

    def restart(self, id: str) -> dict:
        self.stop(id, status=None)
        return self.start(id)

    def run_check_command(self, id: str, argv: list[str], timeout_s: float = 30) -> int:
        """A ``health`` command, in the package's folder, in a job of its own. Never for an app a safety check holds
        (D198): its command runs the app's own code too."""
        held = safety.held(self.state, id)
        if held:
            self.say(id, f"health command not run: {held}")
            return 1
        folder = self.folder(id)
        manifest = self.manifest(id)
        block = run_block(manifest) or {}
        if box_app.wanted(self, id, folder):             # D199: in its Docker box, never here
            return box_app.run_once(self, id, folder, block, list(argv), timeout_s)
        r = self._running.get(id)
        values = self.values(id, folder, block, r.port if r else None)
        env = self.env(id, manifest, r.port if r else None, r.token if r else None, {})
        try:
            argv = noshell.resolve([fill(a, values) for a in argv])
        except noshell.NoShell as exc:
            self.say(id, f"health command not run: {exc.reason}")
            return 1
        return jobs.run(argv, folder, env, self.log_path(id), timeout_s)

    # -- the whole bot ------------------------------------------------------
    def _settings(self) -> dict:
        try:
            return json.loads((self.state / "settings" / "steward.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_settings(self, data: dict) -> None:
        path = self.state / "settings" / "steward.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _turned_on(self) -> set[str]:
        return set(self._settings().get("raw_readers_on", []))

    def stop_all(self, remember: bool = True) -> list[str]:
        """Stop every package (Core stop, D18). Remembers which were running, for ``start_saved``."""
        ids = sorted(self._running)
        if remember:
            data = self._settings()
            data["was_running"] = ids
            self._save_settings(data)
        for id in ids:
            self.stop(id)
        return ids

    def start_saved(self, background: bool = True) -> threading.Thread | None:
        """Start again, one at a time, what was running at the last Core stop (or crash)."""
        data = self._settings()
        if data.get("start_again", True) is False:
            return None
        ids = list(dict.fromkeys(list(data.get("was_running", [])) +
                                 [r["id"] for r in self.registry.list(status="running")]))

        def go() -> None:
            for id in ids:
                if self.registry.get(id) is None:
                    continue
                try:
                    self.start(id)
                except ManifestChanged:
                    continue                              # marked broken with its reason by start()
                except Exception as exc:  # one package failing never stops the rest
                    self.say(id, f"not started again: {exc}")
                    if self.registry.get(id) is not None:
                        self.registry.update(id, status="stopped")
        if not background:
            go()
            return None
        t = threading.Thread(target=go, name="steward-start-saved", daemon=True)
        t.start()
        return t


def _setup_program_problem(argv: list[str], folder: Path, values: dict, block: dict) -> str | None:
    """Why a setup step's program may not run, or None. Only for copied and cloned packages.

    A program outside the package folder (``npm``, ``git``, the Core's Python) is the computer's
    own. One inside it must be Steward's own ``{python}`` (``"python": true``) or a file of the
    checked tree (not a link, not in a folder setup makes)."""
    if not argv or not argv[0]:
        return "has no program"
    prog = Path(argv[0])
    if not prog.is_absolute():
        if len(prog.parts) == 1 and not (folder / prog).exists():
            return None                                   # a program on PATH (npm, git)
        prog = folder / prog
    try:
        resolved = prog.resolve()
        root = folder.resolve()
    except OSError:
        return "names a program that can't be read"
    if resolved != root and root not in resolved.parents:
        return None
    if block.get("python") and resolved == venv_python(folder).resolve():
        return None
    rel = resolved.relative_to(root)
    if any(fsutil.is_skip(part) for part in rel.parts) or fsutil.is_link(prog):
        return f"runs {rel.as_posix()}, which was not in the checked files"
    return None


__all__ = ["MANIFEST_CHANGED", "MANIFEST_UNRECORDED", "PROXY", "FilesChanged", "ManifestChanged", "PinRefused",
           "Running", "SafetyHeld", "SetupStepFailed", "Steward",
           "StewardError", "base_python", "community", "fill", "run_block",
           "split_command", "venv_python", "walled"]
