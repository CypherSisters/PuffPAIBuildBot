r"""D193: a native try runs in a Docker box when a Docker engine is here (the try box).

Before D193 every program of a native try (``pip install``, ``npm install``, ``python app.py``, a server, an MCP ask)
ran on the owner's computer as her own user; only a job object held it. Now, when the tries card said so, each of
those programs runs in a container instead. The Core's own steps around it do not change: the broker's deny rules,
the allowlist, the zone check through its port and the HookGuard all run on the same host line, in the same order
(D192), before the box is reached. The box is added protection, never a replacement.

What Docker enforces for every program of a boxed try (``Box.wrap``):
- **one folder**: the try folder is the only host folder mounted (``/app``, read-write). The box's own Python
  (``/app/.venv``: its ``bin`` and ``pyvenv.cfg``) is a named volume, so the host's own ``.venv`` (the Core's record,
  D51) is never replaced by the box; its ``site-packages`` is the host ``.venv``'s own ``site-packages`` folder,
  mounted in (D199), and ``node_modules`` is the try folder's own. So what the box installs is on this computer, where
  the Core reads it: the rescan of install steps (D197), the lock (D196) and the allowlist's module check see it as
  for a try here. The pip it runs is the one the Core's own Python put in the host ``.venv``. No other host path but,
  for one ``pip install`` only, an empty scratch folder where pip writes its report (:meth:`Box.take_report`), and
  never the Docker engine socket;
- **no direct internet**: the box's containers are only on ``ppbox-<id>-in``, a network made ``--internal``. Its one
  way out is the box's gate (``alpine/socat``, the Docker wall's own pinned image, ``docker_wall.GATE_IMAGE``), which
  forwards one port to the Bridge proxy on this computer, and the proxy variables carry the try's own Bridge
  credential (the Docker wall's pattern, D30). The credential reaches ``docker`` through its environment, never its
  command line;
- ``--cap-drop ALL``, ``no-new-privileges``, a user that is not root (her own user number on Linux, else 1000), a
  process limit (:data:`PIDS`) and a memory limit (:data:`MEMORY`);
- the images are the official ``python`` and ``node`` images, pinned by digest like the gate, and never pulled at a
  run (``--pull never``): the box pulls them itself, once, before the first program that needs one. Docker Desktop
  does that download outside the Bridge (D183); the tries card says so in D183's words (:func:`downloads_line`);
- every container, network and volume carries the D191 labels (role ``try``, ``gate`` or ``page``, and ``try=1``),
  and is removed when the try ends (:meth:`Box.close`). Each program's container is removed when it ends or is
  stopped, whatever the ``docker`` program it ran under was doing.

A server's page reaches this computer only through the box's page gate, which publishes ``127.0.0.1:<the try's
port>`` and nothing else. A server must listen on ``0.0.0.0`` inside its box (it gets ``HOST=0.0.0.0`` and ``PORT``).

What is NOT in the box: ``docker compose`` (it already runs behind the Docker wall), a program from the download
that is a Windows program (it can't run in a Linux container: refused, never run on her computer instead, since the
card said box), an app Toolsmith writes itself (D177, not boxed yet), and an app whose plan needs a program the box
does not have, or that was planned while no Docker engine answered: those try as before, as a program on this
computer, as her, and the card says so for that app. An app tried in a box is installed to run in one (D199,
``zone3.box_app``, the same :class:`Box` with ``kind="app"``); an app tried as a program here runs as one once
installed. The tries card and the install card say which (``find.TRY_BOX``, ``consent.shown``).
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from .. import docker_labels, docker_wall
from ..toolsmith import adopt, find
from ..toolsmith.docker_parts import REGISTRIES
from . import allowlist
from ..toolsmith.runbook import listen_host

#: The official images, pinned by digest (their multi-platform index), as ``docker_wall.GATE_IMAGE`` is.
#: Read with ``docker buildx imagetools inspect`` on 11-12: ``python:3.12-slim`` and ``node:22-slim``.
PYTHON_IMAGE = "python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b"
NODE_IMAGE = "node@sha256:e9f565d32859f0cbfb52125eafe8be39390f24dac302dc3cdf566e8ba3ab21ee"
GATE_IMAGE = docker_wall.GATE_IMAGE
WORK = "/app"
DATA = "/data"                                 # an installed app's data folder (D199)
VENV = f"{WORK}/.venv"
#: The box Python's own site-packages: the host .venv's, mounted in (D199). ``python:3.12-slim`` is Python 3.12.
SITE = f"{VENV}/lib/python3.12/site-packages"
REPORT_DIR = "/pp-report"                      # one pip install's report, out of the box (D199)
REPORT_MAX = 32 * 1024 * 1024
_REPORT_NAME = re.compile(r"^pip-report-\d+\.json$")
GATE_ALIAS = docker_wall.GATE                  # the name the box's programs reach the proxy by
GATE_PORT = docker_wall.GATE_PORT
APP_ALIAS = "pp-app"                           # every server of the box, for its page gate
PIDS = 512
MEMORY = "2g"
PATH_IN_BOX = f"{VENV}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PULL_S = 900
#: The runtimes a box has (a plan's ``runtime`` and ``programs``): anything else tries as a program here.
BOX_RUNTIMES = frozenset({"python", "node", "docker"})
_SECRET_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "npm_config_proxy", "npm_config_https_proxy")
_CRED = re.compile(r"^http://([^:@/\s]+):([^@/\s]+)@[^/\s]+$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_LINUX = sys.platform.startswith("linux")

NO_DOCKER = "Docker is not on this computer."
NOT_ANSWERING = "Docker is not answering."
WINDOWS_CONTAINERS = "Docker is set to Windows containers, and the box needs Linux containers."
#: The try's card said box, and the box can't be made now: nothing runs, never as a program here instead.
BOX_PROMISED = "This app's card says it is tried in a Docker box."
WINDOWS_PROGRAM = ("{name} is a program for this computer from the app's download, and this try runs in a Docker box "
                   "(as its card says), where it can't run. So it was not run.")
NOT_BOXED = ("{name} is not the app's own Python, Node.js, npm or npx, and only those run in this try's Docker box "
             "(as its card says). So it was not run.")
VENV_FIRST = ("The app's own Python in its Docker box is not made yet. Run python -m venv .venv first (the Core makes "
              "it in the box).")
ODD_FOLDER = "The app's folder has a comma or a quote in its path, so it can't be given to a Docker box."
#: D183 at an installed app's start: nothing is downloaded then, so a missing part is said plainly.
IMAGE_MISSING = ("The parts of this app's Docker box are not on this computer, and nothing is downloaded when an app "
                 "starts. Remove it and add it again.")


#: The tries card's sentence (D189, D193): which is true for these tries.
TRIES_HERE = ("Toolsmith tries each app on this computer, as a program running as you, so it could read your files and "
              "change PuffPAI.")
TRIES_BOXED = ("Toolsmith tries each app in a Docker box on this computer, so a try can't read your files or reach the "
               "internet by itself.")
TRIES_MIXED = ("Toolsmith tries each app on this computer: some in a Docker box, the others as a program running as you, "
               "which could read your files. Each app below says which.")
BOX_DOES = "A Docker box sees only the app's own folder, and reaches the internet only through the Bridge."
#: D199 (replaces D193's line that said a kept app runs as her): what is true for an app kept after a boxed try.
KEPT_RUNS_HERE = "An app you keep after its try in a Docker box runs in a Docker box too. Its own card says so."


def downloads_line() -> str:
    """The tries card's line for the box's own downloads, in D183's words (``consent.shown.DOCKER_OUTSIDE``)."""
    from ...consent.shown import DOCKER_OUTSIDE
    hosts = list(REGISTRIES["docker.io"]["downloads"])
    return f"To try apps in a box, Docker downloads the box's parts from: {', '.join(hosts)}. {DOCKER_OUTSIDE}"


def _run(args: list[str], **kw: Any) -> subprocess.CompletedProcess:
    from ..compose_volumes import docker_env
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = kw.pop("env", None)                      # D217 (round six): never more than docker_env
    return subprocess.run(args, capture_output=True, text=True, timeout=kw.pop("timeout", 60),
                          creationflags=flags, env=env if env is not None else docker_env(),
                          stdin=subprocess.DEVNULL, **kw)


def engine(*, runner: Callable[..., subprocess.CompletedProcess] = _run, timeout: float = 20) -> str:
    """``""`` when a Docker engine that runs Linux containers answers here; else why not, in plain words."""
    docker = allowlist.known_docker()
    if not docker:
        return NO_DOCKER
    try:
        r = runner([docker, "info", "--format", "{{.OSType}}"], timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return NOT_ANSWERING
    if r.returncode != 0:
        return NOT_ANSWERING
    return "" if (r.stdout or "").strip() == "linux" else WINDOWS_CONTAINERS


def boxable(cand: dict) -> bool:
    """Can this candidate be tried in a box? A found app whose plan says Python, Node.js or Docker and needs no other
    program. An app Toolsmith writes itself is not boxed (D177)."""
    if not isinstance(cand, dict) or adopt.made(cand):
        return False
    progs = {str(p) for p in cand.get("programs") or []}
    return cand.get("runtime") in BOX_RUNTIMES and progs <= BOX_RUNTIMES


def mark(cand: dict, engine_ready: bool) -> dict:
    """The candidate as the plan keeps it: ``box: True`` only when the engine answered while planning and it fits a
    box. What the card says for it follows from this (``find.tries_line``), and :func:`wants_box` holds the try to it."""
    out = dict(cand)
    out.pop("box", None)
    if engine_ready and boxable(cand):
        out["box"] = True
    return out


def wants_box(b: dict, cand: dict, job_id: str) -> bool:
    """Must this try run in a box? A candidate on the plan: exactly what its card line said. One found after her Yes
    (D121, not on the card): in a box whenever the build's card said apps are tried in a box, whatever its plan's
    labels say, since those labels come from the model."""
    if not isinstance(cand, dict) or adopt.made(cand):
        return False
    job = next((j for j in b.get("jobs") or [] if isinstance(j, dict) and j.get("id") == job_id), {})
    planned = next((c for c in ((job.get("plan") or {}).get("candidates") or [])
                    if isinstance(c, dict) and c.get("ref") == cand.get("ref")), None)
    if planned is not None:
        return planned.get("box") is True
    return b.get("box") is True


def hold_where(b: dict, cand: dict, job_id: str) -> dict:
    """For a job's hold card item: ``{"where": <the box's words>}`` when its try will be held to a box, else ``{}`` (the
    card then says it tries as a program on this computer, as it always did)."""
    return {"where": find.TRY_BOX} if wants_box(b, cand, job_id) else {}


#: D212: an installed app's box can't be made: a container of the same name runs under another bot's install id.
ANOTHER_BOT = "Another BuildBot on this computer with the same bot name is running {app}. Stop it there first."


class BoxError(RuntimeError):
    """The box could not be made or used: its words are for the owner and Toolsmith."""


class BoxInUse(BoxError):
    """D212: what the box would clear is in use by another BuildBot: nothing of it is touched (no clean-up either)."""


class BoxNameTaken(BoxInUse):
    """D217: a name the box would use is already taken by something that is not this app: nothing is made or touched."""


#: D217: her words when one of the box's exact names is taken by something that is not this app.
NAME_TAKEN = ("Something else on this computer already uses the Docker name {name}, and it is not this app. So {app} was "
              "not {done}, and nothing of the other one was touched.")
_LBL = (docker_labels.OWNER, docker_labels.BOT, docker_labels.PACKAGE, docker_labels.INSTALL)


def _owns(labels: Any, bot: str, pkg: str, install: str, app: bool) -> bool:
    """D217: BuildBot's labels for this bot, this package AND this install id (for an installed app's box also none:
    made before install ids). Anything else is not this app's."""
    owner, b, p, inst = (list(labels) + ["", "", "", ""])[:4]
    if owner.strip() != "1" or b.strip() != docker_labels.clean(bot) or p.strip() != docker_labels.clean(pkg):
        return False
    inst = inst.strip()
    if inst == "<no value>":
        inst = ""
    mine = docker_labels.clean(install) if install else ""
    return inst == mine or (app and inst == "")


def names_taken(run: Callable[[list[str]], subprocess.CompletedProcess | None], names: dict[str, list[str]], bot: str,
                pkg: str, install: str, *, app: bool) -> list[str] | None:
    """D217: read-only. Of these exact *names* (``{"container": [...], "network": [...], "volume": [...]}``), the ones
    that exist and are NOT this app's, found by name, never by label. None: Docker did not answer.

    A try's box (*app* False): this app's means :func:`_owns` (this bot, package AND install id). An installed app's
    box (*app* True, the lead's decision joining D212 and D217): BuildBot's own labels for this bot and this package on
    an installed app's box (no try mark; role app, gate or page) count, whatever the install id: a moved bot's
    leftover, which :func:`clear_app_leftovers` then clears by ID when nothing uses it, or refuses with D212's line
    when it runs under another install id. Anything else with one of the names is not this app's: never touched."""
    fields = "\t".join('{{.Label "%s"}}' % k for k in (*_LBL, docker_labels.ROLE, docker_labels.TRY))
    out: list[str] = []
    for kind, ls, col in (("container", ["ps", "-a"], "{{.Names}}"), ("network", ["network", "ls"], "{{.Name}}"),
                          ("volume", ["volume", "ls"], "{{.Name}}")):
        for name in names.get(kind) or []:
            r = run([*ls, "--filter", f"name={name}", "--format", col + "\t" + fields])
            if r is None or r.returncode != 0:
                return None
            for row in (r.stdout or "").splitlines():
                cells = row.split("\t")
                if name not in [n.strip().lstrip("/") for n in cells[0].split(",")]:
                    continue
                if app:
                    owner, b, p, _inst, role, tried = ([c.strip() for c in cells[1:7]] + [""] * 6)[:6]
                    ours = (owner == "1" and b == docker_labels.clean(bot) and p == docker_labels.clean(pkg)
                            and tried != "1" and role in ("app", "gate", "page"))
                else:
                    ours = _owns(cells[1:5], bot, pkg, install, app)
                if not ours:
                    out.append(f"{kind} {name}")
    return sorted(set(out))


def _norm(path: Any) -> str:
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError, TypeError):
        return ""


def _user() -> str:
    """Her own user number on Linux (the files the box writes stay hers); 1000 elsewhere and for root."""
    if os.name != "nt" and hasattr(os, "getuid") and os.getuid() != 0:
        return f"{os.getuid()}:{os.getgid()}"
    return "1000:1000"


class Box:
    """One Docker box: its two networks, its Python's volume, gate and page gate, and the containers of its programs.

    ``kind="try"`` (D193): a try's box, named ``ppbox-<id>-*``, labelled ``try``. ``kind="app"`` (D199): an installed
    app's box, named ``ppapp-<id>-*``, labelled ``app``, with the same limits; its ``.buildbot`` (the Core's files) is
    mounted read-only, its *data* folder at ``/data``, and with ``pull=False`` (its start) an image that is not here
    is never downloaded (D183)."""

    def __init__(self, folder: Path | str, pkg_id: str, port: int | None, proxy_url: str, *, bot: str = "",
                 host_proxy_port: int = 8421, host_gateway: bool = False, docker: str = "",
                 node: str = "", runner: Callable[..., subprocess.CompletedProcess] = _run, kind: str = "try",
                 data: Path | str | None = None, pull: bool = True, python: bool = True,
                 scratch: Path | str | None = None, build: str = "", install: str = "", suffix: str = "",
                 app: str = "") -> None:
        if not re.match(r"^[a-z][a-z0-9_-]{1,39}$", str(pkg_id or "")):
            raise BoxError(f"{pkg_id!r} is not a package id.")
        if kind not in ("try", "app"):
            raise BoxError(f"{kind!r} is not a kind of box.")
        m = _CRED.match(str(proxy_url or ""))
        if not m:
            raise BoxError("The try's Bridge credential is missing, so no Docker box was made." if kind == "try" else
                           "This app's Bridge credential is missing, so its Docker box was not made.")
        if any(re.search(r"[,\"\r\n]", str(p)) for p in (folder, data or "", scratch or "")):
            raise BoxError(ODD_FOLDER)
        self.folder = Path(folder)
        self.kind, self.data, self.pull, self.python = kind, (Path(data) if data else None), bool(pull), bool(python)
        self.scratch = Path(scratch) if scratch else None
        self.pkg, self.port, self.bot = pkg_id, port, bot
        self.build = str(build or "") if kind == "try" else ""      # D212: on its labels, found again after a hard stop
        self.install = str(install or "")                            # D212: this bot's install id, on every label set
        self.gate_url = f"http://{m.group(1)}:{m.group(2)}@{GATE_ALIAS}:{GATE_PORT}"
        self.host_proxy_port, self.host_gateway = int(host_proxy_port), bool(host_gateway)
        self.docker = docker or allowlist.known_docker() or "docker"
        self.node = node
        self.npm = allowlist.npm_cli(node, "npm") if node else None
        self.npx = allowlist.npm_cli(node, "npx") if node else None
        self.runner = runner
        # D217: a try's box names carry the try's own random suffix (``attach`` chooses and records it), so they can
        # never be someone else's; an installed app's keep their stable names, checked before anything is made.
        if suffix and (kind != "try" or not re.fullmatch(r"[0-9a-f]{8}", suffix)):
            raise BoxError(f"{suffix!r} is not a try box's suffix.")
        self.suffix = suffix
        self.app = str(app or pkg_id)
        p = f"ppbox-{pkg_id}-{suffix}" if suffix else f"{'ppbox' if kind == 'try' else 'ppapp'}-{pkg_id}"
        self.prefix = p
        self.inner, self.outer = f"{p}-in", f"{p}-out"
        self.venv_vol = f"{p}-venv"
        self.gate, self.page = f"{p}-gate", f"{p}-page"
        self.started: set[str] = set()            # containers of programs and servers, by name
        self.made = {"networks": [], "volumes": []}
        self.is_up = False
        self.venv_ready = False
        self.images: set[str] = set()
        self.reports: dict[str, tuple[Path, Path]] = {}    # container -> (its report folder, where the Core keeps it)
        self._lock = threading.RLock()

    # -- docker, run by the Core with a fixed argument list (never a try's) ----------------------------------

    def _docker(self, args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
        try:
            return self.runner([self.docker, *args], timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(args, 125, "", f"docker did not answer ({type(exc).__name__})")

    def _must(self, args: list[str], what: str, timeout: float = 60) -> subprocess.CompletedProcess:
        r = self._docker(args, timeout)
        if r.returncode != 0:
            last = ((r.stderr or r.stdout or "").strip().splitlines() or [""])[-1][:200]
            whose = "try's" if self.kind == "try" else "app's"
            raise BoxError(f"The {whose} Docker box could not be made ({what}). Docker said: {last or 'nothing'}")
        return r

    def _labels(self, role: str) -> list[str]:
        if self.kind == "app" and role == "try":
            role = "app"                                 # an installed app's own containers and volume
        return docker_labels.argv(docker_labels.labels(self.bot, self.pkg, role, trying=self.kind == "try",
                                                       build=self.build or None, install=self.install or None))

    def _hardening(self) -> list[str]:
        return ["--cap-drop", "ALL", "--security-opt", "no-new-privileges:true"]

    def ensure_image(self, image: str) -> None:
        """The pinned image is here, or Docker Desktop downloads it now (outside the Bridge, D183; her tries Yes or
        her install Yes). A box made with ``pull=False`` (an installed app's start) never downloads (D183)."""
        if image in self.images:
            return
        if self._docker(["image", "inspect", "--format", "{{.Id}}", image], 30).returncode != 0:
            if not self.pull:
                raise BoxError(IMAGE_MISSING)
            self._must(["pull", "--quiet", image], "downloading its image", PULL_S)
        self.images.add(image)

    # -- up and down -------------------------------------------------------------------------------

    def _mine(self, kind: str) -> list[str]:
        """Items left by an earlier box of this package on this bot (a Core that stopped mid-try): found by our names AND
        this bot's try labels, so nothing else is ever touched. D212: and by this bot's install id; an item with no
        install id at all (made before install ids) is this package's leftover from an older version and goes too,
        while one with another bot's install id never does."""
        names = {"container": [self.gate, self.page], "network": [self.inner, self.outer],
                 "volume": [self.venv_vol]}[kind]
        filters = ["--filter", f"label={docker_labels.BOT}={docker_labels.clean(self.bot)}",
                   "--filter", f"label={docker_labels.PACKAGE}={docker_labels.clean(self.pkg)}"]
        if self.kind == "try":
            filters += ["--filter", f"label={docker_labels.TRY}=1"]
        own = '\t{{.Label "%s"}}' % docker_labels.INSTALL
        # D217: the ID comes from the same row whose labels were filtered, and removal is by that ID (a volume's name
        # is its ID), never by a name it did not just see with these labels
        args = (["ps", "-a", *filters, "--format", "{{.ID}}\t{{.Names}}" + own] if kind == "container"
                else [kind, "ls", *filters, "--format", ("{{.ID}}\t" if kind == "network" else "{{.Name}}\t")
                      + "{{.Name}}" + own])
        r = self._docker(args, 30)
        rows = [(x.split("\t") + ["", "", ""])[:3] for x in (r.stdout or "").splitlines() if x.strip()] \
            if r.returncode == 0 else []
        mine = docker_labels.clean(self.install) if self.install else ""
        found = [(ident.strip(), name.strip()) for ident, name, inst in rows if inst.strip() in ("", mine)]
        if kind == "container":
            return [i for i, n in found if n in names or n.startswith(f"{self.prefix}-c")]
        return [i for i, n in found if n in names]

    def sweep(self) -> None:
        if self.kind == "app":                           # D212: an installed app's own leftovers, by its exact names
            clear_app_leftovers(self.bot, self.pkg, self.install, docker=self.docker, runner=self.runner)
            return
        for ident in self._mine("container"):
            self._docker(["rm", "-f", ident], 60)
        for ident in self._mine("network"):
            self._docker(["network", "rm", ident], 30)
        for ident in self._mine("volume"):
            self._docker(["volume", "rm", "-f", ident], 60)

    def _names(self) -> dict[str, list[str]]:
        return {"container": [self.gate, self.page], "network": [self.inner, self.outer], "volume": [self.venv_vol]}

    def _check_names(self) -> None:
        """D217: before ANY object of the box is made: everything that already has one of its exact names must be
        this app's (:func:`_owns`), else nothing is made or touched (:class:`BoxNameTaken`)."""
        done = "tried" if self.kind == "try" else "started"
        got = names_taken(lambda args: self._docker(args, 30), self._names(), self.bot, self.pkg, self.install,
                          app=self.kind == "app")
        if got is None:
            raise BoxNameTaken(f"{NOT_ANSWERING} So {self.app} was not {done}.")
        if got:
            raise BoxNameTaken(NAME_TAKEN.format(name=got[0].split(" ", 1)[1], app=self.app, done=done))

    def _rm_owned(self, kind: str, name: str) -> bool:
        """D217: remove one object of this box by its ID, only after reading ITS labels and finding them this app's
        (:func:`_owns`). Gone already, or not this app's: nothing is done."""
        if not name:
            return False
        labels = "\t".join('{{index %s "%s"}}' % (".Config.Labels" if kind == "container" else ".Labels", k) for k in _LBL)
        head = "{{.Name}}" if kind == "volume" else "{{.Id}}"
        r = self._docker([kind, "inspect", "--format", f"{head}\t{labels}", name], 30)
        if r.returncode != 0:
            return False
        cells = ((r.stdout or "").strip().split("\t") + [""] * 5)[:5]
        if not cells[0] or not _owns(cells[1:5], self.bot, self.pkg, self.install, self.kind == "app"):
            return False
        rm = {"container": ["rm", "-f"], "network": ["network", "rm"], "volume": ["volume", "rm", "-f"]}[kind]
        self._docker([*rm, cells[0].strip()], 60)
        return True

    def up(self) -> None:
        """Make the box (idempotent): networks, volumes, gate and page gate. A failure removes what it made."""
        with self._lock:
            if self.is_up:
                return
            try:
                self._up()
            except BoxInUse:
                raise                                    # another bot's: nothing of it is touched, not even to clean up
            except BoxError:
                self.close()
                raise
            self.is_up = True

    def _up(self) -> None:
        if not self.made["networks"]:
            self._check_names()                          # D217: before anything is made, removed or swept
            self.sweep()
            inner = ["network", "create", "--internal", *self._labels("gate")]
            if self.host_gateway:
                inner += ["--opt", f"{docker_wall.NO_HOST_ADDRESS}=true"]
            self._must([*inner, self.inner], "its inner network")
            self.made["networks"].append(self.inner)
            self._must(["network", "create", *self._labels("gate"), self.outer], "its outer network")
            self.made["networks"].append(self.outer)
            if _LINUX:
                # D222: read with the box's own docker program and its own call, so a docker that is gone or hangs is
                # an unreadable network (refused, and what was made goes), never an error that leaves it behind
                gateways = docker_wall._gateways(
                    self.inner, lambda args, **kw: self._docker(list(args[1:]), kw.get("timeout", 20)))
                if gateways is None or any(docker_wall._is_here(g) for g in gateways):
                    raise BoxError("This Docker engine gave this computer an address on the box's inner network, so "
                                   "the box would not hold here.")
        if not self.made["volumes"] and self.python:
            self._must(["volume", "create", *self._labels("try"), self.venv_vol], "its volume")
            self.made["volumes"].append(self.venv_vol)
            self.ensure_image(PYTHON_IMAGE)
            # The volume starts as root's: one fixed command makes it the box user's. No app code runs in it.
            self._must(["run", "--rm", "--pull", "never", *self._labels("try"), "--network", "none", "--user", "0:0",
                        "--cap-drop", "ALL", "--cap-add", "CHOWN", "--security-opt", "no-new-privileges:true",
                        "--mount", f"type=volume,source={self.venv_vol},target=/v/venv",
                        PYTHON_IMAGE, "chown", _user(), "/v/venv"], "its volume's owner", 120)
        self.ensure_image(GATE_IMAGE)
        dial = f"tcp-connect:{docker_wall.HOST_ALIAS}:{self.host_proxy_port}" + (
            f",connect-timeout={docker_wall.GATE_CONNECT_S}" if self.host_gateway else "")
        gate = ["run", "-d", "--pull", "never", "--name", self.gate, *self._labels("gate"), "--network", self.outer,
                "--read-only", "--user", docker_wall.GATE_USER, *self._hardening(), "--pids-limit", "64", "--memory", "64m"]
        if self.host_gateway:
            gate += ["--add-host", f"{docker_wall.HOST_ALIAS}:host-gateway"]
        self._must([*gate, GATE_IMAGE, f"tcp-listen:{GATE_PORT},fork,reuseaddr", dial], "its gate")
        self._must(["network", "connect", "--alias", GATE_ALIAS, self.inner, self.gate], "its gate")
        if self.port:
            self._must(["run", "-d", "--pull", "never", "--name", self.page, *self._labels("page"),
                        "--network", self.outer, "-p", f"127.0.0.1:{int(self.port)}:{int(self.port)}", "--read-only",
                        "--user", docker_wall.GATE_USER,
                        *self._hardening(), "--pids-limit", "64", "--memory", "64m", GATE_IMAGE,
                        f"tcp-listen:{int(self.port)},fork,reuseaddr", f"tcp-connect:{APP_ALIAS}:{int(self.port)}"],
                       "its page gate")
            self._must(["network", "connect", self.inner, self.page], "its page gate")

    def remove(self, name: str) -> None:
        """Remove one program's container (it may be gone already: ``--rm``), then take the report its pip wrote."""
        if not name:
            return
        self._rm_owned("container", name)                 # D217: by its ID, after reading its labels
        with self._lock:
            self.started.discard(name)
            got = self.reports.pop(name, None)
        if got is not None:
            self.take_report(*got)

    @staticmethod
    def take_report(folder: Path, target: Path | None) -> bool:
        """D199: pip's report from a box, written by code the try runs, so taken as hostile input: only a plain file
        (no link, at most :data:`REPORT_MAX` bytes) is copied, byte for byte, to *target* in the Core's scratch, where
        ``pins.pip_lock`` reads it as data (its names, versions and hashes are checked there). Its folder goes, junction
        safe. True when a report was kept; *target* None: the folder just goes."""
        from ...packages import fsutil
        kept = False
        try:
            src = folder / "report.json"
            st = os.lstat(src)
            if target is not None and stat.S_ISREG(st.st_mode) and not fsutil.is_link(src) and st.st_size <= REPORT_MAX:
                with open(src, "rb") as fh:
                    data = fh.read(REPORT_MAX + 1)
                if len(data) <= REPORT_MAX:
                    target.write_bytes(data)
                    kept = True
        except OSError:
            kept = False
        fsutil.remove_folder(folder, folder.parent)
        return kept

    def stop(self) -> None:
        """Every container of the box goes (programs, servers, the gate and the page gate). Its networks and volumes
        stay until :meth:`close`, so the try can go on; the next program makes the box up again."""
        with self._lock:
            names = sorted(self.started) + [self.gate, self.page]
            self.started.clear()
            self.is_up = False
            reports, self.reports = list(self.reports.values()), {}
        for name in names:
            self._rm_owned("container", name)             # D217: never a same-named one of someone else
        for got in reports:
            self.take_report(*got)

    def close(self) -> None:
        """The try ended: everything the box made goes."""
        self.stop()
        with self._lock:
            nets, vols = list(self.made["networks"]), list(self.made["volumes"])
            self.made = {"networks": [], "volumes": []}
            self.venv_ready = False
        for net in nets:
            self._rm_owned("network", net)
        for vol in vols:
            self._rm_owned("volume", vol)

    # -- one program -------------------------------------------------------------------------------

    def _command(self, argv: list[str]) -> tuple[str, list[str], list[str]]:
        """``(image, program in the box, its arguments as the host plan has them)`` for a planned argument list."""
        first = _norm(argv[0])
        if first and first == _norm(allowlist.venv_python(self.folder)):
            if not self.venv_ready:
                raise BoxError(VENV_FIRST)
            return PYTHON_IMAGE, [f"{VENV}/bin/python"], list(argv[1:])
        if self.node and first == _norm(self.node):
            rest = list(argv[1:])
            for tool, cli in (("npm", self.npm), ("npx", self.npx)):
                if rest and cli is not None and _norm(rest[0]) == _norm(cli):
                    return NODE_IMAGE, [tool], rest[1:]
            return NODE_IMAGE, ["node"], rest
        name = Path(str(argv[0])).name
        if first and first.startswith(_norm(self.folder) + os.sep):
            raise BoxError(WINDOWS_PROGRAM.format(name=name))
        raise BoxError(NOT_BOXED.format(name=name))

    def _in_box(self, path: Any) -> str:
        """A host path inside the try folder as the box sees it (``/app/...``), else ``""``."""
        real, root = _norm(path), _norm(self.folder)
        if not real or not root:
            return ""
        if real == root:
            return WORK
        if not real.startswith(root + os.sep):
            return ""
        rel = os.path.relpath(os.path.realpath(str(path)), os.path.realpath(str(self.folder)))
        return f"{WORK}/" + rel.replace("\\", "/")

    def _arg(self, arg: str, cwd: Path) -> str:
        """One argument: a whole path inside the try folder becomes the box's; a relative path written with
        backslashes that names a real file there gets forward slashes. Anything else is passed as it is."""
        if os.path.isabs(arg) and re.match(r"^(?:[A-Za-z]:[\\/]|[\\/])", arg):
            inside = self._in_box(arg)
            return inside or arg
        if "\\" in arg and not arg.startswith("-") and os.path.lexists(Path(cwd) / arg):
            return arg.replace("\\", "/")
        return arg

    def env_for(self, env: dict, port: int | None, extra: dict | None = None) -> tuple[dict, list[str]]:
        """``(env for the docker program, -e arguments)``. Values that hold the try's credential are given by name
        only, so they never appear on a command line; the rest are plain and fixed. *extra* (D199: an installed app's
        own settings, its token and keys) is given by name only too, and never replaces one of the box's own."""
        from ...steward import install_scripts
        from ..compose_volumes import docker_env
        # D217 (round six): the docker program itself gets only the system variables it needs, then what it passes in
        # by name below; never the rest of the Core's environment
        client = docker_env(base=env)
        for k in _SECRET_NAMES:
            client[k] = self.gate_url
        plain = {"HOME": "/tmp", "PATH": PATH_IN_BOX, "VIRTUAL_ENV": VENV, "PIP_REQUIRE_VIRTUALENV": "1",
                 "PIP_DISABLE_PIP_VERSION_CHECK": "1", "NO_PROXY": "localhost,127.0.0.1,::1",
                 "no_proxy": "localhost,127.0.0.1,::1", "NODE_USE_ENV_PROXY": "1",
                 "npm_config_update_notifier": "false", "PYTHONUNBUFFERED": "1",
                 # Byte-code inside the box only: never written into the folder, and a planted .pyc there is never read.
                 "PYTHONPYCACHEPREFIX": "/tmp/pycache"}
        # D194 inside the box too: an npm, yarn or pip that a script starts there keeps setup programs off, with the
        # values the guard gave this program (``env`` comes from ``install_scripts.guard``).
        plain.update(install_scripts.box_env(env))
        if port:
            plain.update(PORT=str(int(port)), HOST=listen_host(True))    # D206: its page gate reaches only that
        args: list[str] = []
        for k, v in plain.items():
            args += ["-e", f"{k}={v}"]
        for k in _SECRET_NAMES:
            args += ["-e", k]
        own = {n.upper() for n in (*plain, *_SECRET_NAMES)}
        for k, v in (extra or {}).items():
            if isinstance(k, str) and _ENV_NAME.match(k) and k.upper() not in own and isinstance(v, str) \
                    and k.lower() not in install_scripts.LOOSENERS:     # an app's own env never turns them back on
                client[k] = v
                args += ["-e", k]
        return client, args

    def _host_site(self) -> Path | None:
        """The host ``.venv``'s own site-packages folder (made by the Core's Python), mounted as the box Python's
        (D199); None when there is none, or a link is on the way."""
        venv = allowlist.venv_dir(self.folder)
        if not venv.is_dir() or allowlist._is_link(venv):
            return None
        for site in allowlist.site_packages(self.folder):
            if site.is_dir() and not any(allowlist._is_link(p) for p in (site, site.parent)) \
                    and _norm(site).startswith(_norm(venv) + os.sep):
                return site
        return None

    def _mounts(self, report: Path | None = None) -> list[str]:
        """What a program's container sees of this computer: the folder (``/app``), and nothing else but, for an
        installed app, its ``.buildbot`` read-only over it and its data folder; the box Python's volume with the host
        site-packages; and one pip report folder."""
        out = ["--mount", f"type=bind,source={self.folder},target={WORK}"]
        if self.kind == "app":
            bb = self.folder / ".buildbot"
            if bb.is_dir() and not allowlist._is_link(bb):
                out += ["--mount", f"type=bind,source={bb},target={WORK}/.buildbot,readonly"]
            if self.data is not None:
                out += ["--mount", f"type=bind,source={self.data},target={DATA}"]
        if self.venv_vol in self.made["volumes"]:
            out += ["--mount", f"type=volume,source={self.venv_vol},target={VENV}"]
            site = self._host_site()
            if site is not None:
                out += ["--mount", f"type=bind,source={site},target={SITE}"]
        if report is not None:
            out += ["--mount", f"type=bind,source={report},target={REPORT_DIR}"]
        return out

    def _report(self, rest: list[str]) -> tuple[list[str], Path | None, Path | None]:
        """D199: the Core's own ``--report <scratch>/pip-report-<n>.json`` (``pins.with_report``, always last) points
        pip at an empty folder of its own in the box instead; the Core takes the file when the container ends."""
        if self.scratch is None or len(rest) < 2 or rest[-2] != "--report":
            return rest, None, None
        target = Path(rest[-1])
        if not _REPORT_NAME.match(target.name) or _norm(target.parent) != _norm(self.scratch):
            return rest, None, None
        folder = self.scratch / f"box-report-{secrets.token_hex(4)}"
        folder.mkdir(parents=True, exist_ok=False)
        return [*rest[:-1], f"{REPORT_DIR}/report.json"], folder, target

    def run_argv(self, image: str, program: list[str], args: list[str], work: str, env: dict, *,
                 port: int | None = None, interactive: bool = False, server: bool = False,
                 extra: dict | None = None, report: Path | None = None) -> tuple[list[str], dict, str]:
        """The one ``docker run`` every program of a box runs under (a try's and an installed app's)."""
        self.up()
        self.ensure_image(image)
        name = f"{self.prefix}-c{secrets.token_hex(4)}"
        client, env_args = self.env_for(env, port, extra)
        run = [self.docker, "run", "--rm", "--pull", "never", "--name", name, *self._labels("try"),
               "--network", self.inner, "--user", _user(), *self._hardening(),
               "--pids-limit", str(PIDS), "--memory", MEMORY, "--memory-swap", MEMORY,
               *self._mounts(report), "-w", work, *env_args]
        if server:
            run += ["--network-alias", APP_ALIAS]
        if interactive:
            run.append("-i")
        with self._lock:
            self.started.add(name)
        return [*run, image, *program, *args], client, name

    def wrap(self, argv: list[str], cwd: Path | str, env: dict, *, port: int | None = None,
             interactive: bool = False, server: bool = False) -> tuple[list[str], dict, str]:
        """The ``docker run`` that runs the planned *argv* in the box: ``(argv, env, container name)``. Raises
        :class:`BoxError` for a program the box can't run (never run here instead)."""
        image, program, rest = self._command(list(argv))
        rest, report, target = self._report([str(a) for a in rest])
        args = [self._arg(str(a), Path(cwd)) for a in rest]
        try:
            got = self.run_argv(image, program, args, self._in_box(cwd) or WORK, env, port=port,
                                interactive=interactive, server=server, report=report)
        except BoxError:
            if report is not None:
                self.take_report(report, None)
            raise
        if report is not None and target is not None:
            with self._lock:
                self.reports[got[2]] = (report, target)
        return got

    def venv(self, got: dict, flags: list[str] | None = None, env: dict | None = None) -> dict:
        """After the Core made the host's ``.venv`` (its record, D51): the box's own Python, in its volume, made by the
        image's Python with ``-I`` (nothing in the folder is imported) and no app code. It has no pip of its own
        (D199): its site-packages is the host ``.venv``'s, whose pip the Core's own Python put there."""
        if not got.get("ok"):
            return got
        from .broker import HAS_VENV
        if self.venv_ready and got.get("said") == HAS_VENV:
            return got                                   # both are made already: nothing is cleared
        try:
            self.up()
            self.ensure_image(PYTHON_IMAGE)
        except BoxError as exc:
            return {"ok": False, "exit": None, "output": "", "said": str(exc)}
        from ...steward import install_scripts
        client, env_args = self.env_for(install_scripts.with_defaults(dict(env or os.environ)), None)
        argv = ["run", "--rm", "--pull", "never", "--name", f"{self.prefix}-c{secrets.token_hex(4)}",
                *self._labels("try"), "--network", self.inner, "--user", _user(), *self._hardening(),
                "--pids-limit", str(PIDS), "--memory", MEMORY,
                "--mount", f"type=volume,source={self.venv_vol},target={VENV}", "-w", "/tmp", *env_args,
                PYTHON_IMAGE, "python", "-I", "-m", "venv", "--clear", "--without-pip", VENV]
        try:
            r = self.runner([self.docker, *argv], timeout=600, env=client)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "exit": None, "output": "", "said": f"Its own Python in the box could not be made "
                                                                    f"({type(exc).__name__})."}
        if r.returncode != 0:
            return {"ok": False, "exit": r.returncode, "output": (r.stdout or "") + (r.stderr or ""),
                    "said": "Its own Python in the box could not be made."}
        self.venv_ready = True
        return {**got, "said": str(got.get("said") or "") + " Its Docker box has its own Python too.", "box": True}

    def listening(self, name: str) -> list[tuple[str, int]] | None:
        """Where a server of the box listens inside it (its own listen table), or None when it can't be read."""
        r = self._docker(["exec", name, "cat", "/proc/net/tcp", "/proc/net/tcp6"], 20)
        if r.returncode != 0:
            return None
        out: list[tuple[str, int]] = []
        for line in (r.stdout or "").splitlines()[0:]:
            parts = line.split()
            if len(parts) < 4 or parts[3] != "0A" or ":" not in parts[1]:
                continue
            addr, port = parts[1].rsplit(":", 1)
            try:
                p = int(port, 16)
            except ValueError:
                continue
            if addr == "0B00007F":
                continue                                 # Docker's own name server in every container (127.0.0.11)
            loop = (len(addr) == 8 and addr.endswith("7F")) or addr == "00000000000000000000000001000000"
            here = "127.0.0.1" if loop else "0.0.0.0"
            if (here, p) not in out:
                out.append((here, p))
        return out


# -- the Core's hooks (trials, broker) ------------------------------------------------------------------

def attach(trials: Any, rec: Any) -> str:
    """Right after Drawbridge passed a try and its broker was made: put it in a box when its card said so. ``""`` =
    go on (boxed or not); else the plain reason nothing of it runs (the caller ends the try)."""
    b = trials.host.store.read(rec.build_id) or {}
    if not wants_box(b, rec.cand, rec.job_id):
        return ""
    swept = getattr(trials.host, "box_sweep", None)
    if swept is not None:
        swept.wait(SWEEP_S + 1)               # D212: never race the start sweep removing this package's old box
    check = getattr(trials.ports, "box_engine", None)
    why = check() if callable(check) else NOT_ANSWERING
    if why:
        return f"{BOX_PROMISED} {why} So nothing of it runs. Start Docker, then try again."
    proxy_url = str((rec.broker.proxy_env or {}).get("HTTPS_PROXY") or "")
    kw: dict = {}
    try:
        zone = trials.ports.zone3() if callable(getattr(trials.ports, "zone3", None)) else None
        proxy = getattr(zone, "proxy", None)
        if proxy is not None:
            kw = docker_wall.wall_kw(proxy)
    except docker_wall.WallRefused as exc:
        return f"{BOX_PROMISED} {exc} So nothing of it runs."
    port = kw.get("host_proxy_port")
    if not isinstance(port, int):
        m = re.search(r":(\d{2,5})$", proxy_url)
        port = int(m.group(1)) if m else 0
    try:
        from ... import install_id
        box = Box(rec.folder, rec.pkg_id, rec.port, proxy_url, bot=Path(str(trials.host.state)).name,
                  install=install_id.get(trials.host.state),        # D212
                  host_proxy_port=port, host_gateway=bool(kw.get("host_gateway")), docker=rec.broker.docker,
                  node=rec.broker.node, runner=getattr(trials.ports, "box_runner", None) or _run,
                  scratch=rec.broker.scratch,                # D199: where pip's report comes out of the box
                  build=rec.build_id,                        # D212: the build it is for, on its labels
                  suffix=secrets.token_hex(4),               # D217: its own names, never someone else's
                  app=str(rec.cand.get("name") or rec.pkg_id))
        box.up()
    except BoxError as exc:
        return f"{exc} So nothing of it runs."
    rec.box = box
    rec.broker.box = box
    return ""


#: D212: the roles a try's Docker things carry (its programs and services, its gate and page gate, their networks).
TRY_ROLES = ("try", "gate", "page")
#: D212: the whole start sweep (the engine check and every Docker call) ends within this many seconds.
SWEEP_S = 15.0


def clear_app_leftovers(bot: str, pkg: str, install: str, *, docker: str = "",
                        runner: Callable[..., subprocess.CompletedProcess] = _run) -> list[str]:
    """D212: an INSTALLED app's own box leftovers (a Core that stopped hard, then a bot folder moved, renamed or restored,
    so a new install id; or an id file lost), found by their exact names (``ppapp-<id>-gate``, ``-page``, ``-c...``,
    ``-in``, ``-out``, ``-venv``) and this bot's name and package labels, whatever their install id. Only what is not in
    use goes: a container that is not running, a network with no container attached, the ``.venv`` volume no running
    container mounts. A container of those names RUNNING under another install id (or none) is another BuildBot's:
    nothing is touched and :class:`BoxInUse` says so. Never used for a try's box, nor by the start sweep. Returns what
    was removed."""
    docker = docker or allowlist.known_docker() or "docker"
    prefix = f"ppapp-{pkg}"
    exact = {"container": {f"{prefix}-gate", f"{prefix}-page"}, "network": {f"{prefix}-in", f"{prefix}-out"},
             "volume": {f"{prefix}-venv"}}
    filters = ["--filter", f"label={docker_labels.OWNER}=1", "--filter", f"label={docker_labels.BOT}={docker_labels.clean(bot)}",
               "--filter", f"label={docker_labels.PACKAGE}={docker_labels.clean(pkg)}"]
    mine = docker_labels.clean(install) if install else ""

    def run(args: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
        try:
            return runner([docker, *args], timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(args, 125, "", type(exc).__name__)
    # D217: every removal by the ID read from the same row whose labels were filtered, never by a name alone
    got = run(["ps", "-a", *filters, "--format",
               '{{.ID}}\t{{.Names}}\t{{.State}}\t{{.Label "%s"}}' % docker_labels.INSTALL], 30)
    rows = [(r + ["", "", "", ""])[:4] for r in (x.split("\t") for x in (got.stdout or "").splitlines() if x.strip())] \
        if got.returncode == 0 else []
    ours = [(c.strip(), n.strip(), s.strip(), i.strip()) for c, n, s, i in rows
            if n.strip() in exact["container"] or n.strip().startswith(f"{prefix}-c")]
    for _cid, name, state, inst in ours:
        if state == "running" and inst != mine:
            raise BoxInUse(ANOTHER_BOT.format(app=pkg))
    removed: list[str] = []
    for cid, name, state, inst in ours:
        if cid and (state != "running" or inst == mine):
            run(["rm", "-f", cid])
            removed.append(f"container {name}")
    got = run(["network", "ls", *filters, "--format", "{{.ID}}\t{{.Name}}"], 30)
    nets = [(x.split("\t") + [""])[:2] for x in (got.stdout or "").splitlines() if x.strip()] if got.returncode == 0 else []
    for nid, name in [(i.strip(), n.strip()) for i, n in nets if n.strip() in exact["network"] and i.strip()]:
        used = run(["network", "inspect", "--format", "{{len .Containers}}", nid], 30)
        if used.returncode == 0 and (used.stdout or "").strip() == "0":
            run(["network", "rm", nid], 30)
            removed.append(f"network {name}")
    got = run(["volume", "ls", *filters, "--format", "{{.Name}}"], 30)
    for name in [x.strip() for x in (got.stdout or "").splitlines() if x.strip() in exact["volume"]] if got.returncode == 0 else []:
        users = run(["ps", "--filter", f"volume={name}", "--format", "{{.Names}}"], 30)
        if users.returncode == 0 and not (users.stdout or "").strip():
            run(["volume", "rm", "-f", name])
            removed.append(f"volume {name}")
    return removed


def remove_try_boxes(bot: str, install: str, build: str = "", *, docker: str = "", deadline: float | None = None,
                     runner: Callable[..., subprocess.CompletedProcess] = _run) -> list[str]:
    """D212: every container, network and volume of a native try's Docker box of THIS bot, found by Docker's own labels:
    BuildBot's, this bot's name, ``try=1``, and this bot's own random install id (``install_id``), so a bot whose folder
    has the same name never loses its boxes; with *build*, that build's only. Never by names or by what a Core remembered.
    An installed app's box (D199, no ``try`` label) and anything with no install id (made before install ids) are never
    touched here. No install id given: nothing is removed. *deadline*: a ``time.monotonic()`` past which it stops, each
    Docker call given only the time left. Returns what was removed."""
    import time
    if not install:
        return []
    docker = docker or allowlist.known_docker() or "docker"
    filters = ["--filter", f"label={docker_labels.OWNER}=1", "--filter", f"label={docker_labels.BOT}={docker_labels.clean(bot)}",
               "--filter", f"label={docker_labels.TRY}=1",
               "--filter", f"label={docker_labels.INSTALL}={docker_labels.clean(install)}"]
    if build:
        filters += ["--filter", f"label={docker_labels.BUILD}={docker_labels.clean(build)}"]
    removed: list[str] = []
    role = '\t{{.Label "%s"}}' % docker_labels.ROLE

    def left(cap: float) -> float:
        return cap if deadline is None else min(cap, deadline - time.monotonic())
    # D217: removal by the ID from the same label-filtered row (a volume's name is its ID), never by a name alone
    for kind, ls, rm in (("container", ["ps", "-a", *filters, "--format", "{{.ID}}\t{{.Names}}" + role], ["rm", "-f"]),
                         ("network", ["network", "ls", *filters, "--format", "{{.ID}}\t{{.Name}}" + role],
                          ["network", "rm"]),
                         ("volume", ["volume", "ls", *filters, "--format", "{{.Name}}\t{{.Name}}" + role],
                          ["volume", "rm", "-f"])):
        if left(30) <= 0:
            return removed
        try:
            got = runner([docker, *ls], timeout=left(30))
        except (OSError, subprocess.SubprocessError):
            return removed
        if got.returncode != 0:
            continue
        rows = [(x.split("\t") + ["", ""])[:3] for x in (got.stdout or "").splitlines() if x.strip()]
        # exact values only (D212): try=1 (the filter) AND a try box's own role, never an app's
        for ident, name in [(i.strip(), n.strip()) for i, n, r in rows if r.strip() in TRY_ROLES and i.strip()]:
            if left(60) <= 0:
                return removed
            try:
                runner([docker, *rm, ident], timeout=left(60))
                removed.append(f"{kind} {name}")
            except (OSError, subprocess.SubprocessError):
                pass
    return removed


def close(rec: Any) -> None:
    """The try ended: its box goes (no box: nothing)."""
    box = getattr(rec, "box", None)
    if box is not None:
        box.close()


def listens(rec: Any) -> dict:
    """``Trials.listens`` for a boxed try: where its servers listen, read inside the box. Its page reaches this computer
    only on the try's port, through the page gate (127.0.0.1 only), so nothing is ever exposed beyond it."""
    out: dict[str, Any] = {"port": rec.port, "own": None, "app_port": None, "exposed": [], "taken": [], "said": ""}
    box = rec.broker.box
    own: list[list[Any]] = []
    known = True
    lines: list[str] = []
    name = rec.cand.get("name") or "It"
    for srv in rec.broker.alive():
        got = box.listening(getattr(srv, "box", ""))
        if got is None:
            known = False
            continue
        if ("0.0.0.0", rec.port) in got:
            if ["127.0.0.1", rec.port] not in own:
                own.append(["127.0.0.1", rec.port])
            continue
        if ("127.0.0.1", rec.port) in got:
            lines.append(f"{name} listens on port {rec.port} only inside its Docker box (127.0.0.1 there), so its page "
                         "can't reach this computer. Start it on 0.0.0.0 (it gets HOST=0.0.0.0).")
        others = sorted({p for _a, p in got if p != rec.port})
        if others:
            lines.append(f"{name} listens on port {', '.join(map(str, others))} inside its Docker box, and only its "
                         f"port {rec.port} reaches this computer. Start it on port {rec.port} (it gets PORT).")
    if known:
        out["own"] = own
    out["said"] = " ".join(lines)
    return out


__all__ = ["BOX_PROMISED", "Box", "BoxError", "NODE_IMAGE", "PYTHON_IMAGE", "attach", "boxable", "close",
           "downloads_line", "engine", "hold_where", "listens", "mark", "wants_box"]
