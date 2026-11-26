"""What Docker downloads to set up a Docker app (D183), read from the app's own files.

Docker Desktop downloads an app's images itself, outside the Bridge (checked 11-11: only the sign-in token
request, made by the ``docker`` program on this computer, passes the Bridge proxy). So the install card names
every place Docker downloads from, and the Bridge grants only the token places, only while the app installs.

:func:`parts` reads the compose file's ``image:`` names and, for each service it builds, the Dockerfile's
``FROM`` and ``COPY --from`` / ``ADD --from`` images, (D217, round six) its ``# syntax=`` frontend image and the
images ``RUN --mount=...,from=<image>`` reads, all under the registry rule; and the hosts ``ADD <url>`` downloads from
while it builds, listed with the places Docker downloads from. The registries' hosts are data (``data/registries.json``);
a registry not in it is listed by its own name. The Bridge's own gate image comes from Docker Hub, so Docker
Hub is always listed. An image named by a setting (``${...}``) can't be read: it is returned in ``unread``.
"""

from __future__ import annotations

import importlib.resources
import json
import re
from pathlib import Path
from typing import Any

_DATA = json.loads(importlib.resources.files(__package__).joinpath("data", "registries.json").read_text(encoding="utf-8"))
REGISTRIES: dict[str, dict] = _DATA["registries"]
ALIASES: dict[str, str] = _DATA["aliases"]
GATE_REGISTRY: str = _DATA["gate"]
_FROM = re.compile(r"(?i)^FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$")
_COPY_FROM = re.compile(r"(?i)^(?:COPY|ADD)\s+(?:--\S+\s+)*?--from=(\S+)")
_SYNTAX = re.compile(r"(?i)^#\s*syntax\s*=\s*(\S+)\s*$")
_DIRECTIVE = re.compile(r"^#\s*[A-Za-z][A-Za-z0-9_-]*\s*=")
_MOUNT_FROM = re.compile(r"(?i)--mount=(\S+)")
_ADD = re.compile(r"(?i)^ADD\s+(.*)$")
_URL = re.compile(r"(?i)^(?:https?|git|ssh)://([^/\s:@]+@)?([^/\s:]+)|^git@([^:\s]+):")


def registry_of(image: str) -> str | None:
    """The registry host of an image name (``python:3.12-slim`` is Docker Hub's), or None when it can't be read."""
    ref = str(image or "").strip()
    if not ref or "$" in ref:
        return None
    first, sep, _rest = ref.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost"):
        host = first.split(":")[0].lower()
        return ALIASES.get(host, host)
    return "docker.io"


def _lines(text: str) -> list[str]:
    """Dockerfile lines with ``\\`` continuations joined and comments dropped."""
    out, cur = [], ""
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not cur and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            cur += line[:-1] + " "
            continue
        out.append((cur + line).strip())
        cur = ""
    if cur.strip():
        out.append(cur.strip())
    return out


def dockerfile_images(text: str) -> tuple[list[str], list[str], bool]:
    """``(images, unread, has_run)`` of one Dockerfile: the images it downloads, the ones named by a setting,
    and whether it has setup steps (``RUN``) that can reach the internet while it is built."""
    images: list[str] = []
    unread: list[str] = []
    stages: set[str] = set()
    has_run = False

    def take(name: str) -> None:
        low = name.lower()
        if low == "scratch" or low in stages or name.isdigit():
            return
        if "$" in name:
            if name not in unread:
                unread.append(name)
        elif name not in images:
            images.append(name)
    for raw in str(text or "").splitlines():      # D217: parser directives come first, before any other line
        line = raw.strip()
        m = _SYNTAX.match(line)
        if m:
            take(m.group(1).strip("\"'"))
            continue
        if not _DIRECTIVE.match(line):
            break
    for line in _lines(text):
        if re.match(r"(?i)^RUN\s", line):
            for spec in _MOUNT_FROM.findall(line):   # RUN --mount=type=bind,from=<image or stage>,...
                for part in spec.strip("\"'").split(","):
                    k, _eq, v = part.partition("=")
                    if k.strip().lower() == "from" and v:
                        take(v.strip("\"'"))
        m = _FROM.match(line)
        if m:
            take(m.group(1))
            if m.group(2):
                stages.add(m.group(2).lower())
            continue
        m = _COPY_FROM.match(line)
        if m:
            take(m.group(1).strip("\"'"))
            continue
        if re.match(r"(?i)^RUN\s", line):
            has_run = True
    return images, unread, has_run


def dockerfile_downloads(text: str) -> list[str]:
    """D217 (round six): the hosts one Dockerfile's ``ADD <url>`` (http, https, git) downloads from while it is built:
    BuildKit fetches them itself, outside the Bridge, so the card names them. A host named by a setting is ``$...``."""
    hosts: list[str] = []
    for line in _lines(text):
        m = _ADD.match(line)
        if not m:
            continue
        for word in m.group(1).split():
            if word.startswith("--") or word.startswith("["):
                continue
            u = _URL.match(word.strip("\"',[]"))
            if u:
                host = (u.group(2) or u.group(3) or "").lower()
                if host and host not in hosts:
                    hosts.append(host)
    return hosts


def _inside(folder: Path, rel: str) -> Path | None:
    import os
    if re.match(r"^[/\\]", str(rel)) or re.match(r"^[A-Za-z]:", str(rel)) or os.path.isabs(str(rel)):
        return None             # D217 (round eight): an absolute path or a share is never inside, and never looked up
    try:
        root = folder.resolve()
        p = (folder / rel).resolve()
    except (OSError, ValueError):
        return None
    return p if p == root or root in p.parents else None


def parts(folder: Path | str, compose_name: str) -> dict:
    """``{"hosts", "token_hosts", "registries", "build_steps", "unread"}`` for the app's compose file in *folder*."""
    import yaml
    folder = Path(folder)
    images: list[str] = []
    built_from: list[str] = []                   # D217 (round ten): what a build reads from (FROM, --from, contexts)
    unread: list[str] = []
    adds: list[str] = []
    build_steps = False
    try:
        model = yaml.safe_load((folder / compose_name).read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        model = {}
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}
    for svc in services.values():
        if not isinstance(svc, dict):
            continue
        build: Any = svc.get("build")
        if build is None:
            image = str(svc.get("image") or "")
            if image:
                (unread if "$" in image else images).append(image)
            continue
        context, dockerfile, inline = (build, "Dockerfile", None) if isinstance(build, str) else (
            str((build or {}).get("context") or "."), str((build or {}).get("dockerfile") or "Dockerfile"),
            (build or {}).get("dockerfile_inline"))
        # D217: a docker-image:// build context is an image its build downloads: named on the card like any other
        extra = (build.get("additional_contexts") or {}) if isinstance(build, dict) else {}
        for value in (extra.values() if isinstance(extra, dict) else [str(x).split("=", 1)[-1] for x in extra]):
            ref = str(value)
            if ref.startswith("docker-image://") and ref[len("docker-image://"):] not in images:
                images.append(ref[len("docker-image://"):])
            if ref.startswith("docker-image://"):
                built_from.append(ref[len("docker-image://"):])
        text = ""
        if isinstance(inline, str):
            text = inline
        else:
            ctx = _inside(folder, str(context))
            path = _inside(ctx, dockerfile) if ctx is not None else None
            if path is not None and path.is_file():
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")[:500_000]
                except OSError:
                    text = ""
            else:
                unread.append(f"{context}/{dockerfile}")
        got, odd, runs = dockerfile_images(text)
        adds += [h for h in dockerfile_downloads(text) if h not in adds]
        images += [i for i in got if i not in images]
        built_from += got
        unread += [i for i in odd if i not in unread]
        build_steps = build_steps or runs
    regs: list[str] = []
    for image in images:
        reg = registry_of(image)
        if reg and reg not in regs:
            regs.append(reg)
    named = list(regs)                           # D217 (round ten): what the app's own files name
    if GATE_REGISTRY not in regs:               # the Bridge's own gate image (docker_wall.GATE_IMAGE)
        regs.append(GATE_REGISTRY)
    hosts: list[str] = []
    tokens: list[str] = []
    for reg in regs:
        # D217 (round ten): a registry not in data/registries.json is named on the card and granted nothing
        row = REGISTRIES.get(reg) or {"downloads": [reg], "token": []}
        hosts += [h for h in row["downloads"] if h not in hosts]
        tokens += [h for h in row["token"] if h not in tokens]
    hosts += [h for h in adds if h not in hosts]     # D217: ADD <url> downloads while it builds (never a Bridge grant)
    built_regs = list(dict.fromkeys(r for r in (registry_of(i) for i in built_from) if r))
    return {"hosts": hosts, "token_hosts": tokens, "registries": regs, "build_steps": build_steps or bool(adds),
            "unread": unread, "build_downloads": adds, "named": named, "built_from": built_regs}


#: D217 (round ten): every known registry's sign-in host (the hosts a try's tries card names, so nothing is granted
#: that the card does not show).
SIGN_IN_HOSTS = sorted({h for row in REGISTRIES.values() for h in row.get("token") or []})
UNKNOWN_REGISTRY = "This app builds from an image on {registry}, which BuildBot does not know, so it was not tried."


def sign_in_hosts(registries: list[str]) -> list[str]:
    """The sign-in hosts of the *registries* (``data/registries.json``'s ``token``); an unknown registry gives none."""
    out: list[str] = []
    for reg in registries:
        out += [h for h in (REGISTRIES.get(reg) or {}).get("token") or [] if h not in out]
    return out


#: D217 (round eleven): what the Core says when it can't read which registries a try builds from.
REGISTRIES_UNREAD = ("BuildBot could not read which registries this app builds from, so it was not tried. Docker is on "
                     "this computer and is not the problem.")
_HEREDOC = re.compile(r"<<(-?)\s*([\"']?)([A-Za-z_][A-Za-z0-9_]*)\2")
_ARG = re.compile(r"(?i)^ARG\s+(.*)$")
_FROM_WORD = re.compile(r"(?i)^FROM\s")
#: BuildKit's own platform arguments, usable in FROM without an ARG line. Their values never name a registry.
_PLATFORM_ARGS = {"BUILDPLATFORM": "linux/amd64", "TARGETPLATFORM": "linux/amd64", "BUILDOS": "linux",
                  "TARGETOS": "linux", "BUILDARCH": "amd64", "TARGETARCH": "amd64", "BUILDVARIANT": "",
                  "TARGETVARIANT": ""}
_BOM = ("\ufeff", "\xef\xbb\xbf")


def _heredocs(line: str) -> list[tuple[str, bool]]:
    """D217 (round twelve): ``[(marker, dash)]`` of each ``<<MARKER`` or ``<<-MARKER`` in an instruction that is not
    inside quotes (``RUN echo '<<EOT'`` starts no heredoc, as BuildKit reads it)."""
    out: list[tuple[str, bool]] = []
    quote = ""
    i = 0
    while i < len(line):
        c = line[i]
        if quote:
            quote = "" if c == quote else quote
        elif c in ("'", '"'):
            quote = c
        elif line.startswith("<<", i):
            m = _HEREDOC.match(line, i)
            if m:
                out.append((m.group(3), m.group(1) == "-"))
                i = m.end()
                continue
        i += 1
    return out


def _instructions(text: str) -> list[tuple[str, bool]]:
    """D217 (round eleven): a Dockerfile's instructions as BuildKit reads them: a leading byte-order mark dropped, its
    ``# escape=`` directive honoured (``\\`` or a backtick joins lines), comment lines dropped, each with whether it
    sits in a heredoc's body (``RUN <<EOT`` ... ``EOT``). (Round fifteen: no escape directive is honoured.)"""
    text = str(text or "")
    for bom in _BOM:
        if text.startswith(bom):
            text = text[len(bom):]
    # D217 (round fifteen): a backslash joins lines, always. A try's Dockerfile with an escape directive is refused
    # (compose_keys.try_build_refusals), so this reading and BuildKit's agree for every file a try builds.
    esc = "\\"
    out: list[tuple[str, bool]] = []
    cur = ""
    ends: list[tuple[str, bool]] = []
    for raw in text.split("\n"):
        raw = raw[:-1] if raw.endswith("\r") else raw        # one CR before the LF, as BuildKit's reader drops it
        line = raw.strip()
        if ends:                                    # a heredoc's body: text, never an instruction
            marker, dash = ends[0]
            if (raw.lstrip("\t") if dash else raw) == marker:   # D217 (round twelve): exactly the marker
                ends.pop(0)
            else:
                out.append((line, True))
            continue
        if not line or line.startswith("#"):
            continue
        if line.endswith(esc):
            cur += line[:-1] + " "
            continue
        whole = (cur + line).strip()
        cur = ""
        out.append((whole, False))
        if re.match(r"(?i)^(?:RUN|COPY|ADD)\s", whole):
            ends = _heredocs(whole)
    if cur.strip():
        out.append((cur.strip(), False))
    return out


def _ref_registry(ref: str) -> str | None:
    """The registry of an image reference as BuildKit would read it, or None when it can't be read for sure (a
    setting left in its host part, or not an image name at all)."""
    ref = ref.strip()
    if not ref or not _IMAGE_REF.match(ref):
        return None
    return registry_of(ref)


def model_registries(model: dict, folder: Path | str, texts: dict | None = None) -> dict:
    """D217 (round eleven): ``{"named": registries the app's own files name, "unknown": what its builds read from that
    can't be granted}`` from Docker's resolved model (what the wall checked): every service's ``image`` it runs as it
    is, and for each build, its Dockerfile (or ``dockerfile_inline``) with its global ``ARG`` defaults and the
    resolved ``build.args`` put into ``FROM``, ``COPY --from`` and ``RUN --mount from=``, and its ``docker-image://``
    contexts. A reference that can't be read for sure (a setting left in its host part, a ``FROM`` that is not an
    image name) is unknown. A heredoc's body is never read as an instruction; a ``FROM`` there is unknown only."""
    from ..compose_keys import interpolate
    from ..compose_volumes import _inside as inside_real
    named: list[str] = []
    unknown: list[str] = []
    digest: list[str] = []
    services = model.get("services") if isinstance(model, dict) and isinstance(model.get("services"), dict) else {}

    def judge(ref: str, *, grant: bool, built: bool) -> None:
        if built and "@" in ref and ref[:100] not in digest:
            digest.append(ref[:100])            # D217 (round fourteen): a build's reference by digest, settings put in
        reg = _ref_registry(ref)
        if reg is None:
            if built and ref[:80] not in unknown:
                unknown.append(ref[:80])
            return
        if grant and reg not in named:
            named.append(reg)
        if built and reg not in REGISTRIES and reg not in unknown:
            unknown.append(reg)
    missing: list[str] = []
    # D217 (round fifteen): a service that runs the image another service of the file builds is not built by the
    # wall's files (its build is reset, compose_keys.shared_images): read only the service that builds it
    from ..compose_keys import shared_images
    shared = shared_images(model)[0] if texts is not None else {}
    for _name, svc in sorted(services.items()):
        if not isinstance(svc, dict) or _name in shared:
            continue
        build: Any = svc.get("build")
        if not build:
            if svc.get("image"):
                judge(str(svc["image"]), grant=True, built=False)
            continue
        b = {"context": build} if isinstance(build, str) else build if isinstance(build, dict) else {}
        args = b.get("args") if isinstance(b.get("args"), dict) else {
            str(x).split("=", 1)[0]: str(x).split("=", 1)[1] for x in b.get("args") or [] if "=" in str(x)} \
            if isinstance(b.get("args"), list) else {}
        extra = b.get("additional_contexts") or {}
        for value in (extra.values() if isinstance(extra, dict) else [str(x).split("=", 1)[-1] for x in extra]):
            if str(value).startswith("docker-image://"):
                judge(str(value)[len("docker-image://"):], grant=True, built=True)
        text = b.get("dockerfile_inline") if isinstance(b.get("dockerfile_inline"), str) else None
        if texts is not None:                       # D217 (round fifteen): exactly what the wall handed Docker
            text = texts.get(_name) if isinstance(texts.get(_name), str) else None
            if text is None:
                missing.append(_name)               # no checked text for a build: refused, as missing or empty
                continue
        elif text is None:
            ctx = str(b.get("context") or ".")
            ctx = ctx if Path(ctx).is_absolute() or re.match(r"^[A-Za-z]:", ctx) else str(Path(folder) / ctx)
            df = str(b.get("dockerfile") or "Dockerfile")
            path = df if Path(df).is_absolute() or re.match(r"^[A-Za-z]:", df) else str(Path(ctx) / df)
            if not inside_real(path, folder) or not Path(path).is_file():
                continue                            # outside: the wall refuses it; missing: Docker can't build it
            text = Path(path).read_bytes()[:500_000].decode("utf-8", errors="replace")
        env = dict(_PLATFORM_ARGS)
        # a named build context is read like a stage (FROM base, COPY --from=base): never a registry image
        stages: set[str] = {str(k).lower() for k in (extra if isinstance(extra, dict) else
                                                     [str(x).split("=", 1)[0] for x in extra])}
        seen_from = False
        for line, in_doc in _instructions(text):
            if in_doc:                              # e.g. a shell script or SQL: nothing there is granted, and an
                m = _FROM.match(line)               # image line there that can't be read, or is on a registry not
                if m:                               # known, is refused (D217 round twelve: wherever it is)
                    ref = interpolate(m.group(1), env)
                    reg = _ref_registry(ref)
                    bad = ref[:80] if reg is None else (reg if reg not in REGISTRIES else "")
                    if bad and bad not in unknown:
                        unknown.append(bad)
                continue
            a = _ARG.match(line)
            if a and not seen_from:                 # a global ARG: usable in every FROM
                for word in a.group(1).split():
                    k, eq, v = word.partition("=")
                    k = k.strip()
                    given = args.get(k) if isinstance(args, dict) else None
                    env[k] = str(given) if given is not None else interpolate(v.strip("\"'"), env) if eq else ""
                    if not eq and given is None:
                        env.pop(k, None)            # no value: what it would be can't be read
                continue
            refs: list[str] = []
            if _FROM_WORD.match(line):
                seen_from = True
                m = _FROM.match(line)
                if not m:
                    judge(line, grant=False, built=True)
                    continue
                if m.group(2):
                    stages.add(interpolate(m.group(2), env).lower())
                refs.append(m.group(1))
            m = _COPY_FROM.match(line)
            if m:
                refs.append(m.group(1).strip("\"'"))
            if re.match(r"(?i)^RUN\s", line):
                for spec in _MOUNT_FROM.findall(line):
                    for part in spec.strip("\"'").split(","):
                        k, _eq, v = part.partition("=")
                        if k.strip().lower() == "from" and v:
                            refs.append(v.strip("\"'"))
            for ref in refs:
                ref = interpolate(ref, env)
                low = ref.lower()
                if low == "scratch" or low in stages or ref.isdigit():
                    continue
                judge(ref, grant=True, built=True)
    return {"named": named, "unknown": unknown, "digest": digest, "missing": missing}


def override_texts(override: Path | str) -> dict[str, str]:
    """D217 (round fifteen): ``{service: Dockerfile text}`` exactly as the wall wrote it into its override
    (``dockerfile_inline``), read back as Compose reads it (``$$`` is one ``$``). Compose's own ``!reset`` and
    ``!override`` tags are read as their plain values."""
    import yaml

    class _Tags(yaml.SafeLoader):
        pass
    _Tags.add_multi_constructor("!", lambda loader, suffix, node: (
        loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else
        loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)))
    got = yaml.load(Path(override).read_text(encoding="utf-8"), Loader=_Tags)  # noqa: S506 - SafeLoader + tag readers
    services = got.get("services") if isinstance(got, dict) and isinstance(got.get("services"), dict) else {}
    out: dict[str, str] = {}
    for name, svc in services.items():
        b = svc.get("build") if isinstance(svc, dict) else None
        if isinstance(b, dict) and isinstance(b.get("dockerfile_inline"), str):
            out[str(name)] = b["dockerfile_inline"].replace("$$", "$")
    return out


def try_registries(folder: Path | str, compose_name: str, *, model: dict | None = None,
                   texts: dict | None = None) -> dict:
    """D217 (rounds ten, eleven), for a try: ``{"hosts": the sign-in hosts of every registry the app's own files name
    (its image: references, a Dockerfile's FROM, COPY --from, mount from=, a docker-image:// context), "unknown": what
    its builds read from that data/registries.json does not know, or that can't be read for sure}``, from *model*:
    Docker's resolved model the wall checked (:func:`model_registries`). With no model (a caller with no wall check),
    the file as written, its ``.env`` put in; a file that includes or extends another is unknown then."""
    if model is None:
        from ..compose_keys import compose_env, interpolate_tree, strict_load
        folder = Path(folder)
        written = strict_load((folder / compose_name).read_text(encoding="utf-8", errors="replace"))
        if not isinstance(written, dict):
            return {"hosts": [], "unknown": [compose_name]}
        services = written.get("services") if isinstance(written.get("services"), dict) else {}
        if "include" in written or any(isinstance(s, dict) and "extends" in s for s in services.values()):
            return {"hosts": [], "unknown": ["an included or extended file"]}
        model = interpolate_tree(written, compose_env(folder))
    got = model_registries(model, folder, texts)
    out = {"hosts": sign_in_hosts(got["named"]), "unknown": got["unknown"], "digest": got["digest"]}
    if got["missing"]:
        out["missing"] = got["missing"]
    return out


# -- D214 round two: a compose file BuildBot can fully see --------------------------------------------------------------

#: Top-level keys that can't bring in a build or another file. Anything else (include, secrets, configs, models, an
#: ``x-`` key...) means the file is not fully seen here.
TOP_KEYS = frozenset({"services", "name", "version", "volumes", "networks"})
#: Service keys that can't bring in a build, another file or an image it does not name. A closed list: an unknown key
#: (``extends``, ``env_file``, ``build``, ``pull_policy``, ``develop``, ``provider``, ``profiles``, an ``x-`` key, any
#: spelling of these) means not fully seen.
SERVICE_KEYS = frozenset({"image", "command", "entrypoint", "environment", "ports", "expose", "volumes", "depends_on",
                          "restart", "healthcheck", "working_dir", "user", "labels", "stop_grace_period", "stop_signal",
                          "init", "tmpfs", "read_only", "hostname", "networks", "container_name"})
#: Files Docker Compose adds by itself beside the one it is given.
OVERRIDE_FILES = ("compose.override.yaml", "compose.override.yml", "docker-compose.override.yml",
                  "docker-compose.override.yaml")
#: An image name as Docker reads one (D217 round twelve: ``__`` and ``--`` separate words inside a name part too).
_IMAGE_REF = re.compile(r"^(?:[A-Za-z0-9]+(?:(?:[._]|__|-+)[A-Za-z0-9]+)*(?::\d+)?/)*"
                        r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
                        r"(?::[\w][\w.-]{0,127})?(?:@sha256:[a-f0-9]{64})?$")


def _events_ok(text: str) -> bool:
    """One YAML document, with no anchor, alias, merge key or tag anywhere (a value one place may stand for another)."""
    import yaml
    docs = 0
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.DocumentStartEvent):
                docs += 1
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None):
                return False
            if getattr(ev, "tag", None) is not None:          # !reset, !override, !!str...: never
                return False
            if isinstance(ev, yaml.ScalarEvent) and ev.value == "<<" and ev.style is None:
                return False
    except yaml.YAMLError:
        return False
    return docs == 1


def _no_duplicates(node) -> bool:
    import yaml
    if isinstance(node, yaml.MappingNode):
        keys = [k.value for k, _v in node.value if isinstance(k, yaml.ScalarNode)]
        if len(keys) != len(set(keys)) or len(keys) != len(node.value):
            return False
        return all(_no_duplicates(v) for _k, v in node.value)
    if isinstance(node, yaml.SequenceNode):
        return all(_no_duplicates(v) for v in node.value)
    return True


def strict_compose(text: str, allow_build: bool = False) -> dict | None:
    """The compose file's ``services`` when BuildBot can see all of it from this one text, else None: one document; no
    anchor, alias, merge key, tag or duplicate key; only :data:`TOP_KEYS` at the top (a volume or network named with
    nothing set); only :data:`SERVICE_KEYS` in a service (and ``build``, as a context folder or a mapping of plain
    words, when *allow_build*). No ``$`` in an ``image``. What Docker would resolve (``include``, ``extends``, an
    override file) is never seen here, so such a file is None."""
    import yaml
    if not _events_ok(text):
        return None
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if not _no_duplicates(node) or not isinstance(data, dict) or set(data) - TOP_KEYS:
        return None
    for top in ("volumes", "networks"):
        named = data.get(top)
        if named is not None and (not isinstance(named, dict)
                                  or any(v not in (None, {}) for v in named.values())):
            return None
    services = data.get("services")
    if not isinstance(services, dict) or not services:
        return None
    keys = SERVICE_KEYS | ({"build"} if allow_build else frozenset())
    for svc in services.values():
        if not isinstance(svc, dict) or set(svc) - keys:
            return None
        image = svc.get("image")
        if "build" in svc:
            build = svc["build"]
            if not (isinstance(build, str) and build) and not (isinstance(build, dict) and build
                                                               and set(build) <= {"context", "dockerfile"}
                                                               and all(isinstance(v, str) for v in build.values())):
                return None
            if any("$" in str(v) for v in (build.values() if isinstance(build, dict) else [build])):
                return None
            if image is not None and not isinstance(image, str):
                return None
        elif not isinstance(image, str) or not image:
            return None
        if isinstance(image, str) and ("$" in image or not _IMAGE_REF.match(image)):
            return None
    return services


def more_files(folder: Path | str) -> bool:
    """Would Docker Compose read more than the one file here: an override file beside it, or ``COMPOSE_FILE`` (or a
    path separator for it) in its ``.env``? A link counts as there (never followed, never trusted)."""
    import os
    folder = Path(folder)
    if any(os.path.lexists(folder / n) for n in OVERRIDE_FILES):
        return True
    env = folder / ".env"
    if os.path.lexists(env):
        if os.path.islink(env) or not env.is_file():
            return True
        try:
            text = env.read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            return True
        if re.search(r"(?m)^\s*(?:export\s+)?COMPOSE_(?:FILE|PATH_SEPARATOR|PROFILES)\s*=", text):
            return True
    return False


def listed_image(image: str) -> bool:
    """An image name from a registry in ``data/registries.json`` (never a local image id, never ``localhost``)."""
    if not isinstance(image, str) or "$" in image or not _IMAGE_REF.match(image) or image.lower().startswith("sha256:"):
        return False
    return registry_of(image) in REGISTRIES


__all__ = ["ALIASES", "OVERRIDE_FILES", "REGISTRIES", "SERVICE_KEYS", "TOP_KEYS", "dockerfile_downloads", "dockerfile_images",
           "listed_image", "more_files",
           "parts", "registry_of", "strict_compose"]
