"""D217: a Docker Compose TRY never reads, mounts or removes a Docker volume it did not create itself in this try.

Why: an installed compose app runs as project ``puffpai-<id>``, so its named volumes are ``puffpai-<id>_<name>``, and
removing the app (Steward's ``down``, never ``-v``) leaves them, holding her data. A try used the same project name, so
a later try that resolved to the same id could read that data, and its ``down -v`` (D214) deleted it.

What holds now:
- every compose try gets a project of its own that no installed app can have, chosen by the Core:
  ``puffpai-try-<pkg id>-<8 random hex>`` (:func:`try_project`; ``packages.manifest`` refuses an id starting ``try-``).
  Every compose call of that try uses it, so a try never sees an app's leftover volume;
- before the try's first compose call the Core records the names of the Docker volumes that exist then (``before``), on
  the try's record and in :class:`Ledger` (the Core's own file, so a Core that stops hard still knows);
- at the try's end (:func:`take_down_containers`, then Compose ``down`` with no ``-v``, then :func:`finish`): its
  containers go with their anonymous volumes (``docker rm -f -v``, by its project label), its networks go, and a named
  volume goes only when ALL hold: not in ``before``; Docker's label ``com.docker.compose.project`` is exactly this try's
  project; it carries BuildBot's own label (the wall writes it on every named volume); no other bot's install id; and
  no container uses it. ``before`` missing (Docker did not list volumes, an older record): no named volume goes;
- every call here does nothing for a project name that is not a try's (:func:`is_try_project`).

Removing an INSTALLED app (:func:`app_volumes`): its own named volumes are found by Docker's project label
``puffpai-<id>`` AND BuildBot's labels for this bot and this package (and this bot's install id when one is there), never
by a name pattern; one any container uses is never removed. A volume with no BuildBot label (made before D191, or by
anything else, such as her own ``puffpai-business`` stack) is never one.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from . import docker_labels

logger = logging.getLogger(__name__)

#: The owner's words when a compose file points at a volume that is not its own (the zone check and the Docker wall).
NOT_OWN_TRY = "This app's Docker file asks for a storage volume that is not its own, so it was not tried."
NOT_OWN_APP = "This app's Docker file asks for a storage volume that is not its own, so it was not started."

TRY_PREFIX = "puffpai-try-"
PROJECT = "com.docker.compose.project"
_TRY = re.compile(r"^puffpai-try-[a-z][a-z0-9_-]{1,39}-[0-9a-f]{8}$")
_ID = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
_VOLUME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,254}$")
LEDGER = "compose_tries.json"

Runner = Callable[..., subprocess.CompletedProcess]


def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess:
    """The Core's own ``docker`` call: one argument list, no shell, no window, and (D217) only :func:`docker_env`."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = kw.pop("env", None)
    return subprocess.run(argv, capture_output=True, text=True, timeout=kw.pop("timeout", 60), creationflags=flags,
                          env=env if env is not None else docker_env(), **kw)


def _call(runner: Runner, docker: str, args: list[str], timeout: float = 60) -> subprocess.CompletedProcess | None:
    try:
        r = runner([docker or "docker", *args], timeout=timeout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r if isinstance(r, subprocess.CompletedProcess) else None


def _lines(r: subprocess.CompletedProcess | None) -> list[str] | None:
    if r is None or r.returncode != 0:
        return None
    return [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]


# -- names ------------------------------------------------------------------------------------------------------------

def try_project(pkg_id: str) -> str:
    """A compose try's own project: ``puffpai-try-<pkg id>-<8 random hex>``, chosen by the Core, never by a model."""
    if not _ID.match(str(pkg_id or "")):
        raise ValueError(f"{pkg_id!r} is not a package id.")
    return f"{TRY_PREFIX}{pkg_id}-{secrets.token_hex(4)}"


def is_try_project(name: Any) -> bool:
    return isinstance(name, str) and bool(_TRY.match(name))


def app_project(pkg_id: str) -> str:
    """An installed compose app's project (Steward's start and stop)."""
    return f"puffpai-{pkg_id}"


#: D217: environment settings that would point compose or docker at another project, file, profile, env file, engine or
#: context than the Core chose. Taken out of every environment the Core gives docker for a compose app or try.
_DOCKER_ENV = re.compile(r"^(?:COMPOSE_[A-Z0-9_]*|DOCKER_HOST|DOCKER_CONTEXT|DOCKER_CONFIG|DOCKER_TLS_VERIFY|"
                         r"DOCKER_CERT_PATH|DOCKER_API_VERSION|DOCKER_DEFAULT_PLATFORM|BUILDX_BUILDER)$", re.I)


def clean_env(env: dict | None) -> dict:
    """*env* without the settings in :data:`_DOCKER_ENV`."""
    return {k: v for k, v in (env or {}).items() if not _DOCKER_ENV.match(str(k))}


#: D217 (round five): what a TRY's compose file is interpolated with (``${X}`` in build args, environment, anything):
#: only what the docker program itself needs to run here, never the rest of her environment (a key she keeps there).
_SYSTEM_ENV = frozenset({"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
                         "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
                         "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "LANG", "LC_ALL",
                         "XDG_RUNTIME_DIR", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS"})


def minimal_env(env: dict | None) -> dict:
    """*env* with only :data:`_SYSTEM_ENV` (by name, any case), and none of :func:`clean_env`'s settings."""
    return clean_env({k: v for k, v in (env or {}).items() if str(k).upper() in _SYSTEM_ENV})


def docker_env(extra: dict | None = None, base: dict | None = None) -> dict:
    """D217 (round six): the environment of EVERY ``docker`` process the Core starts for a compose try, a try's box, an
    installed compose app or a boxed app: only :data:`_SYSTEM_ENV` from the Core's own (*base*, else ``os.environ``),
    plus the Core's own explicit values for that call (*extra*: the try's Bridge proxy, an app's ``PUFFPAI_PORT``,
    ``PUFFPAI_DATA``, ``PUFFPAI_API``). Never another of her variables (a token or key she keeps there): compose copies
    a variable a file or ``-e NAME`` names without a value from this environment, and ``${X}`` reads it."""
    return clean_env({**minimal_env(os.environ if base is None else base), **(extra or {})})


_DRIVE = re.compile(r"^[A-Za-z]:(?:[\\/]|$)")
_SHORT = re.compile(r"^([A-Za-z]:[\\/][^:]*|[^:]+)(?::|$)")


def _path_like(src: str) -> bool:
    return src.startswith((".", "~", "/", "\\")) or bool(_DRIVE.match(src))


def not_own(model: dict, *, project: str | None = None, fill: Callable[[str], str] | None = None) -> bool:
    """Rule 3: does this compose model ask for a storage volume that is not its own? True for: a top-level volume that
    is ``external`` (true or a mapping), uses another driver, or has ``driver_opts`` with a device of its own (a host
    folder or a network share); one with a ``name`` (the file as written, *project* None), or, on Docker's resolved
    model (*project*: the project ``config`` was run with), a name that is not ``<project>_<key>``; a service volume
    naming a volume this file does not declare (*fill* puts in ``${X}``; one it can't is not declared); and
    ``volumes_from`` anything but a service of this file (``container:<name>`` reads another container's volumes)."""
    fill = fill or (lambda s: s)
    vols = model.get("volumes")
    if vols is not None and not isinstance(vols, dict):
        return True
    declared = {str(k) for k in (vols or {})}
    for key, v in (vols or {}).items():
        if not isinstance(v, dict):
            continue
        if v.get("external") not in (None, False) or str(v.get("driver") or "local") != "local":
            return True
        if "name" in v and (project is None or v.get("name") != f"{project}_{key}"):
            return True
        if v.get("driver_opts") not in (None, {}):
            return True                     # D217 (round seven): any driver_opts (overlay, cifs, a device...) refused
    services = model.get("services") if isinstance(model.get("services"), dict) else {}
    for svc in services.values():
        if not isinstance(svc, dict):
            continue
        for f in svc.get("volumes_from") or []:
            if not isinstance(f, str) or f.split(":")[0] not in services:
                return True
        for v in svc.get("volumes") or []:
            if isinstance(v, str):
                v = str(fill(v))                        # interpolated first, as Compose does (${X:-d} has a ":")
                if ":" not in v:
                    continue                            # a container path alone: an anonymous volume
                m = _SHORT.match(v)
                src = m.group(1) if m else ""
                if "${" in src or "$" in src:
                    return True                         # a name it can't put in counts as not declared
            elif isinstance(v, dict) and str(v.get("type") or "volume") == "volume":
                src = str(v.get("source") or "")
            else:
                continue                                # a bind (judged by the bind rules), tmpfs, npipe, image
            src = str(fill(src)) if src else ""
            if src and not _path_like(src) and src not in declared:
                return True
    return False


#: D217 (item 2): her words when a compose file reaches into another container, project or this computer's settings.
REACHES_TRY = ("This app's Docker file reaches into another container, another project or this computer's own settings "
               "({what}), so it was not tried.")
REACHES_APP = ("This app's Docker file reaches into another container, another project or this computer's own settings "
               "({what}), so it was not started.")
#: A try runs only under the project name the Core gives it.
OWN_NAME_TRY = "This app's Docker file sets its own project name, and a try runs only under the name BuildBot gives it, so it was not tried."
_LOOSE = re.compile(r"(?i)^(?:seccomp[:=]unconfined|apparmor[:=]unconfined|label[:=]disable|"
                    r"no-new-privileges[:=]false|systempaths[:=]unconfined)$")


def _inside(path: str, folder: Path | str | None) -> bool:
    if os.name == "nt" and re.match(r"^[/\\]", str(path)):
        # D217 (rounds seven, eight): /x on Windows is a place in Docker's own machine, and //host/x is a share:
        # outside, and never looked up (realpath of a share would make Windows contact the host it names)
        return False
    if folder is None:
        return not os.path.isabs(path) and ".." not in Path(path).parts
    root = os.path.normcase(os.path.realpath(str(folder)))
    try:
        real = os.path.normcase(os.path.realpath(path if os.path.isabs(path) else os.path.join(str(folder), path)))
    except (OSError, ValueError):
        return False
    return real == root or real.startswith(root + os.sep)


def _gpu(dev: Any) -> bool:
    """A ``deploy.resources.reservations.devices`` entry that reserves a GPU: its capabilities name ``gpu``, or its
    driver is ``nvidia`` with no capability other than gpu-related ones."""
    if not isinstance(dev, dict):
        return False
    caps = {str(c).lower() for c in (dev.get("capabilities") or [])}
    if "gpu" in caps:
        return True
    return str(dev.get("driver") or "").lower() == "nvidia" and caps <= {"gpu", "compute", "utility", "graphics", "video"}


def reaches_out(model: dict, *, project: str | None = None, folder: Path | str | None = None,
                trying: bool = False) -> tuple[list[str], list[str]]:
    """D217 (item 2): ``(refused, floor)`` for a compose model (as written, or Docker's resolved one with *project*):
    what reaches another container, another project or this computer's own settings. *refused* always refuses; *floor*
    needs the owner's floor-level Yes (no card for it is built, so it refuses too). Never loosens the wall's own
    rules (``docker_wall.check`` keeps network_mode, privileged, the host namespaces, devices, caps and binds)."""
    refused: list[str] = []
    floor: list[str] = []
    services = model.get("services") if isinstance(model.get("services"), dict) else {}
    names = set(services)
    for name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        name_set = str(svc.get("container_name") or "")
        if name_set and not trying and name_set.startswith(OWN_PREFIXES):
            # D217 (round five): container names are computer-wide; an installed app takes none of BuildBot's own (a
            # name another container has is refused by Docker itself). D217 (round nine): a try's is dropped by the
            # wall instead (its containers get the names of its random project), so it is not refused here
            refused.append(f"{name}: container_name {name_set[:60]}")
        if svc.get("volumes_from"):
            refused.append(f"{name}: volumes_from")
        for key in ("pid", "ipc", "uts", "userns_mode", "cgroup"):
            v = str(svc.get(key) or "")
            if v.startswith(("container:", "service:")):
                refused.append(f"{name}: {key} {v[:60]}")
        if svc.get("cgroup_parent"):
            refused.append(f"{name}: cgroup_parent")
        if svc.get("external_links"):
            refused.append(f"{name}: external_links")
        links = svc.get("links") or []
        for link in links if isinstance(links, list) else list(links):
            if str(link).split(":")[0] not in names:
                refused.append(f"{name}: links {str(link)[:60]}")
        # D217 (round nine): extra_hosts (host-gateway too) are no longer refused: the wall resets every service's
        # extra_hosts (and a build's never names this computer, D214), and the job line says so
        opts = svc.get("security_opt") or []
        if any(_LOOSE.match(str(o).strip()) for o in opts):
            refused.append(f"{name}: security_opt that loosens")
        # D217 (round nine): sysctls are judged by the closed list (net.* only, compose_keys)
        # runc and nvidia as base allowed (the GPU runtime a local-AI app needs); any other runtime is refused
        if str(svc.get("runtime") or "runc") not in ("runc", "nvidia"):
            refused.append(f"{name}: runtime {str(svc.get('runtime'))[:40]}")
        if svc.get("device_cgroup_rules"):
            floor.append(f"{name}: device_cgroup_rules")
        # The lead's decision: a GPU reservation (``gpus``, or a reserved device that is a GPU) passes as on base: it
        # reaches no data of hers, and refusing it loses the apps a local-AI owner wants. Any other reserved device
        # is a floor item, like ``devices``.
        res = ((svc.get("deploy") or {}).get("resources") or {}) if isinstance(svc.get("deploy"), dict) else {}
        reserved = ((res.get("reservations") or {}) if isinstance(res, dict) else {}).get("devices") or []
        for dev in reserved if isinstance(reserved, list) else [reserved]:
            if not _gpu(dev):
                floor.append(f"{name}: a reserved device that is not a GPU")
                break
    nets = model.get("networks") if isinstance(model.get("networks"), dict) else {}
    for key, n in nets.items():
        n = n if isinstance(n, dict) else {}
        if n.get("external") not in (None, False) or ("name" in n and (project is None or n.get("name") != f"{project}_{key}")):
            refused.append(f"network {key}")
        if str(n.get("driver") or "bridge") not in ("bridge", "overlay"):
            refused.append(f"network {key}: driver {str(n.get('driver'))[:30]}")
    for top in ("configs", "secrets"):
        block = model.get(top) if isinstance(model.get(top), dict) else {}
        for key, c in block.items():
            c = c if isinstance(c, dict) else {}
            if c.get("external") not in (None, False) or c.get("environment"):
                refused.append(f"{top} {key}")
            elif c.get("file") and not _inside(str(c["file"]), folder):
                refused.append(f"{top} {key}: a file outside the app's folder")
    return refused, floor


#: D217 (round five): her words when a build reads from a folder that is not the app's own.
BUILD_OUTSIDE_TRY = "This app's Docker file builds from a folder that is not its own ({what}), so it was not tried."
BUILD_OUTSIDE_APP = "This app's Docker file builds from a folder that is not its own ({what}), so it was not started."
_REMOTE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://|git@|github\.com/|gitlab\.com/|bitbucket\.org/)")
#: Container names BuildBot gives its own things (a try's own may not take one, nor an installed app's).
OWN_PREFIXES = ("pp-", "ppbox-", "ppapp-", "puffpai-")


def _remote(value: str) -> bool:
    return bool(_REMOTE.match(value)) or value.endswith(".git")


def _cache_ok(entry: Any, folder: Path | str | None) -> bool:
    """A ``cache_from`` entry a build may use: a plain image reference or ``type=registry`` (a download, as an image
    is), or ``type=local,src=`` inside the app's folder. Anything else (gha, s3, azblob, a local folder outside) no."""
    text = str(entry or "").strip()
    if "=" not in text:
        return bool(text) and not text.startswith(("/", "\\", ".")) and not _DRIVE.match(text)
    kv = dict(part.split("=", 1) for part in text.split(",") if "=" in part)
    kind = kv.get("type", "")
    if kind == "registry":
        return True
    if kind == "local":
        src = kv.get("src") or kv.get("source") or ""
        return bool(src) and _inside(src if os.path.isabs(src) or folder is None else os.path.join(str(folder), src),
                                     folder)
    return False


def build_reaches(model: dict, folder: Path | str | None, *, fill: Callable[[str], str] | None = None) \
        -> tuple[list[str], list[str]]:
    """D217 (round five): ``(outside, other)`` for every place a build can read from. *outside*: a ``build.context``,
    a local ``additional_contexts`` value (also ``oci-layout://``), a ``dockerfile`` outside the context, or a
    ``cache_from`` local folder, that is not inside the app's own *folder* (real path, through any link, as binds are
    judged). *other*: a context downloaded by the build itself (a URL or git, which goes around the Bridge and the
    card can't name), ``service:`` of a service not in this file, ``secrets``, ``ssh``, ``entitlements``,
    ``privileged`` and any ``cache_to`` (it uploads). ``docker-image://`` counts as an image (the D183 card names its
    registry); ``dockerfile_inline``, ``args``, ``target``, ``labels``, ``platforms``, ``tags``, ``shm_size``,
    ``ulimits``, ``pull`` and ``no_cache`` are fine. *fill* puts in ``${X}`` on a file as written."""
    fill = fill or (lambda s: s)
    outside: list[str] = []
    other: list[str] = []
    services = model.get("services") if isinstance(model.get("services"), dict) else {}
    root = str(folder) if folder is not None else None

    def at(path: str, base: str | None) -> str:
        return path if os.path.isabs(path) or _DRIVE.match(path) or base is None else os.path.join(base, path)
    for name, svc in services.items():
        b = svc.get("build") if isinstance(svc, dict) else None
        if b is None:
            continue
        if isinstance(b, str):
            b = {"context": b}
        if not isinstance(b, dict):
            other.append(f"{name}: build")
            continue
        ctx = str(fill(str(b.get("context") or ".")))
        ctx_path = None
        if _remote(ctx):
            other.append(f"{name}: build from a download ({ctx[:60]})")
        elif not _inside(at(ctx, root), folder):
            outside.append(f"{name}: build context {ctx[:80]}")
        else:
            ctx_path = at(ctx, root)
        dockerfile = b.get("dockerfile")
        if dockerfile and ctx_path is not None:
            df = str(fill(str(dockerfile)))
            if not _inside(at(df, ctx_path), ctx_path):
                outside.append(f"{name}: build dockerfile {df[:80]}")
        extra = b.get("additional_contexts") or {}
        pairs = extra.items() if isinstance(extra, dict) else [tuple((str(x).split("=", 1) + [""])[:2]) for x in extra]
        for key, value in pairs:
            v = str(fill(str(value)))
            if v.startswith("docker-image://"):
                continue                                       # an image: the registry rule (D183's card)
            if v.startswith("service:"):
                if v[len("service:"):] not in services:
                    other.append(f"{name}: build context {key} from {v[:60]}")
                continue
            if v.startswith("oci-layout://"):
                v = v[len("oci-layout://"):].split("@", 1)[0]      # its folder, without @digest or :tag
                cut = v.rfind(":")
                if cut > max(v.rfind("/"), v.rfind("\\"), 1):
                    v = v[:cut]
            elif _remote(v):
                other.append(f"{name}: build context {key} from a download ({v[:60]})")
                continue
            if not _inside(at(v, root), folder):
                outside.append(f"{name}: build context {key} {v[:80]}")
        for key, words in (("secrets", "build secrets"), ("ssh", "build ssh"), ("entitlements", "build entitlements"),
                           ("privileged", "a privileged build"), ("cache_to", "build cache_to")):
            if b.get(key):
                other.append(f"{name}: {words}")
        for entry in b.get("cache_from") or []:
            if not _cache_ok(fill(str(entry)), folder):
                (outside if "type=local" in str(entry) else other).append(f"{name}: build cache_from {str(entry)[:60]}")
    return outside, other


def volume_names(runner: Runner, docker: str) -> list[str] | None:
    """The names of every Docker volume here now, or None when Docker did not list them."""
    got = _lines(_call(runner, docker, ["volume", "ls", "--format", "{{.Name}}"], 30))
    return None if got is None else sorted({n for n in got if _VOLUME.match(n)})


def _labels(runner: Runner, docker: str, name: str) -> dict | None:
    r = _call(runner, docker, ["volume", "inspect", "--format", "{{json .Labels}}", name], 30)
    if r is None or r.returncode != 0:
        return None
    try:
        got = json.loads((r.stdout or "").strip() or "null")
    except ValueError:
        return None
    return got if isinstance(got, dict) else {}


def in_use(runner: Runner, docker: str, name: str) -> bool:
    """True when any container (running or not) uses volume *name*, or when Docker can't say."""
    got = _lines(_call(runner, docker, ["ps", "-a", "-q", "--filter", f"volume={name}"], 30))
    return got is None or bool(got)


# -- a try's end ------------------------------------------------------------------------------------------------------

def take_down_containers(runner: Runner, docker: str, project: str) -> list[str]:
    """Every container of the try's project goes, with its anonymous volumes (``rm -f -v``; a named volume is never
    removed by this). Only for a try's project."""
    if not is_try_project(project):
        return []
    ids = _lines(_call(runner, docker, ["ps", "-a", "-q", "--filter", f"label={PROJECT}={project}"], 30)) or []
    ids = [i for i in ids if re.fullmatch(r"[0-9a-f]{6,64}", i)]
    if not ids:
        return []
    # Its anonymous volumes (Docker names them with 64 hex; rule 3 leaves a try no other volume but <project>_<key>),
    # read first: one Docker has not removed yet after ``rm -v`` goes too, when no container uses it.
    got = _lines(_call(runner, docker, ["inspect", "--format",
                                        '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}} {{end}}{{end}}', *ids], 30))
    anon = sorted({n for line in got or [] for n in line.split() if re.fullmatch(r"[0-9a-f]{64}", n)})
    _call(runner, docker, ["rm", "-f", "-v", *ids], 120)
    out = [f"container {i}" for i in ids]
    for name in anon:
        if _labels(runner, docker, name) is not None and not in_use(runner, docker, name):
            r = _call(runner, docker, ["volume", "rm", name], 60)
            if r is not None and r.returncode == 0:
                out.append(f"volume {name}")
    return out


def remove_one_offs(runner: Runner, docker: str, project: str) -> list[str]:
    """D217 (round five): the try's one-off containers (``compose run``) still there once its command returned (it
    ended, or the Core's time limit stopped the docker program while its container ran on): removed by their IDs,
    found by the try's own project label AND Compose's one-off label. Only for a try's project."""
    if not is_try_project(project):
        return []
    ids = _lines(_call(runner, docker, ["ps", "-a", "-q", "--filter", f"label={PROJECT}={project}",
                                        "--filter", "label=com.docker.compose.oneoff=True"], 30)) or []
    ids = [i for i in ids if re.fullmatch(r"[0-9a-f]{6,64}", i)]
    if ids:
        _call(runner, docker, ["rm", "-f", "-v", *ids], 120)
    return ids


#: D217 (round seven): her words when the name BuildBot would build an image under is taken by an image it did not
#: build for this app (never overwritten), or a try names a local image that was never downloaded.
IMAGE_TAKEN_TRY = ("Docker already has an image named {name} that BuildBot did not build for this app, so this was not "
                   "tried and that image was not changed.")
IMAGE_TAKEN_APP = ("Docker already has an image named {name} that BuildBot did not build for {app}, so {app} was not "
                   "{done} and that image was not changed.")
IMAGE_LOCAL_TRY = ("Docker has an image named {name} that was made on this computer, not downloaded, and BuildBot did "
                   "not make it for this try, so a try does not run it.")
IMAGE_UNKNOWN = "Docker did not say whether the image {name} is BuildBot's, so nothing was run."

def image_owner(runner: Runner, docker: str, name: str, bot: str, pkg: str, install: str = "", *,
                trying: bool) -> str:
    """Who an image *name* here is: ``"absent"``; ``"ours"`` (BuildBot's labels for this bot and package, no install id
    or this bot's own (as for volumes, D212), and a try's mark exactly when *trying*); ``"pulled"`` (not ours,
    downloaded from a registry: the engine's ``Identity`` says Pull and not Build, or with no Identity, a RepoDigest);
    ``"theirs"`` (not ours, made on this computer); ``"unknown"`` when Docker did not answer (callers refuse)."""
    fmt = "{{json .Config.Labels}}\t{{json .RepoDigests}}"
    r = _call(runner, docker, ["image", "inspect", "--format", fmt + "\t{{json .Identity}}", name], 30)
    if r is not None and r.returncode != 0 and "no such image" not in ((r.stderr or "") + (r.stdout or "")).lower():
        r = _call(runner, docker, ["image", "inspect", "--format", fmt, name], 30)    # an engine with no Identity
    if r is None:
        return "unknown"
    if r.returncode != 0:
        return "absent" if "no such image" in ((r.stderr or "") + (r.stdout or "")).lower() else "unknown"
    if not (r.stdout or "").strip():
        return "unknown"                                # Docker always prints the labels it was asked for
    try:
        parts = (r.stdout or "").strip().split("\t")
        labels = json.loads(parts[0] or "null") or {}
        digests = json.loads(parts[1] if len(parts) > 1 else "null") or []
        identity = json.loads(parts[2] if len(parts) > 2 else "null")
    except ValueError:
        return "unknown"
    # D217 (round eight): with Docker's containerd image store a build made here has a RepoDigest of its own too, so
    # the engine's own record of where the image came from decides: built here ("Build") is not a download
    if isinstance(identity, dict):
        digests = digests if identity.get("Pull") and not identity.get("Build") else []
    clean = docker_labels.clean
    ours = (labels.get(docker_labels.OWNER) == "1" and labels.get(docker_labels.BOT) == clean(bot)
            and labels.get(docker_labels.PACKAGE) == clean(pkg)
            and str(labels.get(docker_labels.INSTALL) or "") in ("", clean(install) if install else "")
            and (labels.get(docker_labels.TRY) == "1") == trying)
    return "ours" if ours else ("pulled" if digests else "theirs")


def remove_try_images(runner: Runner, docker: str, project: str, install: str = "") -> list[str]:
    """D217 (round seven): at a try's end, the images it built: named ``<project>-<service>`` (the wall names them so)
    AND carrying BuildBot's label, a try's mark and this bot's install id. Removed by that name, never forced, so an
    image another name also points at stays. Only for a try's project."""
    if not is_try_project(project):
        return []
    refs = _lines(_call(runner, docker, ["image", "ls", "--filter", f"reference={project}-*", "--format",
                                         "{{.Repository}}:{{.Tag}}\t{{.ID}}"], 30)) or []
    mine = docker_labels.clean(install) if install else ""
    out = []
    for row in refs:
        ref, _tab, image_id = row.partition("\t")
        if not ref.startswith(project + "-"):
            continue
        r = _call(runner, docker, ["image", "inspect", "--format", "{{json .Config.Labels}}", image_id or ref], 30)
        try:
            labels = json.loads((r.stdout or "null").strip()) or {} if r is not None and r.returncode == 0 else None
        except ValueError:
            labels = None
        if not labels or labels.get(docker_labels.OWNER) != "1" or labels.get(docker_labels.TRY) != "1" \
                or str(labels.get(docker_labels.INSTALL) or "") not in ("", mine):
            continue
        got = _call(runner, docker, ["image", "rm", ref], 120)
        if got is not None and got.returncode == 0:
            out.append(f"image {ref}")
    return out


def finish(runner: Runner, docker: str, project: str, before: Iterable[str] | None, install: str = "") -> tuple[list[str], bool]:
    """After the containers went: the try project's networks, then only the named volumes it made itself (the rule in
    the module text). ``(removed, settled)``; *settled* False when Docker did not answer (try again later)."""
    if not is_try_project(project):
        return [], True
    removed: list[str] = []
    nets = _lines(_call(runner, docker, ["network", "ls", "-q", "--filter", f"label={PROJECT}={project}"], 30))
    for n in nets or []:
        if re.fullmatch(r"[0-9a-f]{6,64}", n):
            r = _call(runner, docker, ["network", "rm", n], 30)
            if r is not None and r.returncode == 0:
                removed.append(f"network {n}")
    if before is None:
        return removed, nets is not None            # no record of what was there before: no named volume goes
    seen = set(before)
    mine = docker_labels.clean(install) if install else ""
    names = _lines(_call(runner, docker, ["volume", "ls", "--filter", f"label={PROJECT}={project}",
                                          "--format", "{{.Name}}"], 30))
    for name in names or []:
        if not _VOLUME.match(name) or name in seen:
            continue
        labels = _labels(runner, docker, name)
        if labels is None or labels.get(PROJECT) != project or labels.get(docker_labels.OWNER) != "1":
            continue
        if str(labels.get(docker_labels.INSTALL) or "") not in ("", mine):
            continue                                    # another bot's
        if in_use(runner, docker, name):
            continue
        r = _call(runner, docker, ["volume", "rm", name], 60)
        if r is not None and r.returncode == 0:
            removed.append(f"volume {name}")
    return removed, nets is not None and names is not None


# -- the Core's record of compose tries (survives a hard stop) --------------------------------------------------------

class Ledger:
    """``<state>\\toolsmith\\compose_tries.json``: ``{project: {before, build, at}}`` for every compose try whose end has
    not finished. Written by the Core only; never sent to Toolsmith (volume names are hers)."""

    _lock = threading.Lock()

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if is_try_project(k) and isinstance(v, dict)} if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)

    def entries(self) -> dict:
        with self._lock:
            return self._read()

    def add(self, project: str, before: list[str] | None, build: str) -> None:
        if not is_try_project(project):
            return
        with self._lock:
            data = self._read()
            data[project] = {"before": before, "build": str(build or ""),
                             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            self._write(data)

    def drop(self, project: str) -> None:
        with self._lock:
            data = self._read()
            if data.pop(project, None) is not None:
                self._write(data)


def sweep(ledger: Ledger, runner: Runner, docker: str, install: str, *, build: str = "", live: Iterable[str] = (),
          deadline: float | None = None) -> list[str]:
    """Compose tries the Core recorded and did not finish ending (a Core that stopped hard, Docker not answering): each
    goes by the same rule as a try's end. *build*: only that build's; *live*: projects of tries still open (never
    touched). An entry stays when Docker did not answer, for the next sweep."""
    removed: list[str] = []
    skip = set(live)
    for project, entry in sorted(ledger.entries().items()):
        if project in skip or (build and entry.get("build") != build):
            continue
        if deadline is not None and time.monotonic() >= deadline:
            break
        before = entry.get("before")
        before = [str(x) for x in before] if isinstance(before, list) else None
        removed += take_down_containers(runner, docker, project)
        got, settled = finish(runner, docker, project, before, install)
        removed += got
        removed += remove_try_images(runner, docker, project, install)     # D217 (round seven)
        if settled:
            try:
                ledger.drop(project)
            except OSError:
                logger.warning("the record of compose try %s could not be cleared", project)
    return removed


# -- an installed app never joins a Docker project it does not own ----------------------------------------------------

#: Her words when ``puffpai-<id>`` is used by something that is not this app. *done*: "started", "added", "set up", ...
TAKEN = ("Something else on this computer already uses the Docker name puffpai-{id}, and it is not this app. So {app} "
         "was not {done}, and nothing of the other one was touched.")
TAKEN_REMOVE = ("Something else on this computer already uses the Docker name puffpai-{id}, and it is not this app, so "
                "its Docker parts were left alone.")
SILENT = ("Docker did not answer, so BuildBot could not check that the Docker name puffpai-{id} is this app's alone. So "
          "{app} was not {done}.")
_OWN_FIELDS = "\t".join('{{.Label "%s"}}' % k for k in
                        (docker_labels.OWNER, docker_labels.BOT, docker_labels.PACKAGE, docker_labels.INSTALL, PROJECT))


#: D217 (item 5): an installed app whose Docker items carry no BuildBot label at all (an app installed before D191 has
#: only Compose's own labels): they can't be told from someone else's project, so they are left alone, in these words.
CANT_TELL = ("BuildBot can't tell whether the Docker storage named puffpai-{id} belongs to {app} or to something else on "
             "this computer, so it left it alone. To give it to {app}, run: puffpai docker adopt {id}")


def foreign_items(runner: Runner, docker: str, pkg_id: str, bot: str, install: str = "",
                  adopted: Iterable[tuple[str, str, str]] = ()) -> list[dict] | None:
    """Read-only (list and inspect calls only). What uses the Docker name ``puffpai-<id>`` and is NOT this app, one dict
    each (``kind``, ``name``, ``id``, ``buildbot``: it carries BuildBot's own label, ``running``, ``created``): every
    container, network and volume carrying ``com.docker.compose.project=puffpai-<id>`` that lacks BuildBot's labels for
    this bot and this package, or carries another bot's install id (one with no install id, made before install ids, is
    still this app's); and a volume NAMED ``puffpai-<id>_<key>`` that has no BuildBot label at all (a hand-made one, or
    another project's that took that name). An item she gave to this app with ``puffpai docker adopt`` (*adopted*: its
    kind, name AND Docker creation time, all three) counts as this app's. ``[]``: only this app's, or nothing. None:
    Docker did not answer."""
    if not _ID.match(str(pkg_id or "")):
        return None
    project = app_project(pkg_id)
    adopted = {tuple(a) for a in adopted}
    want = {docker_labels.OWNER: "1", docker_labels.BOT: docker_labels.clean(bot),
            docker_labels.PACKAGE: docker_labels.clean(pkg_id)}
    mine = docker_labels.clean(install) if install else ""
    out: dict[tuple[str, str], dict] = {}
    label = f"label={PROJECT}={project}"
    for kind, args, by_name in (
            ("container", ["ps", "-a", "--filter", label, "--format", "{{.Names}}\t{{.ID}}\t{{.State}}\t{{.CreatedAt}}"], False),
            ("network", ["network", "ls", "--filter", label, "--format", "{{.Name}}\t{{.ID}}\t\t{{.CreatedAt}}"], False),
            ("volume", ["volume", "ls", "--filter", label, "--format", "{{.Name}}\t{{.Name}}\t\t"], False),
            ("volume", ["volume", "ls", "--filter", f"name={project}_", "--format", "{{.Name}}\t{{.Name}}\t\t"], True)):
        rows = _lines(_call(runner, docker, args[:-1] + [args[-1] + "\t" + _OWN_FIELDS], 30))
        if rows is None:
            return None
        for row in rows:
            name, ident, state, created, owner, b, pkg, inst, proj = (row.split("\t") + [""] * 9)[:9]
            if by_name:
                if not name.startswith(f"{project}_") or proj == project:
                    continue                                # a labelled one is judged by its project label above
                if owner == "1" and proj:
                    continue                                # another BuildBot app's own project (an id with "_")
            elif not (any({docker_labels.OWNER: owner, docker_labels.BOT: b, docker_labels.PACKAGE: pkg}[k] != v
                          for k, v in want.items()) or inst not in ("", mine)):
                continue
            out[(kind, name)] = {"kind": kind, "name": name, "id": ident or name, "buildbot": owner == "1",
                                 "running": state == "running", "created": created}
    items = sorted(out.values(), key=lambda i: (i["kind"], i["name"]))
    if adopted:
        for i in items:
            if i["kind"] == "volume":
                i["created"] = volume_created(runner, docker, i["name"])
        items = [i for i in items if (i["kind"], i["name"], i["created"]) not in adopted]
    return items


def volume_created(runner: Runner, docker: str, name: str) -> str:
    r = _call(runner, docker, ["volume", "inspect", "--format", "{{.CreatedAt}}", name], 30)
    return (r.stdout or "").strip() if r is not None and r.returncode == 0 else ""


def foreign(runner: Runner, docker: str, pkg_id: str, bot: str, install: str = "",
            adopted: Iterable[tuple[str, str, str]] = ()) -> list[str] | None:
    """:func:`foreign_items` as ``["<kind> <name>"]``."""
    got = foreign_items(runner, docker, pkg_id, bot, install, adopted)
    return None if got is None else [f"{i['kind']} {i['name']}" for i in got]


def own_containers(runner: Runner, docker: str, pkg_id: str, bot: str, install: str = "") -> list[str]:
    """D217 (item 5): the RUNNING containers of ``puffpai-<id>`` that are provably this app's (BuildBot's labels for
    this bot and package, this install id or none): a stop that leaves the rest alone still stops these."""
    project = app_project(pkg_id)
    mine = docker_labels.clean(install) if install else ""
    rows = _lines(_call(runner, docker, ["ps", "--filter", f"label={PROJECT}={project}",
                                         "--filter", f"label={docker_labels.OWNER}=1",
                                         "--filter", f"label={docker_labels.BOT}={docker_labels.clean(bot)}",
                                         "--filter", f"label={docker_labels.PACKAGE}={docker_labels.clean(pkg_id)}",
                                         "--format", '{{.ID}}\t{{.Label "%s"}}' % docker_labels.INSTALL], 30)) or []
    return [r.split("\t")[0] for r in rows if (r.split("\t") + [""])[1] in ("", mine)
            and re.fullmatch(r"[0-9a-f]{6,64}", r.split("\t")[0])]


class Adoptions:
    """D217 (item 5): what she gave to an app with ``puffpai docker adopt`` (Docker can't change a volume's labels, nor
    a container's): ``<state>\\settings\\docker_adopted.json``, sealed with an HMAC whose key sits beside it
    (``.docker_adopt.key``), both in the Core's own settings folder that no try or app may write. An entry counts only
    when its kind, name AND Docker creation time all match the item, so a volume removed and made again under the
    same name is never taken for the adopted one. A file that fails its seal counts as empty."""

    def __init__(self, state: Path | str) -> None:
        self.path = Path(state) / "settings" / "docker_adopted.json"
        self.key_path = Path(state) / "settings" / ".docker_adopt.key"

    def _key(self, make: bool = False) -> bytes:
        try:
            return bytes.fromhex(self.key_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            if not make:
                return b""
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(32)
        self.key_path.write_text(key.hex(), encoding="utf-8")
        return key

    @staticmethod
    def _seal(key: bytes, body: str) -> str:
        import hashlib
        import hmac
        return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()

    def _read(self) -> dict:
        import hmac
        key = self._key()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        body = json.dumps(data.get("apps"), sort_keys=True) if isinstance(data, dict) else ""
        if not key or not isinstance(data.get("apps"), dict) or not hmac.compare_digest(
                str(data.get("seal") or ""), self._seal(key, body)):
            return {}
        return data["apps"]

    def of(self, pkg_id: str) -> set[tuple[str, str, str]]:
        return {(str(i[0]), str(i[1]), str(i[2])) for i in self._read().get(pkg_id, []) if isinstance(i, list) and len(i) == 3}

    def add(self, pkg_id: str, items: Iterable[tuple[str, str, str]]) -> None:
        key = self._key(make=True)
        apps = self._read()
        have = {tuple(i) for i in apps.get(pkg_id, [])}
        apps[pkg_id] = sorted([list(i) for i in have | {tuple(x) for x in items}])
        body = json.dumps(apps, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(4)}")
        tmp.write_text(json.dumps({"apps": apps, "seal": self._seal(key, body)}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


# -- an installed app's own volumes (Remove) --------------------------------------------------------------------------

def app_volumes(runner: Runner, docker: str, pkg_id: str, bot: str, install: str = "",
                adopted: Iterable[tuple[str, str, str]] = ()) -> list[str] | None:
    """The installed app's own named volumes, by Docker's project label ``puffpai-<id>`` AND BuildBot's labels for this
    bot and package (and this bot's install id when the volume has one). None: Docker did not answer."""
    if not _ID.match(str(pkg_id or "")):
        return []
    project = app_project(pkg_id)
    want = {PROJECT: project, docker_labels.OWNER: "1", docker_labels.BOT: docker_labels.clean(bot),
            docker_labels.PACKAGE: docker_labels.clean(pkg_id)}
    names = _lines(_call(runner, docker, ["volume", "ls", *[w for k, v in want.items() for w in ("--filter", f"label={k}={v}")],
                                          "--format", "{{.Name}}"], 30))
    if names is None:
        return None
    mine = docker_labels.clean(install) if install else ""
    out = []
    for name in names:
        if not _VOLUME.match(name):
            continue
        labels = _labels(runner, docker, name)
        if labels is None or any(labels.get(k) != v for k, v in want.items()):
            continue
        if str(labels.get(docker_labels.INSTALL) or "") not in ("", mine):
            continue
        out.append(name)
    # D217 (item 5): and a volume she gave to this app with puffpai docker adopt (its name AND creation time)
    for kind, name, created in adopted:
        if kind == "volume" and name not in out and _VOLUME.match(name) and created and \
                volume_created(runner, docker, name) == created:
            out.append(name)
    return sorted(out)


#: D217 (item 6): her words when a volume stays because ANOTHER container (not this app's) uses it.
IN_USE_BY = "Its Docker storage {volume} is used by the container {container}, which is not this app, so it stays."


def _users(runner: Runner, docker: str, name: str) -> list[tuple[str, str, dict]] | None:
    """The containers (id, name, labels) that use volume *name*, running or not. None: Docker did not answer."""
    rows = _lines(_call(runner, docker, ["ps", "-a", "--filter", f"volume={name}", "--format", "{{.ID}}\t{{.Names}}"], 30))
    if rows is None:
        return None
    out = []
    for row in rows:
        cid, cname = (row.split("\t") + [""])[:2]
        r = _call(runner, docker, ["inspect", "--format", "{{json .Config.Labels}}", cid], 30)
        try:
            labels = json.loads((r.stdout or "").strip() or "{}") if r is not None and r.returncode == 0 else {}
        except ValueError:
            labels = {}
        out.append((cid, cname, labels if isinstance(labels, dict) else {}))
    return out


def remove_app_volumes(runner: Runner, docker: str, names: Iterable[str], pkg_id: str = "", bot: str = "",
                       install: str = "") -> tuple[list[str], list[str], dict[str, str]]:
    """``(removed, kept, why)``: each named volume goes unless a container uses it (or Docker can't say). D217 (item 6):
    a user that is THIS app's own container (project ``puffpai-<id>`` and BuildBot's labels for this bot and package,
    this install id or none: one that has not stopped yet) is removed first, by its ID, and then the volume is decided;
    *why* names the container for each volume another container keeps."""
    removed: list[str] = []
    kept: list[str] = []
    why: dict[str, str] = {}
    mine = docker_labels.clean(install) if install else ""

    def own(labels: dict) -> bool:
        return (bool(pkg_id) and labels.get(PROJECT) == app_project(pkg_id) and labels.get(docker_labels.OWNER) == "1"
                and labels.get(docker_labels.BOT) == docker_labels.clean(bot)
                and labels.get(docker_labels.PACKAGE) == docker_labels.clean(pkg_id)
                and str(labels.get(docker_labels.INSTALL) or "") in ("", mine))
    for name in names:
        users = _users(runner, docker, name)
        if users is None:
            kept.append(name)
            continue
        for cid, _cname, labels in users:
            if own(labels) and re.fullmatch(r"[0-9a-f]{6,64}", cid):
                _call(runner, docker, ["rm", "-f", cid], 120)           # this app's own, not stopped yet
        others = [cname for cid, cname, labels in users if not own(labels)]
        if others or in_use(runner, docker, name):
            kept.append(name)
            why[name] = (others or ["unknown"])[0]
            continue
        r = _call(runner, docker, ["volume", "rm", name], 60)
        (removed if r is not None and r.returncode == 0 else kept).append(name)
    return removed, kept, why


__all__ = ["Adoptions", "CANT_TELL", "IN_USE_BY", "LEDGER", "Ledger", "NOT_OWN_APP", "NOT_OWN_TRY", "PROJECT",
           "REACHES_APP", "REACHES_TRY", "SILENT", "TAKEN", "TAKEN_REMOVE", "TRY_PREFIX", "clean_env", "foreign_items",
           "own_containers", "reaches_out", "volume_created",
           "app_project", "app_volumes", "foreign",
           "finish", "in_use", "is_try_project", "not_own", "remove_app_volumes", "run", "sweep", "take_down_containers",
           "try_project", "volume_names"]
