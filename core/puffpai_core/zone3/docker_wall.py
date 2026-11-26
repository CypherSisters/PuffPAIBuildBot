# Harvested in idea from PuffPAIBuildBot@63c8a037:src/puffpai/integrate/run_here.py (_service_problems :2085, compose_problems :2171) and box/jail.py (proxy names :114-117); rewritten
"""The Docker wall (D30, Z3 section 6.1): a Docker package's only way out is the Bridge proxy.

``override(manifest, compose_path) -> override_path`` writes
``<package>\\.buildbot\\compose.puffpai.yml``. Steward (lane L1) starts the app
with ``docker compose -p puffpai-<id> -f <theirs> -f <override> up -d``. The app's
own compose file is never edited.

What the override does (each line proven on Docker Desktop 29.6.2 / Compose
v5.3.1, 2026-10-22, see the L4 report; plain Linux Docker in the note below):
1. Every service of the app goes on ``pp-<id>-inner`` only (``networks:
   !override``), a network with ``internal: true``. Its own ports, extra
   hosts, DNS servers and ``network_mode`` are taken away (``!reset``). On an
   internal network a container reaches no internet address, by name or by
   number, and not this computer either (not ``host.docker.internal``, not
   192.168.65.254).
2. One gate, ``pp-gate`` (``alpine/socat`` pinned by digest), joins the inner
   network and ``pp-<id>-out``. It forwards one port, 3128, to the Core's
   proxy on this computer (``host.docker.internal:8421``; Docker Desktop
   reaches a listener bound to 127.0.0.1 this way). It is not a router: an
   app container can't reach the internet through it, only the proxy.
3. Every service gets ``HTTP_PROXY`` / ``HTTPS_PROXY`` (and the npm and Node
   names) pointing at the gate, carrying the package's proxy credential, so
   the proxy knows which package asks (``proxy.Credentials``).
4. Each port the app published becomes one small page gate
   (``pp-page-<n>``) that publishes ``127.0.0.1:<port>`` only and carries
   that one port in to the app's service (Docker publishes nothing from an
   internal-only network).
5. Refused (a :class:`WallRefused`): ``network_mode`` host, ``service:`` or
   ``container:``, ``build.network: host``, a service named like the gate.
   D217 (round seven) refuses outright, with no Yes: ``privileged``, the host's
   ``pid``/``ipc``/``uts``/``userns_mode``, the Docker engine socket or pipe,
   a ``cap_add`` off ``compose_keys.CAPS_OK``, a disk, memory or kernel device,
   ``device_cgroup_rules``, and any source in Docker's own machine
   (``compose_keys``). Refused unless the owner gave a floor-level Yes for
   exactly that (``allow_floor=True``, then the package shows "not held"):
   another ``devices`` entry, and (D193) a host folder or file a service binds
   outside the app's own folder, named in the refusal. No caller passes
   ``allow_floor`` today, so each of these keeps the app from starting: a card
   for that Yes is NOT BUILT.
   Every app service also gets ``no-new-privileges`` (D193) and (D217 round
   seven) drops ``NET_RAW`` and ``MKNOD`` (:data:`WALL_DROPS`, besides its own
   ``cap_drop``); every image it builds is named ``<project>-<service>``
   (:func:`built_image`); the wall's own networks are written with
   ``!override``. Nothing else is taken from it (no ``read_only``: it breaks
   apps).
6. Labels only (D191, ``docker_labels``): every service, its build, the gate, the pages, both networks and the
   app's own named volumes say they are BuildBot's (``com.puffpai.buildbot=1``), which bot and package, and
   their role. Nothing else about how the app runs changes.

"Held" is never taken from this file (F11, D31(e)): :func:`probe` runs a
throwaway container on the inner network and it must fail to reach the
internet and this computer.

Honest notes: traffic a CONNECT proxy can't carry (UDP, NTP, mail, mDNS,
DLNA) does not work behind the wall; image pulls and builds are done by
Docker Desktop itself, outside the wall and outside the Bridge (D183: only the
``docker`` program's sign-in token request passes the Bridge, so the Bridge can't
stop or list the downloads; they happen while the app installs, and its card
names every place); an app that ignores the proxy variables reaches nothing (it
fails closed).

**Plain Linux Docker** (found at run time by :func:`wall_kw`, never assumed; Docker
Desktop, Windows and Mac get none of this). Three things differ from Docker Desktop:
- ``host.docker.internal`` does not exist, so the gate alone gets
  ``extra_hosts: host.docker.internal:host-gateway``. App services keep
  ``extra_hosts: !reset []``.
- A container can't reach this computer's 127.0.0.1, so the proxy also listens on
  the address of Docker's bridge, at each Docker app's start, which covers an engine
  that came up after the Core (``proxy.py`` says what holds there and what doesn't).
- An ``internal: true`` network still gives this computer an address on it, and an
  app can reach anything listening on every address of this computer through that
  (seen on Docker 26.1.5 and 29.9.2: a page on 0.0.0.0 answered). So the inner network
  is made with no address on this computer's side (``inhibit_ipv4``). Docker 26 still
  names a gateway for it, one that is no address here. Docker 29 names none.
A firewall such as ufw can stop containers reaching this computer. That is the
owner's firewall and the Core does not change it: :func:`gate_problem` says so in
plain words after the start, and the app or Toolsmith's try comes down again. While
an app runs, a call the firewall drops ends after ``GATE_CONNECT_S``. With the address
not found or the bind refused, the Core runs on and the Docker app does not start.
The same check after the start also takes the app down when the engine did not honour
``inhibit_ipv4`` (the inner gateway is an address of this computer) or the network
can't be read.
Not checked on: Docker Desktop for Linux beyond its name, rootless Docker, Podman,
and an engine on another computer (for those the bind or the start refuses).
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from . import docker_labels

GATE_IMAGE = "alpine/socat@sha256:a6be4c0262b339c53ddad723cdd178a1a13271e1137c65e27f90a08c16de02b8"
PROBE_IMAGE = "curlimages/curl@sha256:d9b4541e214bcd85196d6e92e2753ac6d0ea699f0af5741f8c6cccbfcf00ef4b"
GATE = "pp-gate"
GATE_PORT = 3128
#: D217: the gate and page gates run as nobody, never root (with read-only, no capabilities, no-new-privileges).
GATE_USER = "65534:65534"
HOST_ALIAS = "host.docker.internal"
GATE_CONNECT_S = 5                 # plain Linux: a firewall that drops the gate's call must not hang the app
NO_HOST_ADDRESS = "com.docker.network.bridge.inhibit_ipv4"
_LINUX = sys.platform.startswith("linux")
_SOCK = re.compile(r"(?i)docker\.sock\b|[\\/]{2}\.[\\/]pipe[\\/]docker_engine")
_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
#: D193: a floor item for a host path outside the app's folder that a service binds (its own sentence, never "around the
#: Bridge": it is about her files).
BIND_WORDS = "it binds a place on this computer outside the app's folder:"

Runner = Callable[..., subprocess.CompletedProcess]


class WallRefused(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__(" ".join(problems))
        self.problems = problems


def inner_network(package_id: str) -> str:
    return f"pp-{package_id}-inner"


def outer_network(package_id: str) -> str:
    return f"pp-{package_id}-out"


def _run(args: list[str], **kw: Any) -> subprocess.CompletedProcess:
    from .compose_volumes import docker_env
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = kw.pop("env", None)                      # D217 (round six): never more than docker_env
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",  # D217 r14: UTF-8
                          timeout=kw.pop("timeout", 60),
                          creationflags=flags, env=env if env is not None else docker_env(), **kw)


#: D217 (round eight): her words when Docker itself can't read the file. There is no fallback reader in a check:
#: a file Docker refuses (a duplicate key, a bad value) is never judged by another parser that reads it otherwise.
DOCKER_UNREADABLE_TRY = "Docker could not read this app's Docker file, so it was not tried: {why}"
DOCKER_UNREADABLE_APP = "Docker could not read this app's Docker file, so it was not started: {why}"


_LOG_LINE = re.compile(r"^(?:time=\S+\s+)?level=(?:warning|info|debug)\b|^time=", re.I)
_ENV_EXAMPLES = (".env.example", ".env.sample", ".env.template", "example.env", ".env.dist", "env.example")
NEEDS_ENV = ("This app needs a settings file named {name}. It ships an example ({example}); copy it first, then try "
             "again.")


def docker_words(text: str, folder: Path | str, *, trying: bool = True) -> str:
    """D217 (round nine): her words for Docker's refusal of a compose file: the first line that is Docker's error
    (never a ``level=warning`` / ``level=info`` / ``time=`` log line), the app's folder said as "the app's folder" and
    any other path under her own folder shortened, cut only between words. A missing settings file that ships an
    example beside it is said as the step to take."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    errors = [ln for ln in lines if not _LOG_LINE.match(ln)]
    first = errors[0] if errors else (lines[0] if lines else "it gave no answer.")
    folder = Path(folder)
    missing = re.search(r"env file (.+?) not found", first, re.I)
    if missing:
        name = Path(missing.group(1).strip().strip('"')).name
        for ex in _ENV_EXAMPLES:
            if (folder / ex).is_file() and not os.path.islink(folder / ex):
                return NEEDS_ENV.format(name=name, example=ex)
    why = first
    for form in {str(folder), str(folder).replace("\\", "/"), os.path.realpath(str(folder))}:
        if form and len(form) > 3:
            why = re.sub(re.escape(form), "the app's folder", why, flags=re.I)
    home = os.path.expanduser("~")
    if home and len(home) > 3:
        for form in {home, home.replace("\\", "/")}:
            why = re.sub(re.escape(form), "~", why, flags=re.I)
    if len(why) > 240:
        cut = why[:240].rsplit(" ", 1)[0]
        why = (cut if len(cut) > 120 else why[:240]) + " ..."
    return (DOCKER_UNREADABLE_TRY if trying else DOCKER_UNREADABLE_APP).format(why=why)


def _docker_config(compose_path: Path | str, extra: list[str], *, env: dict | None, runner: Runner,
                   project: str | None, profiles: list[str] | tuple, trying: bool) -> tuple[dict, str]:
    """``(model, check_as)`` from ``docker compose config --format json`` and *extra*; :class:`WallRefused` in her
    words, with the first line of Docker's own message, when Docker did not give a model for any reason."""
    from .compose_volumes import docker_env
    path = Path(compose_path)
    check_as = project or f"pp-wallcheck-{secrets.token_hex(4)}"
    on = [w for name in profiles for w in ("--profile", str(name))]       # D217: checked with them on
    words = DOCKER_UNREADABLE_TRY if trying else DOCKER_UNREADABLE_APP
    try:
        r = runner(["docker", "compose", "-p", check_as, *on, "-f", str(path), "config", *extra, "--format", "json"],
                   cwd=str(path.parent), env=docker_env(env))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise WallRefused([words.format(why=f"docker did not run ({type(exc).__name__}).")]) from None
    out = (getattr(r, "stdout", "") or "").strip()
    if getattr(r, "returncode", 1) == 0 and out.startswith("{"):
        try:
            got = json.loads(out)
        except ValueError:
            got = None
        if isinstance(got, dict):
            return got, check_as
    raise WallRefused([docker_words((getattr(r, "stderr", "") or "") + "\n" + out, path.parent, trying=trying)])


def load_model(compose_path: Path | str, *, env: dict | None = None, runner: Runner = _run,
               project: str | None = None, profiles: list[str] | tuple = (), minimal: bool = False,
               trying: bool = False) -> dict:
    """The app's compose model with every ``include``, ``extends`` and profile resolved, from ``docker compose
    config`` only (so nothing the file pulls in is missed). D217 (round eight): there is no reader of its own any more:
    when Docker can't read the file, :class:`WallRefused` says so with Docker's own first line.

    D217: Docker resolves it as *project* (the project it will run as; ``-p`` wins over a ``name:`` in the file and
    over ``COMPOSE_PROJECT_NAME``, seen on Compose 5.3.1), or else as a throwaway project with a random name
    (``pp-wallcheck-<hex>``), so a volume the file names itself can never look like the project's own
    (``<project>_<key>``) in :func:`check`. No ``COMPOSE_*`` or ``DOCKER_HOST``/``DOCKER_CONTEXT`` reaches it.

    D217 (round six): for a try and an installed app alike, the file is interpolated with
    ``compose_volumes.docker_env`` only (the system variables docker needs, plus *env*: the Core's own explicit
    values for that call), never a key in her environment. *minimal* is kept for callers; it changes nothing now."""
    got, check_as = _docker_config(compose_path, [], env=env, runner=runner, project=project, profiles=profiles,
                                   trying=trying)
    got["name"] = check_as if got.get("name") == check_as else None
    return got


def load_paths(compose_path: Path | str, *, env: dict | None = None, runner: Runner = _run,
               project: str | None = None, profiles: list[str] | tuple = (), trying: bool = False) -> dict:
    """D217 (round six): the file as Docker reads it, with every ``include``, ``extends`` and profile resolved but
    NOTHING put in (``config --no-interpolate``): Docker's resolved file has already read ``env_file`` and
    ``label_file`` into ``environment`` and ``labels``, so their paths are judged here (a path with ``${X}`` left
    counts as outside). D217 (round eight): Docker only, as :func:`load_model`."""
    return _docker_config(compose_path, ["--no-interpolate"], env=env, runner=runner, project=project,
                          profiles=profiles, trying=trying)[0]


def _volume_sources(svc: dict) -> list[str]:
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict):
            out.append(str(v.get("source") or ""))
    return out


_HOST_PATH = re.compile(r"^(?:[.~/\\]|[A-Za-z]:[\\/])")


def _binds(svc: dict) -> list[str]:
    """The host folders and files a service binds (short or long form); never a named volume."""
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, dict):
            src = str(v.get("source") or "")
            if v.get("type") == "bind" or (v.get("type") in (None, "") and _HOST_PATH.match(src)):
                out.append(src)
        elif isinstance(v, str):
            m = re.match(r"^([A-Za-z]:[\\/][^:]*|[^:]*)(?::|$)", v)
            src = m.group(1) if m else ""
            if src and _HOST_PATH.match(src):
                out.append(src)
    return [s for s in out if s and not _SOCK.search(s)]


def outside_binds(svc: dict, folder: Path | str) -> list[str]:
    """D193: the host paths a service binds that are not inside the app's own *folder* (judged on the real path, through
    any link). A path that can't be judged counts as outside."""
    root = os.path.normcase(os.path.realpath(str(folder)))
    out = []
    for src in _binds(svc):
        path = os.path.expanduser(src) if src.startswith("~") else src
        if os.name == "nt" and re.match(r"^[/\\]", path):
            # D217 (rounds seven, eight): /x is Docker's own machine, //host/x a share: outside, and never looked up
            out.append(src)
            continue
        try:
            real = os.path.normcase(os.path.realpath(path if os.path.isabs(path) else os.path.join(str(folder), path)))
        except (OSError, ValueError):
            real = ""
        if not real or not (real == root or real.startswith(root + os.sep)):
            out.append(src)
    return out


def check(model: dict, folder: Path | str | None = None, *, trying: bool = False) -> tuple[list[str], list[str]]:
    """``(problems, floor_items)``: problems always refuse; floor items need a floor-level Yes. *folder*: the app's own
    folder; a host path a service binds outside it is a floor item that names the path (D193). D217: a storage volume
    that is not the project's own (``compose_volumes.not_own``, judged on Docker's resolved model) is a problem, for a
    try (*trying*) and for an installed app alike: no Yes lets an app read or remove another project's volume."""
    from .compose_keys import (FILE_OUTSIDE_APP, FILE_OUTSIDE_TRY, POWER_APP, POWER_TRY, UNKNOWN_APP, UNKNOWN_TRY,
                               caps_refused, files_outside, keys_problems, vm_sources)
    from .compose_volumes import (BUILD_OUTSIDE_APP, BUILD_OUTSIDE_TRY, NOT_OWN_APP, NOT_OWN_TRY, REACHES_APP,
                                  REACHES_TRY, _inside, build_reaches, not_own, reaches_out)
    problems: list[str] = []
    floor: list[str] = []
    # D217 (round six): the closed list (compose_keys). A key on no list is refused, naming it; a key on the refused
    # list, or a value its rule refuses, reaches out; every file it reads (env_file, label_file) is in its own folder.
    unknown, refused_keys = keys_problems(model)
    if unknown:
        problems.append((UNKNOWN_TRY if trying else UNKNOWN_APP).format(what="; ".join(unknown)[:300]))
    files = files_outside(model, folder, inside=_inside)
    if files:
        problems.append((FILE_OUTSIDE_TRY if trying else FILE_OUTSIDE_APP).format(what="; ".join(files)[:300]))
    from .compose_keys import shared_images
    twice = shared_images(model)[1]          # D217 (round eight)
    if twice:
        problems.append(f"Two of this app's services build the same image ({'; '.join(twice)[:200]}), so it was not "
                        f"{'tried' if trying else 'started'}.")
    from .compose_keys import build_refusals
    problems += build_refusals(model, folder, inside=_inside, trying=trying)   # D217 (rounds nine, twelve)
    powers = caps_refused(model)            # D217 (round seven): cap_add is a closed list, with no floor Yes
    if powers:
        problems.append((POWER_TRY if trying else POWER_APP).format(what="; ".join(powers)[:300]))
    if not_own(model, project=model.get("name") or None):
        problems.append(NOT_OWN_TRY if trying else NOT_OWN_APP)
    # D217 (item 2): volumes_from, another container's namespaces, external links and networks, loosened security,
    # outside configs and secrets: refused for a try and an app alike. A GPU reservation passes as on base (the
    # lead's decision); other reserved devices and device rules need the floor Yes, like devices.
    out, more = reaches_out(model, project=model.get("name") or None, folder=folder, trying=trying)
    out = list(dict.fromkeys(refused_keys + vm_sources(model) + out))
    # D217 (round five): every place a build can read from is inside the app's own folder, as binds are; a build
    # that downloads its own context, or is handed secrets, ssh, entitlements or privileges, is refused
    far, odd = build_reaches(model, folder)
    if far:
        problems.append((BUILD_OUTSIDE_TRY if trying else BUILD_OUTSIDE_APP).format(what="; ".join(far)[:300]))
    out += odd
    if out:
        problems.append((REACHES_TRY if trying else REACHES_APP).format(what="; ".join(out)[:300]))
    floor += more
    services = model.get("services") or {}
    for name, svc in services.items():
        if not isinstance(svc, dict):
            problems.append(f"Service {name!r} is not readable.")
            continue
        if name == GATE or str(name).startswith("pp-page-"):
            problems.append(f"Service {name!r} uses a name the Bridge needs for itself.")
        mode = str(svc.get("network_mode") or "")
        if mode and mode not in ("bridge", "default", "none") and not (_shares_netns(svc, services)
                                                                       and mode != f"service:{name}"):
            problems.append(f"{name}: network_mode {mode} would go around the Bridge.")
        build = svc.get("build")
        if isinstance(build, dict) and str(build.get("network") or "") in ("host",):
            problems.append(f"{name}: building with the host network would go around the Bridge.")
        # D217 (round seven): privileged, the host's namespaces and the Docker engine are refused outright now (the
        # closed list); a bind outside the folder and a device that is not a disk stay floor items
        if any(_SOCK.search(s) for s in _volume_sources(svc)):
            problems.append(f"{name}: the Docker engine socket hands the app all of Docker, so it was not "
                            f"{'tried' if trying else 'started'}.")
        if folder is not None:
            from .compose_keys import time_file
            floor += [f"{name}: {BIND_WORDS} {src}" for src in outside_binds(svc, folder) if not time_file(src)]
        if svc.get("devices"):
            floor.append(f"{name}: devices")
    if not services:
        problems.append("The compose file has no services.")
    return problems, floor


def _published(svc: dict) -> list[tuple[str, int]]:
    """``[(published, target)]`` for a service's ports (long or short form). Published may be a ${VAR}."""
    out = []
    for p in svc.get("ports") or []:
        if isinstance(p, dict):
            target = p.get("target")
            published = p.get("published")
            if target and published not in (None, ""):
                out.append((str(published), int(target)))
        elif isinstance(p, (str, int)):
            parts = str(p).split("/")[0]
            bits = re.split(r":(?![^{]*})", parts)
            if len(bits) >= 2:
                try:
                    out.append((bits[-2], int(bits[-1].split("-")[0])))
                except ValueError:
                    continue
    return out


def _q(v: Any) -> str:
    return json.dumps(v)


def _yaml_text(text: str) -> str:
    """D217 (round fourteen): *text* as a YAML double-quoted scalar Compose reads back exactly: printable characters
    as they are (one outside the BMP too, never a surrogate pair, which Compose's YAML reader refuses), every other one
    escaped."""
    out = ['"']
    for ch in text:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20 or 0x7F <= o <= 0x9F or 0xD800 <= o <= 0xDFFF or o in (0x2028, 0x2029, 0xFEFF, 0xFFFE, 0xFFFF):
            out.append(f"\\u{o:04x}")
        elif o > 0xFFFF:
            out.append(f"\\U{o:08x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _named_volumes(model: dict) -> list[str]:
    """The app's own top-level volumes that Compose makes (an ``external`` one is not BuildBot's)."""
    vols = model.get("volumes") or {}
    if not isinstance(vols, dict):
        return []
    return sorted(str(n) for n, v in vols.items() if not (isinstance(v, dict) and v.get("external")))


def _shares_netns(svc: dict, services: dict) -> bool:
    """D217 (round nine): ``network_mode: service:<name>`` naming another service of this same file (it then shares
    that service's network namespace, which is behind the wall)."""
    mode = str(svc.get("network_mode") or "") if isinstance(svc, dict) else ""
    return mode.startswith("service:") and mode[len("service:"):] in services


def _time_file_targets(svc: dict) -> list[tuple[str, str]]:
    """D217 (round nine): ``(source, target)`` of every bind of ``/etc/localtime`` or ``/etc/timezone``."""
    from .compose_keys import time_file
    out = []
    for v in (svc.get("volumes") or []) if isinstance(svc, dict) else []:
        if isinstance(v, dict) and str(v.get("type") or "bind") == "bind" and time_file(v.get("source")):
            out.append((str(v["source"]), str(v.get("target") or v["source"])))
        elif isinstance(v, str):
            bits = v.split(":")
            if len(bits) >= 2 and time_file(bits[0]):
                out.append((bits[0], bits[1]))
    return out


#: D217 (round seven): what the wall takes from every app service besides the app's own cap_drop. Nothing ordinary
#: needs them behind a proxy (ping-style tools stop working; that is the cost).
WALL_DROPS = ("MKNOD", "NET_RAW")


def built_image(project: str, service: str) -> str:
    """D217 (round seven): the one name BuildBot gives the image it builds for *service*: ``<project>-<service>``
    (a try's random project, or an installed app's ``puffpai-<id>``), lower case. Never the app's own ``image:``."""
    return f"{project}-{service}".lower()


def render(package_id: str, model: dict, proxy_url: str, *, host_proxy_port: int = 8421,
           host_gateway: bool = False, bot: str = "", trying: bool = False, install: str = "",
           project: str | None = None, inlines: dict | None = None) -> str:
    """The override text. Pure: same input, same text. *host_gateway* is plain Linux Docker (:func:`wall_kw`).
    *bot* and *trying* go only into the labels (D191): *trying* for a Toolsmith try, not an install."""
    if not _NAME.match(package_id):
        raise WallRefused([f"{package_id!r} is not a package id."])
    services = model.get("services") or {}
    inner, outer = inner_network(package_id), outer_network(package_id)
    m = re.match(r"^http://([^:@/]+):([^@/]+)@[^/]+$", proxy_url or "")
    if not m:
        raise WallRefused(["The proxy credential is missing."])
    gate_url = f"http://{m.group(1)}:{m.group(2)}@{GATE}:{GATE_PORT}"
    no_proxy = ",".join(["localhost", "127.0.0.1", "::1", *sorted(services)])
    env = {k: gate_url for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                                 "npm_config_proxy", "npm_config_https_proxy")}
    env.update(NODE_USE_ENV_PROXY="1", NO_PROXY=no_proxy, no_proxy=no_proxy)

    def tag(role: str) -> str:
        # D212: every com.puffpai.* key, BuildBot's values ("" where it does not apply), so none of the project's survive
        return docker_labels.yaml_map(docker_labels.full(bot, package_id, role, trying=trying, install=install or None))
    own = "try" if trying else "app"
    lines = ["# Written by the PuffPAI Core (the Docker wall, D30). Do not edit: it is rewritten at every start.",
             "services:"]
    pages: list[tuple[str, str, int]] = []
    # D217 (round eight): a service that runs the image another service of this file builds runs it under BuildBot's
    # name, never pulled (web: {build, image: myapp} with worker: {image: myapp})
    from .compose_keys import shared_images
    uses, _twice = shared_images(model)
    named = project or (f"puffpai-try-{package_id}" if trying else f"puffpai-{package_id}")
    for name in sorted(services):
        svc = services[name] if isinstance(services[name], dict) else {}
        shares = _shares_netns(svc, services)          # D217 (round nine): network_mode service:<its own service>
        lines.append(f"  {name}:")
        if not shares:
            lines += ["    networks: !override", f"      {inner}: {{}}",
                      "    ports: !reset []", "    extra_hosts: !reset []", "    dns: !reset []"]
        lines += ["    security_opt: [\"no-new-privileges:true\"]",       # D193: no setuid climb
                  f"    labels: {tag(own)}"]
        own_drops = {str(c).upper().removeprefix("CAP_") for c in (svc.get("cap_drop") or [])}
        lines.append(f"    cap_drop: !override {_q(sorted(own_drops | set(WALL_DROPS)))}")    # D217 (round seven)
        if trying and svc.get("container_name"):
            lines.append("    container_name: !reset null")   # D217 (round nine): a try's containers, its project's names
        for target in _time_file_targets(svc):          # D217 (round nine): the time-zone files, always read-only
            lines += ["    volumes:" if target == _time_file_targets(svc)[0] else "",
                      f"      - {{type: bind, source: {_q(target[0])}, target: {_q(target[1])}, read_only: true}}"]
        if name in uses:
            # D217 (rounds eight, nine): it runs the image another service builds, under BuildBot's name, never pulled
            # and (a second builder with the same build) never built twice
            lines += [f"    image: {_q(built_image(named, uses[name]))}", "    pull_policy: never"]
            if svc.get("build"):
                lines.append("    build: !reset null")
        elif svc.get("build"):
            # D217 (round seven): never an installed app's namespace for a try, even with no project given. D217
            # (round nine): a try's build fetches every image it builds from (FROM, --from, mount from=, a
            # docker-image:// context) from its registry. Not an image named by digest that Docker already has: it
            # uses its own copy, so a try's build may name no image by digest at all (round fourteen,
            # compose_keys.try_build_refusals)
            lines += [f"    image: {_q(built_image(named, name))}",
                      "    build:", f"      labels: {tag(own)}", f"      extra_hosts: !override {_q(build_hosts(svc))}"]
            if trying:
                lines.append("      pull: true")
                # D217 (round thirteen): the Dockerfile the wall checked, as text in the Core's own file (syntax lines
                # out, $ kept from Compose's own ${...}), so BuildKit's built-in reader builds exactly that: any other
                # build program reads FROM / COPY --from from this computer's images even with pulling forced
                text = (inlines or {}).get(name)
                if text is not None:                    # already as Compose reads it (compose_keys.checked_dockerfiles)
                    lines += ["      dockerfile: !reset null", f"      dockerfile_inline: {_yaml_text(text)}"]
        elif trying and svc.get("image"):
            lines.append("    pull_policy: always")   # D217 (round nine): fetched from its registry, never hers
        if svc.get("network_mode") not in (None, "", "none") and not shares:
            lines.append("    network_mode: !reset null")
        lines = [ln for ln in lines if ln != ""]
        lines.append("    environment:")
        lines += [f"      {k}: {_q(v)}" for k, v in env.items()]
        for published, target in _published(svc):
            pages.append((name, published, target))
    dial = f"tcp-connect:{HOST_ALIAS}:{host_proxy_port}" + (f",connect-timeout={GATE_CONNECT_S}" if host_gateway else "")
    lines += [f"  {GATE}:", f"    image: {_q(GATE_IMAGE)}",
              f"    command: {_q([f'tcp-listen:{GATE_PORT},fork,reuseaddr', dial])}",
              "    networks:", f"      {inner}: {{}}", f"      {outer}: {{}}", "    read_only: true",
              f"    user: {_q(GATE_USER)}",
              "    cap_drop: [\"ALL\"]", "    security_opt: [\"no-new-privileges:true\"]", f"    labels: {tag('gate')}"]
    if host_gateway:
        lines.append(f"    extra_hosts: [{_q(f'{HOST_ALIAS}:host-gateway')}]")     # the gate only, never an app
    for i, (svc_name, published, target) in enumerate(pages, 1):
        lines += [f"  pp-page-{i}:", f"    image: {_q(GATE_IMAGE)}",
                  f"    command: {_q([f'tcp-listen:{target},fork,reuseaddr', f'tcp-connect:{svc_name}:{target}'])}",
                  "    networks:", f"      {inner}: {{}}", f"      {outer}: {{}}",
                  f"    ports: [{_q(f'127.0.0.1:{published}:{target}')}]", "    read_only: true",
                  f"    user: {_q(GATE_USER)}",
                  "    cap_drop: [\"ALL\"]", "    security_opt: [\"no-new-privileges:true\"]",
                  f"    depends_on: [{_q(svc_name)}]", f"    labels: {tag('page')}"]
    # D217 (round seven): the wall's own networks with !override, so nothing of the app's file merges into them
    lines += ["networks:", f"  {inner}: !override", f"    name: {inner}", "    internal: true", f"    labels: {tag('gate')}"]
    if host_gateway:
        lines += ["    driver_opts:", f"      {NO_HOST_ADDRESS}: \"true\""]
    lines += [f"  {outer}: !override", f"    name: {outer}", f"    labels: {tag('gate')}"]
    for net in sorted((model.get("networks") or {})):
        if net not in (inner, outer):
            lines.append(f"  {net}: !reset {{}}")
    volumes = _named_volumes(model)
    if volumes:
        # D217: a try and the installed app never share a volume any more (a try's project is puffpai-try-<id>-<hex>),
        # so nothing a try wrote to one reaches the install. The labels stay the app's set for both: Compose asks to
        # recreate (and so empty) a volume whose labels differ from the file (seen on Compose 5.3.1), so an installed
        # app's data volume keeps exactly the labels it was made with (no try mark, and no install id, D212). A try's
        # volume is told apart by Docker's own project label and the try's record (compose_volumes), never by these;
        # the only removal by label that reaches an installed app's volume is her Remove with "delete its data".
        lines.append("volumes:")
        keep = docker_labels.yaml_map(docker_labels.labels(bot, package_id, "app"))
        for vol in volumes:
            lines += [f"  {_q(vol)}:", f"    labels: {keep}"]
    return "\n".join(lines) + "\n"


#: D214 (the lead's decision, 11-13): in a build, the names Docker Desktop gives this computer name the build's own
#: loopback instead. A cheap reduction only: a build still has the internet open, outside the Bridge, and this
#: computer's gateway address is still reachable from it (builds with no network, or through the Bridge: NOT BUILT).
BUILD_HOSTS = ["host.docker.internal:127.0.0.1", "gateway.docker.internal:127.0.0.1"]
_OURS = frozenset(h.split(":", 1)[0] for h in BUILD_HOSTS)


def _names_this_computer(value: str) -> bool:
    """A host address that is this computer or its home network seen from Docker: ``host-gateway``, or a private,
    link-local, shared or loopback-other address (the gateway's address is one of them). Anything unreadable counts."""
    import ipaddress
    v = str(value or "").strip().strip("[]")
    if v.lower() == "host-gateway":
        return True
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return True
    if ip.is_loopback:
        return False
    return ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_unspecified or \
        ip in ipaddress.ip_network("100.64.0.0/10")


def build_hosts(svc: dict) -> list[str]:
    """The ``build.extra_hosts`` a build gets behind the wall (round two): the project's own entries, less any that name
    this computer (:func:`_names_this_computer`) or one of :data:`BUILD_HOSTS`' names, then those two names on the
    build's own loopback, once each. Written with ``!override`` so it replaces the project's list instead of merging
    (a project that names ``host.docker.internal`` itself then still builds)."""
    build = svc.get("build") if isinstance(svc, dict) else None
    theirs = build.get("extra_hosts") if isinstance(build, dict) else None
    pairs: list[tuple[str, str]] = []
    if isinstance(theirs, dict):
        pairs = [(str(k), str(v)) for k, v in theirs.items()]
    elif isinstance(theirs, list):
        for item in theirs:
            text = str(item)
            sep = min((i for i in (text.find("="), text.find(":")) if i > 0), default=-1)
            if sep > 0:
                pairs.append((text[:sep], text[sep + 1:]))
    kept = [f"{name}:{value}" for name, value in pairs
            if name.strip().lower() not in _OURS and not _names_this_computer(value)]
    return list(dict.fromkeys(kept)) + list(BUILD_HOSTS)


def build_labels(package_id: str, model: dict, *, bot: str = "", install: str = "") -> str:
    """The install-time file (D183 builds there, before any wall file exists): only ``build.labels`` for each
    service the app builds itself, so the images its install builds are labelled (D191). ``""`` when it builds none.
    It holds no wall and no credential."""
    if not _NAME.match(package_id):
        raise WallRefused([f"{package_id!r} is not a package id."])
    tag = docker_labels.yaml_map(docker_labels.labels(bot, package_id, "app", install=install or None))
    services = model.get("services") or {}
    built = [n for n in sorted(services) if isinstance(services[n], dict) and services[n].get("build")]
    if not built:
        return ""
    lines = ["# Written by the PuffPAI Core while this app installs: labels for the images it builds (D191).",
             "services:"]
    from .compose_keys import shared_images
    uses = shared_images(model)[0]
    for user, builder in sorted(uses.items()):      # D217 (rounds eight, nine): never pulled, never built twice
        lines += [f"  {_q(user)}:", f"    image: {_q(built_image(f'puffpai-{package_id}', builder))}",
                  "    pull_policy: never"] + (["    build: !reset null"] if user in built else [])
    for name in [n for n in built if n not in uses]:
        lines += [f"  {_q(name)}:", f"    image: {_q(built_image(f'puffpai-{package_id}', name))}", "    build:",
                  f"      labels: {tag}",
                  f"      extra_hosts: !override {_q(build_hosts(services[name]))}"]
    return "\n".join(lines) + "\n"


#: D217 (round eight): a floor item (a bind outside the folder, a device that is not a disk, a reserved device that
#: is not a GPU) while no floor card for it is built.
FLOOR_NOT_BUILT_TRY = "BuildBot does not give an app this yet ({what}), so it was not tried."
FLOOR_NOT_BUILT_APP = "BuildBot does not give an app this yet ({what}), so it was not started."


def override(manifest: dict, compose_path: Path | str, *, proxy_url: str | None = None,
             allow_floor: bool = False, package_dir: Path | str | None = None, model: dict | None = None,
             env: dict | None = None, host_proxy_port: int = 8421, host_gateway: bool = False,
             bot: str = "", trying: bool = False, runner: Runner = _run, install: str = "",
             project: str | None = None, out_dir: Path | str | None = None,
             profiles: list[str] | tuple = ()) -> Path:
    """Write the wall for one Docker package; returns the override's path (lane L1 calls this at each start).

    *proxy_url* is the package's fresh proxy credential (``proxy.Credentials.issue``);
    when None, the running Core's credentials mint one. ``allow_floor`` only after the
    owner's floor-level Yes for exactly those items; the package then shows "not held".

    D217 (item 4): with *out_dir* (a folder the Core owns, outside the app's folder and outside anything a try or app
    can write), the model the wall CHECKED is written there as ``resolved.json`` beside the override and an empty
    ``empty.env``, and compose then runs only from those (:func:`run_args`): a change to the app's files, ``.env`` or
    an included file after the check has no effect until the wall checks again. *project*: the project it runs as, so
    the check judges the names it will really have. A try's file may not set its own top-level ``name:``.
    """
    package_id = str(manifest.get("id") or "")
    # D217 (round nine): a try's own top-level name: is ignored (the Core's -p wins, seen on Compose 5.3.1)
    paths = None
    if model is None:
        # D217 (round seven): every file an include or extends chain reaches is inside the app's folder, followed
        # through every file on the way (Docker's resolved file keeps no trace of them)
        from .compose_keys import FILE_OUTSIDE_APP as _FO_APP, FILE_OUTSIDE_TRY as _FO_TRY, chain_outside
        from .compose_volumes import _inside as _in
        chain = chain_outside(Path(package_dir) if package_dir else Path(compose_path).parent, inside=_in,
                              start=compose_path)
        if chain:
            raise WallRefused([(_FO_TRY if trying else _FO_APP).format(what="; ".join(chain)[:300])])
        model = load_model(compose_path, env=env, runner=runner, project=project, profiles=profiles, minimal=trying,
                           trying=trying)
        paths = load_paths(compose_path, env=env, runner=runner, project=project, profiles=profiles, trying=trying)
    folder = Path(package_dir) if package_dir else Path(compose_path).parent
    problems, floor = check(model, folder, trying=trying)
    if paths is not None:
        # D217 (round six): env_file and label_file as Docker reads them (the resolved file has read them already)
        from .compose_keys import FILE_OUTSIDE_APP, FILE_OUTSIDE_TRY, files_outside
        from .compose_volumes import _inside
        files = files_outside(paths, folder, inside=_inside)
        if files:
            problems.insert(0, (FILE_OUTSIDE_TRY if trying else FILE_OUTSIDE_APP).format(what="; ".join(files)[:300]))
    if problems:
        raise WallRefused(problems)
    if floor and not allow_floor:
        # D217 (round eight): no floor card exists for these (no caller can pass allow_floor), so the words say what is
        # true, never a PIN or Windows Hello step she can't take
        words = FLOOR_NOT_BUILT_TRY if trying else FLOOR_NOT_BUILT_APP
        raise WallRefused([words.format(what="; ".join(floor)[:300])])
    if proxy_url is None:
        from .service import current
        proxy_url = current().credentials.issue(package_id)
    inlines = None
    if trying:
        from .compose_keys import BUILD_UNCHECKED_TRY, checked_dockerfiles
        from .compose_volumes import _inside as _in2
        inlines = checked_dockerfiles(model, folder, inside=_in2)
        odd = sorted(n for n, t in inlines.items() if t is None)
        if odd:
            raise WallRefused([BUILD_UNCHECKED_TRY.format(what=f"{odd[0]}: its Dockerfile is not UTF-8 text")])
        # D217 (round fourteen): text with a FROM for every build (a shared build is reset, never built twice), and
        # no image named by digest
        from .compose_keys import shared_images, try_build_refusals
        uses = shared_images(model)[0]
        refused = try_build_refusals({"services": {n: s for n, s in (model.get("services") or {}).items()
                                                   if n not in uses}}, inlines)
        if refused:
            raise WallRefused(refused)
    text = render(package_id, model, proxy_url, host_proxy_port=host_proxy_port, host_gateway=host_gateway,
                  bot=bot, trying=trying, install=install, project=project, inlines=inlines)
    if out_dir is not None:
        snap = Path(out_dir)
        snap.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(snap, 0o700)                       # owner only where the system honours it (POSIX)
        except OSError:
            pass
        (snap / "resolved.json").write_text(json.dumps(model, indent=1), encoding="utf-8", newline="\n")
        (snap / "empty.env").write_text("", encoding="utf-8")
        out = snap / "compose.puffpai.yml"
        out.write_text(text, encoding="utf-8", newline="\n")
        if trying:
            _assert_inline(project, folder, snap, env=env, runner=runner, profiles=profiles)
    else:
        out = folder / ".buildbot" / "compose.puffpai.yml"
        out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8", newline="\n")
    (out.parent / "wall.json").write_text(json.dumps({"package": package_id, "not_held": sorted(floor),
                                                      "held_by_probe": None}, indent=1), encoding="utf-8")
    return out


def _assert_inline(project: str | None, folder: Path, snap: Path, *, env: dict | None, runner: Runner,
                   profiles: list[str] | tuple = ()) -> None:
    """D217 (round fourteen): what Docker itself makes of the Core's two files (the merged model it will run): every
    service with a build has a non-empty ``dockerfile_inline`` and no ``dockerfile``. Otherwise, or when Docker gives
    no model, the try is refused (and the files are taken away, so nothing runs from them)."""
    from .compose_keys import DOCKERFILE_MISSING_TRY
    from .compose_volumes import docker_env
    words = DOCKERFILE_MISSING_TRY
    try:
        on = [w for name in profiles for w in ("--profile", str(name))]   # round fifteen: as the run will be
        r = runner(["docker", "compose", *run_args(project or "pp-wallcheck", folder, snap), *on, "config", "--format",
                    "json"], cwd=str(folder), env=docker_env(env))
        got = json.loads((getattr(r, "stdout", "") or "").strip() or "null") if getattr(r, "returncode", 1) == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        got = None
    services = got.get("services") if isinstance(got, dict) and isinstance(got.get("services"), dict) else None
    bad = services is None or any(
        isinstance(s, dict) and s.get("build") and (not isinstance(s["build"], dict)
                                                     or not str(s["build"].get("dockerfile_inline") or "").strip()
                                                     or s["build"].get("dockerfile"))
        for s in services.values())
    if bad:
        for name in ("compose.puffpai.yml", "resolved.json"):
            try:
                (snap / name).unlink()
            except OSError:
                pass
        raise WallRefused([words if services is not None else
                           DOCKER_UNREADABLE_TRY.format(why="it gave no model of the Core's own files.")])


def run_args(project: str, folder: Path | str, out_dir: Path | str) -> list[str]:
    """D217 (item 4): the global part of every compose call after a check (after ``docker compose``): the project, the
    app's folder for relative paths, the Core's own empty env file (no ``.env`` is read again), and ONLY the two files
    the Core wrote in *out_dir*. Nothing a try writes is read."""
    snap = Path(out_dir)
    return ["-p", project, "--project-directory", str(folder), "--env-file", str(snap / "empty.env"),
            "-f", str(snap / "resolved.json"), "-f", str(snap / "compose.puffpai.yml")]


def _gateways(network: str, runner: Runner) -> list[str] | None:
    """The IPv4 gateway addresses Docker names for *network*. Empty: it answered and names none, so there is no such
    address on this computer. None: the engine gave no readable answer, which proves nothing."""
    r = runner(["docker", "network", "inspect", network, "--format", "{{json .IPAM.Config}}"], timeout=20)
    if r.returncode != 0 or not (r.stdout or "").strip():
        return None
    try:
        config = json.loads(r.stdout)
    except ValueError:
        return None
    if config is None:
        return []
    if not isinstance(config, list) or not all(isinstance(c, dict) for c in config):
        return None
    return [g for g in (str(c.get("Gateway") or "") for c in config) if g and "." in g]


def bridge_gateway(*, runner: Runner = _run) -> str:
    """The address of Docker's bridge on this computer, or ``""``. Only a private address is an answer:
    never every address, this computer's loopback, a link-local or a public address."""
    try:
        found = _gateways("bridge", runner)
    except (OSError, subprocess.SubprocessError):
        return ""
    for gateway in found or []:
        try:
            ip = ipaddress.ip_address(gateway)
        except ValueError:
            continue
        if ip.is_private and not (ip.is_unspecified or ip.is_loopback or ip.is_link_local):
            return gateway
    return ""


def _engine_os(runner: Runner) -> str:
    """What the engine calls its operating system. Raises :class:`WallRefused` in plain words when none answers."""
    why = "Docker is installed, but its engine is not answering. Start Docker, then start this app again."
    try:
        r = runner(["docker", "info", "--format", "{{.OperatingSystem}}"], timeout=20)
    except (OSError, subprocess.SubprocessError):
        raise WallRefused([why]) from None
    if r.returncode == 0 and (r.stdout or "").strip():
        return r.stdout.strip()
    if "permission denied" in f"{r.stdout or ''} {r.stderr or ''}".lower():
        why = ("Docker is installed, but this user may not use it. Add this user to the docker group, sign in again, "
               "then start this app again.")
    raise WallRefused([why])


def wall_kw(proxy: Any, *, runner: Runner = _run) -> dict:
    """The wall's arguments for this start, read at this start: ``override(..., **wall_kw(proxy))``.

    On plain Linux Docker this also makes the proxy listen on Docker's bridge, so it is there in time for the
    compose start, whenever the engine came up. Anywhere else nothing changes, and with no ``docker`` program
    the start goes on to say "Docker is not installed on this computer." Raises :class:`WallRefused` in plain
    words when a Docker app can't have a way out here; only that app is refused, the Core runs on."""
    kw: dict = {"host_proxy_port": int(proxy.port)}
    if not _LINUX or not shutil.which("docker"):
        return kw
    if "docker desktop" in _engine_os(runner).lower():
        return kw                          # Docker Desktop has host.docker.internal and reaches 127.0.0.1 itself
    address = bridge_gateway(runner=runner)
    if not address:
        raise WallRefused(["The address of Docker's bridge network could not be found, so this Docker app would "
                           "have no way to the Bridge. It was not started."])
    try:
        proxy.listen_also(address)
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        why = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
        raise WallRefused([f"The Bridge proxy could not listen on Docker's bridge address {address}, port {kw['host_proxy_port']} "
                           f"({why}), so this Docker app would have no way to the Bridge. It was not started."]) from None
    return {**kw, "host_gateway": True}


def _inner_problem(package_id: str, runner: Runner) -> str:
    """Does this app's inner network leave a way to this computer? ``""`` when the engine answered and names no gateway
    that is an address here. A failed read fails closed."""
    try:
        gateways = _gateways(inner_network(package_id), runner)
    except (OSError, subprocess.SubprocessError):
        gateways = None
    if gateways is None:
        return "The app's inner Docker network could not be read, so nothing shows the Docker wall holds."
    if any(_is_here(g) for g in gateways):
        return ("This Docker engine gave this computer an address on the app's inner network, so the app could reach "
                "this computer and the Docker wall does not hold here.")
    return ""


def gate_problem(run: Callable[[list[str]], int], host_proxy_port: int, package_id: str, *, tries: int = 2,
                 pause: float = 1.0, runner: Runner = _run) -> str:
    """After a start on plain Linux Docker: did the wall hold, and can the app's gate reach the proxy? ``""``, or the
    plain reason. No containers are started for it. *run* runs ``docker compose <args>`` for this app and gives the
    exit code. The gate's try is a bare connection: it opens nothing and sends no credential, so the proxy writes no
    ledger line for it."""
    problem = _inner_problem(package_id, runner)
    if problem:
        return problem
    args = ["exec", "-T", GATE, "socat", "-u", "OPEN:/dev/null",
            f"TCP:{HOST_ALIAS}:{int(host_proxy_port)},connect-timeout={GATE_CONNECT_S}"]
    for attempt in range(max(1, tries)):
        if attempt:
            time.sleep(pause)
        if run(args) == 0:
            return ""
    return (f"This Docker app can't reach the Bridge proxy on this computer (port {int(host_proxy_port)}). A firewall "
            "such as ufw may be stopping containers from reaching this computer. PuffPAI does not change your "
            "firewall. Allow Docker's networks to reach that port, then start the app again.")


def _is_here(address: str) -> bool:
    """Is *address* one of this computer's own addresses? Only binding a throwaway socket to it, no listener."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((address, 0))
        return True
    except OSError:
        return False


def probe(package_id: str, *, core_port: int = 8420, proxy_port: int | None = None, bot: str = "",
          runner: Runner = _run, install: str = "") -> dict:
    """The Core's own test (F11): from the inner network, try the internet and this computer.
    Every try must fail. ``{"held": bool, "reached": [what got through]}``.

    Honest (D183): the probe's own small image (``PROBE_IMAGE``, pinned by digest) is downloaded by Docker
    Desktop itself, from Docker Hub, the first time, outside the Bridge, like any Docker download. Only what
    runs inside the probe is tested; its download is not held.

    On Linux this computer has other addresses than Docker Desktop's. A closed port looks the same as no way
    there, so the inner network's gateway must also not be an address of this computer at all. An engine that
    answers and names no gateway has none to try; only a failed read is ``probe_failed``."""
    net = inner_network(package_id)
    tries = {"internet_by_number": "https://1.1.1.1", "internet_by_name": "https://example.com",
             "this_computer_by_name": f"http://{HOST_ALIAS}:{core_port}",
             "this_computer_by_number": f"http://192.168.65.254:{core_port}"}
    reached = []
    tag = docker_labels.argv(docker_labels.labels(bot, package_id, "probe", install=install or None))
    if _LINUX:
        try:
            inner = _gateways(net, runner)
        except (OSError, subprocess.SubprocessError):
            inner = None
        if inner is None:
            return {"held": False, "reached": ["probe_failed"]}
        if any(_is_here(g) for g in inner):
            reached.append("this_computer_by_inner_gateway")
        tries.update({f"this_computer_at_{g}": f"http://{g}:{core_port}" for g in inner})
        bridge = bridge_gateway(runner=runner)
        if bridge:
            tries[f"this_computer_at_{bridge}"] = f"http://{bridge}:{core_port}"
            if proxy_port:
                tries["proxy_without_the_gate"] = f"http://{bridge}:{proxy_port}"
    for what, url in tries.items():
        try:
            r = runner(["docker", "run", "--rm", *tag, "--network", net, PROBE_IMAGE, "-s", "-k", "-m", "5",
                        "-o", "/dev/null", url], timeout=60)
        except (OSError, subprocess.SubprocessError):
            return {"held": False, "reached": ["probe_failed"]}
        if r.returncode == 0:
            reached.append(what)
        elif r.returncode == 125:          # docker itself could not run the probe: not proven
            return {"held": False, "reached": ["probe_failed"]}
    return {"held": not reached, "reached": reached}


__all__ = ["GATE", "GATE_IMAGE", "PROBE_IMAGE", "WallRefused", "bridge_gateway", "build_labels", "check", "gate_problem", "inner_network", "run_args",
           "load_model", "outer_network", "override", "probe", "render", "wall_kw"]
