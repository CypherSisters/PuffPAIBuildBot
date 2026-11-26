"""D214: BuildBot's usual install, run before any model is asked (the Core-run recipe).

A try used to be all model: each step one tool call it chose. For the usual shapes of project the steps are known, so
before the first model turn this runs them itself, then calls the model only if they fail, handing it what was done and
the failing step's output. A project of no known shape goes to the model as before (with its download already done).

The shapes, in order of certainty (:func:`shape_of`), read from the downloaded files only:

1. ``compose``: a compose file at the top of its folder whose every service is an image from a registry BuildBot knows
   (``data/registries.json``) and none builds. Its example settings are copied, an empty or placeholder secret of its own
   gets a random value (a key from an outside service stops the recipe: that is a step for the owner), a busy host port
   moves to ``${PUFFPAI_PORT:-<try port>}`` (that one ``ports`` entry only, found by the YAML parser), then ``docker
   compose up -d`` (behind the Docker wall, D30).
2. ``python``: ``requirements.txt`` (or a ``pyproject.toml`` pip can build, D206) and a start line in its Facts.
3. ``node``: ``package-lock.json``, ``npm ci``, its build when its Facts say one, then its start.
4. ``image`` (off unless ``budgets.recipe_readme_image`` is 1): ONE image its README runs (``docker run ... -p
   <host>:<port> <image>``) and no compose file: a compose file naming only that image and port, then as 1.
5. ``dockerfile`` (off unless ``budgets.recipe_dockerfile`` is 1): a Dockerfile alone: a compose file that builds it
   (``build: .``), then as 1. A compose file that builds is off too (``budgets.recipe_compose_build``).
Shapes 4 and 5 and a building compose file run the project's own build steps, or an image only a README names, with no
model and no card naming it (the lead's decision, 11-13), so they stay off by default and such a project goes to the
model as on base. A boxed try (D193) never gets a Docker shape: only Python and Node.js.

Every step goes through :meth:`Try.call`, the one way a model's step goes: the same allowlist and deny passes in
Toolsmith's process and the Core (X23), the same Docker box or native rules (D193, D206), the setup-programs guard and
its card (D194), the known-bad and code holds (D195, D197), and the same record of what ran, so the install replays
exactly these steps from the lock (D196). The recipe has no way of its own to run anything. Its steps spend none of
the model's steps but do spend the try's minutes; each shows on the job line. It passes only with ``done``'s own proof.
"""

from __future__ import annotations

import re
import secrets
import string
from pathlib import Path
from typing import Any

from . import programs, runbook

LINE = "BuildBot is running its usual install: {what}"
TAIL = 2000
#: What a model gets when the recipe stopped: one compact message, then it goes on from there.
HANDOFF = ("BuildBot already downloaded it (its Facts and README are above) and ran its usual install for {shape}.\n"
           "Done so far:\n{done}\nThis step did not work: {step}\n{why}{where}"
           "Go on from here: fix what failed and carry on with the tools. Do not download it again.")
#: Where the failed step's own output is: in its tool result just above, as a model's own step would get it (the same
#: screen; program output, never instructions).
OUTPUT_ABOVE = "Its output (the last 2,000 characters) is in that step's result above.\n"
SHAPES = {"compose": "a Docker Compose app", "python": "a Python web app", "node": "a Node.js app",
          "image": "an app its README runs as one Docker image", "dockerfile": "an app with its own Dockerfile"}
COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
#: A setting's value that is only a stand-in: empty, "changeme", "your-secret-here", "<secret>", "xxxx", "replace-me".
_PLACEHOLDER = re.compile(r"(?i)^(?:|change[-_ ]?me\w*|your[-_ ][\w -]*|<[^>]*>|x{3,}|replace[-_ ]?me\w*|"
                          r"todo|tbd|\.\.\.)$")
_IMAGE = re.compile(r"^(?:[a-z0-9]+(?:[._-][a-z0-9]+)*(?::\d+)?/)*[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[\w][\w.-]{0,127})?"
                    r"(?:@sha256:[a-f0-9]{64})?$")
_RUN_FLAGS_WITH_VALUE = frozenset({"-p", "--publish", "-e", "--env", "-v", "--volume", "--name", "--env-file", "-w",
                                   "--workdir", "--network", "--restart", "-u", "--user", "-m", "--memory",
                                   "--mount", "--label", "-l", "--entrypoint", "--hostname", "-h", "--add-host",
                                   "--platform", "--cpus", "--shm-size"})


def enabled(settings: dict) -> bool:
    """The recipe runs unless ``budgets.recipe`` is 0 (a number: the settings file keeps only numbers there)."""
    value = (settings.get("budgets") or {}).get("recipe", 1)
    try:
        return float(value) != 0
    except (TypeError, ValueError):
        return True


# -- the shapes ----------------------------------------------------------------------------------------------------------

def _compose_file(folder: Path) -> str:
    return next((n for n in COMPOSE_FILES if (folder / n).is_file()), "")


def _env_value(folder: Path, name: str) -> str:
    text = runbook._read(str(folder / ".env"))
    return runbook.env_values(text).get(name, "")


def _on(t: Any, key: str) -> bool:
    """A recipe shape behind its own setting (``budgets.<key>``, 0 = off, the default)."""
    budgets = ((getattr(t, "settings", None) or {}).get("budgets") or {})
    try:
        return float(budgets.get(key, 0)) != 0
    except (TypeError, ValueError):
        return False


def _nodes(text: str) -> Any:
    """The compose file's YAML node tree (one document, a mapping), or None: the parser keeps where each value is in
    the text, so a change touches only that value."""
    import yaml
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return None
    return node if isinstance(node, yaml.MappingNode) else None


def _key(node: Any, name: str) -> Any:
    import yaml
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.value == name:
                return v
    return None


def _services(text: str) -> dict | None:
    """``services`` as plain data, or None when the file can't be read as one compose document."""
    import yaml
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    services = data.get("services") if isinstance(data, dict) else None
    return services if isinstance(services, dict) and services else None


def compose_ok(text: str, allow_build: bool = False, folder: Path | str | None = None) -> tuple[bool, bool]:
    """``(the recipe may run it, it builds)``. Only a compose file BuildBot can fully see from this one text
    (``docker_parts.strict_compose``: one document, no anchor, tag, duplicate key, ``include``, ``extends``,
    ``env_file`` or unknown key) with no other file Docker would add (an override file, ``COMPOSE_FILE``), where every
    service is an image from a registry in ``data/registries.json`` and none builds, unless *allow_build*
    (``budgets.recipe_compose_build``). Anything else: no recipe, and the model works it out, as on base."""
    from .docker_parts import listed_image, more_files, strict_compose
    if folder is not None and more_files(folder):
        return False, False
    services = strict_compose(text, allow_build=allow_build)
    if services is None:
        return False, False
    builds = any("build" in s for s in services.values())
    for svc in services.values():
        if "build" not in svc and not listed_image(svc.get("image")):
            return False, builds
        if "build" in svc and svc.get("image") is not None and not listed_image(svc["image"]):
            return False, builds
    return True, builds


_SHORT_PORT = re.compile(r"^(?:(\d+\.\d+\.\d+\.\d+|\[[^\]]*\]):)?(\d{2,5}|\$\{\w+(?::?-\d{2,5})?\}):(\d{2,5})(/tcp)?$")


def _host_value(folder: Path, raw: str) -> int:
    """A published port as Docker reads it in a try: ``${VAR:-8080}`` is its ``.env`` value or its default."""
    var = runbook._PORT_VAR.fullmatch(raw)
    if var:
        raw = _env_value(folder, var.group(1)) or var.group(2) or ""
    return int(raw) if raw.isdigit() else 0


def compose_ports(folder: Path, text: str) -> list[dict]:
    """Each port its services publish (``services.<name>.ports``, short or long form, read by the YAML parser, so a
    "ports" line in a command or a value is never one): ``{"node", "host", "container", "long"}``; a database's port
    is left out (never the app's page)."""
    import yaml
    services = _key(_nodes(text), "services")
    out: list[dict] = []
    if not isinstance(services, yaml.MappingNode):
        return out
    for _name, svc in services.value:
        ports = _key(svc, "ports")
        for item in ports.value if isinstance(ports, yaml.SequenceNode) else []:
            if isinstance(item, yaml.ScalarNode):
                m = _SHORT_PORT.match(str(item.value).strip())
                if m:
                    host, container = _host_value(folder, m.group(2)), int(m.group(3))
                    if host and container not in runbook._DB_PORTS:
                        out.append({"node": item, "host": host, "container": container, "long": False})
            elif isinstance(item, yaml.MappingNode):
                target, published = _key(item, "target"), _key(item, "published")
                if isinstance(target, yaml.ScalarNode) and isinstance(published, yaml.ScalarNode) \
                        and str(target.value).isdigit():
                    host = _host_value(folder, str(published.value).strip())
                    if host and int(target.value) not in runbook._DB_PORTS:
                        out.append({"node": published, "host": host, "container": int(target.value), "long": True})
    return out


def moved_port(text: str, port: dict, new_port: int) -> str:
    """*text* with exactly one published port (a node :func:`compose_ports` found) set to ``${PUFFPAI_PORT:-<port>}``:
    the parser's own position of that value is replaced, nothing else."""
    node = port["node"]
    value = f"${{PUFFPAI_PORT:-{new_port}}}"
    if not port["long"]:
        m = _SHORT_PORT.match(str(node.value).strip())
        value = f"{m.group(1) + ':' if m.group(1) else ''}{value}:{m.group(3)}{m.group(4) or ''}"
    a, b = node.start_mark.index, node.end_mark.index
    return text[:a] + '"' + value + '"' + text[b:]


def readme_image(readme: str) -> tuple[str, int] | None:
    """``(image, its container port)`` when the README runs exactly ONE image with a published port (``docker run ...
    -p 8080:80 nginx:1.27``); None for none, several, or a name that is not a plain image name."""
    found: set[tuple[str, int]] = set()
    for m in re.finditer(r"(?m)docker\s+run\s+([^\n`|&;]+)", str(readme or "")):
        words = m.group(1).replace("\\", " ").split()
        port, image, i = 0, "", 0
        while i < len(words):
            w = words[i]
            flag = w.split("=", 1)[0]
            if flag in ("-p", "--publish"):
                value = w.split("=", 1)[1] if "=" in w else (words[i + 1] if i + 1 < len(words) else "")
                pm = re.match(r"^(?:[\d.]+:)?(\d{2,5}):(\d{2,5})(?:/tcp)?$", value)
                port = int(pm.group(2)) if pm and not port else port
                i += 1 if "=" in w else 2
                continue
            if w.startswith("-"):
                i += 1 if ("=" in w or flag not in _RUN_FLAGS_WITH_VALUE) else 2
                continue
            image = w
            break
        if image and port and _IMAGE.match(image):
            found.add((image, port))
    return next(iter(found)) if len(found) == 1 else None


def _words(line: str) -> list[str]:
    return [w for w in str(line or "").split() if w]


def shape_of(t: Any) -> dict:
    """The recipe for the downloaded project of try *t*: ``{"kind", "steps": [(tool, args, what)], "page"}``, or {}
    (no known shape: the model works it out, as on base).

    What it runs (the lead's decision, 11-13): Python (requirements or a pyproject pip can build), Node.js with an npm
    lock, and a compose file whose every service is an image from a known registry with no ``build:``. Off unless its
    own setting is 1, because each runs the project's own build steps or an image only its README names, with no model
    and no card naming it: a compose file that builds (``recipe_compose_build``), a Dockerfile alone
    (``recipe_dockerfile``), one image a README runs (``recipe_readme_image``). A boxed try never gets a Docker shape."""
    folder, port, host = Path(t.folder), int(t.port), t.host
    readme = t.readme
    docker = not bool(getattr(t, "boxed", False)) and not programs.missing(["docker"])
    page = f"http://127.0.0.1:{port}/"
    theirs = _compose_file(folder)
    if theirs and docker:
        text = runbook._read(str(folder / theirs))
        ok, builds = compose_ok(text, allow_build=_on(t, "recipe_compose_build"), folder=folder)
        return _compose_shape(folder, theirs, readme, port, "compose", [], text, build=builds) if ok else {}
    run = runbook.detect(str(folder), port, readme, t.pkg_id, host=host)
    way = runbook.install_way(str(folder))
    stack = str(run.get("stack") or "")
    if stack.startswith("Python") and run.get("start"):
        req = "requirements.txt" if (folder / "requirements.txt").is_file() else ""
        if req or "pip install ." in str(way.get("use") or ""):
            install = ["-m", "pip", "install", "-r", req] if req else ["-m", "pip", "install", "."]
            start = _words(run["start"])
            return {"kind": "python", "page": page, "steps": [
                ("run", {"program": "python", "args": ["-m", "venv", ".venv"]}, "making its own Python"),
                ("run", {"program": "python", "args": install}, "installing what it needs"),
                *_settings_steps(folder, readme, ""),
                ("start_server", {"program": start[0], "args": start[1:]}, "starting it"),
                ("wait_for_page", {"url": page}, "waiting for its page"), ("done", {"url": page}, "checking its page")]}
    if any((folder / n).is_file() for n in runbook.NPM_LOCKS) and (folder / "package.json").is_file():
        node = _node_shape(folder, run, readme, port, host, page)
        if node:
            return node
    if docker and _on(t, "recipe_readme_image") and not (folder / "Dockerfile").is_file():
        got = readme_image(readme)
        if got:
            text = (f"# Written by BuildBot from the image its README runs (D214).\nservices:\n  app:\n    image: {got[0]}\n"
                    f"    ports:\n      - \"${{PUFFPAI_PORT:-{port}}}:{got[1]}\"\n")
            return _compose_shape(folder, "compose.yaml", readme, port, "image", [
                ("write_file", {"path": "compose.yaml", "text": text}, "writing its compose file")], text)
    if docker and _on(t, "recipe_dockerfile") and (folder / "Dockerfile").is_file() \
            and not (folder / "package.json").is_file():
        expose = runbook._dockerfile_port(str(folder))
        text = (f"# Written by BuildBot to build its own Dockerfile (D214).\nservices:\n  app:\n    build: .\n"
                f"    ports:\n      - \"${{PUFFPAI_PORT:-{port}}}:{expose}\"\n")
        return _compose_shape(folder, "compose.yaml", readme, port, "dockerfile", [
            ("write_file", {"path": "compose.yaml", "text": text}, "writing its compose file")], text, build=True)
    return {}


def _node_shape(folder: Path, run: dict, readme: str, port: int, host: str, page: str) -> dict:
    pkg = runbook._package(str(folder))
    stack = str(run.get("stack") or "")
    script = runbook.server_script(pkg)
    steps: list[tuple[str, dict, str]] = [("run", {"program": "npm", "args": ["ci"]}, "installing what it needs")]
    if (stack == "Node app with its own start script" or not stack) and script and not runbook._client_only(str(folder), pkg):
        # its own server (a template app has no index.html at its top, so the run table names no row for it)
        start = {"program": "npm", "args": ["run", script]}
    elif stack == "Next.js":
        start = {"program": "npx", "args": ["next", "dev", "-p", str(port), "-H", host]}
    elif stack == "Vite":
        start = {"program": "npx", "args": ["vite", "--port", str(port), "--host", host, "--strictPort"]}
    elif stack == "Create React App":
        start = {"program": "npm", "args": ["start"]}
    elif stack.startswith("client-only") and runbook.built_dir(pkg):
        steps += [("run", {"program": "npm", "args": ["run", "build"]}, "building it"),
                  ("run", {"program": "python", "args": ["-m", "venv", ".venv"]}, "making a Python to serve it")]
        start = {"program": "python", "args": ["-I", "-m", "http.server", str(port), "--bind", host, "--directory",
                                               runbook.built_dir(pkg)]}
    else:
        return {}
    return {"kind": "node", "page": page, "steps": [
        *steps, *_settings_steps(folder, readme, ""), ("start_server", start, "starting it"),
        ("wait_for_page", {"url": page}, "waiting for its page"), ("done", {"url": page}, "checking its page")]}


def _compose_shape(folder: Path, theirs: str, readme: str, port: int, kind: str, first: list, text: str = "",
                   build: bool = False) -> dict:
    text = text or runbook._read(str(folder / theirs))
    steps = list(first) + _settings_steps(folder, readme, text)
    published = compose_ports(folder, text)
    if not published:
        return {}
    host_port = published[0]["host"]
    if host_port != port and _busy(host_port):
        # A busy host port moves to the Core's port: the try's port now, the installed app's own at each start. Only
        # that one ports entry changes, at the parser's own position; if that can't be done, the recipe stops there.
        try:
            new = moved_port(text, published[0], port)
            moved = [x["host"] for x in compose_ports(folder, new)]
        except (AttributeError, ValueError, IndexError):
            new, moved = "", []
        if not new or new == text or port not in moved:
            steps.append((STOP, {"why": f"Its compose file publishes port {host_port}, which another program holds, "
                                        "and BuildBot could not move it safely."},
                          "moving it off a port another program holds"))
            return {"kind": kind, "page": f"http://127.0.0.1:{port}/", "steps": steps}
        steps.append(("write_file", {"path": theirs, "text": new}, "moving it off a port another program holds"))
        host_port = port
    page = f"http://127.0.0.1:{host_port}/"
    up = ["compose", "up", "-d", *(["--build"] if build else [])]
    steps += [("run", {"program": "docker", "args": up}, "starting it in Docker"),
              ("wait_for_page", {"url": page}, "waiting for its page"), ("done", {"url": page}, "checking its page")]
    return {"kind": kind, "page": page, "steps": steps}


def _busy(port: int) -> bool:
    """Something on this computer answers on *port* (a connect only; Toolsmith's process imports nothing of the
    Core's, D192). Can't tell: not busy, and compose says so if it is."""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def _settings_steps(folder: Path, readme: str, compose_text: str) -> list[tuple[str, dict, str]]:
    """Copy its example settings files (``.env.example`` to ``.env`` and the ones its README or compose file names),
    then give its own empty or placeholder secrets a random value (:data:`SECRETS`)."""
    copies = runbook.example_copies(str(folder), readme, compose_text)
    out = [("copy_path", {"from": a, "to": b}, "copying its example settings") for a, b in copies]
    if any(b == ".env" for _a, b in copies) or (folder / ".env").is_file():
        out.append((SECRETS, {"path": ".env"}, "making its own random secrets"))
    return out


SECRETS = "secrets"                      # a recipe step of its own: read the file, then write_file through the try
STOP = "stop"                            # a recipe step that runs nothing: it stops the recipe with its reason


def _random() -> str:
    """Letters only: a digit run could look like a port written into a file (D183's baked-port check)."""
    return "".join(secrets.choice(string.ascii_letters) for _ in range(40))


def secrets_text(text: str) -> tuple[str, list[str], list[str]]:
    """``(new text, settings given a random value, outside keys it needs)`` for an env file: a setting that holds the
    app's OWN secret (``runbook.secret_setting``) with an empty or placeholder value gets a random one made here; a key
    of an outside service with a placeholder value is a key only the owner can get (the recipe stops for it)."""
    made: list[str] = []
    needs: list[str] = []
    lines = []
    for line in text.splitlines(keepends=True):
        m = re.match(r"^(\s*(?:export\s+)?)([A-Za-z_]\w*)(\s*=\s*)([\"']?)([^\"'#\r\n]*)([\"']?)(.*)$", line.rstrip("\r\n"))
        end = line[len(line.rstrip("\r\n")):]
        if not m:
            lines.append(line)
            continue
        name, value = m.group(2), m.group(5).strip()
        if runbook.secret_setting(name) and _PLACEHOLDER.match(value):
            made.append(name)
            line = f"{m.group(1)}{name}{m.group(3)}{m.group(4)}{_random()}{m.group(6)}{m.group(7)}{end}"
        elif value and _PLACEHOLDER.match(value) and runbook._OUTSIDE_KEY_NAME.search(name) \
                and runbook._SECRET_NAME.search(name):
            needs.append(name)
        lines.append(line)
    return "".join(lines), made, needs


# -- running it ------------------------------------------------------------------------------------------------------------

def _say(t: Any, what: str) -> None:
    from .tries import _now
    _now(t, LINE.format(what=what))


def _call(t: Any, tool: str, args: dict, what: str) -> dict:
    """One step, through the try's own tool call (the one way a model's step goes). It spends none of the model's steps."""
    _say(t, what)
    before = t.steps
    try:
        return t.call(tool, args)
    finally:
        t.steps = before


def _line(tool: str, args: dict) -> str:
    if tool in ("run", "start_server"):
        return " ".join([str(args.get("program") or ""), *[str(a) for a in args.get("args") or []]])
    if tool == "copy_path":
        return f"copy {args.get('from')} to {args.get('to')}"
    if tool == "write_file":
        return f"write {args.get('path')}"
    if tool == SECRETS:
        return f"random values for its own secrets in {args.get('path')}"
    return f"{tool} {args.get('url') or ''}".strip()


def run(t: Any) -> list[dict] | None:
    """Download, then the recipe for its shape. Returns the conversation the model starts from (the task, the download
    and, when the recipe stopped, what it did and why), or None when the try is over (it works, or it ended)."""
    task = {"role": "user", "content": [{"type": "text", "text": t.task()}]}
    got = _call(t, "download", {}, "downloading it")
    if t.finished:
        return None
    reply = str(got.get("said") or "")
    messages = [task, {"role": "assistant", "content": [{"type": "tool_use", "id": "recipe-download", "name": "download",
                                                         "input": {}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "recipe-download", "name": "download",
                                              "content": reply, "is_error": not got.get("ok")}]}]
    if not got.get("ok") or t.folder is None:
        return messages
    plan = shape_of(t)
    if not plan:
        return messages
    t.hooks.say(f"{t.cand['name']}: BuildBot runs its usual install for {SHAPES[plan['kind']]} first.")
    done: list[str] = []
    for tool, args, what in plan["steps"]:
        if t.hooks.stopped() or t.hooks.next_wanted():
            t.end("Stopped by you" if t.hooks.stopped() else "You asked for the next app")
            return None
        if t.limited and t.minutes_used() >= float(t.budgets["adopt_minutes"]):
            t.gave_out(f"it did not reach a working page within {t.budgets['adopt_minutes']} minutes")
            return None
        if tool == SECRETS:
            got, stop = _secrets(t, args, what)
        elif tool == STOP:                           # nothing runs: the recipe stops here with its reason
            got, stop = {"ok": False, "said": ""}, str(args.get("why") or "")
        else:
            got, stop = _call(t, tool, args, what), ""
        if t.finished:
            return None                          # it works (done passed), or the Core or the owner ended it
        if stop or not got.get("ok"):
            said = str(got.get("said") or "")
            if tool in ("wait_for_page", "done"):          # why its page did not come: what its server printed
                try:
                    said = (said + "\nIts server printed:\n" + t.log_tail()).strip()
                except Exception:  # noqa: BLE001 - no log: the page's own words stay
                    pass
            ran = tool not in (SECRETS, STOP)
            report = HANDOFF.format(shape=SHAPES[plan["kind"]], done="\n".join(f"- {d}" for d in done) or "- nothing yet",
                                    step=_line(tool, args), why=(stop + "\n") if stop else "",
                                    where=OUTPUT_ABOVE if ran else "")
            t.hooks.say(f"{t.cand['name']}: BuildBot's usual install stopped at: {_line(tool, args)}"[:300])
            if ran:
                # The failed step as the call it was and its result: the project's output is where a model's own step's
                # output goes (a tool result), never in BuildBot's words.
                messages += [{"role": "assistant", "content": [{"type": "tool_use", "id": "recipe-failed", "name": tool,
                                                                "input": dict(args)}]},
                             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "recipe-failed",
                                                           "name": tool, "content": said[-TAIL:] or "(nothing)",
                                                           "is_error": True}]}]
            messages[-1]["content"].append({"type": "text", "text": report})
            return messages
        done.append(_line(tool, args))
    return None if t.finished else messages


def _secrets(t: Any, args: dict, what: str) -> tuple[dict, str]:
    """Random values for its own empty secrets, written through the try's ``write_file``; a key from an outside
    service stops the recipe (the model may ask the owner for it, ``ask_owner``)."""
    from .tries import _own_file
    path = Path(t.folder) / str(args["path"])
    try:
        # Only the app's own plain file, never through a link (as its README is read, D118).
        text = path.read_text(encoding="utf-8", errors="replace")[:200_000] if _own_file(path, Path(t.folder)) else ""
    except OSError:
        text = ""
    new, made, needs = secrets_text(text)
    if needs:
        return ({"ok": False, "said": ""}, f"It needs a key from an outside service ({', '.join(needs[:5])}), and only "
                                           "the owner can get it: ask_owner for it, or go on without it if it is optional.")
    if not made:
        return {"ok": True, "said": "No secret of its own needed a value."}, ""
    return _call(t, "write_file", {"path": str(args["path"]), "text": new}, what), ""


__all__ = ["HANDOFF", "LINE", "SHAPES", "compose_ports", "enabled", "readme_image", "run", "secrets_text", "shape_of"]
