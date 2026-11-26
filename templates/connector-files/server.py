"""A files connector (D224): never edited per integration. Everything about the folder is in ``connector.json``.

Abilities ``list`` and ``read``, and ``write`` when ``"write": true``, served to the brain as MCP tools
(``connector.py``). The rules, built in:
- Every file goes through the Core's one rule for her files, as ``packages/office`` does (``needs.owner_files``,
  ``GET /v1/owner-files?path=``): a file the Core does not call hers is never listed, read or written. And it must
  also be inside this connector's ``folder`` (empty: the bot's own "Made by" folder in My files).
- Text files only, of the ``types`` listed, at most ``max_kb``; answers are cut at 64 KB.
- ``write`` changes a file that is already there (the Core asks her Yes for any file the bot did not make). A file in
  a folder she linked has its original kept beside it first, as "<name> (before BuildBot).<ext>".

Copyright (c) 2026 Cypher Sisters. Apache-2.0 License.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from connector import Refused, checked_args, main, problems, what  # noqa: E402

WAY = "files"
LIST_MAX = 100
BEFORE = " (before BuildBot)"


class CoreFiles:
    """The Core's one reading of her folders, asked each time (``GET /v1/owner-files``)."""

    def __init__(self, api: str, token: str) -> None:
        self.api, self.token = (api or "").rstrip("/"), token or ""

    def ask(self, path: str | None = None) -> dict:
        url = self.api + "/v1/owner-files" + ("?" + urllib.parse.urlencode({"path": path}) if path is not None else "")
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # the Core is on this computer
        try:
            with opener.open(req, timeout=10) as r:
                got = json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError):
            raise Refused("I could not ask BuildBot where your files are, so nothing was done.") from None
        return got if isinstance(got, dict) else {}


class Files:
    def __init__(self, conn: dict, manifest: dict, env: dict) -> None:
        self.conn, self.manifest = conn, manifest
        self.what = what(manifest)
        self.core = CoreFiles(env.get("PUFFPAI_API", ""), env.get("PUFFPAI_TOKEN", ""))
        self.types = tuple(str(t).lower() for t in conn.get("types") or [])
        self.max = int(conn.get("max_kb") or 0) * 1024 if isinstance(conn.get("max_kb"), int) else 0
        path = {"path": {"type": "string", "does": "The file's name in the folder, as list gives it."}}
        self.abilities = [
            {"name": "list", "does": f"Lists the text files in {self.what}.", "changes": False, "args": {}},
            {"name": "read", "does": f"Reads one text file from {self.what}.", "changes": False, "args": path}]
        if conn.get("write") is True:
            self.abilities.append({"name": "write", "does": f"Replaces the text of one file in {self.what}.",
                                   "changes": True, "args": {**path, "text": {"type": "string",
                                                                              "does": "The file's new text, whole."}}})

    def problems(self) -> list[str]:
        out = problems(self.abilities, self.manifest, WAY)
        folder = self.conn.get("folder")
        if not isinstance(folder, str) or (folder and not os.path.isabs(os.path.expanduser(folder))):
            out.append('folder is "" (the bot\'s own folder in My files) or a full path to a folder you linked.')
        if not self.types or not all(t.startswith(".") and len(t) > 1 for t in self.types):
            out.append('types lists the kinds of text file it may touch, like [".txt", ".md"].')
        if not 1 <= self.max <= 1024 * 1024:
            out.append("max_kb is a whole number of KB, 1 to 1024.")
        want = "write" if self.conn.get("write") is True else "read"
        if (self.manifest.get("needs") or {}).get("owner_files") != want:
            out.append(f'needs.owner_files in puffpai.json must be "{want}".')
        return out

    def folder(self) -> str:
        given = str(self.conn.get("folder") or "")
        folder = os.path.expanduser(given) if given else str(self.core.ask().get("made") or "")
        if not folder or not os.path.isdir(folder):
            raise Refused(f"The folder for {self.what} isn't on this computer.")
        return os.path.realpath(folder)

    def inside(self, real: str, folder: str) -> bool:
        real, folder = os.path.normcase(os.path.realpath(real)), os.path.normcase(folder)
        try:
            return os.path.commonpath([real, folder]) == folder
        except ValueError:                                   # another drive
            return False

    def file(self, name: str) -> tuple[str, str, str]:
        """``(real path, place, folder)`` for a file that is hers by the Core's rule, in this folder, of a type here."""
        folder = self.folder()
        got = self.core.ask(os.path.join(folder, name))
        if got.get("line") or not got.get("path"):
            raise Refused(str(got.get("line") or "I could not find that file."))
        real = str(got["path"])
        if not self.inside(real, folder):
            raise Refused(f"That file is not in the folder for {self.what}.")
        if not real.lower().endswith(self.types):
            raise Refused(f"I only work on {', '.join(self.types)} files here.")
        if os.path.getsize(real) > self.max:
            raise Refused(f"That file is over {self.max // 1024} KB.")
        return real, str(got.get("place") or ""), folder

    def call(self, tool: str, given: Any) -> str:
        a = next(x for x in self.abilities if x["name"] == tool)
        args = checked_args(a["args"], given)
        if tool == "list":
            return self.list()
        real, place, _folder = self.file(args["path"])
        if tool == "read":
            try:
                with open(real, encoding="utf-8") as f:
                    return f.read()
            except UnicodeDecodeError:
                raise Refused("That file is not plain text.") from None
        text = args["text"]
        if len(text.encode("utf-8")) > self.max:
            raise Refused(f"The new text is over {self.max // 1024} KB, so nothing was changed.")
        kept = ""
        if place == "linked":
            stem, ext = os.path.splitext(real)
            kept, n = stem + BEFORE + ext, 2
            while os.path.exists(kept):
                kept, n = f"{stem}{BEFORE} ({n}){ext}", n + 1
            shutil.copy2(real, kept)
        with open(real, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return f"Changed {os.path.basename(real)}." + (f" The original is kept as {os.path.basename(kept)}." if kept else "")

    def list(self) -> str:
        folder, found, line = self.folder(), [], ""
        for here, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(names):
                if n.startswith((".", "~$")) or not n.lower().endswith(self.types) or len(found) >= LIST_MAX:
                    continue
                got = self.core.ask(os.path.join(here, n))
                if got.get("path") and self.inside(str(got["path"]), folder):
                    found.append({"path": os.path.relpath(os.path.join(here, n), folder).replace(os.sep, "/"),
                                  "kb": round(os.path.getsize(got["path"]) / 1024, 1)})
                line = line or str(got.get("line") or "")
        if not found and line:
            raise Refused(line)
        return json.dumps(found, ensure_ascii=False)

    def health(self) -> dict:
        """Never asks the Core: its own folder in My files is always there; a linked one is looked at here."""
        given = str(self.conn.get("folder") or "")
        answering = not given or os.path.isdir(os.path.expanduser(given))
        line = "" if answering else f"The folder for {self.what} isn't on this computer."
        return {"what": self.what, "answering": answering, "line": line}


if __name__ == "__main__":
    raise SystemExit(main(os.path.dirname(os.path.abspath(__file__)), Files))
