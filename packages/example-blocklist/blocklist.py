"""An example Zone 3 bridge provider (D185): flags the places listed in blocklist.txt.

BuildBot starts this program and talks to it over stdin and stdout, one JSON object per line:

  {"op": "hello", "id": "q1"}                     -> {"id": "q1", "version": "..."}
  {"op": "check", "id": "q2", "host": "ads.example.com", "port": 443, "method": "CONNECT",
   "from": "<app id>", "phase": "run"}             -> {"id": "q2", "answer": "fine"}
                                                   or {"id": "q2", "answer": "block", "reason": "on my block list"}

You are asked only about connections the Bridge already allows, and you see only the place, the port,
the method and which app: never what is sent and never a key. Until the owner says Yes to letting you
block, your "block" is only counted and shown to her. Even then you can never let through anything the
Bridge refuses. Answer within 100 ms. Standard library only; it has no internet.
"""

import json
import sys
from pathlib import Path

VERSION = "0.1.0"


def load_list(path: Path) -> set[str]:
    """One host per line (``ads.example.com``); a host covers its sub-hosts. # starts a comment."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.split("#", 1)[0].strip().lower().rstrip(".") for ln in lines} - {""}


def on_list(host: str, blocked: set[str]) -> bool:
    host = host.lower().rstrip(".")
    parts = host.split(".")
    return any(".".join(parts[i:]) in blocked for i in range(len(parts)))


def answer(question: dict, blocked: set[str]) -> dict:
    rid = question.get("id")
    if question.get("op") == "hello":
        return {"id": rid, "version": VERSION}
    if question.get("op") != "check":
        return {"id": rid, "error": "unsupported"}
    if on_list(str(question.get("host") or ""), blocked):
        return {"id": rid, "answer": "block", "reason": "on my block list"}
    return {"id": rid, "answer": "fine"}


def main() -> None:
    blocked = load_list(Path(__file__).with_name("blocklist.txt"))
    for line in sys.stdin:
        try:
            question = json.loads(line)
        except ValueError:
            continue
        sys.stdout.write(json.dumps(answer(question, blocked)) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
