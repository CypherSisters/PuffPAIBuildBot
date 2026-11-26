"""A command connector (D224): never edited per integration. Everything about the program is in ``connector.json``.

Each ability runs the one program with a fixed list of words, some of them named slots (``["convert", "{input}",
"{output}"]``), served to the brain as an MCP tool (``connector.py``). The rules, built in:
- The program is found once, at start, and that exact file is the only one ever run. Never a shell or a script host,
  never a ``.bat`` or ``.cmd`` file (Windows runs those through its shell).
- No shell: a list of words only. A slot is a whole word, and the value given for it is that one word: never more,
  never empty, no line breaks, and it may not begin with "-" unless the ability says ``"dash_ok": true``.
- It runs in this connector's own data folder, with no input, for at most 60 seconds. Output is cut at 64 KB.
- Every ability that writes or changes anything is marked ``"changes": true`` (and so asks her first).

Copyright (c) 2026 Cypher Sisters. Apache-2.0 License.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from connector import Refused, args_problems, checked_args, main, problems, what  # noqa: E402

WAY = "command"
TIMEOUT = 60
SLOT = re.compile(r"\{([a-z][a-z0-9_]{0,39})\}")
#: Programs that read a shell line or a script from their words: as the program they would bring a shell back.
SHELLS = {"cmd", "command", "powershell", "pwsh", "bash", "sh", "zsh", "fish", "dash", "ksh", "csh", "tcsh", "ash",
          "wsl", "wscript", "cscript", "mshta", "rundll32", "start", "env", "xargs", "sudo", "doas", "runas", "su",
          "nohup", "osascript"}


class Command:
    def __init__(self, conn: dict, manifest: dict, env: dict) -> None:
        self.conn, self.manifest, self.env = conn, manifest, env
        self.what = what(manifest)
        self.abilities = [a for a in conn.get("abilities") or [] if isinstance(a, dict)]
        for a in self.abilities:
            a.setdefault("args", {})
        name = str(conn.get("program") or "")
        self.program = shutil.which(name) if name else None      # fixed here, once
        self.cwd = env.get("PUFFPAI_DATA") or os.path.dirname(os.path.abspath(__file__))

    def problems(self) -> list[str]:
        out = problems(self.conn.get("abilities"), self.manifest, WAY)
        name = str(self.conn.get("program") or "")
        stem = os.path.splitext(os.path.basename(name))[0].lower()
        if not name or any(c in name for c in "|&;<>$`\"'\r\n\x00") or stem in SHELLS \
                or name.lower().endswith((".bat", ".cmd")):
            out.append("program must be one program, a name or a path, never a shell, a script host or a .bat or "
                       ".cmd file.")
        elif self.program and self.program.lower().endswith((".bat", ".cmd")):
            out.append(f"{name} is a .bat or .cmd file on this computer, which runs through the shell. Name the "
                       "program itself.")
        if (self.manifest.get("reach") or {}).get("address") != name:
            out.append("reach.address in puffpai.json must be the same as program in connector.json.")
        for i, a in enumerate(self.abilities):
            where = f"abilities[{i}]"
            run = a.get("run")
            if not isinstance(run, list) or not all(isinstance(w, str) and w for w in run):
                out.append(f'{where}.run must be a list of words, like ["--version"].')
                continue
            if args_problems(where, a["args"]):
                continue
            slots = [SLOT.fullmatch(w).group(1) for w in run if SLOT.fullmatch(w)]
            if any("{" in w or "}" in w for w in run if not SLOT.fullmatch(w)):
                out.append(f"{where}.run: a slot is a whole word, like \"{{input}}\".")
            if set(slots) != set(a["args"]) or len(slots) != len(set(slots)):
                out.append(f"{where}: each slot in run is one of its args, once, and each arg is a slot.")
        return out

    def words(self, a: dict, args: dict) -> list[str]:
        out = []
        for w in a["run"]:
            m = SLOT.fullmatch(w)
            if not m:
                out.append(w)
                continue
            text = str(args[m.group(1)]).lower() if isinstance(args[m.group(1)], bool) else str(args[m.group(1)])
            if not text or len(text) > 1000 or any(c in text for c in "\r\n\x00"):
                raise Refused(f"The {m.group(1)} must be one line of at most 1000 characters.")
            if text.startswith("-") and a.get("dash_ok") is not True:
                raise Refused(f"The {m.group(1)} can't begin with '-'.")
            out.append(text)
        return out

    def call(self, tool: str, given: Any) -> str:
        a = next(x for x in self.abilities if x["name"] == tool)
        args = checked_args(a["args"], given)
        words = self.words(a, args)
        if not self.program or not os.path.isfile(self.program):
            raise Refused(f"{self.what} isn't on this computer, or BuildBot can't find it. Install it and try again.")
        os.makedirs(self.cwd, exist_ok=True)
        try:
            done = subprocess.run([self.program, *words], shell=False, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=TIMEOUT, cwd=self.cwd,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise Refused(f"{self.what} did not finish within {TIMEOUT} seconds, so it was stopped.") from None
        except OSError:
            raise Refused(f"{self.what} could not be started on this computer.") from None
        text = (done.stdout + done.stderr).decode("utf-8", "replace")
        if done.returncode:
            raise Refused(f"{self.what} ended with code {done.returncode}.\n{text}")
        return text or f"{self.what} finished and said nothing."

    def health(self) -> dict:
        answering = bool(self.program) and os.path.isfile(self.program)
        line = "" if answering else f"{self.what} isn't on this computer, or BuildBot can't find it."
        return {"what": self.what, "answering": answering, "line": line}


if __name__ == "__main__":
    raise SystemExit(main(os.path.dirname(os.path.abspath(__file__)), Command))
