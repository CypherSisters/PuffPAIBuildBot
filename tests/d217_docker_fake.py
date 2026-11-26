"""D217: a small Docker stand-in for the tests of compose_volumes, Steward and the Package Manager.

Containers (id -> {labels, volumes, anon, state, name}), networks (id -> labels) and volumes (name -> labels). It answers
``ls``/``ps`` with ``label=`` and ``name=`` filters, ``inspect`` and ``rm`` the way the docker CLI does, rendering each
row from the ``--format`` it was asked for (``{{.Names}}``, ``{{.Name}}``, ``{{.ID}}``, ``{{.State}}``,
``{{.CreatedAt}}``, ``{{.Label "k"}}``, ``{{json .Labels}}``, ``{{json .Config.Labels}}``). Records every call."""

from __future__ import annotations

import json
import re
import subprocess

_TOKEN = re.compile(r'\{\{\s*(?:\.(\w+)|\.Label\s+"([^"]+)")\s*\}\}')


def render(fmt: str, fields: dict, labels: dict) -> str:
    def one(m):
        if m.group(2):
            return str(labels.get(m.group(2), ""))
        return str(fields.get(m.group(1), ""))
    return _TOKEN.sub(one, fmt)


class Docker:
    def __init__(self, volumes=None, containers=None, networks=None, fail=(), created=None, images=None):
        self.images = dict(images or {})            # "repo:tag" -> {"id", "labels", "digests"}
        self.volumes = dict(volumes or {})
        self.containers = {k: {"labels": {}, "volumes": [], **v} for k, v in (containers or {}).items()}
        self.networks = dict(networks or {})
        self.fail = set(fail)
        self.created = dict(created or {})          # name -> CreatedAt
        self.slow: set = set()
        self.calls: list[list[str]] = []

    @staticmethod
    def _match(labels, filters, name=""):
        for f in filters:
            if f.startswith("label="):
                k, _, v = f[6:].partition("=")
                if labels.get(k) != v:
                    return False
            elif f.startswith("name=") and f[5:] not in name:
                return False
        return True

    def __call__(self, argv, **kw):
        args = [str(a) for a in argv[1:]]
        self.calls.append(args)
        if "all" in self.fail or (args and args[0] in self.fail) or (args[:1] == ["ps"] and "ps" in self.fail):
            return subprocess.CompletedProcess(argv, 1, "", "no")
        filters = [args[i + 1] for i, a in enumerate(args) if a == "--filter"]
        fmt = args[args.index("--format") + 1] if "--format" in args else (
            "{{.ID}}" if "-q" in args else "{{.Name}}")
        out, code = "", 0
        if args[:2] == ["volume", "ls"]:
            out = "\n".join(render(fmt, {"Name": n}, lab) for n, lab in self.volumes.items() if self._match(lab, filters, n))
        elif args[:2] == ["volume", "inspect"]:
            name = args[-1]
            if name not in self.volumes:
                return subprocess.CompletedProcess(argv, 1, "", "no such volume")
            out = json.dumps(self.volumes[name]) if "json" in fmt else render(
                fmt.replace("index .Labels ", ".Label "), {"Name": name, "CreatedAt": self.created.get(name, "")},
                self.volumes[name])
        elif args[:2] == ["volume", "rm"]:
            name = args[-1]
            if any(name in c["volumes"] for c in self.containers.values()):
                return subprocess.CompletedProcess(argv, 1, "", "in use")
            self.volumes.pop(name, None)
        elif args[:1] == ["ps"]:
            vol = [f.split("=", 1)[1] for f in filters if f.startswith("volume=")]
            rows = []
            for i, c in self.containers.items():
                running = c.get("state", "running") == "running"
                if "-a" not in args and not running:
                    continue
                if self._match(c["labels"], [f for f in filters if not f.startswith("volume=")], c.get("name", i)) \
                        and all(v in c["volumes"] for v in vol):
                    rows.append(render(fmt, {"ID": i, "Names": c.get("name", i), "State": c.get("state", "running"),
                                             "CreatedAt": self.created.get(i, "")}, c["labels"]))
            out = "\n".join(rows)
        elif args[:1] == ["inspect"] or args[:2] == ["container", "inspect"]:
            ids = [a for a in args[args.index("--format") + 2:]] if "--format" in args else args[1:]
            if "json .Config.Labels" in fmt:
                out = "\n".join(json.dumps(self.containers[i]["labels"]) for i in ids if i in self.containers)
            else:
                out = "\n".join(" ".join(self.containers[i]["volumes"]) for i in ids if i in self.containers)
        elif args[:1] == ["rm"]:
            for i in [a for a in args[1:] if not a.startswith("-")]:
                c = self.containers.pop(i, None)
                if c and "-v" in args:
                    for v in c.get("anon", []):
                        if v not in self.slow:                    # Docker has not removed this one yet
                            self.volumes.pop(v, None)
        elif args[:1] == ["stop"]:
            for i in [a for a in args[1:] if not a.startswith("-") and a in self.containers]:
                self.containers[i]["state"] = "exited"
        elif args[:2] == ["network", "ls"]:
            out = "\n".join(render(fmt, {"ID": i, "Name": i, "CreatedAt": self.created.get(i, "")}, lab)
                            for i, lab in self.networks.items() if self._match(lab, filters, i))
        elif args[:2] == ["network", "rm"]:
            self.networks.pop(args[-1], None)
        elif args[:2] == ["image", "inspect"]:             # D217 round seven: images, by name or id
            ref = args[-1]
            hit = next((v for n, v in self.images.items() if ref in (n, v.get("id")) or n == ref + ":latest"), None)
            if hit is None:
                return subprocess.CompletedProcess(argv, 1, "", f"Error: No such image: {ref}")
            out = (json.dumps(hit.get("labels") or None) + ("\t" + json.dumps(hit.get("digests") or [])
                                                           if "RepoDigests" in fmt else "")
                   + ("\t" + json.dumps(hit.get("identity")) if "Identity" in fmt else ""))
        elif args[:2] == ["image", "ls"]:
            refs = [f.split("=", 1)[1] for f in filters if f.startswith("reference=")]
            out = "\n".join(render(fmt, {"Repository": n.rsplit(":", 1)[0], "Tag": n.rsplit(":", 1)[-1],
                                         "ID": v.get("id", "")}, {})
                            for n, v in self.images.items()
                            if all(re.fullmatch(r.replace("*", "[^/]*") + "(:.*)?", n) for r in refs))
        elif args[:2] == ["image", "rm"]:
            if self.images.pop(args[-1], None) is None:
                return subprocess.CompletedProcess(argv, 1, "", "No such image")
        return subprocess.CompletedProcess(argv, code, out, "")

    def changes(self):
        return [c for c in self.calls if not (c[:1] == ["ps"] or c[1:2] in (["ls"], ["inspect"]) or c[:1] == ["inspect"])]

    def removed(self):
        return [c for c in self.calls if c[:2] in (["volume", "rm"], ["network", "rm"]) or c[:1] == ["rm"]]
