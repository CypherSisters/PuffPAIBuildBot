"""Labels on every Docker thing BuildBot makes (D191), and ``puffpai docker list``.

Every container, network and named volume BuildBot's compose projects make, every image Compose builds for it, and the
wall's probe container carry::

    com.puffpai.buildbot=1
    com.puffpai.bot=<the bot's folder name>
    com.puffpai.package=<package id>
    com.puffpai.role=app|gate|page|probe|try     (try: the app's own services and images during a Toolsmith try, and
                                                  the containers and volumes of a native try's Docker box, D193)
    com.puffpai.try=1                            (only for what a try made; never on a volume, see below)
    com.puffpai.build=<build id>                 (D212: only on a native try's Docker box, so the build it is for can be
                                                  found and cleared from Docker itself after a Core that stopped hard)
    com.puffpai.install=<install id>             (D212: this bot's own random id, ``install_id``; every removal by label
                                                  needs it to match, so a bot never removes another's. Not on an app's
                                                  named Compose volumes: their labels never change, see below)

So a cleanup tool finds BuildBot's Docker items with one filter, ``label=com.puffpai.buildbot=1``, and never anything
else. Labels reach Compose only through the wall's override file (the app's own compose file is never edited) and reach
``docker run`` as separate ``--label`` arguments. Values are cleaned to letters, digits, dot, dash and underscore, so a
package id or bot name can never become an extra flag or a YAML key.

A named volume's labels are the app's set, the same for a try and an install, and never change: Compose 5.3.1 asks
"Recreate (data will be lost)?" for a volume whose labels differ from the file (with no terminal it answers No and
keeps the data). D217: a try's volumes are its own (project ``puffpai-try-<id>-<hex>``), never the installed app's
(``puffpai-<id>``); :func:`listing` tells them apart by Docker's project label, and says when a volume is the data of an
app that is no longer installed (Remove with "keep its data" leaves it; adding the same app again uses it). A volume
made before D191 keeps no BuildBot labels; Compose uses it as it is.

Not labelled (Docker can't): images Docker downloads as they are (the app's ``image:`` lines, the gate and probe
images), anonymous volumes, and Compose's own build cache. This module only lists; it never removes anything.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from typing import Any, Callable

OWNER = "com.puffpai.buildbot"
BOT = "com.puffpai.bot"
PACKAGE = "com.puffpai.package"
ROLE = "com.puffpai.role"
TRY = "com.puffpai.try"
BUILD = "com.puffpai.build"
INSTALL = "com.puffpai.install"
ROLES = ("app", "gate", "page", "probe", "try")
FILTER = f"label={OWNER}=1"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")

Runner = Callable[..., subprocess.CompletedProcess]


def clean(value: Any) -> str:
    """A label value that is only letters, digits, ``.``, ``_`` and ``-``, never starting with ``-``, at most 63."""
    out = _UNSAFE.sub("_", str(value or "")).lstrip("._-")[:63]
    return out or "unknown"


def labels(bot: Any, package: Any, role: str, *, trying: bool = False, build: Any = None,
           install: Any = None) -> dict[str, str]:
    """The one label set for a Docker thing BuildBot makes. *build*: a native try box's build id; *install*: this
    bot's install id (both D212)."""
    if role not in ROLES:
        raise ValueError(f"{role!r} is not a BuildBot Docker role.")
    out = {OWNER: "1", BOT: clean(bot), PACKAGE: clean(package), ROLE: role}
    if install:
        out[INSTALL] = clean(install)
    if trying:
        out[TRY] = "1"
    if trying and build:
        out[BUILD] = clean(build)
    return out


#: Every ``com.puffpai.*`` key BuildBot uses (D212): the wall writes each, so an app's compose project can set none.
KEYS = (OWNER, BOT, PACKAGE, ROLE, TRY, BUILD, INSTALL)


def full(bot: Any, package: Any, role: str, *, trying: bool = False, build: Any = None, install: Any = None) -> dict[str, str]:
    """D212: :func:`labels` with every key of :data:`KEYS` present, ``""`` where it does not apply (an installed app is
    no try and has no build), for the Docker wall's override: a value there replaces the project's own, so a compose
    project can never give its container ``com.puffpai.try=1`` or another bot's install id."""
    return {**dict.fromkeys(KEYS, ""), **labels(bot, package, role, trying=trying, build=build, install=install)}


def argv(found: dict[str, str]) -> list[str]:
    """``--label`` ``key=value`` pairs, each its own argument, for ``docker run`` / ``create`` / ``build``."""
    out: list[str] = []
    for key, value in found.items():
        out += ["--label", f"{key}={value}"]
    return out


def yaml_map(found: dict[str, str]) -> str:
    """A one-line YAML mapping (JSON-quoted keys and values) for the override file."""
    return "{" + ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in found.items()) + "}"


def _run(args: list[str], **kw: Any) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, capture_output=True, text=True, timeout=kw.pop("timeout", 60),
                          creationflags=flags, **kw)


_FIELDS = "\t".join('{{.Label "%s"}}' % k for k in (BOT, PACKAGE, ROLE, TRY, INSTALL))
NOT_INSTALLED = "Docker is not installed on this computer, so there is nothing to list."
NOT_RUNNING = "Docker is installed but not running, so nothing was listed. Start Docker and try again."
CLOSING = (f"These are BuildBot's: you can tell them apart from your other Docker items by the label {OWNER}=1. "
           "This list removed nothing.")


def _shown(text: str, keep: str = "") -> str:
    """What Docker said, as printable ASCII only (no control characters reach the terminal)."""
    return "".join(c if "!" <= c <= "~" or c in keep else "?" for c in text)[:120]


def _role(role: str, tried: str, install: str = "", mine: str = "") -> str:
    """Its role, and (D212) whose: "this bot" when its install id is this bot's, "from an older version" when it has
    none (made before install ids), else "another bot with this name"."""
    words = role + (", try" if tried == "1" and role != "try" else "")
    if mine:
        words += ", this bot" if install == mine else ", from an older version" if not install else ", another bot with this name"
    return words


def _rows(r: subprocess.CompletedProcess) -> list[list[str]]:
    return [line.split("\t") for line in (r.stdout or "").splitlines() if line.strip()]


#: D217: what a volume is, beyond its role, read from Docker's own project label.
TRY_VOLUME = "a try's, left after it ended"
KEPT_VOLUME = "data of an app that is not installed now; adding it again uses it"


def _volume_note(project: str, bot: str, pkg: str, me: str, installed: set[str] | None) -> str:
    if project.startswith("puffpai-try-"):
        return TRY_VOLUME
    if installed is not None and me and bot == me and project == f"puffpai-{pkg}" and pkg not in installed:
        return KEPT_VOLUME
    return ""


def listing(*, runner: Runner = _run, docker: str | None = None, install: str = "", bot: str = "",
            installed: set[str] | None = None) -> tuple[int, list[str]]:
    """``(exit code, lines)`` for ``puffpai docker list``: BuildBot's containers, images, networks and volumes,
    found by :data:`FILTER`, grouped by bot and package. Read-only: list and inspect calls only. *install*: this bot's
    install id, so each line says whose it is (D212). D217: *bot* (this bot's name) and *installed* (its installed
    package ids; None = not known, then nothing is called "not installed") say which volume is a removed app's kept
    data, and a try's volume left after it ended says so."""
    mine = clean(install) if install else ""
    me = clean(bot) if bot else ""
    docker = docker if docker is not None else shutil.which("docker")
    if not docker:
        return 1, [NOT_INSTALLED]
    items: list[tuple[str, str, str, str, str, str]] = []     # (bot, package, kind, name, detail, role)
    try:
        r = runner([docker, "ps", "-a", "--filter", FILTER, "--format", "{{.Names}}\t{{.State}}\t" + _FIELDS], timeout=30)
        if r.returncode != 0:
            return 1, [NOT_RUNNING]
        for row in _rows(r):
            name, state, bot, pkg, role, tried, inst = (row + [""] * 7)[:7]
            items.append((bot, pkg, "container", name, state, _role(role, tried, inst, mine)))
        r = runner([docker, "images", "--filter", FILTER, "--format", "{{.ID}}\t{{.Repository}}:{{.Tag}}\t{{.Size}}"],
                   timeout=30)
        images = _rows(r) if r.returncode == 0 else []
        if images:
            ids = [row[0] for row in images]
            fmt = "\t".join('{{index .Config.Labels "%s"}}' % k for k in (BOT, PACKAGE, ROLE, TRY, INSTALL))
            got = runner([docker, "image", "inspect", "--format", fmt, *ids], timeout=30)
            found = _rows(got) if got.returncode == 0 else []
            for i, row in enumerate(images):
                image_id, name, size = (row + [""] * 3)[:3]
                bot, pkg, role, tried, inst = ((found[i] if i < len(found) else []) + [""] * 5)[:5]
                items.append((bot, pkg, "image", name if not name.startswith("<none>") else image_id, size,
                              _role(role, tried, inst if inst != "<no value>" else "", mine)))
        for kind, sub in (("network", "network"), ("volume", "volume")):
            extra = '\t{{.Label "com.docker.compose.project"}}' if kind == "volume" else ""
            r = runner([docker, sub, "ls", "--filter", FILTER, "--format", "{{.Name}}\t" + _FIELDS + extra], timeout=30)
            for row in _rows(r) if r.returncode == 0 else []:
                name, owner, pkg, role, tried, inst, project = (row + [""] * 7)[:7]
                words = _role(role, tried, inst, mine)
                note = _volume_note(project.strip(), owner.strip(), pkg.strip(), me, installed) if kind == "volume" else ""
                items.append((owner, pkg, kind, name, "", f"{words}, {note}" if note else words))
    except (OSError, subprocess.SubprocessError):
        return 1, [NOT_RUNNING]
    if not items:
        return 0, ["BuildBot has no Docker items on this computer.", CLOSING]
    lines = [f"BuildBot's Docker items (found by the label {OWNER}=1):"]
    order = {"container": 0, "image": 1, "network": 2, "volume": 3}
    groups: dict[tuple[str, str], list] = {}
    for bot, pkg, kind, name, detail, role in items:
        groups.setdefault((_shown(bot) or "unknown", _shown(pkg) or "unknown"), []).append(
            (order[kind], kind, _shown(name), _shown(detail), _shown(role, ", ")))
    for (bot, pkg), rows in sorted(groups.items()):
        lines.append("")
        lines.append(f"Bot {bot}, package {pkg}:")
        for _o, kind, name, detail, role in sorted(rows):
            extra = "  ".join(x for x in (detail, f"({role})" if role else "") if x)
            lines.append(f"  {kind:<9}  {name}" + (f"  {extra}" if extra else ""))
    lines += ["", CLOSING]
    return 0, lines


#: D217: ``puffpai uninstall`` removes nothing in Docker; it says what is left and how to remove it.
LEFT_LINE = "These Docker parts of your bot are still on this computer: {items}."
REMOVE_LINE = "Remove them with: {commands}"
VOLUME_WARNING = "A volume holds an app's data: removing it deletes that data."
LEFT_UNKNOWN = ("Docker did not answer, so this bot's Docker parts were not listed. To see them later: "
                "docker ps -a --filter label=com.puffpai.bot={bot} (and the same filter on docker network ls and "
                "docker volume ls).")


def owned(bot: Any, install: str = "", *, runner: Runner = _run, docker: str | None = None) -> dict[str, list[str]] | None:
    """D217: read-only. This bot's own containers, networks and volumes: BuildBot's label, this bot's name, and this
    bot's install id or none at all (made before install ids, and an app's named volumes, which carry none). Another
    bot's install id is never listed. None: Docker is here and did not answer. ``{}``: no Docker program."""
    docker = docker if docker is not None else shutil.which("docker")
    if not docker:
        return {}
    mine = clean(install) if install else ""
    out: dict[str, list[str]] = {"container": [], "network": [], "volume": []}
    filt = ["--filter", FILTER, "--filter", f"label={BOT}={clean(bot)}"]
    for kind, args in (("container", ["ps", "-a", *filt, "--format", '{{.Names}}\t{{.Label "%s"}}' % INSTALL]),
                       ("network", ["network", "ls", *filt, "--format", '{{.Name}}\t{{.Label "%s"}}' % INSTALL]),
                       ("volume", ["volume", "ls", *filt, "--format", '{{.Name}}\t{{.Label "%s"}}' % INSTALL])):
        try:
            r = runner([docker, *args], timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0:
            return None
        for row in _rows(r):
            name, inst = (row + ["", ""])[:2]
            if inst.strip() in ("", mine) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}", name.strip()):
                out[kind].append(name.strip())
    return {k: sorted(set(v)) for k, v in out.items() if v}


def left_lines(found: dict[str, list[str]] | None, bot: Any) -> list[str]:
    """What ``puffpai uninstall`` says about Docker: nothing when nothing is left."""
    if found is None:
        return [LEFT_UNKNOWN.format(bot=clean(bot))]
    if not found:
        return []
    items = "; ".join(f"{kind}s {', '.join(names)}" for kind, names in found.items())
    cmds = []
    if found.get("container"):
        cmds.append("docker rm -f " + " ".join(found["container"]))
    if found.get("network"):
        cmds.append("docker network rm " + " ".join(found["network"]))
    if found.get("volume"):
        cmds.append("docker volume rm " + " ".join(found["volume"]))
    lines = [LEFT_LINE.format(items=items), REMOVE_LINE.format(commands="; ".join(cmds))]
    if found.get("volume"):
        lines.append(VOLUME_WARNING)
    return lines


__all__ = ["BOT", "BUILD", "CLOSING", "LEFT_LINE", "REMOVE_LINE", "left_lines", "owned", "FILTER", "INSTALL", "OWNER", "PACKAGE", "ROLE", "ROLES", "TRY", "argv", "clean", "labels",
           "listing", "yaml_map", "full", "KEYS"]
