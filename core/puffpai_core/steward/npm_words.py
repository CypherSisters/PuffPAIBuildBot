"""npm's words as npm itself reads them (D194): its command table and its option parser, copied from npm 11.9.0.

Recognising npm by the look of its words kept losing: npm takes any unambiguous start of a command or an option, its
own aliases and typo aliases (``npm innit``, ``npm isntall``), camelCase (``installTest``), glued one-letter options
(``-gy``), options anywhere on the line and everything after ``--`` as plain words. So this module reads a line the
way npm does, from npm's own tables, and nothing else decides what an npm line runs:

- :func:`deref`: the command a typed word runs (``lib/utils/cmd-list.js`` of npm 11.9.0, with its abbreviations).
- :func:`nopt`: npm's option parser (``nopt`` with npm's option types and shorthands, ``@npmcli/config``'s
  definitions of npm 11.9.0), giving every option's values and the plain words.
- :func:`npx_words`: what ``npx`` hands to npm (``bin/npx-cli.js``: ``exec``, and ``--`` before its first plain word).
- :data:`CLASSES`: every command in one closed table, by what it does (:func:`kind`).

The tables were read on this computer (npm 11.9.0 with Node.js 24.14.0) on 11-12; ``tests/test_t11_vfc_npm.py``
compares this reader with the real npm's on a corpus of lines when npm is there. Another npm version can add a
command: a try refuses a command this table does not know (closed), and the guard still puts every npm line's setup
programs off.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

NPM_VERSION = "11.9.0"

#: ``commands`` of npm 11.9.0's ``lib/utils/cmd-list.js``.
COMMANDS = tuple("""access adduser audit bugs cache ci completion config dedupe deprecate diff dist-tag docs doctor edit
exec explain explore find-dupes fund get help help-search init install install-ci-test install-test link ll login
logout ls org outdated owner pack ping pkg prefix profile prune publish query rebuild repo restart root run sbom search
set shrinkwrap star stars start stop team test token undeprecate uninstall unpublish unstar update version view
whoami""".split())
#: ``aliases`` of the same file: aliases, short names and typos, each to its command.
ALIASES = {
    "author": "owner", "home": "docs", "issues": "bugs", "info": "view", "show": "view", "find": "search",
    "add": "install", "unlink": "uninstall", "remove": "uninstall", "rm": "uninstall", "r": "uninstall",
    "un": "uninstall", "rb": "rebuild", "list": "ls", "ln": "link", "create": "init", "i": "install",
    "it": "install-test", "cit": "install-ci-test", "up": "update", "c": "config", "s": "search", "se": "search",
    "tst": "test", "t": "test", "ddp": "dedupe", "v": "view", "run-script": "run", "clean-install": "ci",
    "clean-install-test": "install-ci-test", "x": "exec", "why": "explain", "la": "ll", "verison": "version",
    "ic": "ci", "innit": "init", "in": "install", "ins": "install", "inst": "install", "insta": "install",
    "instal": "install", "isnt": "install", "isnta": "install", "isntal": "install", "isntall": "install",
    "install-clean": "ci", "isntall-clean": "ci", "hlep": "help", "dist-tags": "dist-tag", "upgrade": "update",
    "udpate": "update", "rum": "run", "sit": "install-ci-test", "urn": "run", "ogr": "org", "add-user": "adduser",
}

#: What each command does, for a try and for the known bad lookup (D194, D195). One closed table:
#: ``install``: adds the packages typed after it (each looked up before it runs); ``reify``: installs what the app's
#: own package.json or lock names (read before the try), typed names are not added; ``fetch_run``: downloads a package
#: and runs it at once (in a try only one the app already installed, ``--yes=false`` always); ``own_script``: runs
#: one of the app's own scripts; ``harmless``: reads or writes only the app's own files and settings, or asks the
#: registry; ``never``: changes things outside the app (her npm account, the computer's npm cache or links), opens
#: her browser or an editor, or runs a shell: never run in a try.
CLASSES = {
    "install": "install", "install-test": "install", "update": "install",
    "ci": "reify", "install-ci-test": "reify", "dedupe": "reify", "prune": "reify", "uninstall": "reify",
    "rebuild": "reify", "audit": "reify",
    "exec": "fetch_run", "init": "fetch_run",
    "run": "own_script", "test": "own_script", "start": "own_script", "stop": "own_script", "restart": "own_script",
    "version": "own_script", "pack": "own_script",
    "ls": "harmless", "ll": "harmless", "outdated": "harmless", "view": "harmless", "explain": "harmless",
    "search": "harmless", "help-search": "harmless", "fund": "harmless", "prefix": "harmless", "root": "harmless",
    "config": "harmless", "get": "harmless", "query": "harmless", "sbom": "harmless", "shrinkwrap": "harmless",
    "completion": "harmless", "diff": "harmless", "pkg": "harmless", "find-dupes": "harmless", "ping": "harmless",
    "access": "never", "adduser": "never", "bugs": "never", "cache": "never", "deprecate": "never",
    "dist-tag": "never", "docs": "never", "doctor": "never", "edit": "never", "explore": "never", "help": "never",
    "link": "never", "login": "never", "logout": "never", "org": "never", "owner": "never", "profile": "never",
    "publish": "never", "repo": "never", "set": "never", "star": "never", "stars": "never", "team": "never",
    "token": "never", "undeprecate": "never", "unpublish": "never", "unstar": "never", "whoami": "never",
}
assert set(CLASSES) == set(COMMANDS) and set(ALIASES.values()) <= set(COMMANDS)

#: npm 11.9.0's option types (``@npmcli/config`` definitions), grouped: ``B`` Boolean, ``S`` String, ``N`` Number,
#: ``A`` Array, ``O`` another kind (a path, a link, a date, a version, a umask), ``null``, ``false``, a quoted word
#: (that exact value), ``#n`` (that number). ``local-address`` lists this computer's own addresses in npm; here it
#: is any text (it takes a value either way).
_TYPES_BY_KIND = (
    (("B",),
     "all allow-same-version audit bin-links bypass-2fa commit-hooks description dev diff-ignore-all-space "
     "diff-name-only diff-no-prefix diff-text dry-run engine-strict force foreground-scripts "
     "format-package-lock fund git-tag-version global global-style if-present ignore-scripts "
     "include-staged include-workspace-root init-private install-links json legacy-bundling "
     "legacy-peer-deps link long offline omit-lockfile-registry-resolved package-lock package-lock-only "
     "packages-all parseable prefer-dedupe prefer-offline prefer-online progress provenance read-only "
     "rebuild-bundle save save-bundle save-dev save-exact save-optional save-peer save-prod shrinkwrap "
     "sign-git-commit sign-git-tag strict-peer-deps strict-ssl timing unicode update-notifier usage "
     "version versions workspaces-update"),
    (("S",),
     "call diff-dst-prefix diff-src-prefix editor git heading init-author-email init-author-name "
     "init-license init-type init.author.email init.author.name init.license message pack-destination "
     "preid save-prefix scope searchexclude searchopts shell tag tag-version-prefix user-agent viewer"),
    (("O",),
     "cache cafile globalconfig init-module init-version init.module init.version node-gyp prefix "
     "provenance-file registry umask userconfig"),
    (("null", "S"),
     "_auth cert cpu key libc local-address name node-options os otp password script-shell "
     "token-description"),
    (("N",),
     "cache-max cache-min diff-unified fetch-retries fetch-retry-factor fetch-retry-maxtimeout "
     "fetch-retry-mintimeout fetch-timeout logs-max maxsockets searchlimit searchstaleness"),
    (("null", "B"), "expect-results optional production workspaces yes"),
    (("null", "S", "A"), "ca cidr orgs packages scopes"),
    (("S", "A"), "diff noproxy package workspace"),
    (("null", "N"), "depth expect-result-count expires which"),
    (("null", "O"), "before https-proxy logs-dir"),
    (('""', "O"), "init-author-url init.author.url"),
    (("null", '"read-only"', '"read-write"', '"no-access"'), "orgs-permission packages-and-scopes-permission"),
    (('"all"', '"none"', '"root"'), "allow-git"),
    (('"always"', "B"), "color"),
    (('"cyclonedx"', '"spdx"'), "sbom-format"),
    (('"global"', '"user"', '"project"'), "location"),
    (('"hoisted"', '"nested"', '"shallow"', '"linked"'), "install-strategy"),
    (('"legacy"', '"web"'), "auth-type"),
    (('"library"', '"application"', '"framework"'), "sbom-type"),
    (('"npmjs"', '"never"', '"always"', "S"), "replace-registry-host"),
    (('"silent"', '"error"', '"warn"', '"notice"', '"http"', '"info"', '"verbose"', '"silly"'), "loglevel"),
    (("A", '"dev"', '"optional"', '"peer"'), "omit"),
    (("A", '"prod"', '"dev"', '"optional"', '"peer"'), "include"),
    (("null", '"dev"', '"development"'), "also"),
    (("null", '"info"', '"low"', '"moderate"', '"high"', '"critical"', '"none"'), "audit-level"),
    (("null", '"prod"', '"production"'), "only"),
    (("null", '"restricted"', '"public"'), "access"),
    (("null", "#1", "#2", "#3", '"1"', '"2"', '"3"'), "lockfile-version"),
    (("null", "B", "S"), "browser"),
    (("null", "false", "O"), "proxy"),
)
TYPES: dict[str, tuple[str, ...]] = {name: kind for kind, names in _TYPES_BY_KIND for name in names.split()}
SHORTHANDS: dict[str, list[str]] = {
    "enjoy-by": ["--before"], "d": ["--loglevel", "info"], "dd": ["--loglevel", "verbose"],
    "ddd": ["--loglevel", "silly"], "quiet": ["--loglevel", "warn"], "q": ["--loglevel", "warn"],
    "s": ["--loglevel", "silent"], "silent": ["--loglevel", "silent"], "verbose": ["--loglevel", "verbose"],
    "desc": ["--description"], "help": ["--usage"], "local": ["--no-global"], "n": ["--no-yes"], "no": ["--no-yes"],
    "porcelain": ["--parseable"], "readonly": ["--read-only"], "reg": ["--registry"],
    "iwr": ["--include-workspace-root"], "ws": ["--workspaces"], "a": ["--all"], "c": ["--call"], "f": ["--force"],
    "g": ["--global"], "L": ["--location"], "l": ["--long"], "m": ["--message"], "p": ["--parseable"],
    "C": ["--prefix"], "S": ["--save"], "B": ["--save-bundle"], "D": ["--save-dev"], "E": ["--save-exact"],
    "O": ["--save-optional"], "P": ["--save-prod"], "?": ["--usage"], "H": ["--usage"], "h": ["--usage"],
    "v": ["--version"], "w": ["--workspace"], "y": ["--yes"],
}


def abbrev(words: Any) -> dict[str, str]:
    """npm's ``abbrev``: every unambiguous start of each word (and the word itself) -> the word."""
    out: dict[str, str] = {}
    words = sorted(str(w) for w in words)
    prev = ""
    for n, cur in enumerate(words):
        nxt = words[n + 1] if n + 1 < len(words) else ""
        if cur == nxt:
            continue
        j, next_ok, prev_ok = 0, True, True
        while j < len(cur):
            next_ok = next_ok and cur[j] == (nxt[j] if j < len(nxt) else "")
            prev_ok = prev_ok and cur[j] == (prev[j] if j < len(prev) else "")
            j += 1
            if not next_ok and not prev_ok:
                break
        prev = cur
        if j == len(cur):
            out[cur] = cur
            continue
        for k in range(j, len(cur) + 1):
            out[cur[:k]] = cur
    return out


_CMD_ABBREVS = abbrev([*COMMANDS, *ALIASES])
_OPT_ABBREVS = abbrev(TYPES)
_SHORT_ABBREVS = abbrev(SHORTHANDS)
_SINGLES = {k for k in SHORTHANDS if len(k) == 1}


def deref(word: Any) -> str:
    """The npm command a typed word runs (``lib/utils/cmd-list.js`` ``deref``), "" for none."""
    c = str(word or "")
    if not c:
        return ""
    if re.search(r"[A-Z]", c):
        c = re.sub(r"[A-Z]", lambda m: "-" + m.group(0).lower(), c)
    if c in COMMANDS:
        return c
    if c in ALIASES:
        return ALIASES[c]
    a = _CMD_ABBREVS.get(c, "")
    while a in ALIASES:
        a = ALIASES[a]
    return a


def _resolve_short(arg: str) -> list[str] | None:
    """nopt's ``resolveShort``: what a shorthand word stands for, or None."""
    arg = arg.lstrip("-")
    if not arg:
        return []                                       # "--=x": nopt drops the empty name and keeps the value
    if _OPT_ABBREVS.get(arg) == arg:
        return None
    if arg in SHORTHANDS:
        return list(SHORTHANDS[arg])
    if arg and all(c in _SINGLES for c in arg):
        return [w for c in arg for w in SHORTHANDS[c]]
    if arg in _OPT_ABBREVS:
        return None
    arg = _SHORT_ABBREVS.get(arg, arg)
    return list(SHORTHANDS[arg]) if arg in SHORTHANDS else None


def _js_number(text: str) -> bool:
    """``!isNaN(text)`` as JavaScript reads a string."""
    t = text.strip()
    if not t:
        return True
    return bool(re.fullmatch(r"[+-]?(?:\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?|Infinity)|0[xX][0-9a-fA-F]+|"
                             r"0[oO][0-7]+|0[bB][01]+", t))


def nopt(args: list[str]) -> tuple[dict[str, list], list[str]]:
    """``(options, plain words)`` as npm's nopt reads *args* (the words after ``npm``): every option npm sets, each
    with its values in order (the last one counts unless it is a list), and the plain words (``remain``)."""
    args = [str(a) for a in args]
    data: dict[str, list] = {}
    remain: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if re.fullmatch(r"-{2,}", arg):
            remain += args[i + 1:]
            break
        if not (arg.startswith("-") and len(arg) > 1):
            remain.append(arg)
            i += 1
            continue
        had_eq = False
        if "=" in arg:
            had_eq = True
            name, _eq, value = arg.partition("=")
            args[i:i + 1] = [name, value]
            arg = name
        short = _resolve_short(arg)
        if short is not None:
            args[i:i + 1] = short
            if not short or arg != short[0]:
                continue
        arg = re.sub(r"^-+", "", arg)
        no = None
        while arg.lower().startswith("no-"):
            no = not no
            arg = arg[3:]
        if arg in _OPT_ABBREVS and _OPT_ABBREVS[arg] != arg:
            arg = _OPT_ABBREVS[arg]
        kind = TYPES.get(arg)
        is_list = kind is not None and len(kind) > 1
        one = kind[0] if kind is not None and len(kind) == 1 else None
        la = args[i + 1] if i + 1 < len(args) else None
        is_bool = (no is not None or one == "B" or (is_list and "B" in kind) or (kind is None and not had_eq)
                   or (la == "false" and is_list and "null" in kind))
        if is_bool:
            val: Any = not no
            if la in ("true", "false"):
                val = la == "true"
                if no:
                    val = not val
                la = None
                i += 1
            if is_list and la is not None:
                if f'"{la}"' in kind:
                    val, i = la, i + 1
                elif la == "null" and "null" in kind:
                    val, i = None, i + 1
                elif not re.match(r"^-{2,}[^-]", la) and _js_number(la) and "N" in kind:
                    val, i = la, i + 1
                elif not re.match(r"^-[^-]", la) and "S" in kind:
                    val, i = la, i + 1
            data.setdefault(arg, []).append(val)
            i += 1
            continue
        consumed = True
        if one == "S":
            if la is None:
                la = ""
            elif re.match(r"^-{1,2}[^-]+", la):
                la, consumed = "", False
        if la is not None and re.fullmatch(r"-{2,}", la):
            la, consumed = None, False
        data.setdefault(arg, []).append(True if la is None else la)
        i += 2 if consumed else 1
    return data, remain


@dataclass
class Line:
    """One npm line as npm reads it: its command (:func:`deref`, "" none), the command word as typed, the plain
    words after it, and every option with its values."""
    command: str
    typed: str
    args: list[str]
    opts: dict[str, list] = field(default_factory=dict)

    def last(self, key: str, default: Any = None) -> Any:
        values = self.opts.get(key)
        return values[-1] if values else default


def read(args: list[str]) -> Line:
    """npm's own reading of the words after ``npm`` (``lib/npm.js``: nopt, then the first plain word is the command;
    ``--versions`` runs ``version``)."""
    opts, remain = nopt(args)
    if opts.get("versions") and opts["versions"][-1] is True:
        return Line("version", "version", [], opts)
    typed = remain[0] if remain else ""
    return Line(deref(typed) if typed else "", typed, remain[1:], opts)


#: npx-cli.js: words that take no value, and words that take the next one (npm 11.9.0).
_NPX_SWITCHES = frozenset({"always-spawn", "ignore-existing", "shell-auto-fallback", "no-install", "quiet", "q",
                           "version", "v", "help", "h"} | {k for k, t in TYPES.items() if "B" in t})
_NPX_OPTS = frozenset({"npm", "node-arg", "n", "package", "p", "cache", "userconfig", "call", "c", "shell"})
_NPX_REMOVED = frozenset({"always-spawn", "ignore-existing", "shell-auto-fallback", "npm", "node-arg", "n"})


def npx_words(args: list[str]) -> list[str]:
    """The words npm gets from ``npx <args>``: npx-cli.js turns ``npx <args>`` into
    ``npm exec <args>`` with ``--`` before its first plain word (the package), after its own rewrites (``-p`` to
    ``--package``, ``--shell`` to ``--script-shell``, ``--no-install`` to ``--yes=false``, shorthands spelled out,
    removed options dropped)."""
    out = ["exec", *[str(a) for a in args]]
    i = 1
    while i < len(out):
        arg = out[i]
        if arg == "--":
            break
        if arg.startswith("-"):
            key, *v = re.sub(r"^-+", "", arg).split("=")
            if key == "p":
                out[i] = "=".join(["--package", *v])
            elif key == "shell":
                out[i] = "=".join(["--script-shell", *v])
            elif key == "no-install":
                out[i] = "--yes=false"
            elif key in SHORTHANDS and key not in _NPX_REMOVED:
                a = list(SHORTHANDS[key]) + (["=".join(v)] if v else [])
                out[i:i + 1] = a
                continue
            if key in _NPX_REMOVED:
                del out[i]
                if not v and key in _NPX_OPTS and i < len(out):
                    del out[i]
                continue
            if not v and key not in _NPX_SWITCHES and (key in _NPX_OPTS or not (i + 1 < len(out)
                                                                                and out[i + 1].startswith("-"))):
                i += 1
            i += 1
            continue
        out.insert(i, "--")
        break
    return out


def read_npx(args: list[str]) -> Line:
    """npm's reading of an ``npx`` line (:func:`npx_words`, then :func:`read`)."""
    return read(npx_words(args))


def kind(line: Line) -> str:
    """The class of what *line* runs (:data:`CLASSES`): ``npm init`` with no initializer only writes package.json
    (``harmless``); a command npm does not know is ``unknown``; no command (``npm -v``, usage) is ``harmless``."""
    if not line.command:
        return "unknown" if line.typed else "harmless"
    if line.command == "init" and not line.args:
        return "harmless"
    return CLASSES.get(line.command, "unknown")


def fetched(line: Line) -> list[str]:
    """The package specs a ``fetch_run`` line downloads and runs (``npm exec``'s ``--package`` values or its first
    plain word; ``npm init <x>`` as npm maps it: ``create-<x>``, ``@scope/create``). ``[]`` for anything else."""
    if line.command == "exec":
        named = [str(v) for v in line.opts.get("package", []) if v is not True]
        return named or (line.args[:1])
    if line.command == "init" and line.args:
        word = line.args[0]
        m = re.fullmatch(r"@([^/@]+)(?:@(.*))?", word)
        if m:
            return [f"@{m.group(1)}/create" + (f"@{m.group(2)}" if m.group(2) else "")]
        if re.fullmatch(r"(?:@[^/@\s]+/)?[^/@\s:\\]+(?:@[^/\s\\]*)?", word):
            name, _at, spec = word[1:].partition("@") if word.startswith("@") else word.partition("@")
            name = ("@" + name) if word.startswith("@") else name
            scope, _s, base = name.rpartition("/")
            return [(f"{scope}/" if scope else "") + "create-" + base + (f"@{spec}" if _at else "")]
        return [word]
    return []


__all__ = ["ALIASES", "CLASSES", "COMMANDS", "Line", "NPM_VERSION", "SHORTHANDS", "TYPES", "abbrev", "deref",
           "fetched", "kind", "nopt", "npx_words", "read", "read_npx"]
