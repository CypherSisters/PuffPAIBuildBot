"""An example Zone 1 labels provider (D185): marks every word or phrase in words.txt as private.

BuildBot starts this program and talks to it over stdin and stdout, one JSON object per line:

  {"op": "hello", "id": "q1"}                         -> {"id": "q1", "emits": [...], "version": "..."}
  {"op": "scan", "id": "q2", "path": "chat", "lang": "en", "text": "...", "labels_wanted": [...]}
                                                      -> {"id": "q2", "hits": [{"start", "end", "label", "confidence"}]}

Answer with the same id, one line each, quickly (150 ms per 8,000 characters). Return spans only, never
text. You can only add labels you list in detector.emits; BuildBot's own check always runs first and
nothing you return can remove or lower it. Keys, passwords and ID numbers reach you as ***.
Standard library only. It has no internet and no BuildBot sign-in.
"""

import json
import re
import sys
from pathlib import Path

LABEL = "custom.watch_words"
VERSION = "0.1.0"


def load_words(path: Path) -> re.Pattern | None:
    """One word or phrase per line; blank lines and lines starting with # are skipped. Case does not matter."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    words = [w.strip() for w in lines if w.strip() and not w.strip().startswith("#")]
    if not words:
        return None
    words.sort(key=len, reverse=True)             # the longest phrase wins where two overlap
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.IGNORECASE)


def answer(question: dict, pattern: re.Pattern | None) -> dict:
    rid = question.get("id")
    if question.get("op") == "hello":
        return {"id": rid, "emits": [LABEL], "version": VERSION}
    if question.get("op") != "scan":
        return {"id": rid, "error": "unsupported"}
    text = question.get("text") or ""
    hits = [] if pattern is None else [{"start": m.start(), "end": m.end(), "label": LABEL, "confidence": 0.9}
                                       for m in pattern.finditer(text)]
    return {"id": rid, "hits": hits[:1000]}


def main() -> None:
    pattern = load_words(Path(__file__).with_name("words.txt"))
    for line in sys.stdin:
        try:
            question = json.loads(line)
        except ValueError:
            continue
        sys.stdout.write(json.dumps(answer(question, pattern)) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
