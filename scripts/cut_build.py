"""Write BUILD.json, the build marker, and scripts/build-files/<name>.json, the list of the build's files (D247). Run
by the publisher before every push to the public repo, then commit both.

    python scripts/cut_build.py --next               the usual one: the next build, number = BUILD.json's + 1 and
                                                     name = 2.0.<number> (D254)
    python scripts/cut_build.py <name> <number>      for example: python scripts/cut_build.py test18 18
    python scripts/cut_build.py --record <name> <commit or .zip> [<commit or .zip> ...]
                                                     the list of a build already shipped, from git or from the zip
                                                     that was shipped; several sources are merged (a build shipped
                                                     both as a git branch and as a smaller zip), for example
                                                     python scripts/cut_build.py --record test17 7aad0e69 test17.zip

name:   letters, numbers, dots, dashes or underscores, like test18
number: a whole number that only goes up. An owner who has build N is never moved to another copy of build N, so a fix
        that ships needs a new number. The same name and number again only rewrites "top" and the list (before the
        build ships).
top:    the build's top-level files and folders (what git tracks at HEAD, and BUILD.json).
list:   every file of the build (outside scripts/build-files) with the SHA-256 of its bytes, Windows line ends read as
        plain ones; a file shipped in two forms has both digests. The updater needs the list of the build a folder HAS
        to tell the owner's own files from BuildBot's, so every build ships the lists of the builds before it. When a
        build ships as a zip with fewer files than git has, record that zip too (--record <name> <commit> <zip>).

Cutting a build always writes its own list from the tree being cut (the files as they are, so cut after the last
change and commit both). tests/test_d247_update.py fails while the tree's files differ from the list of the build
BUILD.json names, so a build can't ship with a stale list.

No commit is written into BUILD.json: a file in the tree can't name the commit that holds it. The git way shows the
real commit from git itself, and a zip is named by its SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MARKER = REPO / "BUILD.json"
LISTS = "scripts/build-files"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")
NUL = chr(0)


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout


def digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def tracked(paths: list[str]) -> list[str]:
    return sorted(p for p in paths if p and not p.startswith(LISTS + "/"))


def write_list(name: str, files: dict) -> Path:
    path = REPO / LISTS / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"name": name, "files": files}, indent=0, sort_keys=True) + "\n", encoding="utf-8",
                    newline="\n")
    return path


def from_git(commit: str) -> dict[str, str]:
    paths = tracked(git("ls-tree", "-r", "--name-only", "-z", commit).split(NUL))
    batch = subprocess.run(["git", "-C", str(REPO), "cat-file", "--batch"], capture_output=True, check=True,
                           input="".join(f"{commit}:{p}\n" for p in paths).encode("utf-8")).stdout
    files, at = {}, 0
    for p in paths:
        end = batch.index(b"\n", at)
        size = int(batch[at:end].split()[2])
        files[p] = digest(batch[end + 1:end + 1 + size])
        at = end + 1 + size + 1
    return files


def from_zip(path: str) -> dict[str, str]:
    with zipfile.ZipFile(path) as zf:
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
        tops = {n.split("/", 1)[0] for n in names}
        root = next(iter(tops)) + "/" if len(tops) == 1 and f"{next(iter(tops))}/BUILD.json" in names else ""
        return {n[len(root):]: digest(zf.read(n)) for n in names
                if n.startswith(root) and tracked([n[len(root):]])}


def record(name: str, sources: list[str]) -> int:
    """The list of a build already shipped: every file of each source, a path shipped in two forms with both."""
    files: dict[str, list[str]] = {}
    for source in sources:
        got = from_zip(source) if source.lower().endswith(".zip") else from_git(source)
        for p, d in got.items():
            files.setdefault(p, [])
            if d not in files[p]:
                files[p].append(d)
        print(f"  {source}: {len(got)} files")
    out = {p: (d[0] if len(d) == 1 else sorted(d)) for p, d in sorted(files.items())}
    print(f"Wrote {write_list(name, out)}: {len(out)} files of {name}.")
    return 0


def tree_list() -> dict[str, str]:
    """The list of the tree being cut: every file git tracks here (and BUILD.json), from the files as they are now."""
    return {p: digest((REPO / p).read_bytes()) for p in tracked(git("ls-files", "-z").split(NUL) + [MARKER.name])
            if (REPO / p).is_file()}


def list_problems() -> list[str]:
    """What differs between this tree and the list of the build its BUILD.json names: empty when the list describes the
    tree exactly. A tree whose files changed after its list was written needs cut_build.py <name> <number> again."""
    try:
        name = json.loads(MARKER.read_text(encoding="utf-8"))["name"]
        shipped = json.loads((REPO / LISTS / f"{name}.json").read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"no readable list for the build BUILD.json names ({exc})"]
    tree = tree_list()
    out = [f"{p}: in the tree, not in {name}'s list" for p in sorted(set(tree) - set(shipped))]
    out += [f"{p}: in {name}'s list, not in the tree" for p in sorted(set(shipped) - set(tree))]
    out += [f"{p}: other bytes than {name}'s list says" for p in sorted(set(tree) & set(shipped))
            if tree[p] not in (shipped[p] if isinstance(shipped[p], list) else [shipped[p]])]
    return out


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "--record" and NAME.match(argv[1]):
        return record(argv[1], argv[2:])
    if argv == ["--next"]:
        try:
            number = json.loads(MARKER.read_text(encoding="utf-8"))["number"] + 1
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Not written: {MARKER} can't be read ({exc}), so there is no number to count on from.")
            return 1
        argv = [f"2.0.{number}", str(number)]
    if len(argv) != 2 or not NAME.match(argv[0]) or not argv[1].isdigit() or not 1 <= int(argv[1]) <= 1_000_000:
        print(__doc__)
        return 2
    name, number = argv[0], int(argv[1])
    try:
        now = json.loads(MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        now = None
    if isinstance(now, dict) and isinstance(now.get("number"), int):
        if number < now["number"]:
            print(f"Not written: this tree is already build {now['number']} ({now.get('name')}). The number only goes up.")
            return 1
        if number == now["number"] and name != now.get("name"):
            print(f"Not written: build {number} is already called {now.get('name')}. Give a new number for a new name.")
            return 1
    top = sorted(set(git("ls-tree", "--name-only", "HEAD").splitlines()) | {MARKER.name})
    data = {"name": name, "number": number, "top": top}
    MARKER.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    files = tree_list()
    print(f"Wrote {MARKER}: {name}, build {number}; and {write_list(name, files)} ({len(files)} files). Commit both: "
          f"git add BUILD.json {LISTS}/{name}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
