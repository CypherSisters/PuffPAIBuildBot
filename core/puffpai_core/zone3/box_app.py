r"""D199: an app tried in a Docker box is installed to run in one (the installed app's box).

D193 boxed a found Python or Node.js app's try, but once installed it ran as a program on this computer, as her: the
protection ended exactly when the app became permanent. Now the Core's record of the try (``.buildbot/pins.json``,
written by the Core, covered by the tree hash, her Yes and D196's start check) says ``"box": true`` when the try ran in
a box (``Trials._write_pins``), and for that app every program Steward and the Core start for it runs in a box made by
the same code as the try's (``toolsmith_host.try_box.Box``, ``kind="app"``), never as her:

- its setup steps: D196's pinned replay (pip ``--require-hashes --no-deps -r <lock>``, ``npm ci``), checked against
  the box's own platform (the lock was taken in a box), :func:`setup`;
- its start command (:func:`start`), its health command (:func:`run_once`) and its MCP server over stdio (the brain's
  client and Caretaker, :func:`stdio`).

What Docker enforces for each of them: the same digest-pinned ``python:3.12-slim`` or ``node:22-slim`` image as the
try; the package folder at ``/app`` (read-write, as the try had it) with its ``.buildbot`` (the Core's files) read-only
over it, and its data folder at ``/data``: no other host folder, never the Docker engine socket; an ``--internal``
network whose one way out is the gate (the wall's own pinned image) to the Bridge proxy, with this start's own Bridge
credential given by name, never on a command line; ``--cap-drop ALL``, ``no-new-privileges``, user 1000, 512
processes, 2 GB; the D191 labels (role ``app``, ``gate`` or ``page``); a page only through the page gate on
``127.0.0.1:<its port>``. Nothing is downloaded when it starts (D183): the images come while it installs, under her
install Yes, and the install card says so.

Never a fallback to running as her: when Docker does not answer, it does not start (:data:`START_DOCKER`). The box's
containers, networks and its Python's volume exist only while it runs; Stop (and so Remove) takes them all away, and a
Core that stopped mid-run leaves leftovers that the next start of the same app sweeps (by name and this bot's labels).
Its ``.venv`` site-packages and ``node_modules`` are in the package folder, so D196's start check and D197's rules see
them as for any package.

Honest limits: the image downloads at install are outside the Bridge (D183); the app's Bridge credential is in its
container's environment, so anything that can read Docker can read it there; a boxed app can't reach the Core API on
this computer (its own network has no way there), so an app that calls back into PuffPAI does not work boxed; the
folder is read-write in the box (as in the try), so the app can change its own code: D196's start check marks it broken
at its next start, and its ``.buildbot`` can't be changed from inside the box.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..packages import pins

#: The install card's line for an app that runs in a box (replaces D193's "runs as you" line for it).
CARD_LINE = ("Runs in a Docker box on this computer. It can see only its own folder and reach only the hosts you "
             "allow.")
#: Said when Docker does not answer: it does not start, and never as a program on this computer instead.
START_DOCKER = "Start Docker to run this app."
NOT_RUNNING = "{name} runs in a Docker box and is not running now, so it was not started here. Start it first."
SYS_PYTHON = "/usr/local/bin/python"
_PY = re.compile(r"(?i)^(?:python(?:3(?:\.\d+)?)?|pythonw)(?:\.exe)?$")
_NODE_TOOL = re.compile(r"(?i)^(node|npm|npx)(?:\.exe|\.cmd)?$")

_LIVE: dict[str, Any] = {}                     # the package folder -> its running box (try_box.Box)
_LIVE_LOCK = threading.Lock()


class BoxedApp(RuntimeError):
    """A boxed app can't do what was asked now: plain words for her."""


def _cli_env() -> dict:
    """The ``docker`` program's own environment (D217, round six: ``compose_volumes.docker_env``, only the system
    variables docker needs); the box's credential is added by ``Box.env_for``, and nothing here reaches the box but by
    name."""
    from .compose_volumes import docker_env
    return docker_env()


def _key(folder: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(folder)))


def live(folder: Path | str) -> Any:
    with _LIVE_LOCK:
        return _LIVE.get(_key(folder))


def boxed(folder: Path | str, origin: Any) -> bool:
    """Does the Core's record of this adopted app say it runs in a box? Raises ``pins.PinsError`` when there is a
    record that can't be read (callers then treat it as boxed: never run as her on an unreadable record)."""
    return pins.boxed(pins.read(Path(folder), origin))


def wanted(steward: Any, id: str, folder: Path | str) -> bool:
    """Steward's one question: does *id* run in a box? Its box is up now, or the Core's record says so. A record
    that can't be read counts as yes (fail closed). A record changed or removed since setup also stops its next start
    (D196's start check covers ``.buildbot``)."""
    if live(folder) is not None:
        return True
    row = (steward.registry.get(id) if steward.registry is not None else None) or {}
    try:
        return boxed(folder, row.get("origin"))
    except pins.PinsError:
        return True


def _try_box():
    from .toolsmith_host import try_box
    return try_box


def make(steward: Any, id: str, folder: Path, env: dict, *, port: int | None, pull: bool, python: bool) -> Any:
    """The app's box (not up yet). Raises ``StewardError`` with plain words: Docker not answering is
    :data:`START_DOCKER`, never a start as her."""
    from ..steward.steward import StewardError
    tb = _try_box()
    why = tb.engine()
    if why:
        raise StewardError(f"{START_DOCKER} {why}")
    try:
        kw = dict(steward.docker_wall_kw(id)) if steward.docker_wall_kw is not None else {}
    except Exception as exc:  # noqa: BLE001 - no way out for it here: it does not start
        raise StewardError(f"Its Docker box would have no way to the Bridge, so it was not started: {exc}") from None
    proxy_url = str(env.get("HTTPS_PROXY") or "")
    host_port = kw.get("host_proxy_port")
    if not isinstance(host_port, int):
        m = re.search(r":(\d{2,5})$", proxy_url)
        host_port = int(m.group(1)) if m else 0
    try:
        from .. import install_id
        return tb.Box(folder, id, port, proxy_url, bot=steward.state.name, install=install_id.get(steward.state),
                      host_proxy_port=host_port,
                      host_gateway=bool(kw.get("host_gateway")), kind="app", data=steward.data_dir(id), pull=pull,
                      python=python, runner=tb._run,
                      app=str((steward.registry.get(id) or {}).get("name") or id))   # D217: in her words if refused
    except tb.BoxError as exc:
        raise StewardError(str(exc)) from None


def clear_leftovers(steward: Any, id: str) -> list[str]:
    """D212: an installed app's box leftovers that nothing uses (after a hard stop, and a bot folder moved: a new install
    id), by the app's exact names; for Remove. Another BuildBot running it: nothing is touched, and the plain line is
    raised (``try_box.BoxInUse``). Docker not answering: nothing."""
    from .. import install_id
    tb = _try_box()
    if tb.engine():
        return []
    return tb.clear_app_leftovers(steward.state.name, id, install_id.get(steward.state))


def values(box: Any, port: int | None, python: bool) -> dict[str, str]:
    """The placeholders as the box sees them (Steward's own are this computer's paths)."""
    tb = _try_box()
    return {"port": str(port or ""), "python": f"{tb.VENV}/bin/python" if python else SYS_PYTHON, "node": "node",
            "data": tb.DATA, "pkg": tb.WORK}


def command(parts: list[Any], vals: dict[str, str], python: bool) -> tuple[str, list[str], list[str]]:
    """``(image, program, arguments)`` in the box for a manifest's command words (placeholders not yet filled). Only
    its own Python, Node.js, npm and npx run in its box; anything else is refused, never run here instead."""
    from ..steward.steward import fill
    tb = _try_box()
    if not parts:
        raise tb.BoxError("It names no program, so nothing was run.")
    first = str(parts[0])
    rest = [fill(str(p), vals) for p in parts[1:]]
    if first == "{python}" or _PY.match(first):
        return tb.PYTHON_IMAGE, [vals["python"] if (first == "{python}" or python) else SYS_PYTHON], rest
    if first == "{node}":
        return tb.NODE_IMAGE, ["node"], rest
    m = _NODE_TOOL.match(first)
    if m:
        return tb.NODE_IMAGE, [m.group(1).lower()], rest
    raise tb.BoxError(tb.NOT_BOXED.format(name=Path(first).name[:80]))


def _guard(program: list[str], args: list[str], block: dict, env: dict | None = None) -> tuple[list[str], dict]:
    """D194 in the box: a package's own setup program stays off (npm scripts, pip source builds) unless the app's card
    named it (``setup_programs``). ``jobs.Job.spawn`` only sees ``docker run``, so the guard goes on the program's own
    line here, once (the box names npm ``npm``, which the guard knows by its name). Returns ``(arguments, env)``: *env*
    with the guard's variables, which ``Box.env_for`` passes into the box. A refusal is said, and nothing runs."""
    from ..steward import install_scripts, noshell
    tb = _try_box()
    try:
        guarded, genv = install_scripts.guard([*program, *args], dict(env or {}),
                                              install_scripts.allowed(block.get("setup_programs")))
    except noshell.NoShell as exc:
        raise tb.BoxError(exc.reason) from None
    if guarded[:len(program)] != list(program):
        raise tb.BoxError("Its program line could not be checked, so it was not run.")
    return guarded[len(program):], genv


def _extra(steward: Any, id: str, block: dict, vals: dict[str, str], *, token: str | None = None,
           keys: dict | None = None, port: int | None = None) -> dict[str, str]:
    """What the app gets in its box besides the box's own: its run block's ``env`` (D51, the box's placeholders; never
    a name the box sets itself, like HOST), the Core's ``PUFFPAI_*`` and its keys. All given by name."""
    from ..steward.steward import block_env
    out = {k: v for k, v in block_env(block, vals).items() if k.upper() not in ("HOST", "PORT")}
    out.update({"PUFFPAI_DATA": _try_box().DATA, "PUFFPAI_API": str(getattr(steward, "core_api", "") or "")})
    if port:
        out["PUFFPAI_PORT"] = str(port)
    if token:
        out["PUFFPAI_TOKEN"] = token
    out.update({str(k): str(v) for k, v in (keys or {}).items()})
    return out


def platform(box: Any) -> dict:
    """The box's platform in the words of pip's report (what a lock taken in a box says), for the replay's check."""
    machine = ""
    try:
        r = box.runner([box.docker, "info", "--format", "{{.Architecture}}"], timeout=20)
        machine = (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:  # noqa: BLE001 - unknown: the replay then refuses (it can't match)
        machine = ""
    return {"sys_platform": "linux", "platform_machine": machine, "python_version": "3.12",
            "implementation_name": "cpython"}


# -- Steward's hooks ------------------------------------------------------------------------------------------------

def setup(steward: Any, id: str, folder: Path, manifest: dict, block: dict, env: dict, log: Path) -> None:
    """Its install steps, D196's pinned replay, each in the app's box (``install`` phase: her install Yes's hosts).
    The images come now, under that Yes (D183). Everything the box made goes at the end."""
    from ..steward import jobs
    from ..steward.steward import (SETUP_TIMEOUT_S, PinRefused, StewardError, block_cwd, setup_argv)
    tb = _try_box()
    python = bool(block.get("python"))
    box = make(steward, id, folder, env, port=None, pull=True, python=python)
    steward.say(id, "setting up in its Docker box")
    try:
        try:
            box.up()
            if python:
                got = box.venv({"ok": True, "said": ""}, env=env)
                if not got.get("ok"):
                    raise StewardError(f"Its own Python in its Docker box could not be made: {got.get('said')}")
        except tb.BoxError as exc:
            raise StewardError(str(exc)) from None
        vals = values(box, None, python)
        extra = _extra(steward, id, block, vals)
        cwd = block_cwd(folder, block)
        try:
            replay = pins.Replay.of(folder, (steward.registry.get(id) or {}).get("origin"), folder / ".buildbot",
                                    box={"platform": platform(box)})
        except pins.PinsError as exc:
            raise PinRefused(str(exc)) from None
        try:
            for i, line in enumerate(block.get("setup", []), 1):
                parts = setup_argv(line)
                if parts is None:                    # a Core file step: the Core's own, nothing of the app runs
                    steward._file_step(id, folder, block, line, i, env, log)
                    continue
                try:
                    steps = replay.steps(parts, pins.cwd_of(block))
                except pins.PinsError as exc:
                    raise PinRefused(str(exc)) from None
                for words in steps:
                    try:
                        image, program, args = command(words, vals, python)
                        args, genv = _guard(program, args, block, env)
                        args = [box._arg(a, cwd) for a in args]
                        argv, client, name = box.run_argv(image, program, args, box._in_box(cwd) or tb.WORK, genv,
                                                          extra=extra)
                    except tb.BoxError as exc:
                        raise StewardError(f"Setup step {i} ({line}) was not run: {exc}") from None
                    steward.say(id, f"setup step {i} in its Docker box: {' '.join([*program, *args])}"[:2000])
                    since = log.stat().st_size if log.is_file() else 0
                    try:
                        code = jobs.run(argv, cwd, client, log, SETUP_TIMEOUT_S)
                    finally:
                        box.remove(name)
                    if code != 0:
                        if replay.mismatch(log, since):
                            raise PinRefused(pins.PIN_MISMATCH)
                        why = "it ran out of time" if code == -1 else f"exit {code}"
                        raise StewardError(f"Setup step {i} ({line}) failed in its Docker box ({why}). See its log.")
        finally:
            replay.close()
    finally:
        box.close()


def start(steward: Any, id: str, row: dict, folder: Path, manifest: dict, block: dict, env: dict,
          port: int | None, token: str | None, keys: dict) -> Any:
    """Start it in its box: a server with ``start`` (its page through the page gate on 127.0.0.1:<port>), or only its
    box for an MCP server over stdio (the Core starts that on demand, :func:`stdio`). Returns Steward's ``Running``."""
    from ..steward import jobs
    from ..steward.steward import Running, StewardError, block_cwd
    tb = _try_box()
    python = bool(block.get("python"))
    server = bool(block.get("start"))
    box = make(steward, id, folder, env, port=port if server else None, pull=False, python=python)
    job = None
    try:
        try:
            box.up()
            if python:
                got = box.venv({"ok": True, "said": ""}, env=env)
                if not got.get("ok"):
                    raise StewardError(f"{row['name']} was not started: {got.get('said')}")
        except tb.BoxError as exc:
            raise StewardError(f"{row['name']} was not started: {exc}") from None
        if not server:
            running = Running(id, "stdio", None, token, time.time(), box=box)
        else:
            vals = values(box, port, python)
            cwd = block_cwd(folder, block)
            try:
                image, program, args = command(block["start"], vals, python)
                args, genv = _guard(program, args, block, env)
                args = [box._arg(a, cwd) for a in args]
                argv, client, name = box.run_argv(image, program, args, box._in_box(cwd) or tb.WORK, genv, port=port,
                                                  server=True, extra=_extra(steward, id, block, vals, token=token,
                                                                             keys=keys, port=port))
            except tb.BoxError as exc:
                raise StewardError(f"{row['name']} was not started: {exc}") from None
            steward.say(id, f"start in its Docker box on port {port}: {' '.join([*program, *args])}"[:2000])
            try:
                job = jobs.Job.spawn(argv, cwd, client, steward.log_path(id))
            except OSError as exc:
                raise StewardError(f"{row['name']} could not start: {exc.strerror or exc}.") from None
            if not job.contained:
                job.terminate()
                job.close()
                raise StewardError(f"{row['name']} could not be held in a job of its own, so it was stopped before "
                                   "it ran.")
            running = Running(id, "command", port, token, time.time(), job=job, box=box)
    except BaseException:
        box.close()
        raise
    with _LIVE_LOCK:
        _LIVE[_key(folder)] = box
    return running


def stop(running: Any) -> None:
    """Steward's stop: everything the box made goes (containers, networks, its Python's volume)."""
    box = getattr(running, "box", None)
    if box is None:
        return
    with _LIVE_LOCK:
        for k in [k for k, v in _LIVE.items() if v is box]:
            _LIVE.pop(k, None)
    box.close()


def run_once(steward: Any, id: str, folder: Path, block: dict, words: list[str], timeout_s: float) -> int:
    """A health command, in the running app's box (never on this computer). Not running, or refused: 1, said in its
    log."""
    from ..steward import jobs
    from ..steward.steward import block_cwd
    tb = _try_box()
    box = live(folder)
    if box is None:
        steward.say(id, "health command not run: it runs in a Docker box, and that box is not running")
        return 1
    python = bool(block.get("python"))
    vals = values(box, box.port, python)
    try:
        cwd = block_cwd(folder, block)
        image, program, args = command(words, vals, python)
        args, genv = _guard(program, args, block, _cli_env())
        argv, client, name = box.run_argv(image, program, [box._arg(a, cwd) for a in args],
                                          box._in_box(cwd) or tb.WORK, genv,
                                          extra=_extra(steward, id, block, vals))
    except Exception as exc:  # noqa: BLE001 - a command the box can't run is never run here instead
        steward.say(id, f"health command not run: {exc}"[:400])
        return 1
    try:
        return jobs.run(argv, folder, client, steward.log_path(id), timeout_s)
    finally:
        box.remove(name)


# -- the Core's MCP client (the brain) and Caretaker's tools check --------------------------------------------------

def stdio(folder: Path | str, manifest: dict, origin: Any, words: list[Any],
          base_env: Callable[[], dict] | None = None) -> tuple[list[str], Callable[[], dict]] | None:
    """An installed app's MCP server over stdio: None when it is not a boxed app (it starts as before); else
    ``(docker run -i ... argv, env)``, *env* a function for the docker program's environment at each start (the box's
    credential and the app's settings, given by name). Raises :class:`BoxedApp` when it is boxed and not running (or
    its record can't be read): never started on this computer instead."""
    from ..steward.steward import run_block
    folder = Path(folder)
    name = str(manifest.get("name") or folder.name)
    box = live(folder)
    if box is None:
        try:
            if not boxed(folder, origin):
                return None
        except pins.PinsError:
            raise BoxedApp("Its record of the tried files can't be read, so its tools were not started.") from None
        raise BoxedApp(NOT_RUNNING.format(name=name))
    tb = _try_box()
    block = run_block(manifest) or {}
    python = bool(block.get("python"))
    vals = values(box, None, python)
    try:
        image, program, args = command(list(words), vals, python)
        args, genv = _guard(program, args, block)
        cwd = folder
        argv, _client, _name = box.run_argv(image, program, [box._arg(a, cwd) for a in args], tb.WORK, genv,
                                            interactive=True, extra={**{k: "" for k in _names(manifest, block, vals)}})
    except tb.BoxError as exc:
        raise BoxedApp(f"{name}'s tools were not started: {exc}") from None
    own = _extra(None, "", block, vals)
    wanted = set(_names(manifest, block, vals))

    def env() -> dict:
        from .compose_volumes import docker_env
        got = {}
        if base_env is not None:
            try:
                got = dict(base_env())
            except Exception:  # noqa: BLE001 - no settings read: it starts with the box's own only
                got = {}
        # D217 (round six): the docker program gets only docker_env and the settings it passes in by name
        got = docker_env({k: v for k, v in got.items() if k in wanted})
        got.update(own)                          # the box's values for its settings, never this computer's paths
        for k in tb._SECRET_NAMES:
            got[k] = box.gate_url
        return got
    return argv, env


def _names(manifest: dict, block: dict, vals: dict) -> list[str]:
    """Every setting a stdio server may get, by name: its run block's ``env``, the Core's and its keys."""
    keys = [str(k.get("name")) for k in (manifest.get("needs") or {}).get("keys", []) if isinstance(k, dict)]
    return [*_extra(None, "", block, vals), "PUFFPAI_TOKEN", *[k for k in keys if k]]


__all__ = ["BoxedApp", "CARD_LINE", "NOT_RUNNING", "START_DOCKER", "boxed", "command", "live", "make", "run_once",
           "setup", "start", "stdio", "stop", "values", "wanted"]
