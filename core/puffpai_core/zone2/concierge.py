# Harvested from PuffPAIBuildBot@63c8a037:src/puffpai/brain_tools_builtin.py (rewritten: the always-present set from 01)
"""Concierge: the front desk. It picks the tools of each turn (01 "How the brain sees everything").

1. **Always present**: the core tools ``list_installed``, ``open_package``,
   ``search_knowledge``, ``checklist_add``, ``ask_toolsmith``, ``read_app``,
   ``open_app``, ``arrange_home``, ``run_command``, plus any package tools the owner pinned.
   ``arrange_home`` changes only her Home layout file (D82), so it asks nothing.
   ``run_command`` runs one command after her Yes for that one (D138, ``zone2.commands``).
   ``set_persona`` (lane T11) changes the bot's name, tone, greeting or role after her Yes on a ``core_change``
   card, the same card ``add_tool_server`` raises; it is offered only on a turn whose words are about the bot.
   ``stop_build`` (D216, ``zone2.building``) asks her Yes on ONE card for one build, and only her Yes stops it; it is
   offered while a build is open or when her words are about stopping or a build. Her words pick which build by its
   goal (D230, ``building.named_by``).
   D229: on a turn about connecting something she has (a connect word in her words, or a connect flow under way)
   ``ask_toolsmith`` is NOT offered, so a connect ask can never start a build; after ``connect_thing`` in a turn, or for
   a job about connecting, ``ask_toolsmith`` refuses in one plain line and starts nothing. Each ``connect_thing`` result
   is a finished line to say as given.
   ``how_do_i`` (D235, ``zone2.howto``) says how to do anything on the Developer page, from her words, and when chat can
   do it itself; it is offered when her words ask how or where, or name a Developer thing.
2. **Picked per turn**: the request's words are matched against each
   Registry row (name, id, description, its abilities' descriptions and
   sample asks; a plain word match this week, no embedder), and the best
   packages' tools are loaded until the model profile's tool budget is used.
3. **``open_package(id)``** adds any other package's tools mid-turn.

Every package tool goes over MCP with the package's token (``zone2.mcp``).
Arguments get handles, never held values (02 ``accepts_labels``: a tool gets
handles unless the owner said otherwise; that path is PROPOSED and not built).
One exception, the owner's (D140): while changing her documents is on, a tool that makes or changes her file, of a
package that can reach nowhere, gets the real text from a local brain with the vault open, never a key
(:meth:`Concierge._package_args`). Drawbridge's review, her Yes card and the conversation store still see the locked form.
Whether a tool changes things is Drawbridge's one rule
(``zone3.drawbridge.tool_changes``: the manifest's ``abilities.changes``, the
tool's own MCP annotations, Drawbridge's name rule), plus the Registry row's
flags, never the model's word (X27). In a running Core every package tool
call goes through Drawbridge's review first (``wiring.tool_review``).

Calls out to other lanes are passed in by the running Core: ``search(query, limit)``
(``search_knowledge``: lane L3's folders index, ``wiring.knowledge_search``) and ``checklist``
(``checklist_add``: lane L5's Checklist). A brain step is filed with **package-level trust**, never the
Core's: no admin step, no command check, and it is the one step shape (02). It is a reminder only (kind
``confirm`` or ``plug_in``, title and why): chat never raises a step that tells her to run a command or open
an address (lane I6a). ``ask_toolsmith`` calls the
running Core's ``toolsmith(job, ctx)`` (``wiring.chat_toolsmith``: a one-job plan, its ONE Yes card in chat,
the build, the result in the same conversation). A part that is missing says so plainly.

**Tool servers she added** (D137, ``puffpai_core.tool_servers``): a second tool source beside the Registry, passed
in as ``outside``. Their tools are named ``<id>.<tool>`` like a package's and carry the package id ``outside-<id>``,
so each call goes through the same Drawbridge review (``wiring.tool_review``; a tool with no ``readOnlyHint`` counts
as changing). ``add_tool_server``, ``remove_tool_server`` (each with its own Yes card) and ``list_tool_servers`` are
core tools when that source is here. A password never goes through chat: the Developer page takes it.

**Skills** (D149, ``zone2.skills``, ported from v1): the prompt lists each installed skill by name and one line, and
``skill_view`` reads that package's own ``SKILL.md``. Reading runs nothing; a command it asks for goes through
``run_command`` and her Yes. Both are here only on a bot with a skill.

``search_knowledge`` answers from the index only: text the gate already passed, with every held value as
its handle (``{{vault:<ref>}}``). The loop's gate (``to_model``) then gives the local brain the real
value only while the vault is open, on this computer (D25).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .. import owner_files
from . import apps, building, commands, connect_chat, howto, mcp, programs, skills
from .gate import clean_value, no_keys
from ..zone3.drawbridge import tool_changes
from .tools import BadArgs, Tool, ToolTable, check_schema, make

_log = logging.getLogger(__name__)
#: Installed things listed in the prompt every turn; more are reached with list_installed (v1 lesson 20).
PROMPT_ROWS = 60
WORD_RE = re.compile(r"[a-z0-9]+")
STOP = frozenset("a an and are as at be by can do for from have how i in is it me my of on or our please put "
                 "show tell that the this to up us what when where which who will with you your".split())
#: Kinds whose package may have tools for the brain.
TOOL_KINDS = frozenset({"app", "tool", "agent", "skill", "knowledge"})

#: The only Checklist kinds chat may raise: a reminder she ticks, or "plug in" hardware. Never a command to run
#: or an address to open (those come from Toolsmith's checked paths and the Core).
CHAT_STEP_KINDS = ("confirm", "plug_in")
CHAT_STEP_ONLY = ("chat can only add a reminder (kind confirm, or plug_in for hardware), never a command to run "
                  "or an address to open")

#: The Checklist "package" the brain's own steps are filed under: a name no package id can have (02).
BRAIN_STEPS = "core:concierge"
SEARCH_MAX = 20
NO_TOOLSMITH = "Toolsmith is not part of this Core, so nothing was looked for."
#: D126: where her documents go, so the brain never makes up a place ("document storage").
ADD_DOCUMENTS = ("The owner adds her documents on the Knowledge page, with the Add documents button, or adds a whole "
                 "folder there. There is no other place for them.")
NOTHING_FOUND = "No file in the data folder, the linked folders or her documents matches that. " + ADD_DOCUMENTS

CORE_TOOL_NAMES = ("list_installed", "open_package", "search_knowledge", "checklist_add", "ask_toolsmith",
                   "read_app", "open_app", "arrange_home", commands.TOOL)
#: Only when the Core passes its tool servers in (D137), and only on a turn whose words name one, so every other turn
#: spends no tool slot on them.
SERVER_TOOL_NAMES = ("add_tool_server", "remove_tool_server", "list_tool_servers")
SERVER_WORDS = frozenset({"server", "mcp"})
#: Who the bot is (lane T11): its name, how it talks, how it says hello and its role, after her Yes. Only on a turn
#: whose words are about the bot itself, so every other turn spends no tool slot on it.
SET_PERSONA = "set_persona"
PERSONA_WORDS = frozenset({"yourself", "name", "named", "rename", "call", "called", "tone", "talk", "talking", "sound",
                           "greeting", "greet", "hello", "persona", "personality", "role", "cheerful", "friendlier",
                           "formal", "funnier", "serious"})
#: D226: connect something she has, on a turn about connecting or while a connect flow is under way.
CONNECT_TOOL = "connect_thing"
CONNECT_WORDS = frozenset({"connect", "connected", "connecting", "connection", "integrate", "integration", "plug"})
#: D229: a connect ask can never start a build. ``ask_toolsmith`` is not offered on a turn about connecting (her words,
#: or a flow under way); if a model still reaches it after ``connect_thing`` this turn, or with a job about connecting,
#: it refuses with one of these and starts nothing.
CONNECT_NOT_A_BUILD = ("Nothing else was started: a connect ask never starts a build. Tell the owner the connect step's "
                       "own line, as it is, and nothing more.")
CONNECT_JOB = ("Nothing was started: Toolsmith does not start a build to connect something the owner already has. To "
               "connect it, she says connect and its name, like connect my ComfyUI. New apps are in the Store.")
#: D243: a connect from a turn the Core does not count as hers (a program key, an outside AI, a routine).
CONNECT_NOT_HER = ("Connecting something is only for the owner, typing in chat on her own device or on the Developer "
                   "page. Nothing was looked at or added.")
#: D243 round 4: she typed it, but not at the end of her message (where a shortened one could hide).
CONNECT_PUT_LAST = {
    "folder": "Put the folder last in your message, like: connect my notes, the folder is C:\\Notes.",
    "command": "Put the command last in your message, like: connect the time tool server, its command is "
               "mcp-server-time."}
CONNECT_NOT_TYPED = ("A command or a folder is used only as you type it yourself in your message, so nothing was added. "
                     "Type it in chat, or use Connect on the Developer page.")
#: What the brain does with each connect_thing result: say its line as given (D229).
CONNECT_END = "Tell the owner the line in said, as it is, and nothing more. Start nothing else for this ask."
CONNECT_WAIT = ("Tell the owner the line in said, as it is. When she says go on, call connect_thing again with the same "
                "what.")
CONNECT_BROKE = ("Connecting {what} stopped with an error, so nothing was connected, and nothing else was started. You can "
                 "try again, or use the Connect row on the Developer page.")
#: D229 round two: a build job that names a thing chat tried to connect in this conversation, or a flow under way.
CONNECT_SAME = ("Nothing was started: a build was not started for {what}, because it is something the owner is "
                "connecting. The connect step last said: {line}")
CONNECT_SAME_NO_LINE = "the connect step did not finish."
#: D233 (reading in a connect turn): a connect turn whose words also ask for reading in the build's form ends with this
#: line, added in code after the brain's words (``Brain.turn``), once. A connect turn starts no build, so no reading.
CONNECT_NO_READING = ("I did not add any reading in this step. Ask for it on its own and say where it goes, like: find "
                      "articles about first aid for my knowledge library.")
#: D233: words that start like reading ("read about network connections", "learn about my ComfyUI") are no connect
#: turn; when they are no reading ask of the form either, her reply ends with this, added in code once.
READING_HOW = ("To add reading, say where it goes, like: find articles about first aid for my knowledge library. Or use "
               "Find books on the Knowledge page.")
#: "cancel connecting ComfyUI": chat sets the flow aside. Flows has no end of its own yet, so its card stays.
STOP_CONNECTING = "stop_connecting"
CONNECT_ASIDE = ("Chat will not go on connecting {what}: its next step is not taken from here, and nothing more is added. "
                 "Its card is still on Your turn. Say No there to end it, with nothing kept.")
CONNECT_ASIDE_NONE = "No connection by that name is under way, so nothing changed."
CONNECT_WAS_ASIDE = ("Connecting {what} was set aside in chat, so its next step was not taken. To go on, say connect "
                     "and its name again.")
#: D235: say how to do anything on the Developer page (``zone2.howto``).
HOW_DO_I = howto.TOOL
#: Only on a bot with a document pinned (D125), so a bot with none spends no tool slot on it.
READ_PINNED = "read_pinned"
#: Show a fix and the passage it means, highlighted (D140). She makes the change: nothing in the file changes.
SHOW_PASSAGE = "show_passage"
#: Only on a bot with an app that takes files (D127).
SEND_DOCUMENT = "send_document"
#: Only on a bot with a skill installed (D149).
SKILL_VIEW = skills.TOOL
#: Only on a bot with a desktop program she added (D138).
OPEN_IN_PROGRAM = programs.OPEN_TOOL
#: D216: only with Toolsmith's stop wired, and only while a build is open or her words are about stopping or a build.
STOP_BUILD = building.STOP_TOOL
#: What arrange_home can do (D82): an app's own page on Home or off it, every app as pages or small tiles,
#: and the Arrange buttons (layout.LAYOUT_ACTIONS).
HOME_ACTIONS = ("add_app", "remove_app", "apps_as_pages", "apps_as_tiles", "pin", "unpin", "hide", "show", "move",
                "rename")


def words(text: str) -> set[str]:
    out = set()
    for w in WORD_RE.findall(str(text or "").lower()):
        if w in STOP or len(w) < 2:
            continue
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])
    return out


@lru_cache(maxsize=1)
def _step_validator():
    from jsonschema import Draft202012Validator

    from ..paths import contracts_dir
    defs = json.loads((contracts_dir() / "puffpai-package.schema.json").read_text(encoding="utf-8"))["$defs"]
    return Draft202012Validator({"$ref": "#/$defs/step", "$defs": defs})


def step_problem(step: dict) -> str:
    """Empty when *step* fits 02's one step shape, else the first problem in plain words."""
    for err in _step_validator().iter_errors(step):
        plain = err.schema.get("x-plain") if isinstance(err.schema, dict) else None
        return str(plain or err.message)
    return ""


@dataclass
class Concierge:
    """Builds each turn's :class:`ToolTable` from the Registry.

    ``manifest(id)``: the installed package's manifest from the Core's one reader (``Steward.read_manifest``:
    the file her install Yes covered, checked by its sha256), or None. With no reader, no package has a
    manifest here, so no package tool is offered and nothing is started (the Concierge never opens a
    ``puffpai.json`` itself: a project's own top-level file is never what the Core runs).
    ``folder(id)``: the folder the Core installed it in (a stdio MCP server runs there); with none, a
    stdio server is not started.
    ``token(id)``: the package's plain ``PUFFPAI_TOKEN`` (L1's Steward issues it at start).
    ``start(id)``: Steward's start (L1), ``{ok, port, said}``.
    ``targets(id)``: tests may hand an :class:`~.mcp.Target` straight in.
    ``keep(text)``: the gate's locked form, for tool arguments.
    ``real_args(value)``: ``Gate.with_real_values``, for the one exception in :meth:`_package_args`.
    ``reaches(id)``: has she allowed this package an address (``PackageManager._has_address``)? With none, or one
    that breaks, the answer is yes.
    """

    registry: Any
    state: Path
    keep: Callable[[str], str]
    manifest: Optional[Callable[[str], Optional[dict]]] = None
    folder: Optional[Callable[[str], Optional[Path]]] = None
    token: Optional[Callable[[str], Optional[str]]] = None
    start: Optional[Callable[[str], dict]] = None
    targets: Optional[Callable[[str], Optional[mcp.Target]]] = None
    browser: bool = True
    checklist: Any = None
    search: Optional[Callable[[str, int], Any]] = None
    toolsmith: Optional[Callable[[str, dict], Any]] = None
    pinned: Any = None                 # wiring.pinned_documents: names() and read(name, part, find, real) (D125)
    outside: Any = None                # tool_servers.ToolServers: the tool servers she added (D137)
    real_args: Optional[Callable[[Any], Any]] = None
    reaches: Optional[Callable[[str], bool]] = None
    builds: Optional[Callable[[], Any]] = None     # D213: Toolsmith's own build summary, as Builder reads it
    stop_build: Optional[Callable[[str], str]] = None   # D216: D212's stop of one build by id (``wiring.stop_build``)
    connect: Optional[Callable[[], Any]] = None   # D226: the connect flows (``wiring.chat_connect``)
    skills_on: bool = True             # off for a dry run, which is one step long (Brain.sample_ask, Brain.picks)
    _listed: dict = field(default_factory=dict)

    # -- what is installed ---------------------------------------------------
    def rows(self) -> list[dict]:
        return [r for r in self.registry.list() if r.get("status") != "removed"]

    def _manifest(self, pid: str) -> Optional[dict]:
        if self.manifest is None:
            return None
        try:
            got = self.manifest(pid)
        except Exception:  # noqa: BLE001 - a reader that breaks means no manifest (fail closed)
            return None
        return got if isinstance(got, dict) else None

    def _folder(self, pid: str) -> Optional[Path]:
        if self.folder is None:
            return None
        try:
            got = self.folder(pid)
        except Exception:  # noqa: BLE001 - no folder: a stdio server is not started
            return None
        return Path(got) if got else None

    def _find(self, key: str) -> Optional[tuple[dict, Optional[dict]]]:
        """A row by id, or by its name in any spelling ("World Monitor" = "worldmonitor")."""
        flat = re.sub(r"[^a-z0-9]", "", key.lower())
        rows = self.rows()
        row = next((r for r in rows if r["id"] == key), None) or next(
            (r for r in rows if flat and flat in (re.sub(r"[^a-z0-9]", "", r["id"]),
                                                  re.sub(r"[^a-z0-9]", "", r.get("name", "").lower()))), None)
        return (row, self._manifest(row["id"])) if row else None

    def has_mcp(self, row: dict, manifest: Optional[dict]) -> bool:
        m = ((manifest or {}).get("abilities") or {}).get("mcp")
        return row.get("kind") in TOOL_KINDS and isinstance(m, dict) and m.get("audience") != "core"

    def changes_of(self, row: dict, manifest: Optional[dict]) -> set[str]:
        """Tool names (without the id) the row's flags or the manifest's list mark as changing. Each tool
        is also asked of Drawbridge's one rule (``zone3.drawbridge.tool_changes``): either one is enough (X27)."""
        out = {a["tool"].split(".", 1)[1] for a in row.get("abilities") or [] if a.get("changes")}
        out |= {str(t) for t in ((manifest or {}).get("abilities") or {}).get("changes") or []}
        return out

    def prompt_block(self) -> str:
        """Every installed thing, one line each, read fresh every turn."""
        rows = self.rows() + programs.listing(self.state)      # her own programs too (D16): the brain sees everything
        mine = "\n\n" + programs.brain_note(self.state) + self._builds_block()    # D207, D213: said truly
        if not rows:
            return "Nothing is installed on this bot yet." + mine + self._outside_block() + self._pinned_block()
        lines = ["Installed on this bot (use open_package with an id to get its tools; read_app reads an app's page):"]
        for r in rows[:PROMPT_ROWS]:
            desc = (r.get("description") or "").strip()
            lines.append(f"- {r['id']}: {r.get('name')} ({r.get('kind')}, {r.get('status')})" + (f": {desc}" if desc else ""))
        if len(rows) > PROMPT_ROWS:
            lines.append(f"... and {len(rows) - PROMPT_ROWS} more; list_installed shows them all.")
        return "\n".join(lines) + mine + self._outside_block() + self._pinned_block() + self._skills_block()

    def build_status(self) -> Any:
        """D213: the summary Builder shows, or {} when there is none or it can't be read (a turn never stops for it).
        Read once per turn (a Concierge lives for one turn), so the prompt, ``list_installed`` and the claim guard
        (D215) agree."""
        if self.builds is None:
            return {}
        if "builds" not in self._listed:
            self._listed["builds_at"] = time.time()     # one clock for the turn: the words the brain read are the
            try:                                        # words the claim guard knows (D215)
                self._listed["builds"] = self.builds()
            except Exception:  # noqa: BLE001
                self._listed["builds"] = {}
        return self._listed["builds"]

    def build_time(self) -> float:
        """The moment :meth:`build_status` was read this turn (its minutes)."""
        self.build_status()
        return float(self._listed.get("builds_at") or time.time())

    def _builds_block(self) -> str:
        """D213: one line while a build is open; nothing when none is."""
        line = building.brain_line(self.build_status(), self.build_time(), can_stop=self.stop_build is not None)
        return "\n\n" + line if line else ""

    # -- skills (D149) ---------------------------------------------------------
    def _skills(self) -> list[dict]:
        """The installed skills the brain may read: a row of kind skill, in use, its manifest still the file her Yes
        covered, and its own ``SKILL.md`` readable. Read fresh every turn, as the installed list is."""
        if not self.skills_on or self.manifest is None or self.folder is None:
            return []
        out = []
        for r in self.rows():
            if r.get("kind") != "skill" or r.get("status") not in ("running", "stopped", "needs_you"):
                continue
            text = skills.read_own(self._folder(r["id"])) if self._manifest(r["id"]) is not None else None
            if text is not None:
                said = skills.description_of(text) or " ".join(str(r.get("description") or "").split())
                out.append({"id": r["id"], "name": str(r.get("name") or ""), "text": text,
                            "description": said[:skills.LIST_DESCRIPTION_MAX]})
        return out

    def _skills_block(self) -> str:
        block = skills.prompt_block(self._skills())
        return "\n\n" + block if block else ""

    def _skill(self, name: str) -> Optional[dict]:
        """An installed skill by id, or in any spelling: an id always wins over another skill's display name."""
        flat = re.sub(r"[^a-z0-9]", "", name.lower())
        found = self._skills()
        return next((s for s in found if s["id"] == name), None) or next(
            (s for s in found if flat and flat == re.sub(r"[^a-z0-9]", "", s["id"])), None) or next(
            (s for s in found if flat and flat == re.sub(r"[^a-z0-9]", "", s["name"].lower())), None)

    # -- tool servers she added (D137) -----------------------------------------
    def _outside_rows(self) -> list[dict]:
        if self.outside is None:
            return []
        try:
            return list(self.outside.ready())
        except Exception:  # noqa: BLE001 - a list that can't be read is no reason to stop a turn
            return []

    def _outside_block(self) -> str:
        found = self._outside_rows()
        if not found:
            return ""
        return ("\n\nTool servers the owner added (use open_package with an id to get their tools):\n"
                + "\n".join(f"- {r['id']}: {r['name']} ({len(r['tools'])} tools)" for r in found[:PROMPT_ROWS]))

    def _outside_tools(self, rec: dict) -> list[Tool]:
        """A tool server's tools from its live ``list_tools``, as ``<id>.<tool>``. Raises :class:`~.mcp.McpError`."""
        from ..tool_servers import ORIGIN, PREFIX
        pkg = PREFIX + rec["id"]
        target = self.targets(pkg) if self.targets is not None else None
        target = target or self.outside.target(rec["id"])
        key = ("outside", rec["id"], rec.get("url"), rec.get("added_at"))
        listed = self._listed.get(key)
        if listed is None:
            listed = mcp.list_tools(target)
            self._listed[key] = listed
        return self._made(listed, target, rec["id"], rec["name"], pkg, set(), None, ORIGIN)

    def _flows_now(self) -> list:
        """The connect flows under way, read once per turn ([] when there is no seam or it can't be read)."""
        if "flows" not in self._listed:
            try:
                got = self.connect().active() if self.connect is not None else []
                self._listed["flows"] = [r for r in got or [] if isinstance(r, dict)]
            except Exception:  # noqa: BLE001 - can't tell: none under way
                self._listed["flows"] = []
        return self._listed["flows"]

    def _any_flow(self) -> bool:
        """D226: is a connect flow under way (one she did not set aside in chat)? Then connect_thing is offered on every
        turn, for her "go on"."""
        aside = self._memory().aside()
        return any(str(r.get("id")) not in aside for r in self._flows_now())

    def connect_reading_line(self) -> str:
        """D233 (reading in a connect turn): CONNECT_NO_READING when this turn's table (:meth:`core_tools` with her words)
        found a connect turn whose words also ask for reading in the build's form; else ""."""
        return CONNECT_NO_READING if self._listed.get("connect_reading") else \
            READING_HOW if self._listed.get("reading_how") else ""

    def _memory(self) -> connect_chat.Memory:
        return connect_chat.Memory(self.state)

    def _things(self) -> list[str]:
        """D229: the names of things she already has, as the connect flow would find them by itself: each package's
        ``reach.what`` and each app's or tool's product words (installed, built in, or in the saved store copy, as
        ``integrate._in_store`` reads them), the programs she added, the flows under way, and what chat tried to connect.
        Read once per turn; a part that can't be read is left out."""
        if "things" in self._listed:
            return self._listed["things"]
        products: list[str] = []
        from ..connect import integrate
        product = getattr(integrate, "product_words", None)     # D236 (lane f-pick): Word, Excel, PowerPoint
        names: list[str] = []

        def add(m: Any) -> None:
            if not isinstance(m, dict):
                return
            what = (m.get("reach") or {}).get("what") if isinstance(m.get("reach"), dict) else None
            if isinstance(what, str):
                names.append(what)
            if callable(product) and m.get("kind") in ("app", "tool"):
                products.extend(sorted(product(m.get("description"))))
        try:
            for r in self.rows():
                add({**r, **(self._manifest(r["id"]) or {})})
        except Exception:  # noqa: BLE001
            pass
        try:
            from ..packages.store_apps import _folders
            for _f, m in _folders(self.registry):
                add(m)
        except Exception:  # noqa: BLE001
            pass
        try:
            for r in self.connect().core.packages.store.suggestions() if self.connect is not None else []:
                add(r)
        except Exception:  # noqa: BLE001 - no saved store copy, or no Core behind the flows
            pass
        try:
            names.extend(str(p.get("name") or "") for p in programs.rows(self.state))
        except Exception:  # noqa: BLE001
            pass
        names.extend(str(r.get("what") or "") for r in self._flows_now())
        try:
            names.extend(self._memory().things())
        except Exception:  # noqa: BLE001
            pass
        from ..names import name_problem
        seen: set = set()
        out = []
        for n in names:
            flat = re.sub(r"[^a-z0-9]", "", n.lower())
            if len(flat) >= 3 and flat not in seen and flat not in STOP and not name_problem(n.strip()):
                seen.add(flat)
                out.append(n.strip())
        self._listed["things"] = out
        self._listed["products"] = sorted({p for p in products if len(p) >= 3})
        return out

    def _products(self) -> list[str]:
        """D236's product words of apps and tools ("word", "excel"), read with :meth:`_things`."""
        self._things()
        return self._listed.get("products", [])

    def _pinned_names(self) -> list[str]:
        if self.pinned is None:
            return []
        try:
            return list(self.pinned.names())
        except Exception:  # noqa: BLE001 - a list that can't be read is no reason to stop a turn
            return []

    def _can_send(self) -> bool:
        """``send_document`` only on a bot with an app that takes files (D127), so no other spends a tool slot."""
        take = getattr(self.pinned, "apps_take_files", None)
        try:
            return bool(callable(take) and take())
        except Exception:  # noqa: BLE001 - unsure: not offered this turn
            return False

    def _pinned_block(self) -> str:
        """The name of each pinned document, never its words (D125): read_pinned reads them in parts."""
        pinned = self._pinned_names()
        if not pinned:
            return ""
        return ("\n\nThe owner pinned these documents to this bot, for every chat. They are here already: never ask her "
                "to link, paste or send them. Read them with read_pinned, in parts:\n"
                + "\n".join(f"- {n}" for n in pinned[:PROMPT_ROWS]))

    # -- package tools -------------------------------------------------------
    def _target(self, row: dict, manifest: Optional[dict]) -> mcp.Target:
        if self.targets is not None:
            got = self.targets(row["id"])
            if got is not None:
                return got
        return mcp.target_for(row, manifest, self.token_for(row["id"]), self._folder(row["id"]), state=self.state)

    def token_for(self, pid: str) -> Optional[str]:
        """The one token seam: Steward's ``token(id)`` (L1), passed in as ``token``. None means refuse."""
        if self.token is None:
            return None
        try:
            return mcp.usable_token(self.token(pid))   # a non-blank string, or no token at all (D50)
        except Exception:  # noqa: BLE001 - unsure means no token, and no call
            return None

    def package_tools(self, pid: str) -> list[Tool]:
        """The package's tools from its live ``list_tools``. Raises :class:`~.mcp.McpError`."""
        if not any(r["id"] == pid for r in self.rows()):
            rec = next((r for r in self._outside_rows() if r["id"] == pid), None)
            if rec is not None:
                return self._outside_tools(rec)
        hit = self._find(pid)
        if hit is None:
            raise mcp.McpError(f"There is no package called {pid}.", "none")
        row, manifest = hit
        if not self.has_mcp(row, manifest):
            raise mcp.McpError(f"{row['name']} has no tools for the brain. read_app can read its page.", "none")
        target = self._target(row, manifest)
        key = (row["id"], row.get("port"), row.get("version"), row.get("status"))
        listed = self._listed.get(key)
        if listed is None:
            listed = mcp.list_tools(target)
            self._listed[key] = listed
        return self._made(listed, target, row["id"], row["name"], row["id"], self.changes_of(row, manifest), manifest,
                          str(row.get("origin") or "local"))

    def _made(self, listed: list[dict], target: mcp.Target, shown: str, label: str, package: str, changes: set[str],
              manifest: Optional[dict], origin: str) -> list[Tool]:
        out = []
        for t in listed:
            name = f"{shown}.{t['name']}"
            if no_keys(name) != name:
                continue                            # a tool named like a key never reaches the model
            if owner_files.hidden(self.state, manifest, t["name"], t.get("input_schema")):
                continue                            # D140: changing her documents is off until she turns it on
            fn = self._caller(target, t["name"])
            # The package's words go to the model: its description and its whole input
            # schema (property descriptions, enums, defaults) through the gate (D50).
            desc = self.keep(t["description"] or f"{t['name']} from {label}")
            try:
                entry = {"name": t["name"], "annotations": dict(t.get("annotations") or {})}
                out.append(make(name, desc, check_schema(self._handles(t.get("input_schema") or {})), fn,
                                changes=t["name"] in changes or tool_changes(t["name"], manifest, entry, origin),
                                package=package, extra={"entry": entry}))
            except ValueError:
                continue
        return out

    def _handles(self, value: Any) -> Any:
        """Every string in *value*, keys included, in its locked form (handles, never held values)."""
        return clean_value(value, self.keep)

    def _reaches(self, pid: str) -> bool:
        try:
            return self.reaches is None or self.reaches(pid) is not False
        except Exception:  # noqa: BLE001 - can't tell: it may reach somewhere
            return True

    def _package_args(self, target: mcp.Target, tool: str, args: dict, ctx: dict) -> Any:
        """What the package gets: the locked form, or for the owner's one exception the real text (D140), all read now, at
        the call, after any Yes. Any no or any doubt: locked. A file's ``path`` stays locked either way, so the file that
        changes is the file Drawbridge reviewed and her Yes named."""
        safe = self._handles(args)
        if ((ctx or {}).get("real") is not True or target.outside or self.real_args is None
                or not owner_files.takes_real_text(self.state, self._manifest(target.package), tool)
                or self._reaches(target.package)):
            return safe
        real = self.real_args(args)                 # None while the vault is locked
        if not isinstance(real, dict) or not isinstance(safe, dict):
            return safe
        return {**real, "path": safe["path"]} if "path" in safe else real

    def _caller(self, target: mcp.Target, tool: str) -> Callable[[dict, dict], Any]:
        def fn(args: dict, ctx: dict) -> Any:
            got = mcp.call_tool(target, tool, self._package_args(target, tool, args, ctx))
            return got["text"] if got["ok"] else {"ok": False, "error": got["text"]}
        return fn

    def score(self, row: dict, manifest: Optional[dict], asked: set[str]) -> int:
        text = " ".join([row["id"].replace("-", " ").replace("_", " "), row.get("name", ""), row.get("description", "")]
                        + [a.get("description", "") + " " + a["tool"].split(".", 1)[1].replace("_", " ")
                           for a in row.get("abilities") or []])
        examples = ((manifest or {}).get("abilities") or {}).get("examples") or {}
        text += " " + " ".join(f"{k.replace('_', ' ')} {' '.join(v)}" for k, v in examples.items()
                               if isinstance(v, list))
        return len(asked & words(text))

    # -- one turn ------------------------------------------------------------
    def table_for(self, text: str, budget: int, pinned: list[str] | None = None) -> ToolTable:
        asked = words(text)
        table = ToolTable(self.core_tools(lambda: table, asked, said=text))
        ranked = []
        for row in self.rows():
            manifest = self._manifest(row["id"])
            if row.get("status") not in ("running", "stopped", "needs_you") or not self.has_mcp(row, manifest):
                continue
            pin = any(p.startswith(row["id"] + ".") for p in pinned or [])
            s = self.score(row, manifest, asked)
            if s > 0 or pin:
                ranked.append((pin, s, row["id"]))
        for rec in self._outside_rows():                # tool servers she added (D137): the same picking
            pin = any(p.startswith(rec["id"] + ".") for p in pinned or [])
            text = " ".join([rec["id"].replace("_", " "), rec["name"]]
                            + [t["name"].replace("_", " ") + " " + t["description"] for t in rec["tools"]])
            s = len(asked & words(text))
            if s > 0 or pin:
                ranked.append((pin, s, rec["id"]))
        for pin, _s, pid in sorted(ranked, key=lambda x: (not x[0], -x[1], x[2])):
            if len(table) >= budget and not pin:
                break
            try:
                tools = self.package_tools(pid)
            except mcp.McpError:
                continue
            for t in tools:
                if t.name in (pinned or []) or len(table) < budget:
                    table.add(t)
        return table

    def core_tools(self, table_ref: Callable[[], ToolTable], asked: Optional[set[str]] = None,
                   said: Optional[str] = None) -> list[Tool]:
        """This turn's core tools. *asked*: her words (:func:`words`), or None for every tool. *said*: her message as she
        wrote it (its locked form), for what needs her words in order: how or where (D235), a build's name (D230)."""
        for key in ("flows", "things", "products"):        # read fresh for each table: a flow may have started since
            self._listed.pop(key, None)
        her = said if said is not None else asked          # her words, never the model's (D230, D235)
        text = said if said is not None else " ".join(sorted(asked)) if asked is not None else None
        # D229: a turn about connecting something she already has never offers the old build tool, so a connect ask can
        # never start a build. Decided here, from her words (``connect_chat.about_connecting``), not by the model. A
        # turn about stopping a build is stop_build's, and "cancel connecting X" is stop_connecting's.
        build_stop = asked is not None and bool(asked & {"build", "builds"}) and bool(asked & building.STOP_ASKED - {"build"})
        cancel_turn = text is not None and self.connect is not None and connect_chat.cancels(text)
        connect_turn = text is not None and not build_stop and (
            cancel_turn or connect_chat.about_connecting(text, self._things(), self._products()))
        # D233 (reading in a connect turn): her words also ask for reading, in the build's form or not ("add books about
        # world war 2", "I want to read about first aid"). The connect goes on as it is; ``Brain.turn`` ends her reply
        # with CONNECT_NO_READING (:meth:`connect_reading_line`). Words that start like reading ("read about ...",
        # ``connect_chat.reads_like_reading``) are no connect turn, and with no reading ask of the form her reply ends
        # with READING_HOW; when they would have been a connect turn, no build tool is offered either.
        from ..zone3.toolsmith_host.knowledge import asks_reading, only_reading, reading_subjects
        self._listed["connect_reading"] = bool(connect_turn and said is not None
                                               and (reading_subjects(said) or asks_reading(said)))
        how = bool(said is not None and not connect_turn and not build_stop and connect_chat.reads_like_reading(said)
                   and not reading_subjects(said))
        self._listed["reading_how"] = how
        reading_blocked = how and connect_chat.about_connecting(said, self._things(), self._products(),
                                                                reading_wins=False)
        her_reading = said is not None and only_reading(said)

        def conversation(ctx: Any) -> str:
            return str((ctx or {}).get("conversation") or "")

        def remembered(ctx: Any) -> dict:
            """What chat tried to connect in this conversation, and the flows under way: ``{name: last line}``."""
            from ..names import name_problem
            try:
                got = self._memory().things(conversation(ctx))
            except Exception:  # noqa: BLE001
                got = {}
            for r in self._flows_now():
                got.setdefault(str(r.get("what") or ""), "")
            # only a real name: never "it", "my app" or a word a name can't be (the flow's own name rule)
            return {n: line for n, line in got.items() if len(re.sub(r"[^a-z0-9]", "", n.lower())) >= 3
                    and re.sub(r"[^a-z0-9]", "", n.lower()) not in STOP and not name_problem(n.strip())}

        def list_installed(_a: dict, _c: dict) -> Any:
            return [{"id": r["id"], "name": r.get("name"), "kind": r.get("kind"), "status": r.get("status"),
                     "description": r.get("description", ""),
                     "has_tools": self.has_mcp(r, self._manifest(r["id"]))} for r in self.rows()] + [
                {"id": r["id"], "name": r["name"], "kind": "tool_server", "status": "ready", "has_tools": True,
                 "description": f"A tool server the owner added, with {len(r['tools'])} tools."} for r in self._outside_rows()] \
                + programs.listing(self.state) + building.rows(self.build_status(), self.build_time(),     # D213: a build under way
                                                               can_stop=self.stop_build is not None)

        def open_package(a: dict, _c: dict) -> Any:
            try:
                tools = self.package_tools(str(a["id"]))
            except mcp.McpError as exc:
                return {"ok": False, "error": exc.message}
            table = table_ref()
            for t in tools:
                table.add(t)
            return {"ok": True, "tools": [{"name": t.wire, "description": t.description, "changes": t.changes}
                                          for t in tools]}

        def search_knowledge(a: dict, _c: dict) -> Any:
            if self.search is None:
                return {"ok": False, "error": "The knowledge index is not here, so there is nothing to search."}
            try:
                limit = max(1, min(int(a.get("limit") or 5), SEARCH_MAX))
            except (TypeError, ValueError):
                raise BadArgs("limit is a whole number") from None
            hits = self.search(str(a["query"]), limit)
            # Her books and downloads on a drive that is gone or full (D103): still searched, and one plain line.
            away = getattr(self.search, "away", None)
            note = {"note": away()} if callable(away) and away() else {}
            status = getattr(self.search, "status", None)      # D227: what is indexed now, as the Knowledge page says it
            if callable(status):
                try:
                    note["indexed"] = status()
                except Exception:  # noqa: BLE001 - the hits stand without it
                    pass
            if not hits:
                return {"ok": True, "hits": [], "said": NOTHING_FOUND, **note}
            return {"ok": True, "hits": hits, **note}

        def checklist_add(a: dict, _c: dict) -> Any:
            if self.checklist is None:
                return {"ok": False, "error": "The Checklist is not here, so no step was added."}
            kind = str(a.get("kind") or "confirm")
            if kind not in CHAT_STEP_KINDS:
                # A step that tells her to run a command (or open an address) never comes from chat: only from
                # Toolsmith's checked paths and the Core (lane I6a: a plain question raised a run_command step).
                raise BadArgs(CHAT_STEP_ONLY)
            step = {"id": "brain-" + uuid.uuid4().hex[:12], "kind": kind}
            for k in ("title", "why"):
                if k in a:
                    step[k] = self.keep(str(a[k]))        # the Checklist store gets handles, never held values
            problem = step_problem(step)
            if problem:
                raise BadArgs(f"that is not a valid Checklist step: {problem}")
            from ..checklist import ChecklistError
            try:
                # Package-level trust, never the Core's: no admin step, no command check (D49).
                got = self.checklist.add(step, BRAIN_STEPS, trust="package", raised_by="concierge (chat)")
            except ChecklistError as exc:
                return {"ok": False, "error": f"No step was added: {exc}"}
            return {"ok": True, "step": got["id"],
                    "said": f"A 'Your turn' card is on the Desktop: {got.get('title', '')}"}

        def ask_toolsmith(a: dict, ctx: dict) -> Any:
            # D229: never after connect_thing in this turn (a model that has both can't chain them), and never for a job
            # about connecting: each starts nothing and says so in one plain line.
            if self._listed.get("connect_called"):
                return {"ok": False, "started": False, "changed": False, "said": CONNECT_NOT_A_BUILD}
            job = self.keep(str(a["job"]))
            # D229 round two: the JOB's own words, whatever hers were this turn. A thing chat tried to connect in this
            # conversation, or a flow under way, by name (and "comfy", "comfy-mcp"); then any job about connecting.
            # D233 (reading in a connect turn): her message and the job both only ask for reading ("add books about
            # ComfyUI"): naming a thing she is connecting does not stop it. Such a build reads her subjects, nothing else.
            same = None if her_reading and only_reading(job) else connect_chat.named_in(job, list(remembered(ctx)))
            if same:
                line = remembered(ctx).get(same) or CONNECT_SAME_NO_LINE
                from ..names import shown
                return {"ok": False, "started": False, "changed": False,
                        "said": CONNECT_SAME.format(what=shown(same), line=line)}
            # a job's words are judged by its connect words: only her own words may read like reading (D233)
            if connect_chat.about_connecting(job, self._things(), self._products(), reading_wins=False):
                return {"ok": False, "started": False, "changed": False, "said": CONNECT_JOB}
            if self.toolsmith is None:
                return {"ok": False, "error": NO_TOOLSMITH}
            # D77: "first" starts a new build; without it, a build still open in this chat takes the new words.
            return self.toolsmith(job, {**(ctx or {}), "first": a.get("first") is True})

        def read_app(a: dict, _c: dict) -> Any:
            return apps.read_app(self._find, self.start, a, self.browser)

        def open_app(a: dict, _c: dict) -> Any:
            return apps.open_app(self._find, a)

        def arrange_home(a: dict, _c: dict) -> Any:
            from .. import layout
            action, what = str(a.get("action") or "").strip().lower(), str(a.get("tile") or "").strip()
            if action not in HOME_ACTIONS:
                raise BadArgs("action is one of " + ", ".join(HOME_ACTIONS))
            if action.startswith("apps_as_"):
                got = layout.apps_view(self.state, action[len("apps_as_"):], by="brain")
                return {"ok": got["ok"], "said": got["line"]}

            byid = what.startswith(layout.APP_TILE)
            # Her exact words for a core tile ("the bridge") mean that tile, even when an app has a like name.
            hit = self._find(what[len(layout.APP_TILE):] if byid else what) if what and (
                byid or action in ("add_app", "remove_app") or not layout.core_tile(what)) else None
            row = hit[0] if hit else None
            page = bool(row and (row.get("ui") or {}).get("pages"))
            inside = bool(row) and apps.shows_inside(row)
            if action in ("add_app", "remove_app"):
                if row is None:
                    return {"ok": False, "said": f"There is no app called {what or 'that'} here. list_installed shows them."}
                if action == "add_app" and not page:
                    return {"ok": False, "said": f"{row.get('name')} has no page to show on Home. "
                                                 "It is in Your apps, where it opens."}
                got = layout.app_page(self.state, row["id"], row.get("name"), action == "add_app", by="brain",
                                      inside=inside)
                return {"ok": got["ok"], "said": got["line"]}
            name = self.keep(str(a.get("name") or "")) if action == "rename" else ""
            if not page:                          # a tile on Home, by her words for it
                got = layout.arrange(self.state, action, what, position=a.get("position"), name=name, by="brain")
                return {"ok": got["ok"], "said": got["line"]}
            # An installed app she named: its own app/<id> tile, never a core tile with a word in common.
            tid, label, lead = layout.APP_TILE + row["id"], str(row.get("name") or row["id"]), ""
            now = layout.get_layout(self.state)["apps"]
            if row["id"] not in now["pages"] and now["view"] != "pages":
                if action not in ("pin", "show", "move"):
                    return {"ok": False, "said": f"{label}'s page is not on your Home page. It is in Your apps."}
                if action == "move" and layout.position_index(a.get("position"), 0) is None:
                    return {"ok": False, "said": "Say where it goes: first, last, or a number from 1. Nothing changed."}
                lead = layout.app_page(self.state, row["id"], label, True, by="brain", inside=inside)["line"] + " "
            got = layout.arrange(self.state, action, tid, position=a.get("position"), name=name, by="brain",
                                 label=label)
            return {"ok": got["ok"], "said": lead + got["line"] if got["ok"] else got["line"]}

        def read_pinned(a: dict, c: dict) -> Any:
            try:
                part = int(a.get("part") or 1)
            except (TypeError, ValueError):
                raise BadArgs("part is a whole number, from 1") from None
            return self.pinned.read(str(a.get("name") or ""), part, str(a.get("find") or ""),
                                    (c or {}).get("real") is True)

        def show_passage(a: dict, c: dict) -> Any:
            try:
                part = int(a.get("part") or 0)
            except (TypeError, ValueError):
                part = 0
            # Her own document's words have been through the gate; the model's own words here shown as they are may not.
            return self.pinned.show(str(a.get("name") or ""), str(a.get("passage") or ""), no_keys(str(a.get("suggestion") or "")),
                                    no_keys(str(a.get("why") or "")), part, (c or {}).get("real") is True)

        def skill_view(a: dict, _c: dict) -> Any:
            try:
                part = int(a.get("part") or 1)
            except (TypeError, ValueError):
                raise BadArgs("part is a whole number, from 1") from None
            return skills.view(self._skill, str(a.get("name") or ""), part)

        def send_document(a: dict, _c: dict) -> Any:
            return self.pinned.send(str(a.get("name") or ""), str(a.get("app") or ""))

        def add_tool_server(a: dict, _c: dict) -> Any:
            from ..tool_servers import PASSWORD_IN_CHAT
            status, got = self.outside.add(a.get("name") or "", a.get("address"), None, by="chat")
            said = str(got.get("line") or got.get("error") or "")
            if "password" in said.lower() and status >= 300:
                said += " " + PASSWORD_IN_CHAT
            return {"ok": status < 300, "said": said, "state": got.get("state") or "refused"}

        def remove_tool_server(a: dict, _c: dict) -> Any:
            from ..tool_servers import slug
            name = str(a.get("name") or "")
            sid = next((r["id"] for r in self.outside.listed() if name.strip().lower() in (r["id"], r["name"].lower())),
                       slug(name))
            status, got = self.outside.remove(sid)
            return {"ok": status < 300, "said": str(got.get("line") or got.get("error") or "")}

        def list_tool_servers(_a: dict, _c: dict) -> Any:
            found = self.outside.listed()
            if not found:
                return {"ok": True, "servers": [], "said": "No tool servers are added yet."}
            return {"ok": True, "servers": [{"id": r["id"], "name": r["name"], "address": r["address"], "state": r["state"],
                                             "tools": r["tool_count"], "line": r["line"]} for r in found]}

        def server_question(verb: str):
            def question(a: dict, _c: dict) -> dict:
                name = self.keep(" ".join(str(a.get("name") or "").split())[:60])     # handles, never held values
                said = [f"name: {name}"] if name else []
                if a.get("address"):
                    said.append("address: " + self.keep(" ".join(str(a["address"]).split())[:200]))
                return {"kind": "core_change", "tool": f"{verb}_tool_server", "arguments": said,
                        "title": f"May I {verb} the tool server {name or 'you named'}?",
                        "what": ("Add an MCP tool server at that address. BuildBot connects to it first and keeps it only "
                                 "if it answers. One off this computer also needs your Yes on the Bridge page."
                                 if verb == "add" and re.match(r"(?i)\s*https?://", str(a.get("address") or "")) else
                                 "Add a program on this computer as a tool server, started with no shell. A second Yes "
                                 "card then names the exact program; it runs as you, so it can read your files."
                                 if verb == "add" else "Remove that tool server and its tools, and its password from your "
                                                       "vault."),
                        "why": "It changes which tools your bot has, so it asks first."}
            return question

        def set_persona(a: dict, _c: dict) -> Any:
            from . import persona, personality
            if "personality" in a:                     # D178: one of hers, by its name; nothing else changes with it
                try:
                    pid = personality.find(self.state, self.registry, a["personality"])
                    said = personality.use(self.state, self.registry, pid)
                except ValueError as exc:
                    return {"ok": False, "error": str(exc)}
                return {"ok": True, "said": " ".join(said) + " It shows from the next message."}
            try:
                got = persona.change(self.state, **{k: a[k] for k in ("name", "tone", "greeting", "role") if k in a})
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "said": "Changed. It shows from the next message.", "role": got["role"],
                    "tone": got["tone"], "greeting": got["greeting"]}

        def persona_question(a: dict, _c: dict) -> dict:
            said = [f"{k}: " + self.keep(" ".join(str(a[k]).split())[:160]) for k in ("name", "tone", "greeting", "role",
                                                                                      "personality") if k in a]   # handles, never held values
            if not said:
                raise BadArgs("say what to change: name, tone, greeting, role or personality")
            if "personality" in a and len(said) > 1:
                raise BadArgs("switch to a personality on its own, with nothing else changed")
            return {"kind": "core_change", "tool": SET_PERSONA, "arguments": said,
                    "title": "May I change who your bot is?",
                    "what": "Change the parts listed here. You can change them back in Settings, under Who your bot is.",
                    "why": "It changes who your bot is, so it asks first."}

        def stop_pick(a: dict) -> tuple[str, Any]:
            """Read fresh at each call (not the turn's cached status: a build stopped a step ago is not asked again),
            and never a build this turn already stopped."""
            try:
                now = self.builds() if self.builds is not None else {}
            except Exception:  # noqa: BLE001 - can't tell: nothing to stop
                now = {}
            done = self._listed.setdefault("stopped_now", set())
            rows_ = now.get("builds") if isinstance(now, dict) else None
            now = {"builds": [b for b in rows_ if isinstance(b, dict) and str(b.get("id") or "") not in done]} \
                if isinstance(rows_, list) else {}
            try:
                # D230: her own words pick the build when they name one by its goal; the model's code otherwise.
                return building.stop_pick(now, a.get("build"), time.time(), said=her)
            except ValueError as exc:
                raise BadArgs(str(exc)) from None

        def stop_question(a: dict, c: dict) -> Optional[dict]:
            """D216: ONE card for one build, by the Core. None (no card) when there is nothing or more than one to stop:
            then the tool only says so. Only a chat turn asks (its ``keep``): never the tool route outside chat. Safe mode
            does not close it: a stop only narrows, as Builder's Stop does."""
            if not callable((c or {}).get("keep")):
                raise ValueError(building.STOP_ONLY_CHAT)
            how, b = stop_pick(a)
            if how != "one":
                return None
            q = building.stop_question(b)
            if callable((c or {}).get("notify")):
                q["notify"] = c["notify"]          # the card's id goes to the chat once it is raised
            return q

        def stop_build(a: dict, c: dict) -> Any:
            c = c or {}
            q = c.get("yes_for")
            if c.get("said_yes") is True and isinstance(q, dict) and q.get("kind") == building.STOP_KIND:
                # Her Yes was on the card for exactly this build: the question the Core made, never the model's words.
                build = str(q.get("build") or "")
                if not build or self.stop_build is None:
                    return building.stop_result(q, "no_toolsmith")
                try:
                    stopped = str(self.stop_build(build) or "")
                except Exception:  # noqa: BLE001 - the stop's own failure: said plainly, the model never retries it
                    stopped = "failed"
                audit = c.get("audit")
                if callable(audit):
                    try:
                        audit({"actor": "concierge", "action": "build_stop_from_chat", "build": build,
                               "stopped": stopped == "stopped"})
                    except Exception:  # noqa: BLE001 - the stop is done (it only narrows); the line is evidence
                        pass
                if stopped == "failed":
                    raise RuntimeError("the stop did not finish; Builder shows the build as it is now")
                self._listed.setdefault("stopped_now", set()).add(build)
                return building.stop_result(q, stopped)
            if c.get("said_yes") is True:
                raise ValueError(building.STOP_NOT_APPROVED)
            how, b = stop_pick(a)                    # no Yes: it only says what there is, and stops nothing
            if how == "none":
                return {"stopped": False, "changed": False, "said": building.STOP_NONE}
            if how == "kept":                        # D230: the only build running is the one she said to keep
                return {"stopped": False, "changed": False, "said": building.STOP_KEPT}
            if how == "spared":                      # D230: she named the build to keep and asked to stop nothing else
                return {"stopped": False, "changed": False, "said": building.STOP_SPARED}
            if how == "one":                         # one build and no card asked: never stopped without her Yes
                raise ValueError(building.STOP_NOT_APPROVED)
            return building.stop_which(b)            # D230: she is asked by each build's goal, never a code alone

        def open_flow(a: dict) -> Optional[dict]:
            """The connect flow under way for the thing she names (or its port), if any."""
            from ..connect.integrate import names_match
            try:
                found = self.connect().active() if self.connect is not None else []
            except Exception:  # noqa: BLE001 - can't read them: none is under way, so a new one asks first
                return None
            return next((r for r in found if names_match(str(a.get("what") or ""), r.get("what"))
                         or (a.get("port") is not None and str(a.get("port")) == str(r.get("port")))), None)

        def remember(a: dict, ctx: Any, line: str = "") -> None:
            """D229 round two: chat tried to connect this thing in this conversation (any outcome)."""
            what = a.get("what") if isinstance(a.get("what"), str) else ""
            try:
                self._memory().said(conversation(ctx), self.keep(what), line)
            except Exception:  # noqa: BLE001 - the turn's own guard still holds
                pass

        def not_her(a: dict, c: Any) -> bool:
            """D243 (D233's who asked): a turn the Core says is not from her own device starts nothing; a command or a
            folder starts only from a turn it says IS hers (a missing mark is not hers)."""
            mark = (c or {}).get("her_device") if isinstance(c, dict) else None
            return mark is False or (mark is not True and any(a.get(k) not in (None, "") for k in ("command", "folder")))

        def not_typed(a: dict, c: Any) -> str:
            """D243: a command or a folder is used only when she typed it herself in this message (``her_words``, set
            by the Core for her own device's turn), never one only the model wrote (X29: a model reply adds nothing).
            "" when it is fine; else the line to say: :data:`CONNECT_NOT_TYPED`, or (round 4) when she did type it
            but not last, :data:`CONNECT_PUT_LAST` for that kind."""
            mine = " ".join(str((c or {}).get("her_words") or "").split()) if isinstance(c, dict) else ""
            for k in ("command", "folder"):
                v = a.get(k)
                if v in (None, ""):
                    continue
                said = " ".join(str(v).split()).strip('"\'')
                fold = k == "folder" and os.name == "nt"
                if said and typed_whole(said, mine, fold):
                    continue
                if said and typed_whole(said, mine, fold, anywhere=True):
                    return CONNECT_PUT_LAST[k]
                return CONNECT_NOT_TYPED
            return ""

        def typed_whole(said: str, mine: str, fold: bool, anywhere: bool = False) -> bool:
            """D243 round 3: *said* is the END of what she typed: before it the start, a space, a quote, a backtick or
            a colon; after it only closing quotes or backticks, sentence marks, and then at most please, thanks or
            thank you, to the end of her message. So a command the model shortened ("whoami" for her "whoami /user")
            or one inside a longer word ("pythonista") is not hers. *anywhere* (round 4, only to choose the line she
            is told): a whole run anywhere in her message, ending at a space, a quote or a sentence mark."""
            if fold:
                said, mine = said.casefold(), mine.casefold()
            tail = r"[\"'`]*[.,!?;:]*(?:\s+(?i:please|thanks|thank you)[.,!?]*)*\s*$"
            if anywhere:
                tail = r"(?:$|[\s\"'`]|[.,!?;:](?:$|[\s\"'`]))"
            return re.search(r"(?:^|(?<=[\s\"'`:]))" + re.escape(said) + "(?=" + tail + ")", mine) is not None

        def connect_question(a: dict, _c: dict) -> Optional[dict]:
            """D226: a new flow asks first on its own card. A flow under way asks nothing here: its next step runs
            only after her Yes on that step's own card (the look, the company's model, the abilities, the install)."""
            self._listed["connect_called"] = True    # D229: asked before her Yes, so a No still blocks ask_toolsmith
            remember(a, _c)
            if open_flow(a) is not None:
                return None
            from ..names import name_problem, shown
            what = a.get("what").strip(" ") if isinstance(a.get("what"), str) else ""
            if name_problem(what):           # D223: the one rule; no card, and the flow says need_name in a plain line
                return None
            if not_her(a, _c) or not_typed(a, _c):      # D243: no card; connect_thing says why
                return None
            said = [f"{k}: " + self.keep(" ".join(str(a[k]).split())[:120])
                    for k in ("what", "port", "wants", "way", "command", "folder") if a.get(k) not in (None, "")]
            return {"kind": "core_change", "tool": CONNECT_TOOL, "arguments": said,
                    "title": f"May Toolsmith start connecting {shown(what)} to your bot?",
                    "what": ("Toolsmith looks in the store first. It asks your Yes again before it looks at it on this "
                             "computer, before it asks a company's model, and before anything is added."),
                    "why": "It starts changing what your bot can use, so it asks first."}

        def connect_thing(a: dict, _c: dict) -> Any:
            """D229: every result is a finished plain line (``said``) for the brain to say as given (``next``). A flow
            that failed, ended or was refused starts nothing else: ask_toolsmith refuses for the rest of this turn."""
            from ..connect.look import Refused as LookRefused
            from ..names import shown
            self._listed["connect_called"] = True
            if self.connect is None:
                return {"ok": False, "said": "Toolsmith is not part of this Core, so nothing was connected.",
                        "next": CONNECT_END}
            if not_her(a, _c):
                return {"ok": False, "outcome": "refused", "said": CONNECT_NOT_HER, "next": CONNECT_END}
            typed = not_typed(a, _c)
            if typed and open_flow(a) is None:          # "go on" takes the step of the flow she started
                return {"ok": False, "outcome": "refused", "said": typed, "next": CONNECT_END}
            out = connect_step(a)
            remember(a, _c, str(out.get("said") or ""))
            return out

        def connect_step(a: dict) -> dict:
            from ..connect.look import Refused as LookRefused
            from ..names import shown
            try:
                flows, under_way = self.connect(), open_flow(a)
                if under_way is not None and str(under_way.get("id")) in self._memory().aside():
                    # She set it aside in chat: only her own words naming it again take it on.
                    if not (text and connect_chat.thing_named(text, [str(under_way.get("what") or "")])
                            and not cancel_turn):
                        return {"ok": False, "outcome": "set_aside", "next": CONNECT_END,
                                "said": CONNECT_WAS_ASIDE.format(what=shown(under_way.get("what") or "it"))}
                    self._memory().take_back(str(under_way["id"]))
                pick = [str(x) for x in a.get("pick") or [] if isinstance(x, str)] or None
                more = {k: a[k] for k in ("command", "folder") if a.get(k) not in (None, "")}     # D243
                got = flows.advance(under_way["id"], pick) if under_way else flows.connect(
                    a.get("what"), a.get("port"), a.get("wants") or "", a.get("way") or "port", **more)
            except LookRefused as exc:
                return {"ok": False, "outcome": "refused", "said": exc.line, "next": CONNECT_END}
            except Exception as exc:  # noqa: BLE001 - its own plain line, never the error's words (they may hold a path)
                _log.warning("connect_thing stopped with %s", type(exc).__name__)
                what = " ".join(a.get("what").split())[:60] if isinstance(a.get("what"), str) else ""
                return {"ok": False, "outcome": "error", "next": CONNECT_END,
                        "said": CONNECT_BROKE.format(what=shown(what) if what else "it")}
            out = {"ok": got["outcome"] not in ("stopped", "ended", "not_yet"), "outcome": got["outcome"],
                   "said": got["line"] + (" Then tell me to go on." if got.get("card") else ""),
                   "next": CONNECT_WAIT if got.get("card") else CONNECT_END}
            if got.get("card"):
                out["card"] = {"title": got["card"]["title"], "lines": got["card"]["lines"]}
            if got.get("abilities"):
                out["abilities"] = got["abilities"]
            return out

        def stop_connecting(a: dict, c: dict) -> Any:
            """"cancel connecting ComfyUI": the flow under way that her words name (else the model's what; else the
            only one, when she said "connecting" and named none) is set aside in chat. It never answers a card: Flows
            has no end of its own yet, so its card stays on Your turn, where her No ends it."""
            from ..connect.integrate import names_match
            from ..names import shown
            try:
                found = [r for r in self.connect().active() or [] if isinstance(r, dict)]
            except Exception:  # noqa: BLE001
                found = []
            hits = [r for r in found if text and names_match(text, r.get("what"))]
            if not hits and isinstance(a.get("what"), str) and a["what"].strip():
                hits = [r for r in found if names_match(a["what"], r.get("what"))]
            if not hits and len(found) == 1 and not connect_chat.thing_named(text or "", self._things()):
                hits = found
            if not hits:
                return {"ok": False, "changed": False, "said": CONNECT_ASIDE_NONE}
            for r in hits:
                self._memory().set_aside(str(r.get("id")), str(r.get("what") or ""))
                remember({"what": r.get("what")}, c, CONNECT_ASIDE.format(what=shown(r.get("what") or "it")))
            names = " and ".join(shown(r.get("what") or "it") for r in hits)
            return {"ok": True, "changed": False, "said": CONNECT_ASIDE.format(what=names), "next": CONNECT_END}

        s = lambda props, req: {"type": "object", "properties": props, "required": req}  # noqa: E731
        connect_tool = [make(CONNECT_TOOL, "Connect something the owner already has to her bot, like \"connect my "
                             "ComfyUI\" or \"I want my bot to use the app on port 5000\". Call it again with the same "
                             "what when she says go on: each step waits for her Yes on its own card in Your turn.",
                             s({"what": {"type": "string", "description": "The thing's plain name, like ComfyUI."},
                                "port": {"type": "integer", "description": "Its port on this computer, if she said."},
                                "wants": {"type": "string", "description": "What she wants her bot to do with it."},
                                "way": {"type": "string", "enum": ["port", "command", "files"],
                                        "description": "command for a program she runs, files for its files; else "
                                                       "leave it out."},
                                "command": {"type": "string", "description": "The command that starts it, when she "
                                            "says it is a tool server (MCP) started by a command, like "
                                            "mcp-server-time. Exactly as she typed it."},
                                "folder": {"type": "string", "description": "The folder's whole path, for files, "
                                           "exactly as she typed it."},
                                "pick": {"type": "array", "items": {"type": "string"},
                                         "description": "Only the abilities she wants kept, by name, when she says."}},
                               ["what"]) | {"additionalProperties": False}, connect_thing, question=connect_question)] \
            if self.connect is not None and not cancel_turn and (asked is None or connect_turn or self._any_flow()) \
            else []
        stop_connect_tool = [make(STOP_CONNECTING, "Stop connecting something, when the owner says so, like \"cancel "
                                  "connecting ComfyUI\" or \"never mind the ComfyUI connection\". It adds nothing and "
                                  "answers no card.",
                                  s({"what": {"type": "string", "description": "The thing's name, if she said."}}, [])
                                  | {"additionalProperties": False}, stop_connecting)] \
            if self.connect is not None and (asked is None or cancel_turn) else []

        # D235: how to do anything on the Developer page. Her words pick the entry, in code (``howto.match``); the
        # model's "what" only when hers fit none (a follow-up like "and on the page?"). It reads and changes nothing.
        can = {CONNECT_TOOL: self.connect is not None, "add_tool_server": self.outside is not None,
               commands.TOOL: True, "ask_toolsmith": self.toolsmith is not None}

        def how_do_i(a: dict, _c: dict) -> Any:
            found = howto.match(her) if her else []
            if not found and isinstance(a.get("what"), str):
                found = howto.match(a["what"])
            return howto.answer(found, lambda name: can.get(name, False))
        how_tool = [make(HOW_DO_I, howto.WORDS, dict(howto.SCHEMA), how_do_i)] \
            if asked is None or howto.HOW.search(said or "") or asked & howto.NAMES else []
        stop_tool =[make(building.STOP_TOOL, building.STOP_WORDS, dict(building.STOP_SCHEMA), stop_build,
                          question=stop_question)] \
            if self.stop_build is not None and not cancel_turn and (
                asked is None or asked & building.STOP_ASKED
                or building.open_builds(self.build_status(), self.build_time())) else []
        persona_tool = [make(SET_PERSONA, "Change the bot's name, how it talks, how it says hello or its role, when the "
                             "owner asks, like \"call yourself Nova and be more cheerful\". Or switch to one of her "
                             "personalities by its name, like \"switch to the Beacon personality\".",
                             s({"name": {"type": "string", "description": "The new name, 1 to 40 characters."},
                                "tone": {"type": "string", "description": "How it talks, one short line."},
                                "greeting": {"type": "string", "description": "Its first line in a new chat."},
                                "role": {"type": "string", "description": "What it is for the owner, a few words."},
                                "personality": {"type": "string", "description": "The name of one of her personalities "
                                                "to switch to, alone."}}, [])
                             | {"additionalProperties": False}, set_persona, changes=True, question=persona_question)] \
            if asked is None or asked & PERSONA_WORDS else []
        idp ={"id": {"type": "string", "description": "The package id, as listed."}}
        skill_tool = [make(SKILL_VIEW, skills.VIEW_WORDS, skills.VIEW_SCHEMA, skill_view)] if self._skills() else []
        send_tool = [make(SEND_DOCUMENT, "Hand one of the owner's documents to an installed app that takes files, when "
                          "she asks, like \"add my warranty to Document search\" or \"turn my novel into a PDF\". The "
                          "document is one on her list or one in a folder she linked, by its name.",
                          s({"name": {"type": "string", "description": "The document's file name."},
                             "app": {"type": "string", "description": "The app's id, as listed."}}, ["name", "app"])
                          | {"additionalProperties": False}, send_document)] if self._can_send() else []
        pinned_tool = [make(READ_PINNED, "Read a document the owner pinned to this bot, one part at a time, whenever "
                            "she asks about it or wants work done on it. Start at part 1; each result says how many "
                            "parts there are and which is next. To reach the right place in a long one, give find "
                            "(a name, a phrase, \"Chapter 12\"): it answers which parts hold those words.",
                            s({"name": {"type": "string", "description": "The document's name, as listed."},
                               "part": {"type": "integer", "description": "Which part, from 1."},
                               "find": {"type": "string", "description": "Words to look for, instead of reading."}},
                              []) | {"additionalProperties": False}, read_pinned),
                       make(SHOW_PASSAGE, "Show the owner a passage of a document she pinned, highlighted where it is, with a "
                            "fix or a recommendation beside it. Use this for every fix you suggest in her writing: she makes "
                            "the change herself, and nothing in the file changes. The passage must be her exact words, copied "
                            "from read_pinned. Never write her text for her beyond the small fix you suggest.",
                            s({"name": {"type": "string", "description": "The document's name, as listed."},
                               "passage": {"type": "string", "description": "The exact words you mean, copied from the document."},
                               "suggestion": {"type": "string", "description": "The wording you suggest instead, or empty for a comment only."},
                               "why": {"type": "string", "description": "Why, in a sentence."},
                               "part": {"type": "integer", "description": "The part you read it in, if you know."}},
                              ["name", "passage"]) | {"additionalProperties": False}, show_passage)] if self._pinned_names() else []
        server_tools = [
            make("add_tool_server", "Add the owner's own MCP tool server by its web address, when she says something like "
                 "\"add my tool server at http://127.0.0.1:8000/mcp\", or by the command that starts it, like \"add this "
                 "MCP server: npx -y some-server\" (words split on spaces; a program path with spaces must be added "
                 "on the Developer page). BuildBot connects to it first and keeps it only if "
                 "it answers; its tools then show up for you. Never ask for a password or a key in chat: if it needs "
                 "one, the Developer page takes it.",
                 s({"name": {"type": "string", "description": "A short name for it."},
                    "address": {"type": "string", "description": "Its web address, starting with http:// or https://, "
                                "or the command that starts it, like npx -y some-server."}},
                   ["name", "address"]) | {"additionalProperties": False}, add_tool_server, changes=True,
                 question=server_question("add")),
            make("remove_tool_server", "Remove a tool server the owner added, and its tools.",
                 s({"name": {"type": "string", "description": "Its name or id, as listed."}}, ["name"])
                 | {"additionalProperties": False}, remove_tool_server, changes=True,
                 question=server_question("remove")),
            make("list_tool_servers", "List the tool servers the owner added, with how many tools each has.",
                 s({}, []), list_tool_servers),
        ] if self.outside is not None and (asked is None or asked & SERVER_WORDS) else []
        # D138: only when she added a desktop program, so no other bot spends a tool slot on it.
        open_tool = [make(programs.OPEN_TOOL, programs.OPEN_WORDS, programs.OPEN_SCHEMA,
                          lambda a, c: programs.open_tool(self.state, a, c),
                          question=lambda a, c: programs.open_question(self.state, a, c))] \
            if programs.has_desktop(self.state) else []
        from ..routines import chat as routine_chat       # Majordomo's routines (D169): only on a turn about a schedule
        routine_tools = routine_chat.tools(self.state, self.keep) if asked is None or asked & routine_chat.WORDS else []
        # D233: words that start like reading and would have been a connect turn start no build either: her reply says
        # how to ask for reading (READING_HOW), and a build here could only connect or read nothing
        toolsmith_tool = [] if connect_turn or cancel_turn or reading_blocked else [
            make("ask_toolsmith", "Ask Toolsmith for something new for this bot: books or knowledge for its library "
                 "(\"find books on gardening\"), or a new app or tool she does not have yet, in her words or by a "
                 "GitHub address (\"add an app for my plants\", \"add github.com/owner/repo\"), or a job no installed "
                 "tool can do. Toolsmith makes a plan and the owner says Yes or No on its card. It does not build or "
                 "try apps: after her Yes it adds what is in the Store or on her bot, and lists other apps worth a "
                 "look. Nothing is added without this tool. Never for something she already has and wants to use "
                 "with her bot. While a build "
                 "the owner asked for in this chat is still running, her new words are added to that build.",
                 s({"job": {"type": "string", "description": "What she wants, in the owner's words, with any "
                                                              "GitHub address as the owner gave it."},
                    "first": {"type": "boolean",
                              "description": "true only when the owner says this one comes first or wants a new "
                                             "build, like \"do this first\", \"instead\", \"this is more "
                                             "important\" or \"start a new one\". Otherwise leave it out."}},
                   ["job"]),
                 ask_toolsmith)]
        return skill_tool + send_tool + pinned_tool + server_tools + open_tool + persona_tool + routine_tools + stop_tool \
            + connect_tool + stop_connect_tool + how_tool + [
            make("list_installed", "List everything installed on this bot: apps, tools, pages and more, the "
                 "owner's own programs she added, and any build Toolsmith has under way, with each one's id, status and "
                 "what it does. It does not look through her computer.", s({}, []), list_installed),
            make("open_package", "Get the tools of one installed package by its id, to use them in this turn.",
                 s(idp, ["id"]), open_package),
            make("search_knowledge", "Search the owner's knowledge and documents on this computer. Its answer's "
                 "'indexed' says how much is indexed and searchable now, as the Knowledge page says it: use it when she "
                 "asks whether what was downloaded or added is indexed. " + ADD_DOCUMENTS,
                 s({"query": {"type": "string"}, "limit": {"type": "integer"}}, ["query"]), search_knowledge),
            make("checklist_add", "Put a reminder on the owner's Checklist (a 'Your turn' card with a Done tick), "
                 "only when the owner asks to be reminded of something or to tick off a step by hand, like \"remind me "
                 "to water the plants\". Never for answering a question, never for a command to run, and never "
                 "to add an app, a tool or a GitHub project: that is ask_toolsmith.",
                 s({"title": {"type": "string"}, "why": {"type": "string"},
                    "kind": {"type": "string", "enum": list(CHAT_STEP_KINDS)}},
                   ["title", "why"]) | {"additionalProperties": False}, checklist_add),
            *toolsmith_tool,
            make("read_app", "See what is on the page of an app on this computer (its headlines, lists, numbers "
                 "and links), to answer questions about it or summarize it. A stopped app is started first.",
                 s({**idp, "path": {"type": "string", "description": "Another page of it, like /news."}}, ["id"]),
                 read_app, question=lambda a, _c: apps.read_question(self._find, a)),
            make("open_app", "Open an app's own page in the owner's browser, in a new tab.", s(idp, ["id"]),
                 open_app),
            make("arrange_home", "Change the owner's Home page (her dashboard). add_app puts an installed app's own "
                 "page on Home as its own tile (\"put World Monitor on my dashboard\"); remove_app takes it off; "
                 "apps_as_pages shows every app's page on Home, apps_as_tiles only small tiles; pin, unpin, hide, "
                 "show, move (position: first, last or a number) and rename (name) work on any tile. Never for "
                 "installing something new: that is ask_toolsmith.",
                 s({"action": {"type": "string", "enum": list(HOME_ACTIONS)},
                    "tile": {"type": "string", "description": "The app or tile, in the owner's words or by id."},
                    "position": {"description": "For move: first, last, or a number from 1."},
                    "name": {"type": "string", "description": "For rename: the new name."}}, ["action"])
                 | {"additionalProperties": False}, arrange_home),
            make(commands.TOOL, commands.description(self.state), commands.SCHEMA,
                 lambda a, c: commands.run(self.state, a, c), question=lambda a, c: commands.question(self.state, a, c)),
        ]


__all__ = ["CONNECT_JOB", "CONNECT_NOT_A_BUILD", "CORE_TOOL_NAMES", "Concierge", "HOW_DO_I", "OPEN_IN_PROGRAM",
           "PERSONA_WORDS", "READ_PINNED", "SEND_DOCUMENT", "SET_PERSONA",
           "SHOW_PASSAGE", "SERVER_TOOL_NAMES", "SKILL_VIEW", "STOP_BUILD",
           "words"]
