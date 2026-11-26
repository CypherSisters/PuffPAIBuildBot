r"""Knowledge packs (D188): a subject's worth of library material as ONE package she can add, save and share.

A pack is a folder with a ``puffpai.json`` of kind ``knowledge``. It carries its material two ways, both allowed in one
pack:

- ``files``: files inside the pack folder (``.txt``, ``.md``, ``.markdown``, ``.rst``, ``.csv``, ``.tsv``, ``.json``,
  ``.pdf``), each listed with ``path``, ``title``, ``license`` and ``credit`` (and the ``url`` it first came from, if any);
- ``sources``: files to download once, at install: ``url`` (https only), ``sha256``, ``size_mb``, ``license``,
  ``title`` and ``credit``.

A pack runs nothing. The schema refuses a pack with ``run``, ``health``, ``abilities``, ``ui``, keys, hosts or any other
block (its ``needs`` may only name packages), and :func:`plan` refuses a folder holding anything its manifest does not
list (only ``README``, ``LICENSE`` and its icon besides), a listed file that is a program (``MZ``, ``ELF``, Mach-O,
``#!``, a zip) and a ``.zim`` source. Nothing in a pack is ever run.

Adding one is the Package Manager's normal path and its ONE Yes card. The card's words are the Core's
(:func:`card_line`): how many items, the total size, each host that will be contacted, and the licenses. The card's
``install_hosts`` are exactly the hosts of its ``sources``, so her Yes grants them on the Bridge for this pack's subject
(``pkg:<id>``) in the install phase only, and the Bridge closes them when the install ends (``Bridge.end_install``).
They are never added to ``policy.KNOWLEDGE_HOSTS`` and reach nothing for any other subject.

After her Yes, :func:`fill` downloads each source through the Core's own sender (``Ports.http_send``: https only, the
Bridge decides, no redirect is ever followed), only from a host on her card, each checked against its size cap and
sha256 (a mismatch drops that item and says so). Every item's text then takes the same path as fetched knowledge:
Drawbridge's text rules (``Ports.screen_knowledge``: hostile text is not kept, a line aimed at an AI is hidden), then
``fetched.save`` into the library folder ``kn-pack-<id>`` (the Core's record says it is public text, so the Library
indexes it whole as reference text), so ``search_knowledge`` returns it only as a quoted search hit in a tool result.
The Registry row's description is the Core's own words, never the pack's, since the installed list reaches the brain.

Removing the pack removes that folder and its index rows (:func:`remove`, through ``books.remove``).

:func:`save` writes a library folder of FETCHED public material as a pack in ``<bot folder>\packs\<id>``: only files
whose bytes are exactly what the Core's fetch wrote (``fetched.written_by_fetch``). Her linked folders, her documents,
her uploads, her vault, a ``.zim`` she dropped in, and any file she changed or put there by hand never go in one.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .manifest import core_data_folder

KIND = "knowledge"
#: The library folder a pack's material lands in: ``kn-pack-<id>`` (``fetched.PACKAGE`` form, at most 40 characters).
PREFIX = "kn-pack-"
#: What a pack's ``files`` may be: text the Library reads, and PDF (its text is read, never the file opened).
SUFFIXES = (".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".pdf")
#: Files a pack folder may hold besides the ones it lists (its icon too).
EXTRAS = frozenset({"puffpai.json", ".buildbot/puffpai.json", "readme.md", "readme.txt", "license", "license.md",
                    "license.txt"})
MAX_ITEMS = 300
FILE_MAX = 20_000_000                  # one file inside a pack
FILES_MAX = 100_000_000                # every file inside a pack
SOURCE_MAX = 50_000_000                # one download
SOURCES_MAX = 200_000_000              # every download of one pack
#: A source's size cap is its ``size_mb`` rounded up, plus this (so 0.1 MB rounding never drops a good file).
SLACK = 100_000
TIMEOUT_S = 240.0
#: The first bytes of a program, a script or an archive: a pack never carries one.
_PROGRAM = (b"MZ", b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xce",
            b"\xfe\xed\xfa\xcf", b"#!", b"PK\x03\x04", b"\x00asm")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
CONSENT = "It adds public reading material to your library. It runs nothing and adds no tools."
NOT_FETCHED = ("Only a library of public material your bot fetched can be saved as a pack. Your own folders, your "
               "documents and your vault never go in one.")
OWN_ZIM = "That library is a .zim file you added yourself, so it is not saved as a pack. Share the .zim file itself."
NOTHING_PUBLIC = "Nothing in that library is public material exactly as your bot fetched it, so no pack was written."
NOT_THERE = "That library is not there any more."


class PackError(ValueError):
    """A pack that can't be added, filled, removed or saved. ``problems`` holds plain sentences."""

    def __init__(self, problems: list[str] | str) -> None:
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__(" ".join(self.problems))


def library_id(pack_id: str) -> str:
    """The library folder of pack *pack_id*: ``kn-pack-<id>``, shortened with a hash when the id is long."""
    tail = pack_id if len(pack_id) <= 32 else pack_id[:27].rstrip("-") + "-" + hashlib.sha256(
        pack_id.encode("utf-8")).hexdigest()[:4]
    return PREFIX + tail


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _size(n: int) -> str:
    from ..zone1.fetched import size_said
    return f"{max(1, round(n / 1000))} KB" if n < 1_000_000 else size_said(n)


def _cap(size_mb: Any) -> int:
    return int(math.ceil(float(size_mb) * 1_000_000)) + SLACK


def screen(text: str) -> tuple[str | None, str]:
    """Outside text through Drawbridge's text rules, exactly as fetched knowledge is (``Ports.screen_knowledge``)."""
    from ..zone3.toolsmith_host.ports import Ports
    try:
        return Ports(".").screen_knowledge(text)
    except Exception:  # noqa: BLE001 - no screen, or one that breaks: nothing is kept (fail closed)
        return None, "Drawbridge's text check is not here"


def _words_problem(where: str, value: Any) -> str:
    """Why a manifest string can't be used (it reaches her screen and the library), or ""."""
    from ..zone3 import text_rules
    text = str(value or "")
    if text_rules.has_hidden(text) or text_rules.instruction_shaped(text) or text_rules.readme_block(text):
        return f"Its {where} reads like orders to an AI, so it was not added."
    return ""


def _program(raw: bytes) -> bool:
    return raw.lstrip(b"\xef\xbb\xbf").startswith(_PROGRAM)


def _decoded(raw: bytes) -> str | None:
    """Plain text, or None (not UTF-8, or a NUL in it)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return None if "\x00" in text else text


def _pdf_words(path: Path) -> tuple[str, str]:
    """``(text, why not)`` of a PDF: its own words (the downloads' own reader), never the file opened in a viewer."""
    from ..zone3.toolsmith_host import knowledge_downloads as downloads
    try:
        return downloads.pdf_text(path), ""
    except downloads.DownloadFailed as exc:
        return "", str(exc)


def _strings(data: dict) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for i, f in enumerate(data.get("files") or []):
        out += [(f"files[{i}].{k}", f.get(k)) for k in ("title", "license", "credit", "url") if f.get(k)]
    for i, s in enumerate(data.get("sources") or []):
        out += [(f"sources[{i}].{k}", s.get(k)) for k in ("title", "license", "credit") if s.get(k)]
    return out


def _source_problem(i: int, s: dict) -> tuple[str, str]:
    """``(host, problem)`` of one source: https on port 443, a plain public name, never a ``.zim``."""
    from ..zone3 import hosts
    from ..zone3.policy import check_hosts
    url = str(s.get("url") or "")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return "", f"sources[{i}]: {url[:80]!r} is not a web address."
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or not host:
        return host, f"sources[{i}]: only https addresses can be downloaded, not {url[:80]!r}."
    if parts.username or parts.password or port not in (None, 443):
        return host, f"sources[{i}]: the address must be a plain https address with no name, password or port."
    if hosts.is_ip_literal(host) or hosts.is_local_name(host) or check_hosts([host]):
        return host, f"sources[{i}]: {host} is not a plain internet name, so it can't be downloaded from."
    if parts.path.lower().endswith(".zim"):
        return host, (f"sources[{i}]: a .zim library can't come in a pack yet. Put the .zim file in your books folder "
                      "and your bot learns it by itself.")
    if not _SHA.match(str(s.get("sha256") or "")):
        return host, f"sources[{i}]: sha256 must be the file's 64-character fingerprint, in lower case."
    try:
        cap = _cap(s.get("size_mb"))
    except (TypeError, ValueError):
        cap = 0
    if not 0 < float(s.get("size_mb") or 0) or cap > SOURCE_MAX + SLACK:
        return host, f"sources[{i}]: each download must be over 0 and at most {SOURCE_MAX // 1_000_000} MB (size_mb)."
    return host, ""


def _folder_problems(root: Path, data: dict) -> list[str]:
    """Anything in the folder its manifest does not list, and any link: a pack holds only what it says."""
    from .fsutil import is_link
    listed = {str(f.get("path") or "").replace("\\", "/").lower() for f in data.get("files") or []}
    allowed = listed | EXTRAS | ({str(data["icon"]).replace("\\", "/").lower()} if data.get("icon") else set())
    extra: list[str] = []
    links: list[str] = []
    for here, dirs, names in os.walk(root):
        rel_dir = Path(here).relative_to(root).as_posix()
        for d in list(dirs):
            if is_link(Path(here) / d):
                links.append((f"{rel_dir}/{d}" if rel_dir != "." else d))
                dirs.remove(d)
        for name in names:
            rel = f"{rel_dir}/{name}" if rel_dir != "." else name
            if is_link(Path(here) / name):
                links.append(rel)
            elif rel.lower() not in allowed:
                extra.append(rel)
    out = []
    if links:
        out.append(f"Its folder has a link to somewhere else ({', '.join(links[:3])}), so it was not added.")
    if extra:
        out.append(f"Its folder has {_join(extra[:3])}{' and more' if len(extra) > 3 else ''}, which its puffpai.json does "
                   "not list. A knowledge pack holds only the files it lists: no programs, nothing that runs.")
    return out


def _inside(root: Path, rel: str) -> Path | None:
    """The listed file, only while it stays in the pack folder: the schema's own rule again (no drive, no leading slash,
    no ``..``), the resolved path under the folder, and no link or junction on the way. None else. Checked here, where
    the file is opened, whatever checked the manifest before (defense in depth)."""
    from .fsutil import is_link
    parts = rel.replace("\\", "/").split("/")
    if not rel or "\x00" in rel or re.match(r"[A-Za-z]:", rel) or rel[0] in "\\/" or ".." in parts:
        return None
    step = root
    for part in (p for p in parts if p not in ("", ".")):
        step = step / part
        try:
            os.lstat(step)
        except OSError:
            break                                   # not there: the read below says so plainly
        if is_link(step):
            return None
    path = root / rel
    try:
        if not path.resolve().is_relative_to(root.resolve()):
            return None
    except (OSError, ValueError):
        return None
    return path


def plan(folder: Path | str, data: dict) -> dict:
    """What pack *data* in *folder* would add, or :class:`PackError` with every plain reason it can't be added.

    ``{name, files: [{path, title, license, credit, url, text}], sources: [{url, host, sha256, cap, title, license,
    credit}], hosts, licenses, bytes, left_out: [line], hidden}``. Each file's text is already screened."""
    root = Path(folder)
    if data.get("kind") != KIND:
        raise PackError("It is not a knowledge pack.")
    problems: list[str] = []
    if core_data_folder(data.get("id")):          # the one list (manifest.CORE_DATA_FOLDERS), for every kind
        problems.append(f"The id {data['id']!r} is the name of one of your bot's own folders. Pick another id.")
    files, sources = list(data.get("files") or []), list(data.get("sources") or [])
    if not files and not sources:
        problems.append("A knowledge pack lists files inside it, sources to download, or both.")
    if len(files) + len(sources) > MAX_ITEMS:
        problems.append(f"A knowledge pack holds at most {MAX_ITEMS} items.")
    problems += [p for p in (_words_problem(where, v) for where, v in _strings(data)) if p]
    problems += _folder_problems(root, data)
    out_sources, hosts_seen, total_dl = [], [], 0
    for i, s in enumerate(sources):
        host, problem = _source_problem(i, s)
        if problem:
            problems.append(problem)
            continue
        cap = _cap(s["size_mb"])
        total_dl += cap - SLACK
        out_sources.append({"url": s["url"], "host": host, "sha256": s["sha256"], "cap": cap,
                            "title": s["title"], "license": s["license"], "credit": s["credit"]})
        if host not in hosts_seen:
            hosts_seen.append(host)
    if total_dl > SOURCES_MAX:
        problems.append(f"Its downloads add up to more than {SOURCES_MAX // 1_000_000} MB.")
    out_files, left_out, hidden, total_files = [], [], 0, 0
    for i, f in enumerate(files):
        rel = str(f.get("path") or "")
        path = _inside(root, rel)
        if path is None:
            problems.append(f"files[{i}]: {rel!r} is not inside the pack's folder, so it was not read.")
            continue
        suffix = path.suffix.lower()
        if suffix not in SUFFIXES:
            problems.append(f"files[{i}]: {rel!r} is not a kind a pack carries ({', '.join(SUFFIXES)}).")
            continue
        try:
            size = path.stat().st_size
            if not path.is_file() or size > FILE_MAX:
                problems.append(f"files[{i}]: {rel!r} is not a file of at most {FILE_MAX // 1_000_000} MB.")
                continue
            raw = path.read_bytes()
        except OSError:
            problems.append(f"files[{i}]: {rel!r} could not be read.")
            continue
        total_files += size
        if _program(raw):
            problems.append(f"files[{i}]: {rel!r} is a program or an archive, and a pack never carries one.")
            continue
        if suffix == ".pdf":
            if not raw.startswith(b"%PDF-"):
                problems.append(f"files[{i}]: {rel!r} is not the PDF its name says.")
                continue
            text, why = _pdf_words(path)
        else:
            got = _decoded(raw)
            text, why = (got, "") if got is not None else ("", "it is not plain text")
        if why or not text.strip():
            left_out.append(f"{f['title']} is left out: {why or 'it has no text'}.")
            continue
        kept, why = screen(text)
        if kept is None:
            left_out.append(f"{f['title']} is left out: {why}.")
            continue
        from ..zone3.text_rules import HIDDEN_LINE
        hidden += kept.count(HIDDEN_LINE)
        out_files.append({"path": rel, "title": f["title"], "license": f["license"], "credit": f["credit"],
                          "url": str(f.get("url") or ""), "text": kept})
    if total_files > FILES_MAX:
        problems.append(f"Its files add up to more than {FILES_MAX // 1_000_000} MB.")
    if problems:
        raise PackError(problems)
    if not out_files and not out_sources:
        raise PackError(["Nothing in it can be used."] + left_out)
    licenses = list(dict.fromkeys(str(x["license"]).strip() for x in out_files + out_sources))
    return {"name": str(data.get("name") or ""), "files": out_files, "sources": out_sources, "hosts": hosts_seen,
            "licenses": licenses, "bytes": sum(len(x["text"].encode("utf-8")) for x in out_files) + total_dl,
            "left_out": left_out, "hidden": hidden}


# -- the Yes card -------------------------------------------------------------------------------------------------
def card_line(p: dict) -> str:
    """What the card says, in the Core's words: items, size, hosts, licenses."""
    n = len(p["files"]) + len(p["sources"])
    parts = []
    if p["files"]:
        parts.append(f"{_plural(len(p['files']), 'item', 'items')} inside this pack")
    if p["sources"]:
        parts.append(f"{_plural(len(p['sources']), 'item', 'items')} downloaded once from {_join(p['hosts'])}")
    line = f"Adds {_plural(n, 'item', 'items')} to your library ({_size(p['bytes'])}): {_join(parts)}."
    if p["sources"]:
        line += (" Each download is checked against its size and its fingerprint (sha256); one that does not match is "
                 "left out. It goes only to the places named here, only while it is added.")
    else:
        line += " Nothing is downloaded."
    line += f" Licenses: {_join(p['licenses'])}."
    if p["left_out"]:
        line += " " + " ".join(p["left_out"])
    if p["hidden"]:
        line += (f" {_plural(p['hidden'], 'line', 'lines')} of its text read like orders to an AI, so "
                 f"{'they are' if p['hidden'] != 1 else 'it is'} left out.")
    return line + " It runs nothing and adds no tools. Remove it to remove all of it."


def card(card: dict, folder: Path, data: dict, state: Path | str) -> None:
    """Fill a pack's Yes card (the Core's words), or :class:`PackError`. Its ``install_hosts`` are exactly the
    hosts of its sources: what her Yes grants on the Bridge, for this pack, while it installs."""
    p = plan(folder, data)
    lib = library_id(str(data["id"]))
    owner = _owner_of(_store(state, lib))
    if owner not in (None, str(data["id"])):
        raise PackError(f"A library folder named {lib} is already there and is not this pack's.")
    card["title"] = f"Add the knowledge pack {data['name']}?"
    card["consent"] = card_line(p)
    card["install_hosts"] = list(p["hosts"])
    card["pack"] = {"items": len(p["files"]) + len(p["sources"]), "files": len(p["files"]),
                    "downloads": len(p["sources"]), "bytes": p["bytes"], "hosts": list(p["hosts"]),
                    "licenses": list(p["licenses"]), "left_out": list(p["left_out"])}


def description(n: int) -> str:
    """The Registry row's description (it reaches the brain in the installed list): the Core's words only."""
    return f"A knowledge pack: {_plural(n, 'item', 'items')} in your library. search_knowledge finds them."


# -- after her Yes: the material into the library ---------------------------------------------------------------
def _store(state: Path | str, lib: str) -> Path:
    from ..zone1 import fetched
    return fetched.root(state) / lib


def _owner_of(folder: Path | None) -> str | None:
    """The pack id a library folder says it holds, "" for a folder that is not a pack's, None when there is none."""
    if folder is None or not folder.exists():
        return None
    try:
        got = json.loads((folder / "puffpai.json").read_text(encoding="utf-8")).get("pack")
    except (OSError, ValueError, AttributeError):
        return ""
    return got if isinstance(got, str) else ""


def _write_folder_manifest(folder: Path, lib: str, pack_id: str, name: str, kept: list[dict], said: list[str]) -> None:
    """The library folder's own record (never indexed, ``fetched.is_meta``): which pack, and each download kept."""
    rec = {"schema": 1, "id": lib, "kind": KIND, "name": name[:80], "pack": pack_id,
           "sources": [{k: s[k] for k in ("url", "sha256", "size_mb", "license", "title", "credit", "item")}
                       for s in kept], "said": said[:40]}
    tmp = folder / ".puffpai.json.tmp"
    tmp.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / "puffpai.json")


def _index(state: Path, path: Path) -> None:
    from ..zone1.folders import SCAN_LOCK, Library, index_soon
    if SCAN_LOCK.acquire(timeout=5):
        try:
            Library(None, state).scan_file(path)
        except Exception:  # noqa: BLE001 - kept; the next search's scan indexes it
            pass
        finally:
            SCAN_LOCK.release()
    else:                                              # D227: a pass is running: one more after it reads this file
        index_soon(state)


def _keep(state: Path, lib: str, n: int, pack_name: str, item: dict, text: str) -> tuple[Path | None, str]:
    """One item's text through Drawbridge's text rules, then into the library as fetched public text. ``(path, why)``."""
    from ..zone1 import fetched
    from ..zone3.toolsmith_host.knowledge_downloads import TEXT_MAX
    url = str(item.get("url") or "")
    head = (f"{item['title']}\n\nFrom the knowledge pack {pack_name}" + (f", {url}" if url else "")
            + f". {item['credit']} License: {item['license']}.\n\n")
    kept, why = screen(head + text[:TEXT_MAX])
    if kept is None:
        return None, why
    name = f"{fetched.slug(item['title'])[:80]}-{n}"
    meta = {"url": url, "license": item["license"], "credit": item["credit"], "source": lib, "title": item["title"],
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    path = fetched.save(state, lib, name, kept, meta)
    _index(state, path)
    return path, ""


def _download(send: Callable[..., Any] | None, pack_id: str, s: dict, allowed: set[str]) -> tuple[bytes | None, str]:
    """One source's bytes through the Core's own sender, or ``(None, why)``. Only an https address on a host her card
    named; never more than its size cap; exactly its sha256."""
    from ..zone3.toolsmith.errors import Refused
    from ..zone3.toolsmith_host.ports import Redirected
    host, problem = _source_problem(0, {**s, "size_mb": (s["cap"] - SLACK) / 1_000_000})
    if problem:
        return None, "its address is not one a pack may use"
    if host not in allowed:
        return None, f"{host} is not on the card you said Yes to, so nothing was sent"
    if send is None:
        return None, "BuildBot's sender is not here, so nothing was downloaded"
    try:
        status, _headers, body = send("GET", s["url"], subject=f"pkg:{pack_id}", headers={"Accept": "*/*"},
                                      max_bytes=s["cap"] + 1, timeout=TIMEOUT_S, phase="install")
    except Redirected:
        return None, f"{host} answered with a redirect to somewhere else, so nothing more was sent"
    except Refused as exc:
        return None, " ".join(str(exc).split()).rstrip(".")
    except OSError:
        return None, f"{host} could not be reached"
    except Exception as exc:  # noqa: BLE001 - one download's problem ends that download only
        return None, f"the download stopped with an error ({type(exc).__name__})"
    body = bytes(body or b"")
    if int(status or 0) != 200:
        return None, f"{host} answered {status}"
    if len(body) > s["cap"]:
        return None, "it is bigger than the pack says, so it was not kept"
    if hashlib.sha256(body).hexdigest() != s["sha256"]:
        return None, "it did not match its fingerprint (sha256), so it was not kept"
    return body, ""


def _text_of_download(folder: Path, body: bytes, n: int) -> tuple[str, str]:
    if body.startswith(b"%PDF-"):
        tmp = folder / f".download-{n}.pdf.part"
        try:
            tmp.write_bytes(body)
            return _pdf_words(tmp)
        finally:
            tmp.unlink(missing_ok=True)
    if _program(body):
        return "", "it is a program or an archive, and a pack never keeps one"
    text = _decoded(body)
    return (text, "") if text is not None else ("", "it is not text BuildBot can read")


def fill(state: Path | str, pack_id: str, folder: Path | str, data: dict, allowed_hosts: list[str],
         send: Callable[..., Any] | None) -> dict:
    """After her Yes: the pack's material into its own library folder. ``{library, kept, said}``.

    *allowed_hosts* are the hosts on the card she said Yes to; *send* is the Core's own sender (``Ports.http_send``).
    An item that can't be kept is dropped and said; :class:`PackError` (or ``fetched.StoreAway``) only when nothing can
    be written at all. An update's old material goes first."""
    from ..zone1 import fetched
    state = Path(state)
    p = plan(folder, data)
    lib = library_id(pack_id)
    have = _owner_of(_store(state, lib))
    if have not in (None, pack_id):
        raise PackError(f"A library folder named {lib} is already there and is not this pack's.")
    if have == pack_id:
        _clear(state, lib)
    target = fetched.package_folder(state, lib)       # the drive she chose, its room, never through a link
    _write_folder_manifest(target, lib, pack_id, p["name"], [], [])
    said: list[str] = list(p["left_out"])
    kept_sources: list[dict] = []
    n = 0
    for item in p["files"]:
        n += 1
        path, why = _keep(state, lib, n, p["name"], item, item["text"])
        if path is None:
            said.append(f"{item['title']} is left out: {why}.")
    allowed = {h.lower() for h in allowed_hosts}
    for s in p["sources"]:
        n += 1
        body, why = _download(send, pack_id, s, allowed)
        if body is None:
            said.append(f"{s['title']} was not downloaded: {why}.")
            continue
        text, why = _text_of_download(target, body, n)
        if why or not text.strip():
            said.append(f"{s['title']} is left out: {why or 'it has no text'}.")
            continue
        item = {"title": s["title"], "license": s["license"], "credit": s["credit"], "url": s["url"]}
        path, why = _keep(state, lib, n, p["name"], item, text)
        if path is None:
            said.append(f"{s['title']} is left out: {why}.")
            continue
        kept_sources.append({"url": s["url"], "sha256": s["sha256"], "size_mb": round(len(body) / 1_000_000, 3),
                             "license": s["license"], "title": s["title"], "credit": s["credit"], "item": path.stem})
    _write_folder_manifest(target, lib, pack_id, p["name"], kept_sources, said)
    kept = sum(1 for x in target.glob("*.txt"))
    return {"library": lib, "kept": kept, "said": said}


def _clear(state: Path, lib: str) -> None:
    from ..zone1 import books
    try:
        books.remove(state, lib)
    except books.BookRefused as exc:
        if str(exc) != books.GONE:
            raise PackError(str(exc)) from None


def remove(state: Path | str, pack_id: str) -> None:
    """Its library folder and its index rows go (``books.remove``). A folder that is not this pack's is never touched."""
    lib = library_id(pack_id)
    if _owner_of(_store(state, lib)) == pack_id:
        _clear(Path(state), lib)


def said_of(state: Path | str, lib: str) -> dict:
    """``{pack, said}`` of a library folder, for the Library page (``pack`` is None when it is not a pack's)."""
    folder = _store(state, lib)
    owner = _owner_of(folder)
    if not owner:
        return {"pack": None, "said": []}
    try:
        got = json.loads((folder / "puffpai.json").read_text(encoding="utf-8")).get("said")
    except (OSError, ValueError, AttributeError):
        got = []
    return {"pack": owner, "said": [str(x)[:300] for x in got if isinstance(x, str)][:10] if isinstance(got, list) else []}


def mark(state: Path | str, registry: Any, libraries: list[dict]) -> list[dict]:
    """Each library row with ``pack`` (the installed pack it came from, else None), its ``said`` lines, and ``can_save``
    (public material her bot fetched, so "Save as a pack" may be offered)."""
    from ..zone1 import fetched
    out = []
    for row in libraries:
        got = said_of(state, str(row.get("source") or ""))
        pack = got["pack"] if got["pack"] and registry is not None and (registry.get(got["pack"]) or {}).get("kind") == KIND \
            else None
        out.append({**row, "pack": pack, "said": got["said"] if pack else [],
                    "can_save": not str(row.get("source") or "").startswith(fetched.OWN)})
    return out


# -- save as a pack -----------------------------------------------------------------------------------------------
def packs_dir(state: Path | str) -> Path:
    return Path(state) / "packs"


def savable(source: Any) -> str:
    """Why library *source* can't be saved as a pack ("" when it may): only one of the Core's fetched folders by its
    own name, never a path, never a ``.zim`` she dropped in."""
    from ..zone1 import fetched
    if not isinstance(source, str) or not fetched.known(source):
        return NOT_FETCHED
    if source.startswith(fetched.OWN):
        return OWN_ZIM
    return ""


def _meta_items(folder: Path) -> dict:
    from ..zone1 import fetched
    try:
        got = json.loads((folder / fetched.META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = got.get("items") if isinstance(got, dict) else None
    return items if isinstance(items, dict) else {}


def _downloads_of(folder: Path) -> dict[str, dict]:
    """The re-downloadable sources a library folder's own record names, by address: https, a sha256, a size, no .zim."""
    try:
        got = json.loads((folder / "puffpai.json").read_text(encoding="utf-8")).get("sources")
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    for s in got if isinstance(got, list) else []:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "")
        try:
            size = float(s.get("size_mb") or 0)
        except (TypeError, ValueError):
            size = 0
        if _SHA.match(str(s.get("sha256") or "")) and size > 0 and not _source_problem(0, {**s, "size_mb": size})[1]:
            out[url] = {"url": url, "sha256": s["sha256"], "size_mb": size}
    return out


def _clean(value: Any, fallback: str, limit: int = 200) -> str:
    text = " ".join(str(value or "").split())[:limit]
    return text if text and not _words_problem("text", text) else fallback


def _free_id(state: Path, base: str) -> str:
    from ..zone1 import fetched
    base = fetched.slug(base)[:30].strip("-")
    if not base or not base[0].isalpha():
        base = ("pack-" + base).strip("-")[:30]
    for n in range(1, 1000):
        pid = base if n == 1 else f"{base}-{n}"
        if _ID.match(pid) and not core_data_folder(pid) and not (packs_dir(state) / pid).exists():
            return pid
    raise PackError("There are too many packs with that name. Remove one from your packs folder first.")


def save(state: Path | str, source: Any, *, include_files: bool = False, name: Any = None) -> dict:
    """Library folder *source* (fetched public material only) as a pack folder in ``<bot folder>\\packs\\<id>``.
    ``{id, name, folder, files, sources, left_out}``, or :class:`PackError` with the plain sentence."""
    from ..zone1 import fetched
    from ..zone1.knowledge_folder import is_link
    from . import manifest as manifest_mod
    state = Path(state)
    why = savable(source)
    if why:
        raise PackError(why)
    folder = fetched.root(state) / source
    if is_link(fetched.root(state)) or is_link(folder) or not folder.is_dir():
        raise PackError(NOT_THERE)
    title = _clean(name, "") or _clean(_folder_name(folder), "") or source
    downloads = {} if include_files else _downloads_of(folder)
    files: list[tuple[str, str, dict]] = []            # (name, text, entry)
    sources: list[dict] = []
    left_out = 0
    for item, row in sorted(_meta_items(folder).items()):
        path = folder / f"{item}.txt"
        if not isinstance(row, dict) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", str(item)):
            continue
        try:
            raw = path.read_bytes() if path.is_file() and not is_link(path) else None
        except OSError:
            raw = None
        if raw is None or not fetched.written_by_fetch(state, path, raw):
            left_out += 1                               # changed or put there by hand: hers, never in a pack
            continue
        url = str(row.get("url") or "")
        entry = {"title": _clean(row.get("title"), item), "license": _clean(row.get("license"), "See its source", 80),
                 "credit": _clean(row.get("credit"), f"From {title}.", 300)}
        got = downloads.get(url)
        if got is not None:
            if not any(s["url"] == url for s in sources):
                sources.append({"url": url, "sha256": got["sha256"], "size_mb": got["size_mb"], **entry})
            continue
        if url.startswith("https://") and len(url) < 500 and url.isascii():
            entry["url"] = url
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            left_out += 1
            continue
        files.append((item, text, {"path": f"files/{item}.txt", **entry}))
    if not files and not sources:
        raise PackError(NOTHING_PUBLIC)
    pid = _free_id(state, title)
    out = packs_dir(state) / pid
    out.mkdir(parents=True)
    try:
        (out / "files").mkdir()
        for item, text, _entry in files:
            (out / "files" / f"{item}.txt").write_text(text, encoding="utf-8")
        licenses = list(dict.fromkeys(e["license"] for e in [f[2] for f in files] + sources))
        manifest = {"schema": "puffpai-package/1", "id": pid, "kind": KIND, "name": title[:80], "version": "1.0.0",
                    "description": f"{title[:80]}: {_plural(len(files) + len(sources), 'item', 'items')} of public "
                                   "reading material, saved from a PuffPAI library.",
                    "author": "you", "license": licenses[0] if len(licenses) == 1 else "Mixed: see each item",
                    "consent": CONSENT}
        if files:
            manifest["files"] = [f[2] for f in files]
        if sources:
            manifest["sources"] = sources
        (out / "puffpai.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        problems = manifest_mod.validate(manifest)
        if problems:
            raise PackError(problems)
        plan(out, manifest)                              # a saved pack adds on any bot: checked the same way now
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return {"id": pid, "name": manifest["name"], "folder": str(out), "files": len(files), "sources": len(sources),
            "left_out": left_out}


def _folder_name(folder: Path) -> str:
    try:
        got = json.loads((folder / "puffpai.json").read_text(encoding="utf-8")).get("name")
    except (OSError, ValueError, AttributeError):
        got = None
    return str(got or "")


__all__ = ["CONSENT", "KIND", "NOTHING_PUBLIC", "NOT_FETCHED", "OWN_ZIM", "PREFIX", "PackError", "card", "card_line",
           "description", "fill", "library_id", "mark", "packs_dir", "plan", "remove", "said_of", "save", "savable",
           "screen"]
