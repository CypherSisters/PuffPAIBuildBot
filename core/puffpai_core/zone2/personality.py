r"""A personality (D178): who the bot is, as one plain folder the owner can save, share, add and switch to.

A personality changes only how the bot talks and looks: its name, how it talks, how it says hello, its character
text, what it calls the owner, its look and its avatar. It runs nothing and can never add a tool, a key, a host or
a setting. The folder is a package of ``kind: personality``: a ``puffpai.json`` (no run, health, abilities or ui; the
schema refuses them) and a ``PERSONALITY.md``::

    ---
    name: Beacon
    tone: calm, clear and brief
    greeting: Beacon here. What do you need?
    look: look-slate            (optional: the id of a look)
    avatar: avatar-pebble       (optional: the id of an avatar)
    call_me: Captain            (optional: what it calls the owner)
    ---
    The character, in plain prose (at most 4,000 characters).

Its text comes from outside, so it is screened with Drawbridge's text rules every time it is read (:func:`screen`):
a line that reads like orders to an AI is left out, clearly hostile text refuses it, and what is left must pass the
same screen as the owner's own words (``persona.flag``). The character text goes into the SAME slot as her own words
(``persona.json`` ``text``, the role slot in ``persona.system_text``), so the final rules still come after it and win.

Where they are: one she added is a Registry row (``packages\<id>``, added through the Package Manager with its Yes
card); one the Core saved for her (the one in use before a switch, or "Save this as a personality") is a plain folder
in ``personalities\<id>`` in the bot's own folder. Before any switch, the one in use is saved first when it is not
already one of hers, so nothing is ever lost (:func:`apply`). ``settings\personality.json`` keeps which one is in use and
the sha256 of each added one's ``PERSONALITY.md`` at her Yes; words changed after that Yes are not used.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import jsonfile
from . import persona

FILE = "PERSONALITY.md"
FIELDS = ("name", "tone", "greeting", "call_me", "look", "avatar")
MAX_TEXT = persona.MAX_CHARS
CALL_ME_CHARS = 40
ID = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
KIND = "personality"
CONSENT = ("It runs nothing and adds no tools. It only changes how your bot talks and looks: its name, how it talks, "
           "how it says hello, its character, its look and its avatar.")
CHANGED = "Its words changed after you said Yes to it, so it was not used. Add it again."


class PersonalityError(ValueError):
    def __init__(self, problems: list[str] | str) -> None:
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__(" ".join(self.problems))


def saved_dir(state: Path | str) -> Path:
    return Path(state) / "personalities"


def _settings(state: Path | str) -> Path:
    return Path(state) / "settings" / "personality.json"


def _record(state: Path | str) -> dict:
    got = jsonfile.read(_settings(state), {})
    return got if isinstance(got, dict) else {}


def _write_record(state: Path | str, rec: dict) -> None:
    jsonfile.write(_settings(state), rec)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


# -- reading one ---------------------------------------------------------------------------------------
def parse(raw: str) -> tuple[dict, str, list[str]]:
    """``(front, body, problems)`` of a PERSONALITY.md: the part between the two ``---`` lines, then the rest."""
    lines = raw.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, "", [f"{FILE} starts with a part between two --- lines, with its name, how it talks and how it says hello."]
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, "", [f"{FILE}'s first part has no closing --- line."]
    front: dict = {}
    problems: list[str] = []
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or key not in FIELDS:
            problems.append(f"{FILE}'s first part may have only {', '.join(FIELDS)}, not {key[:30]!r}.")
            continue
        if key in front:
            problems.append(f"{FILE} says {key} twice.")
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        front[key] = value
    return front, "\n".join(lines[end + 1:]).strip(), problems


def screen(front: dict, body: str) -> dict:
    """The personality as it may be used, or :class:`PersonalityError` with every plain reason. ``hidden`` is how many
    lines of its text were left out because they read like orders to an AI."""
    from .. import bot
    from ..zone3 import text_rules
    problems: list[str] = []
    out: dict = {}
    try:
        out["name"] = bot.check_name(front.get("name", ""))
    except ValueError as exc:
        problems.append(f"Its name: {exc}")
    for key in ("tone", "greeting"):
        try:
            out[key] = persona.check_line(key, front.get(key, ""))
        except ValueError as exc:
            problems.append(str(exc))
    call_me = " ".join(str(front.get("call_me") or "").split())
    if call_me and (len(call_me) > CALL_ME_CHARS or text_rules.has_hidden(call_me) or persona.flag(call_me)):
        problems.append(f"What it calls you must be plain words, up to {CALL_ME_CHARS} characters.")
    out["call_me"] = call_me
    for key in ("look", "avatar"):
        value = str(front.get(key) or "").strip()
        if value and not ID.match(value):
            problems.append(f"Its {key} is the id of a {key} package, like {'look-slate' if key == 'look' else 'avatar-pebble'}.")
        out[key] = value
    problem = persona.control_problem(body) if body else ""
    if problem:
        problems.append(f"Its character text: {problem}")
    why = text_rules.readme_block(body)
    if why:
        problems.append(f"Its character text has words aimed at an AI ({why}), so it can't be used.")
    hidden_text, hidden = text_rules.hide_ai_lines(body)
    kept = "\n".join(x for x in str(hidden_text or "").split("\n") if x != text_rules.HIDDEN_LINE).strip()
    if len(kept) > MAX_TEXT:
        problems.append(f"Its character text is {len(kept)} characters. Keep it to {MAX_TEXT} or fewer.")
    flagged = persona.flag(kept) if kept and not problem else ""
    if flagged:
        problems.append(f"Its character text can't be used: {flagged}.")
    if problems:
        raise PersonalityError(problems)
    out["text"] = kept
    out["hidden"] = hidden
    return out


def read_folder(folder: Path | str) -> dict:
    """The screened personality in *folder* (its PERSONALITY.md), with ``sha`` (of the file's bytes)."""
    path = Path(folder) / FILE
    try:
        if not path.is_file() or path.stat().st_size > 64 * 1024:
            raise PersonalityError(f"There is no {FILE} of a sane size in it.")
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise PersonalityError(f"Its {FILE} could not be read as plain text.") from None
    front, body, problems = parse(text)
    if problems:
        raise PersonalityError(problems)
    return {**screen(front, body), "sha": _sha(raw)}


# -- the Yes card and her Yes (the Package Manager's normal path) -----------------------------------------------------
def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]


def card_line(p: dict) -> str:
    """What its Yes card says it changes, in plain words."""
    parts = [f"your bot's name to {p['name']}"]
    parts += [words for key, words in (("text", "its character"), ("tone", "how it talks"), ("greeting", "how it says hello"),
                                       ("call_me", "what it calls you"), ("look", "its look"), ("avatar", "its avatar"))
              if p.get(key)]
    line = f"Changes {_join(parts)}. Your current one is saved so you can switch back."
    if p.get("hidden"):
        line += (f" {p['hidden']} line{'s' if p['hidden'] != 1 else ''} of its text read like orders to an AI, so "
                 f"{'they are' if p['hidden'] != 1 else 'it is'} left out.")
    return line + " It runs nothing and adds no tools."


def approve(state: Path | str, id: str, folder: Path | str) -> dict:
    """After her Yes: the words she said Yes to are the ones kept for *id* (their sha256)."""
    p = read_folder(folder)
    rec = _record(state)
    rec.setdefault("approved", {})[id] = p["sha"]
    _write_record(state, rec)
    return p


def forget(state: Path | str, id: str) -> None:
    rec = _record(state)
    (rec.get("approved") or {}).pop(id, None)
    if rec.get("in_use") == id:
        rec["in_use"] = None
    _write_record(state, rec)


# -- what she has ----------------------------------------------------------------------------------------------------
def _installed_folder(state: Path | str, id: str) -> Path | None:
    from ..packages.installs import Installs
    return Installs(state).folder(id)


def _entries(state: Path | str, registry: Any) -> list[tuple[str, str, Path | None]]:
    """``(id, where, folder)``: the ones saved for her, then the ones she added."""
    out: list[tuple[str, str, Path | None]] = []
    root = saved_dir(state)
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        if folder.is_dir() and ID.match(folder.name) and (folder / FILE).is_file():
            out.append((folder.name, "saved", folder))
    for row in registry.list(kind=KIND) if registry is not None else []:
        if row.get("status") != "removed" and row["id"] not in {x[0] for x in out}:
            out.append((row["id"], "added", _installed_folder(state, row["id"])))
    return out


def load(state: Path | str, registry: Any, id: str) -> dict:
    """One of hers, screened, or :class:`PersonalityError`. One she added must still have the words of her Yes."""
    for pid, where, folder in _entries(state, registry):
        if pid != id:
            continue
        if folder is None:
            raise PersonalityError("Its files are not where they were added.")
        p = read_folder(folder)
        if where == "added" and (_record(state).get("approved") or {}).get(id) != p["sha"]:
            raise PersonalityError(CHANGED)
        return {**p, "id": id, "where": where, "folder": str(folder)}
    raise PersonalityError("There is no personality with that id here.")


def current(state: Path | str, registry: Any) -> dict:
    """Who the bot is now, in a personality's fields."""
    from .. import bot, desktop
    rec = persona.load(state)
    now = bot.read(state, registry)
    return {"name": now["name"], "tone": rec.get("tone") or "", "greeting": rec.get("greeting") or "",
            "text": rec.get("text") or "", "look": now["theme"],
            "avatar": desktop.choices(Path(state), registry).get("avatar") or ""}


def _same(text: str) -> str:
    return " ".join(str(text or "").split())


def _title(folder: Path | None, fallback: str) -> str:
    """Its own name in its puffpai.json (like "Juniper, before 2026-11-11"), else *fallback*."""
    try:
        name = json.loads((Path(folder) / "puffpai.json").read_text(encoding="utf-8")).get("name")
    except (OSError, ValueError, TypeError, AttributeError):
        return fallback
    return " ".join(name.split())[:80] if isinstance(name, str) and name.strip() and not persona.flag(name) else fallback


def _have(state: Path | str, registry: Any) -> set[str]:
    """The ids of the looks and avatars on this bot now."""
    from .. import bot, desktop
    return set(bot.theme_ids(state, registry)) | (set(desktop.avatar_ids(registry)) if registry is not None else set())


def wears(now: dict, p: dict, have: set[str] | frozenset = frozenset()) -> bool:
    """True when the bot is now exactly *p*. Its look and avatar count only when *p* names one that is on the bot
    (*have*): one that is not stays as it was when *p* was worn."""
    return (all(_same(now.get(k)) == _same(p.get(k)) for k in ("name", "tone", "greeting", "text"))
            and all(p.get(k) not in have or p.get(k) == now.get(k) for k in ("look", "avatar")))


def listing(state: Path | str, registry: Any) -> dict:
    """``GET /v1/personalities``: hers, which one is in use (only while the bot still is exactly that one)."""
    now, have = current(state, registry), _have(state, registry)
    want = _record(state).get("in_use")
    out = []
    for pid, where, folder in _entries(state, registry):
        item = {"id": pid, "where": where, "in_use": False}
        try:
            p = load(state, registry, pid)
            item.update(name=_title(folder, p["name"]), bot_name=p["name"], tone=p["tone"], greeting=p["greeting"],
                        look=p["look"], avatar=p["avatar"], in_use=pid == want and wears(now, p, have))
        except PersonalityError as exc:
            item.update(name=pid, problem=exc.problems[0])
        if where == "saved":
            item["folder"] = str(folder)
        out.append(item)
    return {"personalities": out, "in_use": next((x["id"] for x in out if x["in_use"]), None),
            "folder": str(saved_dir(state))}


# -- writing one -------------------------------------------------------------------------------------------------
def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = "my-" + slug
    return slug[:30].rstrip("-") or "my-personality"


def _free_id(state: Path | str, registry: Any, base: str) -> str:
    taken = {pid for pid, _w, _f in _entries(state, registry)}
    base = _slug(base)
    for n in range(1, 1000):
        pid = base if n == 1 else f"{base}-{n}"
        if len(pid) >= 2 and ID.match(pid) and pid not in taken and not (saved_dir(state) / pid).exists():
            return pid
    raise PersonalityError("There are too many personalities with that name. Remove one first.")


def _value(v: str) -> str:
    return f'"{v}"' if v[:1] in "\"'" else v


def text_of(p: dict) -> str:
    """A PERSONALITY.md for *p*."""
    front = ["---"] + [f"{k}: {_value(str(p[k]))}" for k in FIELDS if str(p.get(k) or "").strip()] + ["---", ""]
    return "\n".join(front) + (str(p.get("text") or "").strip() + "\n" if p.get("text") else "")


def write_folder(folder: Path, p: dict, id: str, title: str) -> Path:
    """A personality folder that the Package Manager can add on any bot: ``puffpai.json`` and ``PERSONALITY.md``."""
    folder.mkdir(parents=True, exist_ok=False)
    manifest ={"schema": "puffpai-package/1", "id": id, "kind": KIND, "name": title, "version": "1.0.0",
                "description": f"Who your bot is: {p['name']}, how it talks, how it says hello and its look.",
                "author": "you", "license": "MIT", "consent": CONSENT}
    (folder / "puffpai.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / FILE).write_text(text_of(p), encoding="utf-8")
    return folder


def save_current(state: Path | str, registry: Any, title: str | None = None) -> dict:
    """Who the bot is now, as a personality of hers (in ``personalities\\<id>``). ``{id, name, folder}``."""
    from .. import bot
    now = current(state, registry)
    title = " ".join(str(title or "").split()) or now["name"]
    title = bot.check_name(title)
    pid = _free_id(state, registry, title)
    folder = write_folder(saved_dir(state) / pid, now, pid, title)
    rec = _record(state)
    rec["in_use"] = pid
    _write_record(state, rec)
    return {"id": pid, "name": title, "folder": str(folder)}


def _keep_current(state: Path | str, registry: Any) -> str:
    """Before a switch: the one in use, saved as "<name>, before <date>" unless it is already one of hers. The
    line that says so, or ""."""
    now = current(state, registry)
    for pid, _where, _folder in _entries(state, registry):
        try:
            if wears(now, load(state, registry, pid), _have(state, registry)):
                return ""
        except PersonalityError:
            continue
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    got = save_current(state, registry, f"{now['name'][:24]}, before {day}")
    return f"Your current one is saved as {got['name']}."


def apply(state: Path | str, registry: Any, p: dict, id: str, bus: Any = None) -> list[str]:
    """Wear *p* (screened, from :func:`load` or :func:`approve`): the current one is kept first. Plain lines."""
    from .. import bot, desktop, you
    said = [x for x in [_keep_current(state, registry)] if x]
    bot.save(state, name=p["name"], by="personality", registry=registry)
    rec = persona.load(state)
    for key in ("text", "tone", "greeting"):
        if p.get(key):
            rec[key] = p[key]
        else:
            rec.pop(key, None)
    rec.update(source="personality", personality=id, written_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    persona.save(state, rec)
    if p.get("look"):
        if p["look"] in bot.theme_ids(state, registry):
            bot.save(state, theme=p["look"], by="personality", registry=registry)
        else:
            said.append(f"Its look {p['look']} is not on this bot yet, so the look stays as it is.")
    if p.get("avatar"):
        if p["avatar"] in desktop.avatar_ids(registry):
            desktop.set_avatar(Path(state), registry, p["avatar"])
        else:
            said.append(f"Its avatar {p['avatar']} is not on this bot yet, so the avatar stays as it is.")
    if p.get("call_me"):
        try:
            mine = you.load(state, bus=bus)
            you.save(state, {**mine, "call_me": p["call_me"]}, bus=bus)
        except Exception:  # noqa: BLE001 - locked, no vault or not set up: said, nothing else changes
            said.append("What it calls you did not change: open your vault and set it under You.")
    rec = _record(state)
    rec["in_use"] = id
    _write_record(state, rec)
    return said + [f"Your bot is {p['name']} now."]


def use(state: Path | str, registry: Any, id: str, bus: Any = None) -> list[str]:
    """Her own click (or her Yes in chat): switch to one of hers."""
    return apply(state, registry, load(state, registry, id), id, bus)


def find(state: Path | str, registry: Any, words: Any) -> str:
    """The id of hers that *words* name (its id or its name, any case), or :class:`PersonalityError`."""
    said = _same(words).lower().removesuffix(" personality").removeprefix("the ").strip()
    names = []
    for pid, _where, _folder in _entries(state, registry):
        try:
            name = load(state, registry, pid)["name"]
        except PersonalityError:
            name = pid
        title = _title(_folder, name)
        names.append(title)
        if said and said in (pid, name.lower(), title.lower()):
            return pid
    raise PersonalityError("There is no personality called that here. " + (
        f"You have: {', '.join(names)}." if names else "You have none yet."))


def remove(state: Path | str, registry: Any, id: str, packages: Any = None) -> dict:
    """Remove one that is not in use: a saved folder goes; one she added is removed by the Package Manager."""
    from ..packages import fsutil
    listed = {x["id"]: x for x in listing(state, registry)["personalities"]}
    item = listed.get(id)
    if item is None:
        raise PersonalityError("There is no personality with that id here.")
    if item["in_use"]:
        raise PersonalityError("That one is in use. Switch to another one first.")
    if item["where"] == "saved":
        fsutil.remove_folder(saved_dir(state) / id, saved_dir(state))
    else:
        if packages is None:
            raise PersonalityError("The Package Manager is not here, so it can't be removed now.")
        packages.remove(id, keep_data="delete")
    forget(state, id)
    return listing(state, registry)


__all__ = ["CHANGED", "CONSENT", "FILE", "KIND", "MAX_TEXT", "PersonalityError", "apply", "approve", "card_line", "current",
           "find", "forget", "listing", "load", "parse", "read_folder", "remove", "save_current", "saved_dir", "screen",
           "text_of", "use", "wears", "write_folder"]
