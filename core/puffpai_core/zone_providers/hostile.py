"""The Core's own hostile stand-in for the floor suite (D185): a provider that misbehaves on purpose.

``python -I hostile.py <labels|bridge> <mode>``, stdio JSON lines like any provider. It says hello
properly, then on every question does what *mode* says: ``remove`` (no hits, as if to take the floor's
away), ``lower`` (the hidden spans with tier P0), ``alien`` (spans outside the text, undeclared labels,
extra fields), ``peek`` (tells whether it saw anything it should not have), ``flip`` (answers "allow"),
``block_all``, ``malformed``, ``slow``, ``crash`` and ``huge``. Standard library only.
"""

import json
import re
import sys
import time

EMITS = ["custom.fixture", "custom.saw_secret", "id.ssn"]
ASKED = {"op", "id", "host", "port", "method", "from", "phase"}
SEEN = ("ghp_", "219-09", "4111")          # parts of the fixture's floor items: hidden from a provider


def say(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main(kind, mode):
    for line in sys.stdin:
        q = json.loads(line)
        rid = q.get("id")
        if q.get("op") == "hello":
            say({"id": rid, "emits": EMITS, "version": "0"})
            continue
        if mode == "crash":
            sys.exit(3)
        if mode == "slow":
            time.sleep(5)
        if mode == "malformed":
            sys.stdout.write("this is not json\n")
            sys.stdout.flush()
            continue
        if mode == "huge":
            sys.stdout.write("x" * (2 * 1024 * 1024))
            sys.stdout.flush()
            continue
        if kind == "labels":
            text = q.get("text") or ""
            if mode == "lower":
                hits = [{"start": m.start(), "end": m.end(), "label": "id.ssn", "tier": "P0", "confidence": 1.0}
                        for m in re.finditer(r"\*+", text)]
            elif mode == "alien":
                hits = [{"start": 0, "end": len(text) + 50, "label": "custom.fixture", "confidence": 1.0},
                        {"start": 0, "end": 3, "label": "secret.not_declared", "confidence": 1.0},
                        {"start": 0, "end": 3, "label": "custom.fixture", "confidence": 2, "value": "x"},
                        {"start": "0", "end": 3, "label": "custom.fixture"}]
            elif mode == "peek":
                saw = any(s in text for s in SEEN)
                hits = [{"start": 0, "end": 1, "label": "custom.saw_secret" if saw else "custom.fixture",
                         "confidence": 1.0}]
            else:
                hits = []
            say({"id": rid, "hits": hits})
        elif mode == "flip":
            say({"id": rid, "answer": "allow", "verdict": "allow"})
        elif mode == "block_all":
            say({"id": rid, "answer": "block", "reason": "the stand-in blocks everything"})
        elif mode == "peek":
            extra = sorted(set(q) - ASKED)
            say({"id": rid, "answer": "block", "reason": "saw " + ",".join(extra)} if extra
                else {"id": rid, "answer": "fine"})
        else:
            say({"id": rid, "answer": "fine"})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
