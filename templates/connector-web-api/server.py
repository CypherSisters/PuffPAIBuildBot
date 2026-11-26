"""A web API connector (D224): never edited per integration. Everything about the thing is in ``connector.json``.

Each ability is one HTTP call to the one ``base`` address, served to the brain as an MCP tool (``connector.py``).
The rules, built in:
- Only ``base``: its scheme, host and port are fixed at start. A ``path`` starts with "/" and has no "..", no scheme,
  no "@" and no "\\"; the address it makes is checked again before every call, and a redirect is never followed.
- Methods GET, POST, PUT, PATCH and DELETE. Any but GET must be marked ``"changes": true``.
- On this computer the base is ``127.0.0.1`` and its port is in ``needs.local_services``; anywhere else its host is in
  ``needs.hosts``. Either way every call goes through the Bridge proxy BuildBot gives the package (D223), so it is in the
  outside log, and a closed Bridge or her Off stops it: then the tool says so in a plain line.
- A key, when it needs one, is the environment variable BuildBot fills from her vault for a key in ``needs.keys``
  (``"key": {"env", "header", "prefix"}``); never a key in connector.json.
- 30 second timeout. An answer is JSON, at most 64 KB (``returns.keep``: the top-level keys passed back).
- When the thing does not answer, every tool says "<what> isn't answering on this computer. Start it and try again."

Copyright (c) 2026 Cypher Sisters. Apache-2.0 License.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from connector import Refused, args_problems, checked_args, main, problems, what  # noqa: E402

WAY = "web_api"
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
TIMEOUT = 30
PATH_RE = re.compile(r"/(?!/)[A-Za-z0-9._~\-/{}?=&,+]*")
SLOT = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")
WHERE = ("query", "path", "json")
BRIDGE_HEADER = "X-PuffPAI-Bridge"                        # the Bridge proxy's own refusal, never the thing's answer


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                                          # a 3xx comes back as itself, never followed


def path_problem(path: Any) -> str:
    text = str(path or "")
    if not PATH_RE.fullmatch(text) or "://" in text or ".." in text.split("?", 1)[0].split("/"):
        return (f"the path {text!r} must start with one '/', use letters, digits and - . _ ~ / {{ }} ? = & , + only, "
                "and have no '..'.")
    return ""


class WebApi:
    def __init__(self, conn: dict, manifest: dict, env: dict) -> None:
        self.conn, self.manifest, self.env = conn, manifest, env
        self.what = what(manifest)
        self.abilities = [a for a in conn.get("abilities") or [] if isinstance(a, dict)]
        for a in self.abilities:
            a.setdefault("args", {})
            a["method"] = str(a.get("method") or "GET").upper()
        base = urllib.parse.urlsplit(str(conn.get("base") or ""))
        self.scheme, self.host = base.scheme, base.hostname or ""
        try:
            self.port = base.port or (443 if base.scheme == "https" else 80)
        except ValueError:
            self.port = 0
        self.prefix = base.path.rstrip("/")
        self.base_ok = (base.scheme in ("http", "https") and self.host and self.port and not base.username
                        and not base.password and not base.query and not base.fragment and "@" not in base.netloc)
        self.here = self.host in ("127.0.0.1", "localhost", "::1")
        # Through the Bridge proxy BuildBot gives the package (HTTP_PROXY, NO_PROXY), this computer too (D223).
        self.opener = urllib.request.build_opener(NoRedirect())

    def problems(self) -> list[str]:
        out = problems(self.conn.get("abilities"), self.manifest, WAY)
        needs = self.manifest.get("needs") or {}
        if not self.base_ok:
            out.append("base must be a plain web address like http://127.0.0.1:8188, with no name, password, ? or #.")
        elif self.here and self.host != "127.0.0.1":
            out.append("For a thing on this computer, base uses 127.0.0.1.")
        elif self.here and self.port not in {s.get("port") for s in needs.get("local_services") or []
                                             if isinstance(s, dict)}:
            out.append(f"needs.local_services in puffpai.json must name port {self.port}.")
        elif not self.here and self.host not in (needs.get("hosts") or []):
            out.append(f"needs.hosts in puffpai.json must name {self.host}.")
        if self.base_ok and (self.manifest.get("reach") or {}).get("address") != str(self.conn.get("base")):
            out.append("reach.address in puffpai.json must be the same as base in connector.json.")
        if path_problem((self.conn.get("health") or {}).get("path")):
            out.append('health needs a harmless GET path, like {"method": "GET", "path": "/"}.')
        key = self.conn.get("key")
        if key is not None:
            names = {k.get("name") for k in needs.get("keys") or [] if isinstance(k, dict)}
            if not isinstance(key, dict) or set(key) - {"env", "header", "prefix"} or key.get("env") not in names \
                    or not re.fullmatch(r"[A-Za-z0-9-]{1,60}", str(key.get("header") or "")):
                out.append('key is {"env": <a name in needs.keys>, "header": "Authorization", "prefix": "Bearer "}; '
                           "the key itself lives in your vault, never here.")
        for i, a in enumerate(self.abilities):
            where = f"abilities[{i}]"
            if a["method"] not in METHODS:
                out.append(f"{where}.method must be one of {', '.join(METHODS)}.")
            elif a["method"] != "GET" and a.get("changes") is not True:
                out.append(f'{where} uses {a["method"]}, so it must be marked "changes": true.')
            bad = path_problem(a.get("path"))
            if bad:
                out.append(f"{where}: {bad}")
            if args_problems(where, a["args"]):
                continue
            for name, spec in a["args"].items():
                if spec.get("in", "query") not in WHERE:
                    out.append(f"{where}.args.{name}.in must be query, path or json.")
                elif (spec.get("in") == "path") != (f"{{{name}}}" in str(a.get("path"))):
                    out.append(f"{where}.args.{name}: a path argument and a {{{name}}} in the path go together.")
            if set(SLOT.findall(str(a.get("path")))) - set(a["args"]):
                out.append(f"{where}.path names a {{slot}} that is not in its args.")
        return out

    def url(self, a: dict, args: dict) -> str:
        path, query = str(a.get("path") or "/"), []
        for name, value in args.items():
            spec = a["args"][name]
            if spec.get("in") == "path":
                text = str(value)
                if text in (".", "..") or not text:
                    raise Refused(f"The {name} can't be {text!r}.")
                path = path.replace(f"{{{name}}}", urllib.parse.quote(text, safe=""))
            elif spec.get("in", "query") == "query":
                query.append((name, str(value).lower() if isinstance(value, bool) else str(value)))
        url = f"{self.scheme}://{urllib.parse.urlsplit(str(self.conn['base'])).netloc}{self.prefix}{path}"
        if query:
            url += ("&" if "?" in path else "?") + urllib.parse.urlencode(query)
        got = urllib.parse.urlsplit(url)
        if (got.scheme, got.hostname, got.port or self.port) != (self.scheme, self.host, self.port) \
                or not got.path.startswith(self.prefix + "/") or "@" in got.netloc:
            raise Refused(f"That call would leave {self.what}, so it was not made.")
        return url

    def body(self, a: dict, args: dict) -> bytes | None:
        given = {n: v for n, v in args.items() if a["args"][n].get("in") == "json"}

        def fill(node: Any) -> Any:                          # a "{name}" string in the body takes that argument whole
            if isinstance(node, str) and SLOT.fullmatch(node) and node[1:-1] in a["args"]:
                return given.get(node[1:-1])
            if isinstance(node, dict):
                return {k: fill(v) for k, v in node.items()}
            if isinstance(node, list):
                return [fill(v) for v in node]
            return node
        if "body" in a:
            return json.dumps(fill(a["body"])).encode("utf-8")
        return json.dumps(given).encode("utf-8") if given or a["method"] != "GET" else None

    def send(self, method: str, url: str, body: bytes | None) -> tuple[int, bytes]:
        headers = {"Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        key = self.conn.get("key")
        if key:
            value = self.env.get(key["env"])
            if not value:
                raise Refused(f"{self.what} needs its key, and BuildBot did not give it. Save it in your vault, then "
                              "start this connector again.")
            headers[key["header"]] = str(key.get("prefix") or "") + value
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=TIMEOUT) as r:
                return r.status, r.read(MAX_READ)
        except urllib.error.HTTPError as exc:
            if exc.code == 403 and (exc.headers or {}).get(BRIDGE_HEADER) == "refused":
                raise Refused(f'The Bridge did not let this through to "{self.what}": the Bridge is closed, this app '
                              f'is turned off, or you have not said Yes to "{self.what}". Nothing was sent.') from None
            return exc.code, exc.read(MAX_READ) if exc.fp else b""
        except (OSError, ValueError):
            raise Refused(f"{self.what} isn't answering on this computer. Start it and try again.") from None

    def call(self, tool: str, given: Any) -> str:
        a = next(x for x in self.abilities if x["name"] == tool)
        args = checked_args(a["args"], given)
        status, raw = self.send(a["method"], self.url(a, args), self.body(a, args))
        text = raw.decode("utf-8", "replace")
        if status >= 300:
            raise Refused(f"{self.what} answered {status}: {text[:2000]}")
        try:
            got = json.loads(text) if text.strip() else None
        except ValueError:
            return text
        keep = (a.get("returns") or {}).get("keep")
        if keep and isinstance(got, dict):
            got = {k: got[k] for k in keep if k in got}
        return json.dumps(got, ensure_ascii=False)

    def health(self) -> dict:
        h = self.conn.get("health") or {}
        try:
            status, _raw = self.send("GET", self.url({"path": h.get("path"), "args": {}}, {}), None)
            answering = 200 <= status < 300
        except Refused:
            answering = False
        line = "" if answering else f"{self.what} isn't answering on this computer. Start it and try again."
        return {"what": self.what, "answering": answering, "line": line}


MAX_READ = 4 * 1024 * 1024        # what is read from one answer; what goes back is cut at 64 KB

if __name__ == "__main__":
    raise SystemExit(main(os.path.dirname(os.path.abspath(__file__)), WebApi))
