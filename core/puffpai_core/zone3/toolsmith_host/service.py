r"""Toolsmith's host in the Core: the owner's Toolsmith routes, Toolsmith's process, and its token routes.

Toolsmith's loop (find, try, adopt, prove; its model calls) runs in its OWN
process (09 section 3, point 1; ``process.ProcessRunner``). This object is
the Core's side and runs in the Core process:

- **For the owner** (routes with access ``owner``): pick Toolsmith's model,
  plan (the Core starts Toolsmith's process to find apps and waits for the
  plan), the ONE Yes check, start (the Core starts Toolsmith's process for
  the build), the build and job views, "Try next app", and stop.
- **For Toolsmith's process** (routes with access ``toolsmith``, its token
  bound to one build, ``agent_*`` here): read its build, write its plan and
  its job status, read the Registry, read a page through ``toolsmith:search``,
  one model turn (local, or "lend and send": the Core screens, translates,
  screens the final body, checks the cap, adds the key and sends), the
  brain's JSON and answer, the try routes (download, Drawbridge check, run,
  start, log, write a file, end, add to the Package Manager), and Checklist
  steps. Nothing else: no route writes ``settings\``, the Bridge policy,
  consent records, providers or the audit log (X24).
- **Her ticks on the plan card** (lane I4b): an offer (an installed package one
  brain ask picked) is used for its job only when she ticked it on the plan
  card. :meth:`ToolsmithHost.use_offers` records that from her answer (the
  wizard's Yes step, or an owner route), before her Yes; :meth:`start` fixes it
  in the Yes record and the job reuses that package (its candidates go, so no
  try can be opened for it). No Toolsmith route writes it.
- **Her ticks** (D60): when she ticks Done on a step Toolsmith raised for a
  build, the Checklist tells this host (``Checklist.on_done``) and the Core
  writes ``ticked[<step id>]`` into that build's ``build.json`` with the step's
  fingerprint (``packages.plan_cover.step_sha``). Only that record lets the
  plan's Yes cover an adopted app's setup step; no Toolsmith route writes it.

- **Keys for the life of a build** (D68, lane I19a): her Yes (the plan card, a
  "Check again") borrows the build's keys from Archivist at once
  (:meth:`ToolsmithHost.take_keys`): the cloud model's key, and her GitHub key
  when one is saved and the vault is open. They are kept until the build's
  process ends, she locks the vault by hand, or 3 hours pass (X22), whichever
  is first; the idle lock does not end them (:meth:`ToolsmithHost.end_keys`).
  When the vault is locked at her Yes, the build view says ``keys.unlock`` and
  the Desktop asks for her PIN on the same card, then answers.

Everything Toolsmith sends is checked here (``store``, ``trials``), and a
missing part of another lane is the floor's answer (X26). When Toolsmith's
process ends, its token is revoked and what it left open is ended
(:meth:`ToolsmithHost._child_done`).
"""

from __future__ import annotations

import copy
import hashlib
import http.client
import json
import logging
import math
import os
import re
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from ...consent.store import CARD_LIFE_MAX, CARD_TTL, CHAT_PLAN_LIFE
from ...packages import plan_cover
from ...packages import store_index
from ...packages.store_index import FETCH_TIMEOUT_S
from .. import policy as bridge_rules
from ..toolsmith import agent as agent_mod, find as find_mod, programs, scout, shelves, tries as agent_tries
from ..toolsmith import make as agent_make, recommend
from ..toolsmith import held as held_words
from ..toolsmith.errors import BrainBusy,CloudError, CloudHeld, CloudOffline, CloudWaitVault, NotBuilt, Refused
from ..toolsmith.names import short_name
from ..toolsmith.knowledge import MAX_CALLS as AGENT_CALLS     # D249: the ask loop's calls in one plan run
from . import (address, broker, cloud_words, knowledge as knowledge_mod, open_tools, owner_apis, public_read, redact, sender,
               settings as settings_mod, setup_programs, store, store_phase, trials, try_box)
from .process import ProcessRunner
from .store_phase import FAILED as STORE_FAILED, FINAL as STORE_FINAL, NO_ANSWER as STORE_NO_ANSWER

logger = logging.getLogger(__name__)
DEFAULT_API = "http://127.0.0.1:8420"
STOPPED_LINE = "Toolsmith stopped before this job finished, so it is held. Check again to retry."
CRASHED_LINE = "Toolsmith stopped with an error before this job finished, so it is held. Check again to retry."
#: What stopped it, when Toolsmith's agent log says (lane I18a): the error's class name, never its message.
STOPPED_BY_LINE = "Toolsmith stopped before this job finished ({what}), so it is held. Check again to retry."
_CLASS = r"([A-Za-z_][A-Za-z0-9_]{0,59})"
_LEFT_RE = re.compile(r"^Toolsmith: job (\S{1,120}) " + re.escape(agent_mod.LEFT_MARK) + _CLASS + r"\s*$")
_CRASH_RE = re.compile(r"^Toolsmith stopped: " + _CLASS + r"\s*$")
_LOG_TAIL_BYTES = 256_000
NO_PLAN_LINE = "Toolsmith could not make a plan this time. Try again."
#: D242: the store's list is read before a plan only under Toolsmith's own search Yes (the store's host is on it), and
#: the plan waits for it at most the store page's own timeout, and never more than 10 seconds.
STORE_SUBJECT = "toolsmith:search"
STORE_WAIT_S = min(float(FETCH_TIMEOUT_S), 10.0)
#: A Yes from before her plan card said a cloud build reads public pages and tries other apps (D121).
AGAIN_OLDER_YES_LINE = "Your last Yes did not say Toolsmith may read public pages and try other apps."
AGAIN_NO_READ_YES_LINE = "Your last Yes to check again did not name the places this plan reads knowledge from."
#: Her GitHub key in the vault, named like Toolsmith's cloud keys (``toolsmith.<provider>``): used only on
#: api.github.com, for search and her own project list (D135), through the Bridge, never logged (lane I15). None saved:
#: searches go unkeyed and the list is not read.
GITHUB_KEY_NAME = "toolsmith.github"
GITHUB_API_HOST = "api.github.com"
GITHUB_PURPOSE = "GitHub search"
#: The only GitHub API paths the owner's key goes to, and only on a GET Toolsmith's own search asks to key: the
#: repository search, one repository's facts, and her own project list in exactly the shape below (D135). Any other
#: path (``/user/emails``, a repository's contents) and every try's read go without it (lane I15 fix).
_KEYED_PATHS = (re.compile(r"/search/repositories"),
                re.compile(r"/repos/(?!\.{1,2}/)[A-Za-z0-9_.-]{1,100}/(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}"))


_OWN_LISTS = {"/user/repos": re.compile(r"affiliation=owner&sort=updated&per_page=[0-9]{1,3}&page=[0-9]{1,2}"),
              "/user/starred": re.compile(r"per_page=[0-9]{1,3}&page=[0-9]{1,2}")}


def _github_api(url: Any) -> urllib.parse.SplitResult | None:
    """*url*'s parts when it is ``https://api.github.com`` (no port, no user part, no fragment)."""
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return None
    return parts if parts.scheme == "https" and parts.netloc.lower() == GITHUB_API_HOST and not parts.fragment else None


def own_list_url(url: Any) -> bool:
    """True only for a page of her own project list (D135, :data:`_OWN_LISTS`)."""
    parts = _github_api(url)
    want = _OWN_LISTS.get(parts.path) if parts else None
    return want is not None and want.fullmatch(parts.query) is not None


def github_keyed_url(url: Any, method: str = "GET") -> bool:
    """True only for a GET to ``https://api.github.com`` (no port, no user part) and one of :data:`_KEYED_PATHS`, or a
    page of her list; a ``/repos`` read with a query string goes without the key (lane I15 re-check)."""
    parts = _github_api(url) if method == "GET" else None
    if parts is None:
        return False
    search, repo = _KEYED_PATHS
    return bool(search.fullmatch(parts.path)) or (bool(repo.fullmatch(parts.path)) and not parts.query) or own_list_url(url)


#: /queries asks per job in one plan run (lane I15 fix): Toolsmith needs two (the brain's queries, then its
#: search queue); more would let it probe which names the screen holds.
QUERIES_PER_JOB = 3
SEARCH_HELD_LINE = ("That address held words BuildBot never sends (a name or a personal detail), so nothing was "
                    "sent.")
NOT_PLAIN_LINE = "That address is not in a plain form (an odd host, path or encoding), so nothing was sent."
#: /web: what a reader may ask for as its time limit (seconds), and the most it reads off a ``list`` row's file.
WEB_TIMEOUT_MIN_S, WEB_TIMEOUT_MAX_S = 1.0, 30.0
#: The only ``Accept`` values /web sends (what Toolsmith's own reads ask for): any other is dropped, never carried out.
WEB_ACCEPTS = frozenset({"application/json", "application/vnd.github+json"})
WEB_MAX_BYTES = 3_000_000
#: Her own web search keys (``sources.json`` rows ``web``, vault ``toolsmith.<id>``): a key's characters only, as
#: :data:`_GITHUB_KEY_SHAPE`. Six at least: some places give short keys. Lent per search while a plan is made, ended
#: at once, sent in the row's own header on its one host, never in an address.
WEB_KEY_NO_ROW_LINE = "That address can't use a search key, so nothing was sent."
WEB_KEY_NEEDED_LINE = "{name} needs your own key, and BuildBot can't use one right now, so nothing was sent."
WEB_KEY_REFUSED_LINE = "{name} did not accept your key, so it is off for this plan and nothing was sent."
WEB_KEY_NOT_NOW_LINE = ("A search key is used only while Toolsmith makes a plan, or builds on a cloud model after your "
                        "Yes, so nothing was sent.")
WEB_KEY_BRIDGE_LINE = "The Bridge is closed for {host}, so nothing was sent."
#: The APIs she added herself (``owner_apis``).
OWNER_API_NOT_NOW_LINE = ("An API you added is used only while Toolsmith makes a plan, or builds on a cloud model after "
                          "your Yes, so nothing was sent.")
OWNER_API_CANT_SEND_LINE = "BuildBot can't check that address before sending here, so nothing was sent."
OWNER_API_WORD_LINE = "Type a plain search word to test with, on one line."
OWNER_API_WORD_HELD_LINE = "That word holds a name or a personal detail BuildBot never sends, so nothing was sent."
OWNER_API_WORD_SHAPE_LINE = "That word can't go in this address, so nothing was sent. Try one plain word."
OWNER_API_NO_KEY_LINE = "{name} needs your key. Link it, and unlock your vault if it is locked, then press Test again."
OWNER_API_BAD_KEY_LINE = "That key has characters BuildBot won't send. Link it again."
OWNER_API_KEY_SAID_NO_LINE = "{name} did not accept your key ({status}). Check the key and where it goes."
OWNER_API_SAID_NO_LINE = "{name} answered {status}, so there are no results to read."
OWNER_API_NO_READ_LINE = "It answered, but Toolsmith can't read results from it. Name the fields, or remove it."
OWNER_API_READ_LINE = "It works. Toolsmith read {count} from {name}."
OWNER_API_TEST_WORDS = 80
WEB_KEY_NO_MORE = (401, 403, 422)                  # the place said no to the key: no second send on this plan
_WEB_KEY_SHAPE = re.compile(r"[A-Za-z0-9\-._~+/]{6,255}=*")
#: A GitHub key as the Core will put it in a header: RFC 6750 token characters only (letters, digits and
#: ``- . _ ~ + /``, then ``=`` padding), 20 to 255 of them, and nothing else anywhere: no space, no newline, no
#: control or non-ASCII character, not even at the ends (lane I15 fix: a newline made http.client raise with the
#: key in its message).
_GITHUB_KEY_SHAPE = re.compile(r"[A-Za-z0-9\-._~+/]{20,255}=*")


def github_key_ok(key: Any) -> bool:
    """True when *key* has a usable key's strict shape (:data:`_GITHUB_KEY_SHAPE`)."""
    return isinstance(key, str) and len(key) <= 255 and _GITHUB_KEY_SHAPE.fullmatch(key) is not None


def web_key_ok(key: Any) -> bool:
    """True when *key* has a usable web search key's strict shape (:data:`_WEB_KEY_SHAPE`)."""
    return isinstance(key, str) and len(key) <= 255 and _WEB_KEY_SHAPE.fullmatch(key) is not None


def _web_purpose(row: dict) -> str:
    return f"{row.get('short') or 'web'} search"


def _timeout_s(value: Any) -> float | None:
    """A reader's time limit for one /web read, between the two limits; anything else: the Core's own."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return max(WEB_TIMEOUT_MIN_S, min(float(value), WEB_TIMEOUT_MAX_S))


MAX_REQUEST_BYTES = sender.MAX_BODY_BYTES
STEP_KINDS = ("run_command", "open_url", "enter_secret", "plug_in", "confirm")
PAUSED_LINE = "BuildBot is in safe mode: {why} Restart BuildBot to leave it."
CANT_TELL = "BuildBot could not tell whether it is in safe mode."
NO_CLOUD_YES_LINE = ("You picked {company} for Toolsmith, but BuildBot has no Yes from you on record for it, so "
                     "nothing was sent. Pick {company} again in Settings and say yes, or let Toolsmith use this "
                     "computer.")


#: "Check again" (lane I18e): its plain lines.
AGAIN_NO_YES_LINE = "This build has not started yet, so there is nothing to check again."
AGAIN_RUNNING_LINE = "Toolsmith is already working on this build. Check again once it stops."
AGAIN_NOTHING_LINE = "Every job of this build has ended, so there is nothing to check again."
#: D231: Check again on the default path (tries frozen): nothing is tried, so nothing new to recommend is said plainly.
AGAIN_NOTHING_TO_RECOMMEND_LINE = ("Toolsmith found nothing new to recommend for this job. To add a project you know, "
                                   "give its github.com address, or ask for something new in other words.")
AGAIN_NOTHING_NEW_LINE = ("Nothing new to try for this job. Paste a GitHub address, or ask Toolsmith to look again "
                          "with other words.")
AGAIN_VAULT_LINE = "Unlock your vault first. Toolsmith needs its cloud key from your vault to check again."
AGAIN_NOT_YOURS_LINE = "That Yes is not for checking this build again."
AGAIN_GONE_LINE = "Your Yes to check again is not there any more. Check again to ask once more."
AGAIN_NOT_STARTED_LINE = "Toolsmith could not start again ({why}), so this job is held. Check again to retry."
AGAIN_SAY = "You asked to check again: Toolsmith tries this job's apps once more."
#: D231 (fourth round): Check again with tries off (as BuildBot ships): nothing is tried.
AGAIN_SAY_FROZEN = "You asked to check again: Toolsmith looks again for this job, and nothing is downloaded or run."
AGAIN_TITLE = "Check again?"
AGAIN_TERMS_CHANGED_LINE = "Toolsmith's model or its cost cap changed after the last card, so this card asks again."
#: D212: her Stop on one build (the words live in ``store``).
OWNER_STOPPED_LINE = store.OWNER_STOPPED_LINE
OWNER_STOPPED_CARD_LINE = store.OWNER_STOPPED_CARD_LINE
OWNER_STOPPED_ENDED_LINE = "This build had already ended, so nothing was stopped."


#: How long the plan's card waits for the model-needs ask (lane I17) before it goes on without a model offer.
MODEL_NEEDS_WAIT_S = 30.0


#: How long her Yes on a plan card keeps counting as live, for the start that follows it (D153). Without it, a Yes that
#: came past her idle setting could lock the vault just before the build borrows its keys.
CARD_YES_S = 60.0


#: D182: what the Core says when this computer's model did not answer a build's ask (Toolsmith asks again).
BRAIN_BUSY_LINE = "Your bot's brain did not answer in time."
#: D182: how long after Toolsmith's process last wrote to the Core a build still counts as working (the vault's idle
#: timer waits while it works). A step that runs longer than this (a long download) is covered by D153's hold.
WORK_QUIET_S = 15 * 60.0
#: D182: the job states that are Toolsmith's own work, not a wait on the owner.
WORKING_STATES = ("planned", "building")


def _brain_busy(exc: BaseException) -> BrainBusy | None:
    """D182: a BrainError from this computer's model that may answer later (slow, busy, loading or not reachable) as the
    typed ``brain_busy`` answer Toolsmith asks again on. Anything else (a refusal, no model, no privacy gate): None."""
    if type(exc).__name__ != "BrainError" or getattr(exc, "retry", False) is not True:
        return None
    logger.warning("the brain did not answer Toolsmith (%s)", str(getattr(exc, "code", "") or "error")[:40])
    return BrainBusy(str(getattr(exc, "code", "") or "error")[:40], BRAIN_BUSY_LINE)


def _process_alive(child: Any) -> bool:
    """Is this Toolsmith process itself still running (D153)? A runner with no ``ended`` says it by ``wait``."""
    ended = getattr(child, "ended", None)
    return not ended() if callable(ended) else not child.wait(0)


class Paused(Refused):
    """Toolsmith is paused (safe mode): every plan, start and agent route says so (409 ``refused``)."""


class ToolsmithHost:
    """The service the Core API's ``toolsmith`` group calls."""

    def __init__(self, state: Path | str, ports: Any, registry: Any = None, tokens: Any = None, *,
                 runner: Any = None, api: str | Callable[[], str] = DEFAULT_API,
                 provider_dirs: list[Path] | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self.state = Path(state)
        self.ports, self.registry, self.tokens = ports, registry, tokens
        self.store = store.Builds(self.state)
        self.trials = trials.Trials(self)
        self.knowledge = knowledge_mod.Fetcher(self)
        self.store_phase = store_phase.StorePhase(self)     # ticked store apps, added before the build (lane I16)
        self.runner = runner or ProcessRunner(api, self.state / "logs" / "toolsmith")
        self.provider_dirs = provider_dirs
        self.sleep = sleep
        self._lock = threading.RLock()
        self._next: set[str] = set()
        self._store_cards: dict[str, dict[str, dict]] = {}   # the store apps the goal's conversation asked for (D152)
        self._stopping = False
        self._paused = ""                          # safe mode's reason, plain words ("" = not paused)
        self._children: dict[str, Any] = {}
        self._senders: dict[str, sender.FrontierSender] = {}
        self._opaque = sender.OpaqueRecord()        # the company items the Core received (09 section 4)
        self._ledgers: dict[str, sender.Ledger] = {}
        self._steps: dict[str, set[str]] = {}
        self._hidden: dict[str, str] = {}
        self._queries_asked: dict[str, int] = {}   # /queries asks per build in this plan run (lane I15 fix)
        self._searches: dict[str, int] = {}        # D249: the ask loop's searches per build in this plan run
        self._asks: dict[str, str] = {}            # D249: her chat message for the ask loop, in memory only, while planning
        self._words: dict[str, dict] = {}          # D241: who answered this plan run's search word and topic asks
        self._needs: dict[str, threading.Thread] = {}   # the model-needs ask per build being planned (lane I17)
        self._launch_failed: dict[str, str] = {}         # why a build's last launch did not start (lane I17 fix)
        self._owner_stops: set[str] = set()              # D212: builds she stopped; no Toolsmith step runs for them
        self.box_sweep = threading.Event()               # D212: set when no start sweep is running (a try waits on it)
        self.box_sweep.set()
        self._again_busy: set[str] = set()               # builds a "Check again" is starting now (lane I18e)
        self._gh_leases: dict[str, str] = {}             # build id -> its GitHub key lease, for the build (D68)
        self._cards_out: dict[str, float] = {}           # build id -> until when its plan card counts as live (D153)
        self._heard: dict[str, float] = {}               # build id -> when its process last wrote a job status (D182)
        self._job_states: dict[str, dict[str, str]] = {}  # build id -> {job: its last state}, this run (D182)
        self._auto_starts: dict[str, threading.Thread] = {}  # build id -> the start after her last card's answer (D189)
        self._now: Callable[[], float] = time.monotonic
        self.cards: list[dict] = []                # what the Core tells her (safe mode, a stopped try)
        if hasattr(ports, "toolsmith"):
            ports.toolsmith = self                 # the ports' safe-mode fallback pauses this host too
        self._hook_caretaker()
        on_granted = getattr(getattr(ports, "consent", None), "on_granted", None)
        if callable(on_granted):
            on_granted(self._granted)              # her plan Yes fixes the offers she ticked (lane I4b)
        on_answer = getattr(getattr(ports, "consent", None), "on_answer", None)
        if callable(on_answer):
            on_answer(self._answered)              # her No on a plan card ends that build (lane I6b)
        self._hook_packages()
        hooks = getattr(getattr(ports, "checklist", None), "on_done", None)
        if isinstance(hooks, list):
            hooks.append(self._ticked)             # her Done on a build step, recorded by the Core (D60)
        self._forget_her_words()

    def _forget_her_words(self) -> None:
        """D233 (reading form): a build kept by an earlier version may still hold her raw chat message (``her_words``).
        It is taken out of every build file once, at start. Never raises."""
        try:
            olds = [b["id"] for b in self.store.all() if isinstance(b, dict) and "her_words" in b]
        except Exception as exc:  # noqa: BLE001 - an unreadable store is read (and said) elsewhere
            logger.info("builds not read for her_words: %s", type(exc).__name__)
            return
        for bid in olds:
            try:
                self.store.change(bid, lambda x: x.pop("her_words", None))
            except Exception as exc:  # noqa: BLE001
                logger.warning("her_words not taken out of build %s: %s", bid, type(exc).__name__)

    # -- settings and providers -------------------------------------------------

    def settings(self) -> dict:
        return settings_mod.read(self.state)

    def providers(self) -> dict[str, dict]:
        if self.provider_dirs is not None:                  # tests: folders of provider manifests
            return sender.load_providers(*self.provider_dirs)
        # The running Core: installed provider packages only, through the Core's one manifest reader
        # (never a puffpai.json in packages\ itself: a try's download lives there too).
        read = getattr(getattr(self.ports, "steward", None), "read_manifest", None)
        if not callable(read):
            from ...packages import manifest as manifest_mod
            from ...packages.installs import Installs
            installs = Installs(self.state)
            read = lambda i: manifest_mod.read_installed(self.registry, installs, i)   # noqa: E731
        return sender.installed_providers(self.registry, read)

    @staticmethod
    def _cloud_for(b: dict, st: dict) -> bool:
        """Cloud only when she chose it now AND this build was planned (and said yes to) with that provider."""
        rec = b.get("model") or {}
        return (st.get("where") == "cloud" and rec.get("where") == "cloud"
                and rec.get("provider") == st.get("provider"))

    def _local_goal(self) -> dict:
        """``Ports.local_goal`` (D154). Ports with none (a test double): {}, so a local build walks its plan as it did."""
        fn = getattr(self.ports, "local_goal", None)
        try:
            got = fn() if callable(fn) else {}
        except Exception:  # noqa: BLE001 - can't tell: the walk down the plan
            return {}
        return got if isinstance(got, dict) else {}

    def looks_after_yes(self, b: dict, st: dict) -> bool:
        """After her Yes this build looks further than its plan: a cloud build (D121), or a local one (D154). Never while
        find-and-try is frozen (D231): looking further is finding apps to try."""
        if not recommend.tries_on(st):
            return False
        return self._cloud_for(b, st) or (st.get("where") != "cloud" and bool(self._local_goal().get("makes")))

    @staticmethod
    def _plan_choice(st: dict) -> dict:
        """D231: the model choice a new plan is made with. While find-and-try is frozen, this computer's model: nothing of a
        build needs a company model (it searches, reads READMEs and recommends; no try, no make, no cloud spend). Her
        Toolsmith setting itself is unchanged (a connect flow still uses her company, D226)."""
        if recommend.tries_on(st):
            return st
        return {**{k: v for k, v in st.items() if k not in ("provider", "model", "cost_cap_usd", "consent")},
                "where": "local"}

    def _company(self, st: dict) -> str:
        prov = self.providers().get(str(st.get("provider") or "")) or {}
        return str((prov.get("toolsmith_model") or {}).get("company") or st.get("provider") or "")

    def choose(self, body: dict, by: str = "owner") -> dict:
        """The owner's pick for Toolsmith's model (wizard step 5 or Settings).

        A company: her Yes to its consent sentence is recorded as the Bridge's ``cloud`` Yes (only its own model
        hosts, only while a build runs), before the setting says cloud; no record, no cloud. This computer: every
        cloud Yes is taken back and toolsmith:cloud closes."""
        if body.get("where") != "cloud":
            self._cloud_consent(None)
            return settings_mod.write(self.state, {"where": "local"})
        prov = self.providers().get(str(body.get("provider") or ""))
        if prov is None:
            raise ValueError("There is no such provider for Toolsmith.")
        problems = sender.provider_problems(prov)
        if problems:
            raise ValueError(problems[0])
        tm = prov["toolsmith_model"]
        model = str(body.get("model") or tm.get("default_model") or "")
        if model not in [m["id"] for m in tm["models"]]:
            raise ValueError(f"Pick one of {tm['company']}'s models.")
        if body.get("consent_sha") != sender.consent_sha(prov):
            raise ValueError(f"Read what Toolsmith sends to {tm['company']} and say yes to that sentence first.")
        try:
            cap = float(body.get("cost_cap_usd", tm["cost_cap"]["per_build_usd"]))
        except (TypeError, ValueError):
            raise ValueError("The cost cap is a number of dollars.") from None
        if not cap >= 0:
            raise ValueError("The cost cap is a number of dollars.")
        listed = sender.known_hosts().get(str(tm["company"]), [])
        self._cloud_consent(prov["id"], [h for h in tm["hosts"] if h in listed], body["consent_sha"], by,
                            company=str(tm["company"]))
        return settings_mod.write(self.state, {
            "where": "cloud", "provider": prov["id"], "model": model, "cost_cap_usd": cap,
            "consent": {"sha": body["consent_sha"], "at": settings_mod.now(), "by": by}})

    def _cloud_consent(self, provider: str | None, hosts: list[str] | None = None, consent_sha: str = "",
                       by: str = "owner", company: str = "") -> None:
        """Her cloud Yes on the Bridge (``Ports.cloud_yes``), or every cloud Yes taken back (*provider* None).
        Ports without these calls (a test double) record nothing. A Yes that can't be recorded refuses the
        choice, so the setting never says cloud without it; taking back that fails is logged (this computer
        is used either way)."""
        if provider is None:
            off = getattr(self.ports, "cloud_off", None)
            if callable(off):
                try:
                    off()
                except Exception:  # noqa: BLE001 - local is used whatever the Bridge says
                    logger.exception("cloud Yes not taken back")
            return
        yes = getattr(self.ports, "cloud_yes", None)
        if not callable(yes):
            return
        if not hosts:
            raise ValueError(f"{company or 'That company'} has no host on the Core's known list, so Toolsmith "
                             "can't use it.")
        try:
            yes(provider, list(hosts), consent_sha, by=by or "owner")
        except Exception as exc:  # noqa: BLE001 - no record means no cloud: said plainly
            why = str(getattr(exc, "message", "") or exc).strip().rstrip(".")
            self._cloud_consent(None)                  # what the line says: this computer, nothing half kept
            settings_mod.write(self.state, {"where": "local"})
            raise ValueError(f"BuildBot could not keep your Yes for {company or 'that company'}"
                             + (f" ({why})" if why else "") + ", so Toolsmith keeps using this computer.") from None

    def _consent_changed(self, st: dict) -> str:
        """Why her saved cloud Yes no longer covers what is sent (``sender.consent_change``). "" on a bot with no
        saved cloud Yes, or with a Yes for this very sentence."""
        prov = self.providers().get(str(st.get("provider") or "")) if st.get("where") == "cloud" else None
        return sender.consent_change(prov, (st.get("consent") or {}).get("sha")) if prov else ""

    def _companies(self) -> dict[str, str]:
        """Each installed provider's company name, by its id. Can't read them: {} (the id is said instead)."""
        try:
            return {pid: str((p.get("toolsmith_model") or {}).get("company") or pid) for pid, p in self.providers().items()}
        except Exception:  # noqa: BLE001 - only words on a page
            return {}

    def model_said(self, b: dict, st: dict, companies: dict[str, str]) -> dict:
        """D209: the model this build was planned with (its own record), and the one it uses now (``_cloud_for``,
        unchanged), so the pages can say why a key saved later does not move it. Only reads."""
        rec = b.get("model") if isinstance(b.get("model"), dict) else {}
        name = lambda pid: companies.get(str(pid or "")) or str(pid or "")   # noqa: E731
        planned = {"where": "cloud", "provider": rec.get("provider"), "company": name(rec.get("provider"))} \
            if rec.get("where") == "cloud" else {"where": "local"}
        uses = {"where": "cloud", "provider": st.get("provider"), "company": name(st.get("provider")),
                "cost_cap_usd": st.get("cost_cap_usd")} if self._cloud_for(b, st) else {"where": "local"}
        return {"planned_with": planned, "uses": uses}

    def status(self) -> dict:
        st = self.settings()
        companies = self._companies()
        out = {"where": st["where"], "builds": [dict(self._summary(b), **self.model_said(b, st, companies))
                                                for b in self.store.all()],
               # D231: False while find-and-try is frozen, so a new build is planned on this computer whatever is picked
               "tries": recommend.tries_on(st)}
        if st["where"] == "cloud":
            out.update(provider=st["provider"], model=st.get("model"), cost_cap_usd=st["cost_cap_usd"],
                       company=self._company(st))
            changed = self._consent_changed(st)
            if changed:
                out["consent_changed"] = changed       # Settings says why it asks again (D118); never on a new bot
        return out

    def _settled(self, b: dict) -> dict:
        """D160: a fetch whose process is gone (the Core was stopped hard, so ``_child_done`` never ran) ends now with its plain
        line, so it stops saying it is reading and Check again can read the rest."""
        run = b.get("knowledge_run")
        if not isinstance(run, dict) or run.get("state") != "fetching":
            return b
        with self._lock:
            busy = b["id"] in self._again_busy
        if busy or self.running(b["id"]):
            return b
        with self.knowledge._lock(b["id"]):
            self.store.change(b["id"], knowledge_mod.end_unfinished)
        return self.store.read(b["id"]) or b

    def _summary(self, b: dict) -> dict:
        b = self._settled(b)
        return {"id": b["id"], "goal": b["goal"], "created_at": b["created_at"], "books_only": bool(b.get("books_only")),
                "jobs": [{"id": j["id"], "name": j["name"], "status": store.job_status(b, j),
                          **({"library": True} if store.library_job(j) else {})} for j in b["jobs"]],
                "library": knowledge_mod.progress(b),         # the knowledge fetch, for Home (lane I19b)
                **({"stopped": {k: b["stopped"].get(k) for k in ("by", "at", "started")}}
                   if isinstance(b.get("stopped"), dict) else {})}   # D212: she stopped it, and when

    # -- plan, Yes, start (the owner) ------------------------------------------------

    def plan(self, goal: str, jobs: Any = None, words: str = "", from_build: str = "", this_computer: bool = False) -> dict:
        """Toolsmith's process finds apps for every job; the Core keeps the plan and asks ONE Yes. D231: while tries are
        frozen, a job that is her own GitHub address (her words through an owner route: Apps > Add, Builder's Ask for
        something new, ``puffpai build``) is added as ``puffpai add <git url>`` adds it (:meth:`her_repo`), never planned.
        *words*: what she typed. The address and the reading subjects are read from them only, never from *goal* (D233,
        fourth round); a page's ``pasted`` address counts only when no words came. *from_build*: a re-plan of that build
        (:meth:`_replan`): nothing is read, its subjects are kept. D245 (the owner, 11-24: "Yes, plan locally"): a locked
        vault never stops a plan: this computer's model chooses the words and the card says why and how to use her company
        model (D241's line). *this_computer*: her pick of this computer's model, kept on the build."""
        self._refuse_if_paused()
        if from_build:
            return self._replan(goal, jobs, str(from_build), this_computer)
        if not recommend.tries_on(self.settings()):
            text = str(words or "")                # D233 (fourth round): only what she typed, never a goal
            if text:
                found = recommend.repo_in(text)
            else:
                pasted = [u for j in (jobs if isinstance(jobs, list) else []) if isinstance(j, dict)
                          for u in (j.get("pasted") if isinstance(j.get("pasted"), list) else [])]
                found = recommend.repo_in(" ".join(str(u) for u in pasted))
            if len(found) > 1:
                return {"repo_add": True, "ok": False, "line": recommend.TWO_REPOS_LINE}
            if found:
                return self.her_repo(found[0], text, by="owner")
        # D233 (reading form): what this build reads is decided now, from her own typed text (Builder, Apps > Add,
        # /build: *words*), and only the subjects are kept, never her text. A job with a
        # GitHub address (the GitHub route's "Add <repo> from GitHub") reads nothing.
        pasted = any(isinstance(j, dict) and j.get("pasted") for j in (jobs if isinstance(jobs, list) else []))
        hers = str(words or "")[:2000]             # D233 (fourth round): her typed words only, never a goal
        said = knowledge_mod.not_toolsmith_line(hers) if hers else ""
        if said:                                   # D248: "hello", "pull up the lease": one plain sentence, no plan
            return {"asked_nothing": True, "ok": False, "line": said, "error": said}
        subjects, dropped = ([], False) if pasted else self.her_subjects(hers)
        # D249: her typed ask goes to Toolsmith's ask loop: its model decides reading or apps. Kept for when no model
        # answers: only the screened phrases of her words (``read_fallback``), never her words.
        reading = self.agent_fields(hers) if hers and not pasted else None
        left: list[str] = []
        if not jobs:
            split, left = self.her_jobs(hers)      # D242: one job per thing her words ask for (none or one: as before)
            jobs = split or jobs
        new = self.draft(goal, jobs)["id"]
        self.store.change(new, lambda x: x.update({"asked_as": "app", "read_subjects": subjects,
                                                   **({"words_local": True} if this_computer else {}),   # D245
                                                   **({"asks_left": left} if left else {}),
                                                   **({"read_dropped": True} if dropped else {}), **(reading or {})}))
        if reading:
            self.hold_ask(new, hers)                   # D251: her typed ask, in memory only while it plans, as chat's
        self._replace_same_goal(new)
        return self.plan_build(new)

    def _her_screen(self) -> Any:
        """D233 (fourth round): the screen a subject of her words passes BEFORE it is stored: the household and the
        outbound privacy screen (no screen, or the household can't be read: none kept, fail closed)."""
        screen = getattr(self.ports, "screen_outbound", None)
        household = self._household()

        def ok(subject: str) -> bool:
            if not callable(screen) or household is None:
                return False
            return knowledge_mod.clean_topics([subject], screen, household=household) == [subject]
        return ok

    def her_subjects(self, text: Any) -> tuple[list[str], bool]:
        """D233 (fourth round): the subjects her own typed words ask to read, screened BEFORE they are stored
        (:meth:`_her_screen`). ``(subjects, dropped)``: *dropped* is True when the form matched but nothing was kept, so
        her card says she should use plain words."""
        return knowledge_mod.reading_form(text, self._her_screen())

    def her_jobs(self, text: Any) -> tuple[list[dict], list[str]]:
        """D242: ``(jobs, left)``: one job per thing her own typed words ask for (``interpret.her_asks``), the first
        ``interpret.SHORT_GOAL_JOBS`` of them, and *left*, the rest in her own piece's words, said on the card (D84:
        nothing dropped quietly). Every piece, planned or left, is screened BEFORE it is stored, as her subjects are (a
        hidden character, flagged words, a household name, or text the outbound privacy screen would change).
        ``([], [])`` (the plan is made as before) for one thing, a reading ask, a GitHub address, or when any piece fails
        the screen or the screen or the household can't be read."""
        from . import interpret
        from ..text_rules import has_hidden, owner_text_flag
        jobs = interpret.her_asks(text)
        screen = getattr(self.ports, "screen_outbound", None)
        household = self._household()
        if len(jobs) < 2 or not callable(screen) or household is None:
            return [], []
        names = knowledge_mod.name_words(household)
        for j in jobs:
            for t in (j["name"], j["does"], *j.get("subject", [])):
                try:
                    if has_hidden(t) or owner_text_flag(t) or (names and knowledge_mod.names_a_household_name(t, names)) \
                            or screen(t) != t:
                        return [], []
                except Exception:  # noqa: BLE001 - no screen: nothing of her words is kept
                    return [], []
        cap = interpret.SHORT_GOAL_JOBS
        return jobs[:cap], [j["does"][:80] for j in jobs[cap:]]

    def hold_ask(self, build_id: str, text: Any) -> None:
        """D249: her own chat message, for Toolsmith's ask loop of this build only: kept in memory while it plans, never
        on the build (D233), gone when its plan is in."""
        if isinstance(text, str) and text.strip():
            with self._lock:
                self._asks[str(build_id)] = text[:2000]

    def agent_fields(self, text: Any) -> dict:
        """D249: the marks of an ask for Toolsmith's ask loop (``agent_ask``), and what its fallback reads when no model
        answers: when the word rule reads her words as a reading ask (:meth:`her_reading`, which also refuses personal,
        live and thing words), their screened subjects and the catalog tags they bring; else none. Its model decides
        reading or apps; nothing here routes an ask a model answers."""
        got = self.her_reading(text) or {}
        return {"agent_ask": True, "read_fallback": got.get("read_subjects") or got.get("read_fallback") or [],
                **({"read_rule": True} if got else {}),
                # D251: the screen dropped a phrase of her own words (an address, a household name, a personal detail),
                # so her company is sent none of this ask (``cloud_words.ask_of``)
                **({"agent_held": True} if got.get("read_dropped") else {}),
                **{k: got[k] for k in ("read_prep", "read_tags", "read_dropped") if k in got}}

    def her_reading(self, text: Any) -> dict | None:
        """D239: her own typed words are a library ask (``knowledge.library_ask``): a reading-only build (``books_only``,
        ``read_ask``: no app, store app or GitHub project is looked for; the knowledge sources are always asked). Its
        fields, or None (no library ask: the build plans exactly as before). Topics: her subjects in the form when every
        clause is in it (her words without the destination), else the brain's, else ``read_fallback``: the phrases of her
        words with no model (``knowledge.fallback_topics``). Every subject and phrase is screened exactly as a subject of
        the form is (``topic_problem`` and the word limit, then :meth:`_her_screen`) BEFORE it is stored; a leading
        "the", "a" or "an" is taken off. Stored: only the kept topics, the reading-only marks and the catalog tags those
        topics bring. Never her message. D248: her list ("<ask>: a, b, c") is read as it is: its phrases are the topics
        (``read_listed``: no model is asked to choose others)."""
        ok, rest = knowledge_mod.library_ask(text)
        if not ok:
            return None
        is_list = bool(knowledge_mod.listed(text)[1])
        subjects, dropped = self.her_subjects(rest) if knowledge_mod.only_reading(rest) and not is_list else ([], False)
        subjects = knowledge_mod.merged_subjects([knowledge_mod.no_article(t) for t in subjects])
        keep = self._her_screen()
        found = [] if subjects or dropped else knowledge_mod.listed_topics(rest) if is_list \
            else knowledge_mod.fallback_topics(rest)
        # each phrase screened whole at its full length, exactly as a subject of the form is (its shape and word limit,
        # then the household and privacy screen): one that fails is dropped whole, never repaired into a shorter one
        fallback = [t for t in found if not knowledge_mod.topic_problem(t) and keep(t)]
        # how much of her words was dropped for a screen reason: a URL or an email, a failed phrase, a failed subject
        left = len(knowledge_mod._ADDRESS.findall(rest)) + len(found) - len(fallback) + int(bool(dropped))
        topics = subjects or fallback
        tags, prep = knowledge_mod.reading_tags(", ".join(topics), topics)
        # anything dropped: no brain is asked for topics (her words held something that may not be sent)
        return {"books_only": True, "read_ask": True, "read_subjects": subjects, "read_fallback": fallback,
                "read_prep": prep, "read_tags": tags, **({"read_dropped": left} if left else {}),
                **({"read_listed": True} if is_list and fallback and not subjects else {})}

    def _replan(self, goal: str, jobs: Any, old_id: str, this_computer: bool = False) -> dict:
        """D233 (fourth round): a re-plan of a build she already has ("Let it go online and look again"). Its goal is the
        old build's, which in chat is the model's job text, so nothing is read from it: no subject and no GitHub address.
        The new build keeps exactly what the old one kept (``read_subjects``, and its mark: a chat or app build stays one,
        the setup wizard's own build stays the wizard's). No build of that id: no subjects at all."""
        old = self.store.read(old_id) if store._ID.match(old_id) else None
        wizard = old is not None and not old.get("chat") and old.get("asked_as") != "app" and not old.get("books_only")
        if wizard and str(old.get("goal") or "").strip():
            # D233 (setup re-plan): a setup build's goal changes only through the wizard's own routes, so a re-plan
            # keeps the old goal and the topics it read, whatever goal the body sent
            goal = str(old["goal"])
        new = self.draft(goal, jobs)["id"]
        if this_computer:                              # D245: her pick, kept: this plan sends her company nothing
            self.store.change(new, lambda x: x.update(words_local=True))
        if old is None or not cloud_words.hers(old):
            # D241 (X31): a re-plan of a build whose goal she did not type herself (or of none) is still not hers, so it
            # never asks her company model. D245 round 4: one that was no chat build is said as such (``not_seen``).
            seen = {} if old is not None and isinstance(old.get("chat"), dict) else {"not_seen": True}
            self.store.change(new, lambda x: x.update(not_hers=True, **seen))
        if wizard:
            topics = (old.get("knowledge_plan") or {}).get("topics") if isinstance(old.get("knowledge_plan"), dict) \
                else None
            if isinstance(topics, list) and topics:
                kept_topics = [str(t) for t in topics if isinstance(t, str)]
                self.store.change(new, lambda x: x.update(replan_topics=kept_topics))
        if old is None or old.get("chat") or old.get("asked_as") == "app":
            kept = knowledge_mod.merged_subjects((old or {}).get("read_subjects"))
            dropped = bool((old or {}).get("read_dropped"))
            reads = {k: old[k] for k in ("books_only", "read_ask", "read_fallback", "read_prep", "read_tags", "read_dropped",
                                         "read_listed")
                     if k in old} if old is not None and old.get("read_ask") else {}      # D239: still reading only
            if old is not None and old.get("agent_ask"):   # D249: her ask goes to the ask loop again, which decides
                reads = {k: old[k] for k in ("agent_ask", "read_fallback", "read_prep", "read_tags", "agent_held")
                         if k in old}
            self.store.change(new, lambda x: x.update(asked_as="app", read_subjects=kept,
                                                      **({"read_dropped": True} if dropped else {}), **reads))
        elif old.get("books_only"):
            self.store.change(new, lambda x: x.update(books_only=True))
        self._replace_same_goal(new)
        return self.plan_build(new)

    def _replace_same_goal(self, new_id: str) -> None:
        """A new plan for a goal whose older plan card still waits for her answer ("Let it go online and look
        again" on an offline plan): the older one is replaced (:meth:`replace`), so its card closes with "Replaced
        by a newer plan." and a Yes on it is refused. She never sees two cards for one goal. Drafts with no card,
        answered cards and started builds are left alone."""
        def norm(g: Any) -> str:
            return " ".join(str(g or "").split()).casefold()
        goal = norm((self.store.read(new_id) or {}).get("goal"))
        if not goal:
            return
        for raw in self.store.all():
            cid = str((raw.get("consent") or {}).get("id") or "")
            if raw.get("id") == new_id or raw.get("yes") or raw.get("replaced_by") or not cid \
                    or norm(raw.get("goal")) != goal or self._consent_status(cid) != "pending":
                continue
            self.replace(raw["id"], new_id)

    def plan_books(self, words: str) -> dict:
        """Books only (D136, v1's Find more knowledge): the plan's card with no app looked for and no model asked, so
        it costs nothing. Her words are the one topic, screened as every topic is."""
        self._refuse_if_paused()
        b = self.draft(words, [{"name": words, "does": words}])
        self.store.change(b["id"], lambda x: x.update(books_only=True))
        return self.plan_build(b["id"])

    def her_repo(self, url: str, words: Any = "", *, by: str = "") -> dict:
        """D231 (fix round): a project SHE named is her choice, so it is added the way ``puffpai add <git url>`` adds it:
        the Package Manager fetches it, Drawbridge checks it and its own card ("Add <name>?") asks her Yes. No plan, no
        try, no box, no company model. ``{repo_add, ok, line, consent_id?, id?}``; a refusal is ``add``'s own reason,
        and a project that is no BuildBot package says what she can do instead. *words*: her whole ask (in memory only);
        when it asks for more than the add, one fixed line says only the project was added (her words are never said
        back). *by*: who asked (D233, reading form): only ``"owner"`` (her own chat, her owner routes, Setup's box) is
        added; anyone else is refused before anything is fetched."""
        self._refuse_if_paused()
        name = url.rstrip("/").rsplit("/", 1)[-1] or url
        out: dict = {"repo_add": True, "url": url}
        if by != "owner":
            return dict(out, ok=False, line=recommend.NOT_HERS_LINE)
        # D231 (fourth round): once only. Already on her bot, or its "Add <name>?" card still waiting: said, nothing fetched.
        key = url.lower()
        rows = self.registry.list() if self.registry is not None else []
        if any(str(r.get("origin") or "").lower() == f"github:{key}" and r.get("status") != "removed" for r in rows):
            return dict(out, ok=True, line=recommend.ALREADY_ON_BOT_LINE.format(name=name))
        kept = self._her_projects().get(key) or {}
        if kept.get("consent_id") and self._consent_status(str(kept["consent_id"])) == "pending":
            return dict(out, ok=True, line=recommend.ALREADY_ASKED_LINE.format(name=name),
                        consent_id=str(kept["consent_id"]), id=kept.get("id"))
        try:
            got = self.ports.packages_add(url)
        except (Refused, NotBuilt) as exc:
            why = " ".join(str(exc).split())
            out.update(ok=False, line=recommend.NOT_A_PACKAGE_LINE.format(name=name)
                       if why.startswith("No puffpai.json") or "has no puffpai.json" in why
                       else recommend.NOT_ADDED_LINE.format(name=name, why=why))
        except Exception as exc:  # noqa: BLE001 - anything else: a plain line, never a crash of the step that asked
            logger.warning("her project %s was not added: %s", name, type(exc).__name__)
            out.update(ok=False, line=recommend.NOT_ADDED_LINE.format(
                name=name, why=f"adding it stopped ({exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__})."))
        else:
            out.update(ok=True, line=recommend.REPO_CARD_LINE.format(name=name), consent_id=str(got["consent_id"]),
                       id=got.get("id"))
            self._her_projects({key: {"consent_id": str(got["consent_id"]), "id": got.get("id")}})
            if recommend.asked_more(words):
                out["line"] = f"{out['line']} {recommend.ONLY_ADDED_LINE}"
        return out

    def _her_projects(self, add: dict | None = None) -> dict:
        """D231 (fourth round): her projects asked for, by address (lower case): ``{consent_id, id}`` of the card raised,
        kept in ``toolsmith/her_projects.json`` so a second ask (Setup again, chat, the GitHub block) raises no second
        card. Only addresses she typed and the Core's own ids; can't read it: empty."""
        path = self.state / "toolsmith" / "her_projects.json"
        try:
            got = json.loads(path.read_text(encoding="utf-8"))
            got = got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            got = {}
        if add:
            got.update(add)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(got, indent=2), encoding="utf-8")
            os.replace(tmp, path)
        return got

    def her_repo_in(self, job_text: Any, her_words: Any, *, by: str = "") -> dict | None:
        """D231 (fix round), chat: when tries are frozen and the ask names a GitHub project that SHE typed in her own
        message (owner and repo compared case-blind; never one only the model or a search produced), it is added as
        :meth:`her_repo` adds it, from HER text: the model's address is only compared, never what is fetched. Two or
        more projects in her message: none is added, one line says so. None: not that case, so the ask goes on.
        *by*: ``"owner"`` only for her own chat turn (D233, reading form); anyone else is refused by :meth:`her_repo`."""
        if recommend.tries_on(self.settings()):
            return None
        hers = recommend.repo_in(her_words)
        if len(hers) > 1:
            return {"repo_add": True, "ok": False, "line": recommend.TWO_REPOS_LINE}
        named = {u.lower() for u in recommend.repo_in(job_text)}
        mine = [u for u in hers if u.lower() in named]
        return self.her_repo(mine[0], her_words, by=by) if mine else None

    def draft(self, goal: str, jobs: Any = None, left_out: Any = None) -> dict:
        """A build with its goal and jobs (the wizard's goal step), not planned yet. *left_out*: what she asked
        for that is not a job, said on the plan card (D84)."""
        self._refuse_if_paused()
        b = self.store.create(goal, jobs, self.settings(), left_out=left_out)
        self.store.change(b["id"], lambda x: x.update(planning=False))
        return self.view(b["id"])

    def plan_build(self, build_id: str) -> dict:
        """Plan a drafted build (once): Toolsmith's process finds apps; the Core keeps the plan and asks ONE Yes."""
        self._refuse_if_paused()
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        if b.get("plan_sha") or b.get("yes"):
            return self.view(build_id)
        st = self._plan_choice(self.settings())    # D231: frozen tries, so a build is planned and run on this computer
        self.store.change(build_id, lambda x: x.update(planning=True, said="",
                                                         model={"where": st["where"], "provider": st.get("provider"),
                                                                "model": st.get("model")}))
        self._model_needs_begin(build_id)        # lane I17: alongside the plan, never in its way
        child = self._launch("plan", build_id)
        if child is not None and not child.wait(float(self.settings()["timing"]["plan_wait_s"])):
            child.stop()
            child.wait(30)
        b = self.store.read(build_id) or b
        if b.get("planning"):
            self.store.change(build_id, lambda x: x.update(planning=False, said=NO_PLAN_LINE))
        return self.view(build_id)

    def _model_needs_begin(self, build_id: str) -> None:
        """Ask :meth:`_model_needs` on a thread of its own, so a slow brain never holds up the plan; the plan's
        card waits for it a short while (:data:`MODEL_NEEDS_WAIT_S`), then goes on without a model offer."""
        if not callable(getattr(self.ports, "model_needs", None)):
            return
        th = threading.Thread(target=self._model_needs, args=(build_id,), name=f"model-needs-{build_id}", daemon=True)
        with self._lock:
            self._needs[build_id] = th
        th.start()

    def _model_needs(self, build_id: str) -> None:
        """Lane I17: does this goal need a coding or picture model? One small JSON ask, ALWAYS on this
        computer's brain (``Ports.model_needs``), before the plan Yes (nothing is sent). Asked once per build,
        and only when a role it could offer has no model yet. Ports without it (a test double) ask nothing."""
        needs, offer = getattr(self.ports, "model_needs", None), getattr(self.ports, "model_offer", None)
        b = self.store.read(build_id) or {}
        if not callable(needs) or not callable(offer) or b.get("model_needs") is not None:
            return
        from ...zone2.roles import OFFERED
        try:
            open_roles = [r for r in OFFERED if offer(r) is not None]
            wanted = [r for r in (needs(b.get("goal") or "", b.get("jobs_in") or []) if open_roles else [])
                      if r in open_roles]
        except Exception:  # noqa: BLE001 - never a veto: the plan goes on without a model offer
            logger.exception("model needs of build %s not asked", build_id)
            wanted = []
        self.store.change(build_id, lambda x: x.update(model_needs=wanted))

    def _model_offers(self, build_id: str) -> list[dict]:
        """The plan card's model offers (lane I17): for each role the goal needs, worked out now."""
        offer = getattr(self.ports, "model_offer", None)
        with self._lock:
            th = self._needs.pop(build_id, None)
        if th is not None:
            th.join(MODEL_NEEDS_WAIT_S)            # still asking after that: no model offer on this card
        wanted = (self.store.read(build_id) or {}).get("model_needs") or []
        if not callable(offer) or not wanted:
            return []
        out = []
        for role in wanted:
            try:
                got = offer(role)
            except Exception:  # noqa: BLE001 - no offer for that role
                logger.exception("model offer for %s not worked out", role)
                got = None
            if isinstance(got, dict):
                out.append(got)
        return out

    def model_adds(self, build_id: str) -> list[dict]:
        """The model offers she ticked on this build's plan card (fixed at her Yes), lane I17:
        ``[{role, model, name, disk_gb, installed}]``. Each is downloaded (its own Yes card) and its role set
        before the build starts (``store_phase``)."""
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        fixed = b.get("use_fixed") if isinstance(b.get("use_fixed"), dict) else {}
        ticked = fixed.get("models") if isinstance(fixed.get("models"), dict) else {}
        out = []
        for m in (b.get("card") or {}).get("model_offers") or []:
            if isinstance(m, dict) and m.get("model") and ticked.get(m.get("role")) == m["model"]:
                out.append({"role": m["role"], "model": m["model"], "name": m.get("label") or m["model"],
                            "disk_gb": m.get("disk_gb"), "installed": bool(m.get("installed"))})
        return out

    def persona_ask(self, build_id: str, system: str, user: str) -> tuple[Any, str]:
        """One small JSON ask about a build for the Core (who the bot is, lane I12), ALWAYS on this computer's
        brain (``Ports.brain_json``), even when she picked a cloud company for Toolsmith: it runs before her plan
        Yes, so nothing is sent and no key or Bridge grant is used (D66). ``(parsed JSON or None, "local")``;
        never a veto."""
        self._refuse_if_paused()
        self._build(build_id, after_yes=False)
        return self.ports.brain_json(system, user), "local"

    def holds_vault(self) -> bool:
        """D153: is a build live now, so the vault's idle timer is its 60 minutes? Only what a dead build can't leave
        true counts, and never a stored status: Toolsmith's own process (planning or building, and whatever it waits on
        with her), a store phase's thread, or a plan card this Core raised, not yet answered and not past its time. All
        of it is this process's memory, so a stop or a crash ends it. Paused or stopping: no. A plan card holds for its
        first 10 minutes (CARD_TTL) only, however long it waits for her (D238).

        The vault asks with its own lock held, and the writers that seal take their locks before the vault's. So this
        takes no lock and never asks the consent store (its sweep runs listeners that reach those writers)."""
        if self.halted():
            return False
        now = self._now()
        return (any(_process_alive(child) for child in list(self._children.values()))
                or self.store_phase.alive()
                or any(now < end for end in list(self._cards_out.values())))

    def halted(self) -> bool:
        """Paused or stopping: nothing holds the vault open, whichever reason would (D153). No lock."""
        return self._stopping or bool(self.paused_reason())

    def _card_out(self, build_id: str) -> None:
        # D238: the hold stays at CARD_TTL (10 minutes) even when the plan's card lives longer (plan_life)
        self._cards_out[build_id] = self._now() + CARD_TTL.total_seconds()

    @staticmethod
    def plan_life(b: dict) -> Any:
        """D238: how long a plan's Yes card and its other cards wait for her: 30 minutes when a chat turn waits on it
        (the build has its ``chat`` mark, set only by the Core's chat path), else 12 hours (setup, Builder, Apps > Add,
        /build). The Core's own constants: nothing a plan, a model or a request sends picks or stretches it."""
        return CHAT_PLAN_LIFE if isinstance(b.get("chat"), dict) else CARD_LIFE_MAX

    def running(self, build_id: str) -> bool:
        """True while Toolsmith's process works on this build."""
        with self._lock:
            child = self._children.get(build_id)
        return child is not None and not child.wait(0)

    def steps_of(self, build_id: str) -> list[dict]:
        """The "Your turn" steps Toolsmith raised for this build, as the Checklist keeps them."""
        ids = set(self._steps.get(build_id, set())) | {sid for rec in self.trials.of_build(build_id)
                                                        for sid in rec.approvals.values()}
        checklist = getattr(self.ports, "checklist", None)
        out = []
        for sid in sorted(ids):
            row = checklist.get(sid) if checklist is not None and hasattr(checklist, "get") else None
            if isinstance(row, dict):
                out.append(row)
        return out

    def answer_step(self, build_id: str, step_id: str, answer: str, by: str = "owner") -> str:
        """Her Done or Skip on one of this build's steps (the wizard's build step). "" or a plain reason."""
        if step_id not in {s.get("id") for s in self.steps_of(build_id)}:
            return "That step is not one of this build's."
        checklist = getattr(self.ports, "checklist", None)
        if checklist is None:
            return "The Checklist is not here, so the step can't be ticked."
        if answer == "skip":
            checklist.skip(step_id, by=by)
            return ""
        ok, _row, said = checklist.done(step_id, by=by)
        return "" if ok else (said or "Not done yet.")

    def _ticked(self, step: dict) -> None:
        """Her Done on one of Toolsmith's build steps: the Core's record of that tick, in the build's own file.

        Only a step the Core raised for Toolsmith (``raised_by`` toolsmith, filed under a job of the build),
        closed by the owner, counts. The fingerprint is of the Checklist's own row (what she saw), never of
        what Toolsmith later writes in a manifest."""
        if not isinstance(step, dict) or step.get("state") != "done" or step.get("closed_by") != "owner"                 or step.get("raised_by") != "toolsmith" or step.get("package") != "toolsmith":
            return
        asked = str(step.get("asked_id") or "")
        if not asked:
            return
        mark = {"step": str(step.get("id") or ""), "sha": plan_cover.step_sha({**step, "id": asked}),
                "at": step.get("closed_at"), "by": "owner"}
        for block in step.get("blocks") or []:
            if not isinstance(block, str) or not block.startswith("job:"):
                continue
            job_id = block[len("job:"):]
            build_id = job_id.rsplit("-", 1)[0]

            def fn(b: dict, job_id: str = job_id) -> None:
                if any(j.get("id") == job_id for j in b.get("jobs") or []):
                    b.setdefault("ticked", {})[asked] = dict(mark)
            self.store.change(build_id, fn)

    def _yes_ok(self, b: dict, consent_id: str) -> str:
        """"" when the owner said yes to exactly this plan; else the plain reason."""
        if b.get("replaced_by"):
            return store.REPLACED_LINE
        if not consent_id or consent_id != (b.get("consent") or {}).get("id"):
            return "That Yes is not for this plan."
        try:
            rec = self.ports.consent_record(consent_id)
        except NotBuilt as exc:
            return str(exc)
        if not rec:
            return "The plan has no Yes from you yet."
        scope = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
        covers = rec.get("covers") if isinstance(rec.get("covers"), dict) else {}
        bound = rec.get("bound") if isinstance(rec.get("bound"), dict) else {}
        if (scope.get("kind") != "package" or scope.get("target") != store.bridge_target(b["id"])
                or covers.get("plan_sha") != b.get("plan_sha") or covers.get("build") != b["id"]
                or bound.get("plan_sha", b.get("plan_sha")) != b.get("plan_sha")):
            return "That Yes was for a different plan."
        return ""

    def start(self, build_id: str, consent_id: str) -> dict:
        """Start a build after its plan Yes; safe to call more than once, from any path. When the plan has
        ticked PuffPAI store apps not on the bot yet, they are added first (``store_phase``, lane I16): this
        starts nothing then, and the Core starts the build itself once every one has a final answer."""
        try:
            return self._start(build_id, consent_id)
        except BaseException:
            self.settle_keys(build_id)                 # refused (safe mode, not her Yes): nothing stays lent
            raise

    def _start(self, build_id: str, consent_id: str) -> dict:
        self._refuse_if_paused()
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        again = b.get("again") if isinstance(b.get("again"), dict) else {}
        if b.get("yes") and consent_id and consent_id == again.get("consent_id") \
                and consent_id != (b.get("yes") or {}).get("consent_id"):
            return self.again(build_id, consent_id)    # her Yes on a "Check again" card (lane I18e), from any path
        if self.stopped(build_id, b):
            raise PermissionError(OWNER_STOPPED_LINE)  # D212: she stopped it; a Yes that comes later starts nothing
        why = self._yes_ok(b, consent_id)
        if why:
            raise PermissionError(why)
        if not b.get("yes") and self._parts_waiting(b):
            return self.view(build_id)                 # D189: her last answer on its other cards starts it (_part_answered)
        if not b.get("yes"):
            self.store.fix_use(build_id, consent_id)   # the ticks of this Yes, if its listener has not run yet
            if self.store_phase.begin(build_id, consent_id):
                return self.view(build_id)
        return self._begin_build(build_id, consent_id)

    def settle_after_restart(self) -> list[str]:
        """Core start: Toolsmith's process does not outlive a hard stop of the Core, and nothing is left to hold the jobs it
        was on (``_child_done`` runs only while the Core lives). They hold now, with its line, so Check again can run. A
        build whose store adds go on from here is left to ``resume_store_adds``. The ids settled.

        D212: first every native try's Docker box on this bot is removed (no try outlives the Core that made it; base had
        only ``Box.sweep``, for the same package when a new box of it is made), then a stop she asked for and a hard stop
        cut off runs to its end."""
        out = []
        self.start_box_sweep()                         # every try box of this bot, in the background (one deadline)
        for b in self.store.all():
            if self.stop_unfinished(b["id"], b):
                try:
                    self.stop_by_owner(b["id"], sweep=False)   # its boxes are the start sweep's
                    out.append(b["id"])
                except Exception:  # noqa: BLE001 - her next press finishes it
                    logger.exception("the stop of build %s did not finish at start", b["id"])
        for b in self.store.all():
            jobs = b.get("jobs") or []
            if (not b.get("yes") or b.get("stopped") or self.running(b["id"])
                    or not any((j.get("run") or {}).get("state") in store.ACTIVE for j in jobs)
                    or (self.store_phase.record(b["id"]) or {}).get("state") in store_phase.RUNNING + ("asking",)):
                continue

            def fn(x: dict) -> None:
                for j in x["jobs"]:
                    if j["run"].get("state") in store.ACTIVE:
                        j["run"].update(state="held", line=STOPPED_LINE, trying=None, since=settings_mod.now())
                knowledge_mod.end_unfinished(x)
            self.store.change(b["id"], fn)
            out.append(b["id"])
        return out

    def resume_store_adds(self) -> list[str]:
        """Core start: the builds whose store apps were being added go on (``store_phase.resume``, lane I16)."""
        return self.store_phase.resume()

    def start_now(self, build_id: str, consent_id: str) -> dict:
        """The build itself starts (once; a second call changes nothing), with its Yes checked again. The
        store phase calls it when its adds are done."""
        try:
            return self._start_now(build_id, consent_id)
        except BaseException:
            self.settle_keys(build_id)
            raise

    def _start_now(self, build_id: str, consent_id: str) -> dict:
        self._refuse_if_paused()
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        if self.stopped(build_id, b):
            raise PermissionError(OWNER_STOPPED_LINE)  # D212
        why = self._yes_ok(b, consent_id)
        if why:
            raise PermissionError(why)
        if not b.get("yes") and self._parts_waiting(b):
            raise PermissionError(store.PARTS_WAIT_LINE)     # D189: never before every card has her answer
        return self._begin_build(build_id, consent_id)

    def _begin_build(self, build_id: str, consent_id: str) -> dict:
        """Write the Yes and launch the build, once; the Yes was checked by the caller."""
        started = {}
        refused: dict = {}
        # D173: each granted package's installed manifest sha at her Yes ("" when it can't be read: never used).
        shas = {o["package"]: o.get("sha") or "" for o in self._tool_offers()}
        # D189: her answers on the build's other cards, read now from the consent store. A build from before D189: its one
        # Yes (part_why_not says ""), and no store app unless she ticked it on that card.
        b0 = self.store.read(build_id) or {}
        tries_ok = not self.part_why_not(b0, "tries")
        shop_yes = set(((b0.get("parts") or {}).get("store") or {}).get("packages") or []) \
            if self._part_record(b0, "store") is not None else set()

        def fn(x: dict) -> None:
            if x.get("yes"):
                return
            if x.get("stopped"):                       # D212: she stopped it before it started; a later Yes starts nothing
                refused["why"] = OWNER_STOPPED_LINE
                return
            if x.get("replaced_by"):
                # Under the store's lock (lane I8a): a newer plan that replaced it after the check above wins,
                # and a start that wrote its Yes first makes replace leave it alone (end_replaced reads "yes").
                refused["why"] = store.REPLACED_LINE
                return
            # Only the copy the Core made when the card was granted counts (never a tick written after it).
            use = x.get("use_fixed") if isinstance(x.get("use_fixed"), dict) \
                and x["use_fixed"].get("consent_id") == consent_id else {}
            ticked = {jid: pkg for jid, pkg in (use.get("jobs") or {}).items() if isinstance(pkg, str)}
            for j in x["jobs"]:                        # D189: her Yes on the store card adds each app it listed
                pkg = (j["plan"].get("store") or {}).get("package")
                if pkg and pkg in shop_yes:
                    ticked.setdefault(j["id"], pkg)
            x["yes"] = {"given": True, "at": settings_mod.now(), "consent_id": consent_id, "sha": x["plan_sha"],
                        "use": dict(ticked)}
            if (x.get("envelope") or {}).get("tools"):     # D173: what Toolsmith may also use, bound to this Yes
                grants = [[p, shas.get(p, "")] for p in open_tools.granted(x["envelope"], use)]
                x["yes"]["tools"] = grants             # (package id, its installed manifest sha)
                x["yes"]["tools_sha"] = store.sha_of({"plan_sha": x["plan_sha"], "consent_id": consent_id,
                                                      "tools": grants})
            off = set(use.get("off") or [])
            if not tries_ok:                           # D189: no Yes to trying, so no "Also popular" row is a job
                off |= {j["id"] for j in x["jobs"] if j.get("popular")}
            x["jobs"] = store.popular_at_yes(x["jobs"], off)     # D181: an unticked popular row is no job at all
            gone = set(use.get("sites_off") or [])
            if gone and isinstance(x.get("knowledge_plan"), dict):      # D167: a source she took off is not read
                kp = x["knowledge_plan"]
                kp["fetch"] = [f for f in kp.get("fetch") or [] if f.get("source") not in gone]
            for j in x["jobs"]:
                j["run"]["state"] = "planned"
                if j["id"] in off:                 # she took it off the card before her Yes (D165): it is not built
                    j["run"].update(state="said_no", line=store.TAKEN_OFF_LINE)
                    continue
                offer = j["plan"].get("offer") or {}
                shop = j["plan"].get("store") or {}
                if ticked.get(j["id"]) and ticked[j["id"]] == shop.get("package"):
                    # Her tick on a PuffPAI store app (lane I10c): added with its own Yes card before the build;
                    # this job uses it and never searches.
                    # ``reuse`` is the Registry's id; a row of the store's index is added as ``store:<id>`` (D96).
                    pkg = store.bare_id(shop["package"])
                    j["plan"].update(reuse=pkg, reuse_name=shop.get("name") or pkg,
                                     picked=list(shop.get("picked") or []), reuse_by="store", candidates=[],
                                     **({"from_index": True} if pkg != shop["package"] else {}))
                    continue
                if ticked.get(j["id"]) and ticked[j["id"]] == offer.get("package"):
                    # Her tick: this job reuses the offered package; the build-time re-ask and the health
                    # check still decide "working". Its candidates go, so no try is opened for it.
                    j["plan"].update(reuse=offer["package"], reuse_name=offer.get("name") or offer["package"],
                                     picked=list(offer.get("picked") or []), reuse_by="tick", candidates=[])
                    continue
                if not tries_ok and j["plan"].get("candidates"):
                    # D189: no Yes on the tries card: its apps stay listed as not tried, and nothing of them is fetched.
                    j["plan"]["not_used"] = list(j["plan"].get("not_used") or []) + [
                        {"name": c["name"], "ref": c["ref"], "why": store.TRIES_NO_WHY} for c in j["plan"]["candidates"]]
                    j["plan"].update(candidates=[], tries_said_no=True)
                    if j.get("pasted"):                # her own project: nothing else can be done for it
                        j["run"].update(state="said_no", line=store.TRIES_NO_LINE)
            started["now"] = True
        self.store.change(build_id, fn)
        if refused:
            raise PermissionError(refused["why"])
        if started:
            self._refuse_if_paused()               # safe mode may have come while the Yes was written
            self._launch_failed.pop(build_id, None)
            self.take_keys(build_id)               # D68: kept for the life of the build (a no-op when taken)
            try:
                self._launch("build", build_id)
            except BaseException:
                self.end_keys(build_id)
                raise
            why = self._launch_failed.pop(build_id, None)    # _launch's own record of why it did not start
            if why:                                # it did not start: never "started", and it can start again
                self._not_launched(build_id)
                self.store_phase.not_launched(build_id, why)
            else:
                self.store_phase.launched(build_id)    # its store phase says done only now, after the launch
        return self.view(build_id)

    def _not_launched(self, build_id: str) -> None:
        """A build whose launch failed: its Yes is taken off and its jobs wait again, so ``start`` (or the store
        phase) can start it again. The Yes card itself stays granted."""
        self.end_keys(build_id)                        # it did not start: its keys go back now (D68)

        def fn(x: dict) -> None:
            x.pop("yes", None)
            for j in x.get("jobs") or []:
                if (j.get("run") or {}).get("state") in ("planned", "held"):
                    j["run"].update(state="planned", line="", trying=None)
        self.store.change(build_id, fn)

    # -- "Check again" (lane I18e) ----------------------------------------------------------

    def again(self, build_id: str, consent_id: str = "") -> dict:
        """"Check again": try this build's unfinished jobs once more (held, not working yet, nothing found), and
        read what its knowledge fetch did not (D160).

        Jobs that work already stay as they are; each job tried again starts its tries over, with the hold-card
        answers she already gave (``Trials.restore_answers``). Her first Yes is reused only while the consent
        rules allow it (:meth:`_reuse_why`); otherwise ONE new Yes card asks again, covering no more than the
        plan did: the same plan sha, only the jobs tried again and their install hosts, the plan's knowledge hosts
        when its fetch came up short, and the cost cap the card names, which counts what this build spent already
        (its ledger). *consent_id*: her Yes on that card. Refused plainly while Toolsmith works on the build, in
        safe mode, or (with a cloud model and a job to try) while the vault is locked."""
        self._refuse_if_paused()
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        if b.get("replaced_by"):
            raise Refused(store.REPLACED_LINE)
        if not b.get("yes") or not b.get("plan_sha"):
            raise Refused(AGAIN_NO_YES_LINE)
        b = self._settled(b)
        with self._lock:
            if build_id in self._again_busy or self.running(build_id):
                raise Refused(AGAIN_RUNNING_LINE)
            self._again_busy.add(build_id)
        try:
            return self._again(b, consent_id)
        finally:
            with self._lock:
                self._again_busy.discard(build_id)

    def _again(self, b: dict, consent_id: str) -> dict:
        build_id = b["id"]
        if (self.store_phase.record(build_id) or {}).get("state") in store_phase.RUNNING:
            raise Refused(AGAIN_RUNNING_LINE)
        st = self.settings()
        cloud = self._cloud_for(b, st)
        short = bool(knowledge_mod.missing(b))              # D160: its fetch came up short, so this run reads the rest
        if not short and not any(store.job_status(b, j) in store.UNFINISHED for j in b["jobs"]):
            raise Refused(AGAIN_NOTHING_LINE)
        jobs = self._again_jobs(b, cloud, self.looks_after_yes(b, st))
        if not jobs and not short:
            raise Refused(AGAIN_NOTHING_NEW_LINE if recommend.tries_on(st) else AGAIN_NOTHING_TO_RECOMMEND_LINE)
        if jobs:                                            # with none, the Core only reads: no cloud key to wait for
            self._again_vault(b, st)                        # D68: the key is borrowed now, for this run
        launched = {"ok": False}
        try:
            got = self._again_go(b, consent_id, jobs, st, launched)
        except BaseException:
            if not launched["ok"]:
                self.end_keys(build_id)                     # no run started: the key goes back now
            raise
        if not launched["ok"]:
            self.end_keys(build_id)
            got["keys"] = self.keys_view(b)                 # said after it went back, never "leased"
        return got

    @staticmethod
    def _again_jobs(b: dict, cloud: bool, looks: bool | None = None) -> list[str]:
        """The jobs a "Check again" tries. Lane I19e: a job with no app on its plan has nothing to try again (no new
        search runs without a new plan), so it is left out. D121, D154: a build that looks further after her Yes looks
        again, so it stays in. D160: a job left planned by a hard stop starts in any run, so it is named here, and the
        vault, the model and the cost are checked for it as for any job."""
        looks = cloud if looks is None else looks
        return [j["id"] for j in b["jobs"] if (store.job_status(b, j) in store.UNFINISHED or store.job_status(b, j) == "planned")
                and ((j.get("plan") or {}).get("reuse") or (j.get("plan") or {}).get("candidates")
                     or (looks and not j.get("pasted")))]

    def _again_go(self, b: dict, consent_id: str, jobs: list[str], st: dict, launched: dict) -> dict:
        build_id = b["id"]
        rec = b.get("again") if isinstance(b.get("again"), dict) else {}
        if consent_id == (b.get("yes") or {}).get("consent_id"):
            consent_id = ""                                 # her first Yes: the reuse rule decides
        if consent_id and consent_id != rec.get("consent_id"):
            raise PermissionError(AGAIN_NOT_YOURS_LINE)
        if not consent_id and rec.get("state") == "asking" and rec.get("consent_id"):
            status = self._consent_status(str(rec["consent_id"]))
            if status == "granted":
                consent_id = str(rec["consent_id"])         # answered somewhere else: it starts now
            elif status == "pending":
                return self.view(build_id)                  # its card still waits for her
        if consent_id:
            why = self._again_yes_ok(b, consent_id, rec)
            if why:
                raise PermissionError(why)
            terms = self._terms_of(consent_id)
            if terms != self._choice_now(b, st):
                # The model or cap changed after that card was raised: her Yes was not for these, so ask again.
                revoke = getattr(self.ports, "consent_revoke", None)
                if callable(revoke):
                    revoke(consent_id)
                return self._again_ask(b, jobs, st, AGAIN_TERMS_CHANGED_LINE)
            launched["ok"] = True                           # _again_launch ends the keys itself if it fails
            return self._again_launch(build_id, [j for j in jobs if j in (rec.get("jobs") or [])], consent_id,
                                      terms=terms)
        why = self._reuse_why(b, st, jobs)
        if not why:
            launched["ok"] = True
            return self._again_launch(build_id, jobs, str(b["yes"]["consent_id"]))
        return self._again_ask(b, jobs, st, why)

    def _terms_of(self, cid: str) -> dict | None:
        """The model terms a "Check again" card itself named (``covers.terms``, sealed with the card), or None."""
        try:
            got = self.ports.consent_record(cid) or {}
        except NotBuilt:
            return None
        terms = (got.get("covers") or {}).get("terms") if isinstance(got.get("covers"), dict) else None
        return dict(terms) if isinstance(terms, dict) else None

    def _consent_status(self, cid: str) -> str:
        """A card's status from the consent store: ``granted`` only for a live Yes (its seal, not past its end,
        not taken back). Ports without ``consent_state`` (a test double): a Yes record is granted."""
        state = getattr(self.ports, "consent_state", None)
        try:
            if callable(state):
                return str((state(cid) or {}).get("status") or "gone")
            return "granted" if self.ports.consent_record(cid) else "pending"
        except Exception:  # noqa: BLE001 - can't tell: no Yes
            return "gone"

    def _choice_now(self, b: dict, st: dict) -> dict:
        """The model this build would use now (``_cloud_for``), in the plan card's terms (``store.agreed_choice``)."""
        return store.agreed_choice(st) if self._cloud_for(b, st) else {"where": "local"}

    def _reuse_why(self, b: dict, st: dict, jobs: list[str]) -> str:
        """"" when the build's Yes still covers a "Check again" of *jobs*: the same plan sha, that Yes still live
        (not taken back, not past its end) and for exactly this plan (an earlier "Check again" Yes: for these
        jobs), naming the plan's knowledge hosts when its fetch came up short (D160), and the same Toolsmith model
        and cost cap as her card said when a job uses them. Else the plain reason a new card gives."""
        yes = b.get("yes") or {}
        cid = str(yes.get("consent_id") or "")
        if yes.get("sha") != b.get("plan_sha"):
            return "The plan changed since your Yes."
        if self._yes_ok(b, cid) or self._consent_status(cid) != "granted":
            return "Your first Yes for this plan is not there any more."
        holds = (self.ports.consent_record(cid) or {}).get("covers") or {}
        covered = holds.get("again")
        if isinstance(covered, list) and not set(jobs) <= set(covered):
            return "Your last Yes to check again was for other jobs."
        if knowledge_mod.missing(b) and not set((b.get("knowledge_plan") or {}).get("hosts") or []) \
                <= set(holds.get("knowledge_hosts") or []):
            return AGAIN_NO_READ_YES_LINE
        if not jobs:                                   # D160: the Core only reads, so no model or cost is in play
            return ""
        agreed = self._terms_of(cid) if isinstance(covered, list) else None   # a "Check again" Yes: its own terms
        if agreed is None and not isinstance(covered, list):
            agreed = b.get("agreed") if isinstance(b.get("agreed"), dict) else store.agreed_choice(
                {**(b.get("model") or {}), "cost_cap_usd": None})   # a build from before lane I18e: cap unknown
        if agreed != self._choice_now(b, st):
            return "Toolsmith's model or its cost cap changed since your Yes."
        if self._choice_now(b, st).get("where") == "cloud" and (
                (bridge_rules.READ_PUBLIC_PAGES and holds.get("reads_public") is not True)
                # D189: trying found apps is its own card's answer now, unchanged by Check again
                or (bridge_rules.TRY_FOUND_APPS and holds.get("tries_found") is not True
                    and not isinstance(b.get("parts"), dict))):
            return AGAIN_OLDER_YES_LINE
        return ""

    def _again_yes_ok(self, b: dict, cid: str, rec: dict) -> str:
        """"" when *cid* is her live Yes on this build's own "Check again" card, for this plan and these jobs."""
        try:
            got = self.ports.consent_record(cid)
        except NotBuilt as exc:
            return str(exc)
        if not got or self._consent_status(cid) != "granted":
            return AGAIN_GONE_LINE
        scope = got.get("scope") if isinstance(got.get("scope"), dict) else {}
        covers = got.get("covers") if isinstance(got.get("covers"), dict) else {}
        bound = got.get("bound") if isinstance(got.get("bound"), dict) else {}
        if (scope.get("kind") != "package" or scope.get("target") != store.bridge_target(b["id"])
                or covers.get("build") != b["id"] or covers.get("plan_sha") != b.get("plan_sha")
                or bound.get("plan_sha") != b.get("plan_sha") or covers.get("again") != rec.get("jobs")):
            return AGAIN_NOT_YOURS_LINE
        return ""

    def _again_vault(self, b: dict, st: dict) -> None:
        """With a cloud model, its key must be lendable now: a locked vault says "Unlock your vault first". The
        lease taken here is the run's own (D68): kept when the run starts, ended by the caller when none does."""
        if not self._cloud_for(b, st):
            return
        try:
            self._sender(b["id"]).probe()
        except CloudWaitVault:
            self.end_keys(b["id"])
            raise Refused(AGAIN_VAULT_LINE) from None
        except CloudError as exc:
            self.end_keys(b["id"])
            raise Refused(exc.message) from None

    def _again_ask(self, b: dict, jobs: list[str], st: dict, why: str) -> dict:
        """ONE new Yes card for a "Check again", raised the normal way (a plan card for this build, bound to its
        plan sha). It covers only the jobs tried again and their install hosts from the plan, and, when its fetch came
        up short, the plan's own knowledge hosts (D160). With no job to try it opens nothing else."""
        build_id = b["id"]
        terms = self._choice_now(b, st)                 # what this card names: checked again at her Yes
        # D124: a cloud build keeps reading and trying what it finds, but only a job does that.
        cloud = terms.get("where") == "cloud" and bool(jobs)
        covers = {"build": build_id, "plan_sha": b["plan_sha"], "card": self._again_card(b, jobs, st, why),
                  "install_hosts": store.again_hosts(b, jobs, cloud), "again": list(jobs), "terms": terms}
        if cloud and bridge_rules.READ_PUBLIC_PAGES:
            covers["reads_public"] = True
        if cloud and bridge_rules.TRY_FOUND_APPS and not isinstance(b.get("parts"), dict):
            covers["tries_found"] = True               # a build before D189; after it, the tries card's own answer stands
        hosts = (b.get("knowledge_plan") or {}).get("hosts") or []
        if knowledge_mod.missing(b) and hosts:          # Bridge.open_build grants these from this Yes, while it runs
            covers["knowledge_hosts"] = list(hosts)
        try:
            cid = self.ports.consent_request("package", store.bridge_target(build_id), covers, False,
                                             bound={"plan_sha": b["plan_sha"]})
        except NotBuilt as exc:
            raise Refused(f"{exc} So Toolsmith can't ask you to check again yet.") from None
        self._card_out(build_id)
        self.store.change(build_id, lambda x: x.update(again={"consent_id": cid, "jobs": list(jobs),
                                                             "state": "asking", "why": why, "terms": terms,
                                                             "at": settings_mod.now()}))
        return self.view(build_id)

    def _again_card(self, b: dict, jobs: list[str], st: dict, why: str) -> dict:
        """The "Check again" card, in the Core's own words."""
        mine = [j for j in b["jobs"] if j["id"] in jobs]
        choice = self._choice_now(b, st)
        who = "the model on this computer"
        lines = [why]
        cloud = choice["where"] == "cloud" and bool(mine)   # D160: with no job to try, no model and no key is used
        # D189: "other apps" is said only when trying is still hers to allow here: a build before D189, or her live tries Yes.
        found = store.found_line(self._company(st), tries=not self.part_why_not(b, "tries")) if cloud else ""
        if cloud:
            who = (f"{self._company(st) or choice['provider']} ({choice['model']}), "
                   f"up to ${choice['cost_cap_usd']:g} for this build")
            spent = float(self._ledger(b["id"]).read().get("total_usd") or 0.0)
            lines.append(f"This build has spent ${spent:.2f} of that already.")
            lines.append(store.KEY_KEPT_LINE)
        n = len(mine)
        goal = str(b.get("goal") or "")[:120]
        short = knowledge_mod.missing(b)
        reads = "reads what is missing from your bot's library"
        verb = "tries" if recommend.tries_on(st) else "looks again for"      # D231: with tries off nothing is tried
        sentence = f"Toolsmith {verb} {n} job{'s' if n != 1 else ''} of your plan for \"{goal}\" again, using {who}" \
            + (f", and {reads}." if short else ".") if mine else f"Toolsmith {reads} for your plan for \"{goal}\"."
        if mine and not recommend.tries_on(st):
            sentence = f"Toolsmith {reads} and looks again for {n} job{'s' if n != 1 else ''} of your plan for \"{goal}\", " \
                       f"using {who}. Nothing is downloaded or run." if short else \
                f"Toolsmith looks again for {n} job{'s' if n != 1 else ''} of your plan for \"{goal}\", using {who}. " \
                "Nothing is downloaded or run."
        if short:
            lines.append(short)
        for j in mine:
            p = j.get("plan") or {}
            if p.get("reuse"):
                lines.append(f"{j['name']}: checks {p.get('reuse_name') or p['reuse']} again.")
            elif cloud and not j.get("pasted"):
                lines.append(f"{j['name']}: looks again with {self._company(st) or choice['provider']}'s model.")
            elif p.get("candidates"):
                names = ", ".join(c["name"] for c in p["candidates"])
                lines.append(f"{j['name']}: tries the apps the plan listed again: {names}.")
            else:
                lines.append(f"{j['name']}: looks again, with nothing new added.")
        lines += [found if cloud else "Nothing new is added: no new job, app or place on the internet.",
                  "Jobs that work already stay as they are. Your answers on held apps still count." if mine
                  else "Your jobs stay as they are."]
        return {"title": AGAIN_TITLE, "sentence": sentence, "lines": lines}

    def _again_launch(self, build_id: str, jobs: list[str], cid: str, terms: dict | None = None) -> dict:
        """The jobs tried again start their tries over (``planned``), the Yes that covers it is the build's Yes
        now, and Toolsmith's process starts for them. A launch that fails holds them again with its reason."""
        now = settings_mod.now()
        said = AGAIN_SAY if recommend.tries_on(self.settings()) else AGAIN_SAY_FROZEN     # D231: true for the switch

        with self._lock:
            self._owner_stops.discard(build_id)       # D212: Check again goes on with a build she stopped

        def fn(x: dict) -> None:
            x.pop("stopped", None)
            yes = x["yes"]
            if cid != yes.get("consent_id"):           # her Yes on the "Check again" card covers the build now
                x["yes"] = {**yes, "consent_id": cid, "at": now,
                            "before": list(yes.get("before") or []) + [yes.get("consent_id")]}
                x["consent"]["id"] = cid
                if terms is not None:
                    x["agreed"] = dict(terms)          # that card's own model terms are what she agreed to now
            for j in x["jobs"]:
                run = j["run"]
                if j["id"] in jobs and run.get("state") in store.UNFINISHED:
                    run.update(state="planned", line="", trying=None, now="", tried=[], result=None, since=now, found=[],
                               lines=(list(run.get("lines") or []) + [said])[-60:])
            knowledge_mod.read_again(x)                # D160: what its fetch did not read goes back in its queue
            x["again"] = {"consent_id": cid, "jobs": list(jobs), "state": "started", "at": now}
        self.store.change(build_id, fn)
        self.trials.restore_answers(build_id, jobs)
        self._launch_failed.pop(build_id, None)
        if jobs:                                       # D160: a run that only reads borrows no key
            self.take_keys(build_id)                   # D68: this run keeps its keys until it ends
        try:
            self._launch("build", build_id)
        except Paused:
            self._again_held(build_id, jobs, "BuildBot is in safe mode")
            raise
        why = self._launch_failed.pop(build_id, None)
        if why:
            self._again_held(build_id, jobs, why)
        return self.view(build_id)

    def _again_held(self, build_id: str, jobs: list[str], why: str) -> None:
        """A "Check again" whose launch failed: the jobs it was for hold again, with why, and its fetch ends short."""
        self.end_keys(build_id)
        line = AGAIN_NOT_STARTED_LINE.format(why=why)

        def fn(x: dict) -> None:
            for j in x["jobs"]:
                if j["id"] in jobs and j["run"].get("state") in store.ACTIVE + ("held",):
                    j["run"].update(state="held", line=line, trying=None, now="")
            knowledge_mod.end_unfinished(x)            # D160: never "fetching" with no process
        self.store.change(build_id, fn)

    def replace(self, old_id: str, new_id: str) -> bool:
        """A newer plan for the same goal takes *old_id*'s place (the wizard's plan step, after she pasted an
        address). The old build ends with "Replaced by a newer plan.", its plan card closes with that line (a
        Yes on it, from the Desktop or anywhere, is refused), a Yes already given to it is taken back, and its
        Toolsmith process, token and build grants end. A build her Yes already started is left as it is. D189: its
        other cards (tries, make, store) close the same way. True when it ended something."""
        if not old_id or old_id == new_id:
            return False
        try:
            cid = self.store.end_replaced(old_id, new_id)
        except KeyError:
            return False
        if cid is None:
            return False
        self._close_parts(self.store.read(old_id) or {}, store.REPLACED_LINE)
        self.end_keys(old_id)                             # replaced: its keys go back now (D68)
        if cid:
            expire = getattr(self.ports, "consent_expire", None)
            if callable(expire):
                expire(cid, store.REPLACED_LINE)          # a waiting card: closed with the reason
            revoke = getattr(self.ports, "consent_revoke", None)
            if callable(revoke):
                revoke(cid)                               # a Yes given but not started: taken back
        with self._lock:
            child = self._children.get(old_id)
        if child is not None and not child.wait(0):
            child.stop()                                  # its on_exit (_child_done) closes the rest
        else:
            if self.tokens is not None:
                self.tokens.revoke_toolsmith(old_id)
            self._bridge("bridge_build_end", old_id)      # only narrows: nothing of it stays open
        return True

    def _hook_packages(self) -> None:
        """D212: the Package Manager asks this host, before it installs from a card that names a build, whether she
        stopped that build (``PackageManager.build_stopped``); a Yes on such a card installs nothing."""
        pm = getattr(self.ports, "packages", None)
        if pm is not None and hasattr(pm, "add"):
            try:
                pm.build_stopped = self.stopped
            except AttributeError:
                pass

    def stopped(self, build_id: str, b: dict | None = None) -> bool:
        """D212: she stopped this build, or is stopping it now (this Core's memory, or the mark saved in its record first,
        so a Core that restarted keeps it). Check again on a build that had started lifts it."""
        with self._lock:
            if str(build_id) in self._owner_stops:
                return True
        b = b if b is not None else (self.store.read(str(build_id)) or {})
        return isinstance(b.get("stopped"), dict)

    def _refuse_if_stopped(self, build_id: str) -> None:
        if self.stopped(build_id):
            raise Refused(OWNER_STOPPED_LINE)

    def stop_by_owner(self, build_id: str, sweep: bool = True) -> dict:
        """D212: she stops this one build. First it is marked as stopping, in memory and in its record under the store's
        lock (the lock every start takes), so no start, Yes, plan, store add or launch after this point begins anything.
        Then Toolsmith's process for it ends by its Job Object (its ``on_exit``, :meth:`_child_done`, ends its tries,
        closes its Bridge grants, revokes its token, gives its keys back); every try ends the way a failed try ends
        (``Trials.end``: programs, Docker box, folder, never an installed app); its store adds stop; what a cloud call
        holds against the cap goes; every card of it still waiting closes, found in the consent store by this build's
        id (:meth:`_close_build_cards`). Apps it already added stay installed and running. Other builds go on. Pressing
        it again, or on a build that ended, changes nothing. Returns ``{stopped, said, build}``."""
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        if not self._stoppable(b):
            return {"stopped": False, "said": OWNER_STOPPED_ENDED_LINE, "build": self.view(build_id)}
        self._hook_packages()                          # the Package Manager given later than this host still asks
        now = settings_mod.now()

        def mark(x: dict) -> None:
            # Asked first and durable; "done" only after every step below returned, so a Core that stops hard in the middle
            # finishes it at its next start (settle_after_restart) or at her next press.
            if not isinstance(x.get("stopped"), dict):
                x["stopped"] = {"by": "owner", "at": now, "started": bool(x.get("yes")), "apps": [], "library": 0,
                                "done": False}
        with self._lock:
            self._owner_stops.add(build_id)
            child = self._children.get(build_id)
        self.store.change(build_id, mark)
        self._stop_store_adds(build_id)
        self._close_build_cards(build_id)
        ran = child is not None and not child.wait(0)
        if ran:
            child.stop()                               # its Job Object: the process and all it started
            child.wait(30)                             # its on_exit (_child_done) closes the rest, with her line
        if not ran or not child.wait(0):              # no process (or one not ended yet): close what it would have closed
            if self.tokens is not None:
                self.tokens.revoke_toolsmith(build_id)
            self._bridge("bridge_build_end", build_id)
            self._bridge("bridge_knowledge_end", build_id)
        for rec in self.trials.of_build(build_id):      # every try, a kept made app too, as a failed try ends
            try:
                self.trials.end(rec)
            except Exception:  # noqa: BLE001 - the next one still ends
                logger.exception("a try of build %s did not end", build_id)
        self.trials.forget_build(build_id)            # its hold cards still waiting close
        if sweep:
            self.sweep_try_boxes(build_id)             # its tries' Docker boxes, by their labels (after a hard stop too)
        self.end_keys(build_id)                        # its keys go back; its store cards close (D68, D152)
        with self._lock:
            self._ledgers.pop(build_id, None)          # nothing held against its cap now (spent stays in usage.json)
        self._job_states.pop(build_id, None)
        self._heard.pop(build_id, None)
        self._cards_out.pop(build_id, None)
        self._close_build_steps(build_id)
        self._finish_stop(build_id, ran=ran)
        self._close_build_cards(build_id)              # a card raised while it was being stopped closes too
        self.store.change(build_id, lambda x: x["stopped"].update(done=True) if isinstance(x.get("stopped"), dict) else None)
        return {"stopped": True, "said": OWNER_STOPPED_LINE, "build": self.view(build_id)}

    def stop_unfinished(self, build_id: str, b: dict | None = None) -> bool:
        """D212: she asked to stop it and the stop did not get to its end (a Core that stopped hard in the middle)."""
        b = b if b is not None else (self.store.read(build_id) or {})
        rec = b.get("stopped")
        return isinstance(rec, dict) and rec.get("done") is not True

    def sweep_try_boxes(self, build_id: str = "") -> list[str]:
        """D212: the Docker boxes of native tries of THIS bot, found by their labels (D191) and its own install id
        (``install_id``), and removed: with *build_id*, that build's; with none (Core start), every one, since no try
        outlives the Core that made it. An installed app's box (D199), and anything with no install id (made before
        install ids), is never one. The engine check and every Docker call share one deadline, ``try_box.SWEEP_S``.
        Docker not answering: nothing."""
        from ... import install_id
        deadline = time.monotonic() + try_box.SWEEP_S
        engine = getattr(self.ports, "box_engine", None)
        try:
            if not callable(engine):
                return []
            try:
                why = engine(timeout=max(1.0, deadline - time.monotonic()))
            except TypeError:                          # an engine check that takes no time limit
                why = engine()
            if why or time.monotonic() >= deadline:
                return []
            runner = getattr(self.ports, "box_runner", None) or try_box._run
            # D217: compose tries the Core recorded and did not finish ending, first, by their recorded project (their
            # containers go with their anonymous volumes; a named volume only by compose_volumes' rule); never a try
            # still open. Then D212's boxes by their labels.
            from .. import compose_volumes
            from .allowlist import known_docker
            docker = known_docker() or "docker"
            live = self.trials.compose_projects()
            ledger = compose_volumes.Ledger(Path(str(self.state)) / "toolsmith" / compose_volumes.LEDGER)
            gone = compose_volumes.sweep(ledger, getattr(self.ports, "docker_runner", None) or runner, docker,
                                         install_id.peek(self.state), build=build_id, live=live, deadline=deadline)
            # D217 (item 4): the Core's copies of what the wall checked, for tries that are neither open nor recorded
            snaps = Path(str(self.state)) / "toolsmith" / "compose"
            kept = set(live) | set(ledger.entries())
            for d in (list(snaps.iterdir()) if snaps.is_dir() else []):
                if d.is_dir() and compose_volumes.is_try_project(d.name) and d.name not in kept:
                    import shutil
                    shutil.rmtree(d, ignore_errors=True)
            return gone + try_box.remove_try_boxes(Path(str(self.state)).name, install_id.get(self.state), build_id,
                                                   deadline=deadline, runner=runner)
        except Exception:  # noqa: BLE001 - the next start, or her next press, sweeps again
            logger.exception("the try boxes%s were not swept", f" of build {build_id}" if build_id else "")
            return []

    def start_box_sweep(self, wait: bool = False) -> threading.Thread:
        """D212: the Core start's sweep, in the background so the Core answers at once. A try's box waits for it
        (``box_sweep``, at most its deadline) so a try never races the removal of its package's old box."""
        self.box_sweep.clear()

        def go() -> None:
            try:
                self.sweep_try_boxes()
            finally:
                self.box_sweep.set()
        th = threading.Thread(target=go, name="toolsmith-box-sweep", daemon=True)
        th.start()
        if wait:
            th.join(try_box.SWEEP_S + 5)
        return th

    #: D212: her Yes on a try's own card (hold, setup programs) whose try is gone (a Core restarted, an upgrade).
    TRY_ENDED_LINE = "That try has ended, so nothing was done."

    def ended_try_card(self, rec: dict) -> bool:
        """True when *rec* is a try's own card (a hold card, a setup-programs card) and no try of this Core holds it: a
        Yes on it can do nothing, so the answer route says so instead (``TRY_ENDED_LINE``)."""
        card = rec.get("card") if isinstance(rec, dict) and isinstance(rec.get("card"), dict) else {}
        if not (card.get("try_holds") or card.get("try_hold") or card.get("try_setup_programs") is True):
            return False
        return not self.trials.holds_card(str(rec.get("consent_id") or ""))

    def _close_build_steps(self, build_id: str) -> None:
        """D212: every Your turn step Toolsmith raised for this build and still open (an approval for a try, a question
        from a try, a step it added) closes, skipped by "Stopped by you". They are found in the Checklist by this build's
        own job ids (``job:<build id>-<n>``), never by a list a Core remembered."""
        checklist = getattr(self.ports, "checklist", None)
        if checklist is None or not hasattr(checklist, "list") or not hasattr(checklist, "skip"):
            return
        jobs = {f"job:{j['id']}" for j in (self.store.read(build_id) or {}).get("jobs") or [] if j.get("id")}
        try:
            rows = checklist.list("toolsmith")
        except Exception:  # noqa: BLE001 - nothing to close by
            logger.exception("the Your turn steps of build %s could not be listed", build_id)
            return
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("state") == "open" and jobs & set(row.get("blocks") or []):
                try:
                    checklist.skip(row["id"], by=store.OWNER_STOPPED_HEADING)
                except Exception:  # noqa: BLE001 - the next one still closes
                    logger.info("step %s not closed", row.get("id"))

    def _finish_stop(self, build_id: str, ran: bool) -> None:
        """Her stop, written: jobs not ended hold with "Stopped by you." (the chip says it), and what it finished. A build
        whose Toolsmith never ran and whose jobs never moved had not started: its Yes, if one came as she stopped it, is
        taken off and taken back, so it ends as not started."""
        apps = self._apps_added(build_id)
        library = int((knowledge_mod.progress(self.store.read(build_id) or {}) or {}).get("done") or 0)
        took_back: list[str] = []

        def fn(x: dict) -> None:
            moved = any((j.get("run") or {}).get("state") not in ("planned", "waiting_yes") for j in x["jobs"])
            started = bool(x.get("yes")) and (ran or moved)
            if x.get("yes") and not started:
                took_back.append(str((x.get("yes") or {}).get("consent_id") or ""))
                x.pop("yes", None)
            for j in x["jobs"]:
                run = j["run"]
                if run.get("state") in store.ACTIVE + ("waiting_yes",):
                    run.update(state="held", line=OWNER_STOPPED_LINE, heading=store.OWNER_STOPPED_HEADING,
                               cause="stopped_by_you", trying=None, now="", since=settings_mod.now())
            if x.get("planning") or not started:
                x.update(planning=False, said=OWNER_STOPPED_LINE)
            if isinstance(x.get("consent"), dict) and not started:
                x["consent"]["said"] = OWNER_STOPPED_CARD_LINE
            knowledge_mod.end_unfinished(x)
            rec = x["stopped"] if isinstance(x.get("stopped"), dict) else {"by": "owner", "at": settings_mod.now()}
            rec.update(started=started, apps=apps, library=library)
            x["stopped"] = rec
        with self.knowledge._lock(build_id):
            self.store.change(build_id, fn)
        after = self.store.read(build_id) or {}
        if not (after.get("stopped") or {}).get("started"):
            parts = after.get("parts") if isinstance(after.get("parts"), dict) else {}
            took_back += [str((after.get("consent") or {}).get("id") or "")] \
                + [str((r or {}).get("consent_id") or "") for r in parts.values()]
        revoke = getattr(self.ports, "consent_revoke", None)
        for cid in dict.fromkeys(c for c in took_back if c):
            if callable(revoke) and self._consent_status(cid) == "granted":
                try:
                    revoke(cid, OWNER_STOPPED_CARD_LINE)   # her Yes on a build that never started is taken back
                except TypeError:
                    revoke(cid)
                except Exception:  # noqa: BLE001 - it can't start anyway (stopped)
                    logger.info("plan Yes %s not taken back", cid)

    def _apps_added(self, build_id: str) -> list[str]:
        """The apps this build really installed, by their names, from the Registry (never a free site, a library-only
        job, or an app it reused): what its tries installed, what its working jobs say they installed, its store adds."""
        b = self.store.read(build_id) or {}
        ids = set(self.trials.installed_ids(build_id))
        for j in b.get("jobs") or []:
            run = j.get("run") or {}
            result = run.get("result") if isinstance(run.get("result"), dict) else {}
            pkg = str(result.get("package") or "")
            if (run.get("state") == "working" and pkg and not result.get("site") and result.get("by") != "knowledge"
                    and pkg != str((j.get("plan") or {}).get("reuse") or "")):
                ids.add(pkg)
        for a in ((b.get("store_adds") or {}).get("apps") or []) if isinstance(b.get("store_adds"), dict) else []:
            if a.get("state") == "added" and a.get("kind") != "model" and a.get("package"):
                ids.add(store.bare_id(str(a["package"])))
        names = []
        for i in sorted(ids):
            row = self.registry.get(i) if self.registry is not None else None
            if isinstance(row, dict) and row.get("status") != "removed":
                names.append(str(row.get("name") or i))
        return names

    def _stoppable(self, b: dict) -> bool:
        """Something of this build still goes or waits: its process, a try, planning, store adds, a job not ended, or
        its plan card (waiting, or said Yes to and not started)."""
        if self.running(b["id"]) or b.get("planning") or self.trials.of_build(b["id"]):
            return True
        if (self.store_phase.record(b["id"]) or {}).get("state") in store_phase.RUNNING + ("asking",):
            return True
        if isinstance(b.get("stopped"), dict):
            return self.stop_unfinished(b["id"], b)     # D212: a stop a hard stop of the Core cut off finishes on her press
        if b.get("replaced_by"):
            return False
        jobs = b.get("jobs") or []
        if b.get("yes"):
            return any((j.get("run") or {}).get("state") in store.ACTIVE for j in jobs)
        cid = str((b.get("consent") or {}).get("id") or "")
        return bool(cid) and self._consent_status(cid) in ("pending", "granted") \
            and not any((j.get("run") or {}).get("state") in store.NO_YES_ENDS for j in jobs)

    def _stop_store_adds(self, build_id: str) -> None:
        """D212: the store phase stops before its next add (its thread no longer owns the phase, so it does nothing more
        and never starts the build); an add already under way finishes, and that app stays."""
        def fn(x: dict) -> None:
            rec = x.get("store_adds")
            if not isinstance(rec, dict) or rec.get("state") not in store_phase.RUNNING + ("asking",):
                return
            rec.update(state="done", owner="stopped", line=OWNER_STOPPED_LINE)
            rec.setdefault("said", []).append(OWNER_STOPPED_LINE)
            for a in rec.get("apps") or []:
                if a.get("state") not in ("added", "not_added"):
                    a.update(state="not_added", line=OWNER_STOPPED_LINE)
        with self.store_phase._lock:
            self.store.change(build_id, fn)

    @staticmethod
    def card_of_build(rec: dict, build_id: str) -> bool:
        """D212: is this consent card one of *build_id*'s? Only by the full build id the card itself carries: its plan
        card and Check again card (``covers.build``), its other cards (``covers.of_build``), its hold and setup-program
        cards and every install card the Package Manager raised for it (``card.for_build``; a plan-covered one names
        it in ``card.plan.build``). Never by the shape of a target: a package's own card is never taken for a build's."""
        covers = rec.get("covers") if isinstance(rec.get("covers"), dict) else {}
        card = rec.get("card") if isinstance(rec.get("card"), dict) else {}
        plan = card.get("plan") if isinstance(card.get("plan"), dict) else {}
        return bool(build_id) and build_id in (str(covers.get("build") or ""), str(covers.get("of_build") or ""),
                                               str(card.get("for_build") or ""), str(plan.get("build") or ""))

    def _close_build_cards(self, build_id: str) -> None:
        """D212: every card of this build still waiting, found in the consent store itself by this build's id (never
        from the lists the stop happens to hold), closes with "Stopped by you, so this card is closed." A card raised by
        an installed app ("Keep this change") is not the build's and stays."""
        lister = getattr(self.ports, "consent_pending", None)
        known = [str(a.get("card")) for a in (self.store_phase.record(build_id) or {}).get("apps") or []
                 if isinstance(a, dict) and a.get("card")]
        try:
            pending = lister() if callable(lister) else []
        except Exception:  # noqa: BLE001 - what it knows still closes
            logger.exception("the cards of build %s could not be listed", build_id)
            pending = []
        mine = [str(r.get("consent_id") or "") for r in pending if isinstance(r, dict) and self.card_of_build(r, build_id)]
        b = self.store.read(build_id) or {}
        again = b.get("again") if isinstance(b.get("again"), dict) else {}
        parts = b.get("parts") if isinstance(b.get("parts"), dict) else {}
        known += [str((b.get("consent") or {}).get("id") or ""), str(again.get("consent_id") or "")] \
            + [str((r or {}).get("consent_id") or "") for r in parts.values()]
        self._expire([c for c in dict.fromkeys(mine + known) if c])

    def _expire(self, cids: list[str]) -> None:
        for cid in cids:
            try:
                if self._consent_status(cid) == "pending":
                    self.ports.consent_expire(cid, OWNER_STOPPED_CARD_LINE)
            except Exception:  # noqa: BLE001 - a card ends by itself after its time
                logger.info("card %s not closed", cid)

    def use_offers(self, build_id: str, consent_id: str, use: Any, by: str = "owner") -> dict:
        """Her ticks on the plan card's offers (job numbers), from her own answer; only while the card waits."""
        return self.store.set_use(build_id, consent_id, use if isinstance(use, list) else [], by=by,
                                  pending=self._card_waiting)

    def _card_waiting(self, cid: str) -> bool:
        """The plan card still waits for her answer (unknown: no, fail closed)."""
        state = getattr(self.ports, "consent_state", None)
        try:
            if callable(state):
                return (state(cid) or {}).get("status") == "pending"
            return self.ports.consent_record(cid) is None and bool(cid)
        except Exception:  # noqa: BLE001 - can't tell: not waiting
            return False

    def _granted(self, rec: dict) -> None:
        """The consent store's Yes listener: a build's plan card was granted, so its ticks are fixed now."""
        covers = rec.get("covers") if isinstance(rec, dict) and isinstance(rec.get("covers"), dict) else {}
        build_id = str(covers.get("build") or "")
        if not build_id or not covers.get("plan_sha"):
            return
        if build_id in self._cards_out:
            self._cards_out[build_id] = self._now() + CARD_YES_S     # the start that follows her Yes takes over (D153)
        try:
            self.store.fix_use(build_id, str(rec.get("consent_id") or ""))
        except Exception:  # noqa: BLE001 - no copy means no tick counts (start reads only the copy)
            logger.exception("ticks of build %s not fixed", build_id)
            return
        # Lane I16: ticked store apps are added now, whichever path asked for the Yes; the build starts after.
        # D189: only once every other card of this build has her answer (the last answer starts it, _part_answered).
        adding = False
        try:
            waiting = self._parts_waiting(self.store.read(build_id) or {})
            if waiting:                                # D153: her other cards are out still, so they hold as the plan's did
                self._card_out(build_id)
            adding = not waiting and bool(self.store_phase.begin(build_id, str(rec.get("consent_id") or "")))
        except Exception:  # noqa: BLE001 - start (from the wizard, chat or Desktop) begins it again
            logger.exception("store adds of build %s not begun", build_id)
        # D68: while store apps or a model are added first, her Yes lends the build its keys now, so an idle lock
        # meanwhile never stops it. Only for THIS build's own plan card (its consent id and plan sha, the same check
        # as the start); with nothing to add, the start that follows her Yes lends them. Never breaks her answer.
        try:
            b = self.store.read(build_id)
            cid = str(rec.get("consent_id") or "")
            if adding and b is not None and not b.get("yes") and not self._yes_ok(b, cid):
                self.take_keys(build_id)
        except Exception:  # noqa: BLE001 - the build borrows its key when it starts, as before
            logger.exception("keys of build %s not taken at the Yes", build_id)

    def _answered(self, rec: dict) -> None:
        """The consent store's answer listener: a build's plan card ended with no Yes (her No, or no answer in
        time). Its jobs end with one plain line, Toolsmith's process for it ends (if one still runs), its token
        goes, and its build grants on the Bridge close. A Yes is handled by ``start``, never here. D189: an answer on one of
        the build's other cards is :meth:`_part_answered`'s, and a plan's No closes those cards too."""
        if not isinstance(rec, dict):
            return
        try:
            if self._part_answered(rec):
                return
        except Exception:  # noqa: BLE001 - never breaks her answer; Builder's start covers a missed one
            logger.exception("an answer on a build's card was not taken")
            return
        if rec.get("status") not in ("declined", "expired"):
            return
        covers = rec.get("covers") if isinstance(rec.get("covers"), dict) else {}
        scope = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
        build_id = str(covers.get("build") or "")
        self._cards_out.pop(build_id, None)            # her No, or no answer in time: the card holds nothing now (D153)
        if build_id and self.stopped(build_id):
            return                                     # D212: her Stop closed it; the stop says so, never "no answer"
        if not build_id or not covers.get("plan_sha") or scope.get("kind") != "package"                 or scope.get("target") != store.bridge_target(build_id):
            return
        try:
            if not self.store.end_without_yes(build_id, str(rec.get("consent_id") or ""), rec["status"]):
                return
        except Exception:  # noqa: BLE001 - never breaks her answer; the build stays as it was
            logger.exception("build %s did not end after its plan card", build_id)
            return
        self._close_parts(self.store.read(build_id) or {}, store.SAID_NO_LINE)     # D189: its other cards close too
        self.end_keys(build_id)                        # no Yes: nothing of this build keeps a key (D68)
        with self._lock:
            child = self._children.get(build_id)
        if child is not None and not child.wait(0):
            child.stop()                               # its on_exit (_child_done) closes the rest
            return
        if self.tokens is not None:
            self.tokens.revoke_toolsmith(build_id)
        self._bridge("bridge_build_end", build_id)     # only narrows: nothing of this build stays open

    def _installed_ids(self) -> set[str]:
        """The installed apps and tools an offer may name (the Registry's own rows)."""
        from ..toolsmith import find
        rows = self.registry.list() if self.registry is not None else []
        return {str(r.get("id")) for r in rows if r.get("kind") in find.REUSE_KINDS
                and r.get("status") in find.REUSE_STATUS}

    def _hook_caretaker(self) -> None:
        """Re-scan running tries' start-up files on every Caretaker tick (L1's ``on_tick`` hook list), and hand the
        tries to Zone 3's bypass watch (D198: a native try that goes around the Bridge is ended)."""
        c = getattr(self.ports, "caretaker", None)
        hooks = getattr(c, "on_tick", None)
        if isinstance(hooks, list) and self.trials.rescan_all not in hooks:
            hooks.append(self.trials.rescan_all)
        z = self.ports.zone3() if callable(getattr(self.ports, "zone3", None)) else None
        sources = getattr(z, "watch_sources", None)
        if isinstance(sources, list) and self.trials not in sources:
            sources.append(self.trials)                # D198: the bypass watch covers native tries too

    def paused_reason(self) -> str:
        """Why Toolsmith is paused, in plain words; "" when it is not. Safe mode is read from Caretaker too,
        so a host made after safe mode began is paused as well. Can't tell = paused (fail closed)."""
        if self._paused:
            return self._paused
        c = getattr(self.ports, "caretaker", None)
        if c is None:
            return ""
        try:
            if getattr(c, "in_safe_mode", False) is True:
                return " ".join(str(r) for r in c.safe_reasons) or "A safety check failed."
        except Exception:  # noqa: BLE001
            return CANT_TELL
        return ""

    def _refuse_if_paused(self) -> None:
        why = self.paused_reason()
        if why:
            raise Paused(PAUSED_LINE.format(why=why if why.endswith(".") else why + "."))

    def pause(self, reason: str = "") -> str:
        """Safe mode: Toolsmith is paused until the Core restarts (01 "Core start"). Every plan, start and
        agent route refuses with the reason (:meth:`_refuse_if_paused`); Toolsmith's processes and every
        process its tries started are stopped now (each by its Job Object)."""
        why = " ".join(str(reason or "").split())[:300] or self.paused_reason() or "A safety check failed."
        with self._lock:
            if not self._paused:
                self._paused = why
            self._stopping = True
            children = list(self._children.values())
        for c in children:
            try:
                c.stop()                           # its Job Object: the process and all it started
            except Exception:  # noqa: BLE001 - the next one still stops
                pass
        for b in self.store.all():
            for rec in self.trials.of_build(b["id"]):
                try:
                    self.trials.end(rec)
                except Exception:  # noqa: BLE001
                    pass
            self.trials.forget_build(b["id"])
        self._end_all_keys()                       # safe mode: every key a Yes lent goes back now (D68)
        for c in children:
            try:
                c.wait(5)
            except Exception:  # noqa: BLE001
                pass
        return "Toolsmith is paused"

    def card(self, card: dict) -> None:
        """A card for her (from L4's HookGuard and safe mode): kept here and on Zone 3's own list."""
        self.cards.append(dict(card))
        z = self.ports.zone3() if hasattr(self.ports, "zone3") else None
        if z is not None and isinstance(getattr(z, "cards", None), list):
            z.cards.append(dict(card))

    def safe_mode(self, reason: str) -> None:
        """Safe mode (01 "Core start"): Toolsmith stops (every try ends), the Bridge closes, the vault
        locks, nothing new installs, one card. Called by L4's HookGuard on a change to the Core's own Python.
        Toolsmith pauses first, so it is paused even when the rest can't run."""
        from ...caretaker.caretaker import plain_reason
        self.pause(plain_reason(reason))
        done = self.ports.safe_mode(reason) if hasattr(self.ports, "safe_mode") else []
        self.card({"kind": "safe_mode", "reason": str(reason)[:80], "done": done,
                   "line": "PuffPAI went into safe mode: " + (", ".join(done) or "Toolsmith stopped") + "."})

    def next_app(self, job_id: str) -> None:
        with self._lock:
            self._next.add(job_id)

    def stop(self, timeout: float = 30.0, grace_s: float = 5.0) -> None:
        """Stop every build (D18): Toolsmith's processes end, and so does everything their tries started.
        *grace_s*: how long each process may take to end by itself first (0 at Core stop: Ctrl+C stops at once)."""
        self._stopping = True
        with self._lock:
            children = list(self._children.values())
        end = time.monotonic() + timeout
        for c in children:
            c.wait(max(0.0, min(grace_s, end - time.monotonic())))
            c.stop()
            c.wait(max(0.0, end - time.monotonic()))
        for b in self.store.all():
            for rec in self.trials.of_build(b["id"]):
                self.trials.end(rec)
        self._end_all_keys()                       # closing BuildBot ends every key a Yes lent (D68), even one
                                                   # taken while store apps were added, with no process yet

    def view(self, build_id: str) -> dict:
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        b = self._settled(b)
        b.pop("her_words", None)                   # D233 (reading form): her raw message is never kept or shown
        ledger = self._ledger(build_id).read()
        b["cost"] = {"usd": round(float(ledger.get("total_usd") or 0.0), 4), "calls": ledger.get("calls", 0)}
        for j in b["jobs"]:
            j["status"] = store.job_status(b, j)
            if store.library_job(j):
                j["library"] = True                # D123: every screen says no app yet
        b["keys"] = self.keys_view(b)
        b.update(self.model_said(b, self.settings(), self._companies()))   # D209: planned with, and uses now
        b["knowledge_missing"] = knowledge_mod.missing(b)    # D160: what its fetch did not read, "" when nothing
        b["todo"] = held_words.todo(b["jobs"]) if b.get("yes") else ""   # D182: one line when every job left waits on her
        # D189: the build's other cards, in order, each with its answer as the consent store has it now.
        parts = b.get("parts") if isinstance(b.get("parts"), dict) else {}
        b["other_cards"] = [{"part": p, "title": store.PART_TITLES[p], "consent_id": str(parts[p]["consent_id"]),
                            "status": self._consent_status(str(parts[p]["consent_id"]))}
                           for p in store.PARTS if (parts.get(p) or {}).get("consent_id")]
        waiting = [c["part"] for c in b["other_cards"] if c["status"] == "pending"]
        b["parts_waiting"] = waiting if not b.get("yes") else []
        cid = str((b.get("consent") or {}).get("id") or "")
        # Every card answered and her plan Yes there, but not started (a start that failed): Builder offers the start.
        b["start_ready"] = bool(parts) and not b.get("yes") and not waiting and not b.get("replaced_by") and bool(cid) \
            and not self._yes_ok(b, cid) and self._consent_status(cid) == "granted" \
            and (self.store_phase.record(build_id) or {}).get("state") not in store_phase.RUNNING
        return b

    # -- keys for the life of a build (D68, lane I19a) ---------------------------------------

    def take_keys(self, build_id: str) -> str:
        """Her Yes: borrow this build's keys now, kept until the build ends (D68). The cloud model's key when
        the build uses one; her GitHub key when one is saved and the vault is open (never a reason to ask for
        her PIN: searches go unkeyed without it). Returns "" when done or nothing is needed, "locked" when
        the build needs its cloud key and the vault is locked (the build view says ``keys.unlock``). Never
        raises: the build still starts and waits for the vault as before (lane I18a)."""
        out = ""
        b = self.store.read(build_id)
        if b is None or not self.may_hold_keys(build_id, live=False):
            return out
        try:
            if self._cloud_for(b, self.settings()):
                self._sender(build_id).probe()
        except CloudWaitVault:
            out = "locked"
        except CloudError:
            pass                                       # no key saved, no Yes for that company: the job says so
        except Exception:  # noqa: BLE001
            logger.exception("the cloud key of build %s was not taken", build_id)
        self._github_lease(build_id)
        return out

    def _github_lease(self, build_id: str) -> None:
        lend = getattr(self.ports, "lend_key", None)
        if not callable(lend):
            return
        with self._lock:
            kept = self._gh_leases.get(build_id)
        if kept and self._lease_live(kept):
            return
        try:
            handle = lend(GITHUB_KEY_NAME, "toolsmith", GITHUB_PURPOSE, hosts=(GITHUB_API_HOST,), job=build_id)
        except Exception:  # noqa: BLE001 - none saved, the vault locked: searches go unkeyed, as before
            return
        with self._lock:
            old = self._gh_leases.get(build_id)
            self._gh_leases[build_id] = str(handle)
        if old:
            self._end_handle(old)

    def _lease_live(self, handle: str) -> bool:
        live = getattr(self.ports, "lease_live", None)
        if not callable(live):
            return True
        try:
            return bool(live(handle))
        except Exception:  # noqa: BLE001
            return False

    def _end_handle(self, handle: str) -> None:
        end = getattr(self.ports, "end_lease", None)
        if callable(end):
            try:
                end(handle)
            except Exception:  # noqa: BLE001 - Archivist also ends it at its 3 hour cap
                pass

    def may_hold_keys(self, build_id: str, *, live: bool = True) -> bool:
        """THE rule for this build's keys (D68): not in safe mode, not replaced, a Yes (the build's own, or its
        store phase adding apps for that Yes), and, with *live*, a run going on now (Toolsmith's process, or the
        store phase that starts it). Every path that may end a build asks this (:meth:`settle_keys`)."""
        if self.paused_reason():
            return False
        b = self.store.read(build_id)
        if b is None or b.get("replaced_by"):
            return False
        adding = (self.store_phase.record(build_id) or {}).get("state") in store_phase.RUNNING
        if not (b.get("yes") or adding):
            return False
        return not live or adding or self.running(build_id)

    def settle_keys(self, build_id: str) -> None:
        """Keys only while :meth:`may_hold_keys` says so: otherwise they go back now."""
        try:
            keep = self.may_hold_keys(build_id)
        except Exception:  # noqa: BLE001 - can't tell: give them back (fail closed)
            keep = False
        if not keep:
            self.end_keys(build_id)

    def _end_all_keys(self) -> None:
        with self._lock:
            lent = set(self._senders) | set(self._gh_leases)
        for build_id in lent:
            self.end_keys(build_id)

    def end_keys(self, build_id: str) -> None:
        """The build ended (its process ended, it did not start, a No): every key it borrowed goes back now, and a store
        card the goal's conversation raised and she never answered closes, so a later Yes installs nothing (D152)."""
        with self._lock:
            done = self._senders.pop(build_id, None)
            gh = self._gh_leases.pop(build_id, None)
            cards = self._store_cards.pop(build_id, None) or {}
        if done is not None:
            done.close()
        if gh:
            self._end_handle(gh)
        for cid, mine in cards.items():
            try:
                if (self.ports.consent_state(cid) or {}).get("status") == "pending":
                    self.ports.consent_expire(cid, f"{mine['name']} was not added: the build ended before your answer.")
            except Exception:  # noqa: BLE001 - it ends by itself in ten minutes
                logger.exception("store card %s not closed", cid)

    def keys_view(self, b: dict) -> dict:
        """For her Yes in one step (D68): ``cloud`` (this build uses a cloud model's key), ``leased`` (it holds
        a live lease for it now) and ``unlock`` (it needs that key, holds none, and the vault is locked now, so
        the Desktop asks for her PIN with the Yes). Reading this never unlocks and never counts as vault use."""
        try:
            cloud = self._cloud_for(b, self.settings())
        except Exception:  # noqa: BLE001
            cloud = False
        with self._lock:
            s = self._senders.get(b.get("id"))
        leased = bool(cloud and s is not None and s.leased())
        locked = False
        opened = getattr(self.ports, "vault_open", None)
        if cloud and not leased and callable(opened):
            try:
                locked = opened() is False
            except Exception:  # noqa: BLE001 - can't tell: not asked here; the build still waits plainly
                locked = False
        # D160: its next Check again only reads what its fetch missed, with no job going on: no key, so no PIN to ask.
        if locked and knowledge_mod.missing(b) and not self._again_jobs(b, cloud) \
                and not any((j.get("run") or {}).get("state") in store.ACTIVE for j in b.get("jobs") or []):
            locked = False
        return {"cloud": cloud, "leased": leased, "unlock": bool(cloud and not leased and locked)}

    def job(self, job_id: str) -> dict:
        b = self.view(str(job_id).rsplit("-", 1)[0])
        for j in b["jobs"]:
            if j["id"] == job_id:
                return j
        raise KeyError(job_id)

    # -- Toolsmith's process ---------------------------------------------------------

    def _launch(self, do: str, build_id: str) -> Any:
        if self.stopped(build_id):                     # D212: she is stopping it, or stopped it
            self._launch_failed[build_id] = OWNER_STOPPED_LINE
            return None
        why = self.paused_reason()
        if why:                                    # the last gate before a process: never in safe mode
            line = PAUSED_LINE.format(why=why if why.endswith(".") else why + ".")
            self.store.change(build_id, lambda x: x.update(planning=False, said=line))
            raise Paused(line)
        if self.tokens is None:
            self.store.change(build_id, lambda x: x.update(planning=False, said="Toolsmith can't start yet: "
                                                           "the Core has no token store."))
            self._launch_failed[build_id] = "the Core has no token store"
            return None
        token = self.tokens.issue_toolsmith(build_id)
        if do == "plan":
            with self._lock:
                self._queries_asked.pop(build_id, None)   # each plan run has its own /queries asks
                self._searches.pop(build_id, None)        # and its own ask loop searches (D249)
                self._words.pop(build_id, None)           # and its own record of who chose its words (D241)
            self.store.change(build_id, lambda x: [x.pop(k, None) for k in ("github_searches", "searches_by_place",
                                                                            "read_whole", "web_off", "held_names")])
        cache = self.state / "cache" / "toolsmith"
        # Its build grants open now and close in _child_done, whatever way the process ends (Z3 section 2).
        # D189: the plan Yes's install hosts (what a try downloads with) open only with her Yes on the tries card too.
        now = self.store.read(build_id) or {}
        self._bridge("bridge_build_open", build_id, (now.get("consent") or {}).get("id"), not self.part_why_not(now, "tries"))
        if do == "plan":
            self._store_first(build_id)            # D242: the store's list is there before the plan looks in it
        if do == "build":                          # D182: its work, from before its first status write
            jobs = (self.store.read(build_id) or {}).get("jobs") or []
            self._job_states[build_id] = {str(j.get("id")): str((j.get("run") or {}).get("state") or "planned")
                                          for j in jobs if isinstance(j, dict)}
            self._heard[build_id] = self._now()
        try:
            child = self.runner.launch(do, build_id, token, cache=cache,
                                       on_exit=lambda code: self._child_done(build_id, do, code))
        except Exception as exc:  # noqa: BLE001 - it did not start: say so, leave nothing open
            self._launch_failed[build_id] = type(exc).__name__
            self._child_done(build_id, do, None)
            return None
        finally:
            token = ""
        with self._lock:
            if not child.wait(0):              # still running (a finished one already cleaned up)
                self._children[build_id] = child
        if self.stopped(build_id) and not child.wait(0):
            child.stop()                       # D212: her Stop came while it was launched: it ends now
        if do == "build":
            self._cards_out.pop(build_id, None)     # the process counts as live from here (D153)
        return child

    def _child_done(self, build_id: str, do: str, code: int | None) -> None:
        """Toolsmith's process ended: its token goes, its open tries end, mid-way jobs hold, and its build
        grants on the Bridge close (done, not yet, gave up, an error, a stop: every way ends here)."""
        try:
            if self.tokens is not None:
                self.tokens.revoke_toolsmith(build_id)
            for rec in self.trials.of_build(build_id):
                if rec.kept:                           # D177: a made app not done yet waits for "Try again"
                    continue
                try:
                    self.trials.end(rec)
                except Exception:  # noqa: BLE001 - the next one still ends
                    pass
            if do == "build":
                self.trials.forget_build(build_id)    # its hold cards still waiting close
        finally:
            try:
                self._bridge("bridge_build_end", build_id)
            finally:
                # Lane I11: its knowledge grants close here whatever failed above or in end_build (logged),
                # never left open until the next Core start.
                self._bridge("bridge_knowledge_end", build_id)
        line = STOPPED_LINE if code == 0 else CRASHED_LINE
        with self._lock:
            mine = build_id in self._owner_stops          # D212: she stopped it; that is what it says
        left, crashed = self._left_by(build_id) if do == "build" and not mine else ({}, "")

        def fn(b: dict) -> None:
            if do == "plan" and b.get("planning"):
                b.update(planning=False, said=OWNER_STOPPED_LINE if mine else NO_PLAN_LINE)
            if do == "build":
                for j in b["jobs"]:
                    if j["run"].get("state") in store.ACTIVE:
                        what = left.get(j["id"]) or crashed
                        j["run"].update(state="held", line=OWNER_STOPPED_LINE if mine else
                                        STOPPED_BY_LINE.format(what=what) if what else line,
                                        trying=None, since=settings_mod.now())
                        if mine:                       # D212: the chip says her Stop, not a stop on its own
                            j["run"].update(heading=store.OWNER_STOPPED_HEADING, cause="stopped_by_you")
                knowledge_mod.end_unfinished(b)        # a fetch it did not finish ends with a plain line
        with self.knowledge._lock(build_id):           # never while a knowledge step still writes
            self.store.change(build_id, fn)
        with self._lock:
            self._children.pop(build_id, None)
        self._job_states.pop(build_id, None)         # D182: no process, no work (the vault's normal timer from now)
        self._heard.pop(build_id, None)
        if do == "build":
            self.end_keys(build_id)                    # its key leases end with the build (D41, D68)

    def _left_by(self, build_id: str) -> tuple[dict[str, str], str]:
        """What Toolsmith's agent log says stopped its jobs (lane I18a): ``({job id: class name}, the class the
        whole process stopped on)``. Only a class name is read from a line, never anything else in it."""
        log_dir = getattr(self.runner, "log_dir", None)
        if not log_dir:
            return {}, ""
        try:
            with open(Path(log_dir) / f"agent-{build_id}.log", "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - _LOG_TAIL_BYTES))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            return {}, ""
        lines = [x.strip() for x in text.splitlines()]
        start = "Toolsmith: " + agent_mod.BUILD_STARTED
        if start in lines:                             # the log is appended to: only this run's lines count
            lines = lines[len(lines) - 1 - lines[::-1].index(start):]
        left: dict[str, str] = {}
        crashed = ""
        for raw in lines:
            m = _LEFT_RE.match(raw)
            if m:
                left[m.group(1)] = m.group(2)
                continue
            m = _CRASH_RE.match(raw)
            if m:
                crashed = m.group(1)
        return left, crashed

    def _bridge(self, name: str, *args: Any) -> None:
        """The Bridge's build grants (``Ports.bridge_build_open`` / ``bridge_build_end``). A port that is not
        there opens nothing; one that breaks is logged (the Core's next start closes what was left)."""
        fn = getattr(self.ports, name, None)
        if not callable(fn):
            return
        try:
            fn(*args)
        except Exception:  # noqa: BLE001 - never stops a build's own clean-up
            logger.exception("the Bridge's build grants (%s) for %s", name, args[0] if args else "")

    # -- the routes Toolsmith's process may call (its token is bound to *build_id*) ---

    def _build(self, build_id: str, *, after_yes: bool = True) -> dict:
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        if self.stopped(build_id, b):                  # D212: a step already on its way when she stopped it
            raise Refused(OWNER_STOPPED_LINE)
        self.trials.rescan_all(build_id)               # every Toolsmith step: its running tries are re-checked
        if after_yes and not b.get("yes"):
            raise Refused("This build has no Yes yet.")
        return b

    def _job_of(self, b: dict, job_id: str) -> dict:
        job = next((j for j in b["jobs"] if j["id"] == job_id), None)
        if job is None:
            raise KeyError(job_id)
        return job

    def agent_build(self, build_id: str) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        st = self.settings()
        cloud = self._cloud_for(b, st)
        return {"build": {"id": b["id"], "goal": b["goal"], "jobs_in": b["jobs_in"], "jobs": b["jobs"],
                          "planning": bool(b.get("planning")), "yes": bool(b.get("yes")),
                          "knowledge": bool((b.get("knowledge_plan") or {}).get("topics")),
                          "books_only": bool(b.get("books_only")),
                          "agent_ask": bool(b.get("agent_ask")) and not b.get("books_only"),   # D249: the ask loop
                          "ask": self._asks.get(str(b["id"]), "") if b.get("planning") else "",   # D249: her message
                          "read_rule": bool(b.get("read_rule")),   # D249: with no model, the word rule reads her words
                          # D239: a reading ask: the brain picks its topics when she named no subject in the form, else
                          # the phrases of her words the Core kept (screened when she asked)
                          "read_ask": bool(b.get("read_ask")),
                          "read_dropped": bool(b.get("read_ask") and b.get("read_dropped")),
                          "read_listed": bool(b.get("read_ask") and b.get("read_listed")),     # D248: her list is the topics
                          "read_fallback": [str(t) for t in b.get("read_fallback") or [] if isinstance(t, str)]
                          [:knowledge_mod.MAX_LISTED],
                          "reads_knowledge": knowledge_mod.wanted(b),     # D233: no topics are asked for when False
                          # D233 (reading form): her own subjects (a list) for any build but books only and the wizard's
                          # (a setup re-plan sends the old build's topics: the brain is not asked again)
                          "read_subjects": knowledge_mod.fixed_subjects(b) if not isinstance(b.get("replan_topics"), list)
                          else list(b["replan_topics"]),
                          # D167: the found skills her Yes kept, added before the jobs; a Check again does not add them twice
                          "skills": list((b.get("use_fixed") or {}).get("skills") or []), "again": bool(b.get("again"))},
                "settings": {"budgets": st["budgets"], "timing": st["timing"], "where": "cloud" if cloud else "local",
                             "provider": st.get("provider") if cloud else None,
                             "model": st.get("model") if cloud else None,
                             "company": self._company(st) if cloud else ""},
                "shell": "none", "os_name": "Windows" if os.name == "nt" else "macOS" if sys.platform == "darwin" else "Linux",
                "stop": self._stopping, "tries_found": not public_read.found_why_not(self, b), "local_goal": self._local_goal(),
                # D189: her answer on the make card (a build before D189: as tries_found was), and whether she said No
                "makes": not public_read.found_why_not(self, b, "make"), "make_said_no": self.part_said_no(b, "make"),
                "bridge_closed": self._bridge_closed(), **self._places(b)}

    def _bridge_closed(self) -> bool:
        """Does the Bridge read closed right now (D151)? Words only. Ports that can't say: no."""
        read = getattr(self.ports, "bridge_closed", None)
        try:
            return callable(read) and read() is True
        except Exception:  # noqa: BLE001 - only words: can't tell is the usual words
            return False

    def _search_closed(self, body: dict) -> bool:
        """Is the closed Bridge really why this plan found so little (D151)? Toolsmith's count: it read something, every
        read was refused for a closed Bridge, none answered and none failed another way. The Core's own word: it still
        reads closed. Words only: it blocks nothing and opens nothing."""
        places = body.get("places") if isinstance(body.get("places"), dict) else {}
        reads = places.get("reads") if isinstance(places.get("reads"), dict) else {}
        closed, other = reads.get("closed"), reads.get("other")
        if type(closed) is not int or type(other) is not int or closed < 1 or other != 0:
            return False
        return self._bridge_closed()

    def _places(self, b: dict) -> dict:
        """``search_places``: the hosts Toolsmith may ask right now; ``web_ready``: the ``web`` rows that are on (her
        Yes for its key, the search on, the vault lends the key, and it was not refused on this plan), whose hosts
        are in ``search_places`` too. ``owner_apis``: the APIs she added that are on, the same way, plus a Test that read
        results; each is in ``web_ready`` too. Never a key value. Read without a line in the outside log. Can't tell:
        none (fail closed)."""
        ports = self.ports
        try:
            places = [str(h) for h in ports.search_places()]
        except Exception:  # noqa: BLE001 - no fake, no Zone 3, a broken read
            places = []
        ready: list[str] = []
        owner: list[dict] = []
        if b.get("planning") or self._keys_after_plan(b):
            for rid, row in address.key_rows().items():
                try:
                    if rid not in (b.get("web_off") or []) and ports.bridge_peek("toolsmith:search", row["host"]) \
                            and self._shipped_key_yes(row) and self._web_key_lends(b["id"], row):
                        ready.append(rid)
                        places.append(row["host"])
                except Exception:  # noqa: BLE001 - can't tell: that row stays off
                    continue
            for rid, row in self._owner_rows().items():
                try:
                    if row.get("_live") and rid not in (b.get("web_off") or []) \
                            and ports.bridge_peek("toolsmith:search", row["host"]) \
                            and (not row["key"] or self._web_key_lends(b["id"], row)):
                        ready.append(rid)
                        places.append(row["host"])
                        owner.append(owner_apis.public(row))
                except Exception:  # noqa: BLE001 - can't tell: that row stays off
                    continue
        return {"search_places": list(dict.fromkeys(places)), "web_ready": ready, "owner_apis": owner}

    def _keys_after_plan(self, b: dict) -> bool:
        """Her saved search keys after planning (D121): only while her cloud build runs under a live plan Yes that holds
        ``reads_public`` (:func:`.public_read.why_not`). A local plan, an ended build or an older Yes: no. Can't tell: no."""
        try:
            return not b.get("planning") and not public_read.why_not(self, b)[0]
        except Exception:  # noqa: BLE001 - no decision means no
            return False

    def _owner_rows(self) -> dict[str, dict]:
        """The APIs she added, as ``address.row_read`` takes them, each with her Yes checked right now. Can't read her
        Yes: none is live (fail closed)."""
        read = getattr(self.ports, "search_yeses", None)
        try:
            records = read() if callable(read) else None
        except Exception:  # noqa: BLE001
            records = None
        return owner_apis.for_reads(self.state, records)

    def _shipped_key_yes(self, row: dict) -> bool:
        """A shipped row's Bridge grant must come from its own Yes. An API she added on the same host opens that host for
        her own row only, so it never lends the shipped row's key, and the same goes the other way (``owner_apis.yes_of``)."""
        read = getattr(self.ports, "search_yeses", None)
        records = read() if callable(read) else None
        if records is None:
            return not any(r["host"] == row["host"] for r in owner_apis.rows(self.state).values())
        named = [r for r in records if (r.get("covers") or {}).get("hosts") == [row["host"]]]
        return not named or any(not (r.get("covers") or {}).get("owner_api") for r in named)

    def agent_plan(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        if self.stopped(build_id):                     # D212: no plan, and no card, for a build she stopped
            raise Refused(OWNER_STOPPED_LINE)
        st = self._plan_choice(self.settings())        # D231: frozen tries plan on this computer
        with self._lock:
            self._asks.pop(build_id, None)             # D249: her message is not held past her plan
        # No key ever lands in the plan detail or the build log (lane I15 fix: a backstop under the key check).
        body = redact.scrub(dict(body)) if isinstance(body, dict) else {}
        raw = body.get("knowledge") if isinstance(body.get("knowledge"), dict) else {}
        known = self.store.read(build_id) or {}
        known = self._agent_route(build_id, known, body) or known
        reads, fixed = knowledge_mod.wanted(known), knowledge_mod.fixed_subjects(known)
        if fixed is not None:
            # D233 (reading form): the topics are exactly her subjects, kept when her words were first read; whatever
            # the process sent is not used. None kept: no topic at all.
            raw = {"asked": raw.get("asked"), "topics": list(fixed)}
        elif isinstance(known.get("replan_topics"), list):
            raw = {"asked": raw.get("asked"), "topics": list(known["replan_topics"])}   # D233: a setup re-plan's own
        # Topics are sent to Wikipedia and Gutenberg as search words: one the outbound privacy screen would
        # change (a key, a personal detail) is never kept; no screen here keeps none (fail closed).
        # A name from the household (the people list, her own name and what she is called) is never sent, nor a
        # capitalised word her goal never used where the model's style makes it a name. Can't read the
        # household: no topics at all (fail closed).
        body["knowledge"] = {"topics": self._screened(build_id, raw.get("topics"), held_as="topics")}
        # The build log (D84): how many topics the brain gave and how many the Core kept. Counts only.
        asked = raw.get("asked") if isinstance(raw.get("asked"), dict) else {}
        body["knowledge"]["asked"] = {**{k: _count(asked.get(k)) for k in ("jobs", "gave", "no_answer", "timed_out")},
                                      "kept": len(body["knowledge"]["topics"])}
        if not reads or (fixed is not None and not body["knowledge"]["topics"]):
            body["knowledge"]["off"] = True            # D233: the card says no knowledge is added, and why
            if known.get("read_dropped"):
                body["knowledge"]["dropped"] = True    # D233 (fourth round): her subject could not be used: said so
        elif known.get("read_ask") and known.get("read_dropped") and not body["knowledge"]["topics"]:
            body["knowledge"]["dropped"] = True        # D239: every phrase of hers was dropped by the screen: said so
        changed =self._consent_changed(st)            # said on her plan card, before her Yes (D118)
        search_closed = self._search_closed(body)      # said on her plan card too, so her Yes covers it (D151)
        if known.get("read_ask") and not search_closed:
            # D239: a reading ask whose sources could not be asked at all (no search place, or the Bridge reads closed)
            search_closed = self._bridge_closed() or not self._places(known)["search_places"]
        local_looks = st.get("where") != "cloud" and bool(self._local_goal().get("makes")) and recommend.tries_on(st)
        engine = getattr(self.ports, "box_engine", None)      # D193: a Docker engine now: found apps are tried in a box
        box = {"box": True} if callable(engine) and not engine() else {}
        b = self.store.set_plan(build_id, body, {**st, **({"consent_changed": changed} if changed else {}), **({"looks": True} if local_looks else {}), **box},
                                self._company(st),
                                installed=self._installed_ids(),
                                rows=self.registry.list() if self.registry is not None else [],
                                shop=self._store_rows(), models=self._model_offers(build_id), search_closed=search_closed,
                                open_offers=self._tool_offers(),
                                # D245 round 4: who supplied the words really used, after every screen (the Finder's
                                # own decision, and only the topics the Core kept)
                                words=self._words_said(build_id, cloud_words.used(body.get("words_from"),
                                                                                  body["knowledge"]["topics"])))
        kp = b.get("knowledge_plan") or {}
        # D121: a cloud job with no app still gets a Yes card, since after her Yes it looks further with the company's model.
        looks = self.looks_after_yes(b, st) and any(not j["plan"]["reuse"] and not j.get("pasted") for j in b["jobs"])
        if local_looks:
            self.store.change(build_id, lambda x: x.update(looks_after_yes=True))       # chat reads it (wiring)
        if not looks and not any(j["plan"]["reuse"] or j["plan"]["candidates"] or j["plan"].get("offer") or j["plan"].get("store")
                                 for j in b["jobs"]) and not kp.get("topics") and not (b.get("card") or {}).get("model_offers"):
            # Nothing to install: no Yes card at all (one that could be answered would cover nothing).
            def empty(x: dict) -> None:
                # D248: finds worth a look but nothing to say Yes to is said as such, never as "found nothing"
                nothing = (knowledge_mod.KNOWLEDGE_DROPPED_LINE if x.get("read_dropped") else knowledge_mod.NOTHING_TO_READ_LINE) \
                    if x.get("read_ask") else recommend.LOOKS_ONLY_LINE if recommend.any_items(x["jobs"]) \
                    else store.EMPTY_PLAN_LINE   # D239
                down = shelves.all_down_line(body.get("places"), find_mod.sources().get("shelves"))
                if down:                               # D248: named only when every place asked gave no answer
                    x["places_down"] = down
                    nothing = f"{nothing} {down}"
                x["consent"]["said"] = f"{store.PLAN_BRIDGE_CLOSED_LINE} {nothing}" if search_closed else nothing
                if not x.get("read_ask"):              # D242: whether the store was looked in, and what is left
                    more = store.store_lines(x.get("store_read"), x.get("store_old")) + [store.asks_left_line(x.get("asks_left"))]
                    x["consent"]["said"] = " ".join([x["consent"]["said"], *(m for m in more if m)])
                why = (x.get("words_by") or {}).get("line")
                if why:                                # D241: who chose the words, either way (D245: her company too)
                    x["consent"]["said"] = f"{x['consent']['said']} {why}"
                for j in x["jobs"]:
                    j["run"].update(state="nothing_found",           # D179: offline, no paste instruction
                                    line=store.nothing_line(j, find_mod.pasted_any(x["jobs"]) or search_closed))
            self.store.change(build_id, empty)
            return {"ok": True, "consent": None}
        covers = {"build": build_id, "plan_sha": b["plan_sha"], "card": b["card"],
                  "install_hosts": b["envelope"]["install_hosts"]}
        if b["envelope"].get("registry_hosts"):
            # D217 (round ten): on the tries card; granted only per try, never by this Yes alone (Bridge.open_registries)
            covers["registry_hosts"] = list(b["envelope"]["registry_hosts"])
        if (st.get("where") == "cloud" or local_looks) and bridge_rules.READ_PUBLIC_PAGES:
            covers["reads_public"] = True              # her Yes for public reads while this build runs (D121)
        # D189: "other apps" (tries_found, D121) is on the tries card now, never on the plan's Yes.
        if kp.get("hosts"):
            # The Core's own knowledge reads (lane I11): granted from this Yes only while this build runs.
            covers["knowledge_hosts"] = list(kp["hosts"])
        try:
            cid = self.ports.consent_request("package", store.bridge_target(build_id), covers, False,
                                             bound={"plan_sha": b["plan_sha"]}, life=self.plan_life(b))
        except NotBuilt as exc:
            self.store.change(build_id, lambda x: x["consent"].update(said=f"{exc} The plan can't get its Yes yet."))
            return {"ok": True, "consent": None}

        self._card_out(build_id)
        parts = self._raise_parts(b, cid, st, local_looks)

        def fn(x: dict) -> None:
            x["consent"]["id"] = cid
            x["parts"] = parts                         # D189: from here on, each kind needs its own card's Yes
            for j in x["jobs"]:
                j["run"]["state"] = "waiting_yes"
        self.store.change(build_id, fn)
        if self.stopped(build_id):                     # D212: she stopped it while this plan was being kept
            self._close_build_cards(build_id)
            self._finish_stop(build_id, ran=False)
            raise Refused(OWNER_STOPPED_LINE)
        return {"ok": True, "consent": cid, "parts": {p: r["consent_id"] for p, r in parts.items()}}

    # -- D189: the build's other Yes cards (tries, make, store) ----------------------------------

    def _raise_parts(self, b: dict, plan_cid: str, st: dict, local_looks: bool) -> dict:
        """Raise the plan's other cards (``store.part_cards``), each its own consent card bound to this plan's sha, with
        no default answer. ``{part: {consent_id, packages?}}``. A card that can't be raised is not here, so its kind can't
        happen (``part_why_not`` finds no Yes). The covers name the build as ``of_build``, never ``build``: no path that
        reads a plan card (its Yes starts a build) takes one of these for it."""
        out: dict[str, dict] = {}
        for part, words in (b.get("part_cards") or {}).items():
            if part not in store.PARTS or not isinstance(words, dict):
                continue
            covers = {"part": part, "of_build": b["id"], "of_plan": b["plan_sha"], "plan_card": plan_cid,
                      "card": {k: v for k, v in words.items() if k in ("title", "sentence", "lines")}}
            if part == "tries" and (st.get("where") == "cloud" or local_looks) and bridge_rules.TRY_FOUND_APPS:
                covers["tries_found"] = True           # its "other apps" line (D121), with its own Yes
            if part == "store" and words.get("more"):
                covers["store_more"] = True            # its "other store apps" line, with its own Yes
            try:
                cid = self.ports.consent_request("package", store.bridge_target(b["id"]), covers, False,
                                                 bound={"plan_sha": b["plan_sha"]}, life=self.plan_life(b))
            except NotBuilt:
                logger.warning("the %s card of build %s could not be raised; that kind does not happen", part, b["id"])
                continue
            out[part] = {"consent_id": cid, **({"packages": list(words.get("packages") or [])} if part == "store" else {})}
            if part == "store" and words.get("more"):
                out[part]["more"] = True
        return out

    def _part_record(self, b: dict, part: str) -> dict | None:
        """Her live Yes on this build's card for *part*, checked against the build and its plan sha, or None."""
        rec = (b.get("parts") or {}).get(part) if isinstance(b.get("parts"), dict) else None
        cid = str((rec or {}).get("consent_id") or "")
        if not cid or self._consent_status(cid) != "granted":
            return None
        try:
            got = self.ports.consent_record(cid)
        except Exception:  # noqa: BLE001 - can't tell is no Yes
            return None
        scope = (got or {}).get("scope") if isinstance((got or {}).get("scope"), dict) else {}
        covers = (got or {}).get("covers") if isinstance((got or {}).get("covers"), dict) else {}
        bound = (got or {}).get("bound") if isinstance((got or {}).get("bound"), dict) else {}
        if (scope.get("kind") != "package" or scope.get("target") != store.bridge_target(b["id"])
                or covers.get("part") != part or covers.get("of_build") != b["id"]
                or covers.get("of_plan") != b.get("plan_sha") or bound.get("plan_sha") != b.get("plan_sha")):
            return None
        return got

    def part_why_not(self, b: dict, part: str) -> str:
        """D189: "" when this build may do *part* (``tries``, ``make``, ``store``) now, else the plain reason. Her live Yes on
        that card, for this build and plan, read from the consent store each time, so taking it back stops the next step.
        A build planned before D189 (no ``parts``): its one Yes covered all of it, as that card said, and the older checks
        stand (``found_why_not``). ``plan``: covered by the plan's own Yes, which every caller checks already."""
        if part == "plan" or not isinstance(b.get("parts"), dict):
            return ""
        if not (b["parts"].get(part) or {}).get("consent_id"):
            return store.PART_NO_CARD.get(part, store.PART_NO_YES.get(part, "No."))
        return "" if self._part_record(b, part) is not None else store.PART_NO_YES.get(part, "No.")

    def part_said_no(self, b: dict, part: str) -> bool:
        """She answered *part*'s card with no Yes (No, no answer in time, taken back). False for a build before D189 and
        for a kind with no card."""
        rec = (b.get("parts") or {}).get(part) if isinstance(b.get("parts"), dict) else None
        cid = str((rec or {}).get("consent_id") or "")
        return bool(cid) and self._consent_status(cid) not in ("pending", "granted")

    def _parts_waiting(self, b: dict) -> list[str]:
        """The build's other cards still waiting for her answer. The build starts only when none is (D189)."""
        parts = b.get("parts") if isinstance(b.get("parts"), dict) else {}
        return [p for p in store.PARTS if (parts.get(p) or {}).get("consent_id")
                and self._consent_status(str(parts[p]["consent_id"])) == "pending"]

    def _close_parts(self, b: dict, note: str) -> None:
        """The plan ended with no Yes, or a newer plan replaced it: its other cards close too (a waiting one ends with
        *note*; a Yes given on one is taken back). Only narrows; best effort."""
        for rec in ((b.get("parts") or {}) if isinstance(b.get("parts"), dict) else {}).values():
            cid = str((rec or {}).get("consent_id") or "")
            if not cid:
                continue
            for name, args in (("consent_expire", (cid, note)), ("consent_revoke", (cid,))):
                fn = getattr(self.ports, name, None)
                if callable(fn):
                    try:
                        fn(*args)
                    except Exception:  # noqa: BLE001 - the build refuses to start anyway
                        logger.info("card %s not closed", cid)

    def _part_answered(self, rec: dict) -> bool:
        """The consent store's answer listener, for one of a build's other cards: when it was the last one she had to
        answer and her plan Yes is there, the build starts (in its own thread: never inside her answer). True when *rec*
        was such a card."""
        covers = rec.get("covers") if isinstance(rec.get("covers"), dict) else {}
        if covers.get("part") not in store.PARTS or not covers.get("of_build"):
            return False
        build_id = str(covers["of_build"])
        b = self.store.read(build_id)
        if (b is None or b.get("yes") or b.get("replaced_by") or self.stopped(build_id, b)
                or str(((b.get("parts") or {}).get(covers["part"]) or {}).get("consent_id") or "") != str(rec.get("consent_id") or "")):
            return True
        cid = str((b.get("consent") or {}).get("id") or "")
        if not cid or self._yes_ok(b, cid) or self._consent_status(cid) != "granted" or self._parts_waiting(b):
            return True
        if build_id in self._cards_out:
            self._cards_out[build_id] = self._now() + CARD_YES_S     # D153: the start that follows takes over

        def go() -> None:
            try:
                self.start(build_id, cid)
            except Exception:  # noqa: BLE001 - Builder shows "Start the build" for a build that is ready and not started
                logger.exception("build %s did not start after its last card", build_id)
        th = threading.Thread(target=go, name=f"toolsmith-start-{build_id}", daemon=True)
        with self._lock:
            self._auto_starts[build_id] = th
        th.start()
        return True

    def agent_fits(self, build_id: str, body: dict) -> dict:
        """Does an installed package fit a job? The brain gets the job's words and the Concierge's normal tools;
        it fits only when it picks one of that package's tools (``puffpai check`` item 12's test)."""
        self._refuse_if_paused()
        self._build(build_id, after_yes=False)
        body = body if isinstance(body, dict) else {}
        pkg, ask = body.get("package", ""), body.get("ask")
        if not isinstance(pkg, str) or not isinstance(ask, str) or not ask.strip():
            raise ValueError("Send {ask, package?}: the job's words, and a package id to check (or none: whose "
                             "tool does the brain pick?).")
        if body.get("store") and pkg:
            raise ValueError("A store ask names no package: it asks whose store app's tool the brain picks.")
        if pkg and (self.registry is None or self.registry.get(pkg) is None):
            raise KeyError(pkg)
        if body.get("store"):
            # Lane I10c: the same ask, with the PuffPAI store's apps' listed tools in the table; whose did it pick?
            shop = self._store_rows()
            if not shop:
                return {"ok": False, "asked": False, "called": [], "reason": "the PuffPAI store has no app to offer"}
            try:
                return self.ports.brain_picks("", " ".join(ask.split())[:300], store=shop)
            except Exception as exc:  # noqa: BLE001 - NotBuilt, or a brain that can't take the store: not asked
                return {"ok": False, "asked": False, "called": [], "reason": str(exc) or type(exc).__name__}
        try:
            return self.ports.brain_picks(pkg, " ".join(ask.split())[:300])
        except NotBuilt as exc:
            return {"ok": False, "asked": False, "called": [], "reason": str(exc)}

    def agent_now(self, build_id: str, body: dict) -> dict:
        """What Toolsmith does now while it plans: one plain line, kept on the build (never on the card)."""
        self._refuse_if_paused()
        self._build(build_id, after_yes=False)
        raw = (body or {}).get("line") if isinstance(body, dict) else None
        if not isinstance(raw, str):
            raise ValueError("line is one plain string.")
        line = redact.scrub_text(" ".join(raw.split()))[:300]
        self.store.change(build_id, lambda x: x.update(now=line, now_at=settings_mod.now()))
        return {"ok": True}

    def agent_job_status(self, build_id: str, job_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id)
        job = self._job_of(b, job_id)
        body = redact.scrub(body) if isinstance(body, dict) else {}
        self._heard[build_id] = self._now()            # D182: Toolsmith's process is at work on this build
        if body:
            self.store.job_update(build_id, job_id, body)
        state = body.get("state")
        if isinstance(state, str) and state in store.STATES:
            self._job_states.setdefault(build_id, {})[job_id] = state
            self._held_why(build_id, job_id, body)
        result = body.get("result") if isinstance(body.get("result"), dict) else None
        if body.get("state") == "working" and result:
            pkg = str(result.get("package") or "")
            if pkg and (pkg in self.trials.installed_ids(build_id) or pkg == job["plan"]["reuse"]):
                self.store.remember_proven(job, pkg)
        with self._lock:
            nxt = job_id in self._next
            self._next.discard(job_id)
        return {"ok": True, "stop": self._stopping, "next": nxt}

    def _held_why(self, build_id: str, job_id: str, body: dict) -> None:
        """D182: a held job keeps its cause (checked against the one list), the heading for it, and the technical name
        of an unexpected error (a class name, for Details only). Any other state drops them."""
        held = body.get("state") == "held"
        cause = held_words.cause(body.get("cause")) if held else ""
        raw = body.get("detail")
        detail = raw if held and isinstance(raw, str) and re.fullmatch(_CLASS, raw) else ""

        def fn(b: dict) -> None:
            for j in b.get("jobs") or []:
                if j.get("id") != job_id or not isinstance(j.get("run"), dict):
                    continue
                for k in ("cause", "heading", "detail"):
                    j["run"].pop(k, None)
                if held:
                    j["run"].update(cause=cause, heading=held_words.heading(cause))
                    if detail:
                        j["run"]["detail"] = detail
        self.store.change(build_id, fn)

    def works_now(self) -> bool:
        """D182: is a build actively working now, so the vault's idle timer does not run? Toolsmith's own build process
        alive, heard from in the last :data:`WORK_QUIET_S`, with a job of its own work left (planned or building), not
        all waiting on the owner (a card, her PIN, Check again). Memory only and no lock, like :meth:`holds_vault`.
        Paused or stopping: no."""
        if self.halted():
            return False
        now = self._now()
        for build_id, child in list(self._children.items()):
            if not _process_alive(child) or now - self._heard.get(build_id, float("-inf")) > WORK_QUIET_S:
                continue
            if any(s in WORKING_STATES for s in list(self._job_states.get(build_id, {}).values())):
                return True
        return False

    def agent_holds_ask(self, build_id: str, job_id: str) -> dict:
        """ONE hold card for the job (lane I4b): the candidates Drawbridge couldn't fully check, set aside. The
        Core writes the card; nothing here answers it."""
        self._refuse_if_paused()
        b = self._build(build_id)
        self._job_of(b, job_id)
        return self.trials.holds_ask(build_id, job_id)

    def agent_holds_state(self, build_id: str, job_id: str) -> dict:
        """Her answer to the job's hold card: which set-aside candidates Toolsmith may now try."""
        self._refuse_if_paused()
        b = self._build(build_id)
        self._job_of(b, job_id)
        return self.trials.holds_state(build_id, job_id)

    def agent_registry(self, build_id: str) -> dict:
        self._refuse_if_paused()
        self._build(build_id, after_yes=False)
        rows = self.registry.list() if self.registry is not None else []
        keep = ("id", "name", "kind", "origin", "status", "port", "ui", "health", "built_with", "description")
        out = []
        for r in rows:
            row = {k: r.get(k) for k in keep}
            # What it can do, so a job it already covers reuses it (03 Part 2, question 2).
            row["abilities"] = [{"tool": str(a.get("tool") or ""), "description": str(a.get("description") or "")}
                                for a in r.get("abilities") or [] if isinstance(a, dict)]
            row["examples"] = self._examples(str(r.get("id") or ""))
            out.append(row)
        return {"rows": out, "proven": self.store.proven(), "store": self._store_rows()}

    def _store_first(self, build_id: str) -> None:
        """D242: before Toolsmith's process plans, the official store's saved copy is brought up to date when it is
        missing or older than a plan's freshness (``store_index.PLAN_FRESH_S``, an hour), by the store page's own fetch
        (``Store.index``: the same host, the same check of the index, the same saved copy). Only when the Bridge would
        let Toolsmith's search reach the store's host right now (her online Yes, the Bridge open, her switch on; the
        build's grants are open by now), asked first without a line in the outside log, then once with one. At most
        :data:`STORE_WAIT_S` of waiting; a slower read finishes on its own and only saves its copy. Then the build keeps
        ``store_read``: whether a saved copy is there for the plan to read, and ``store_old``: when that copy was saved, if
        it is still older than an hour (it could not be read anew). Who asked for the plan does not change any of this:
        the one GET is fixed and carries nothing of anyone's. No store here at all, or a plan that never
        looks in the store (reading only, D239; only projects she pasted): nothing is read and nothing is kept."""
        st = getattr(getattr(self.ports, "packages", None), "store", None)
        b = self.store.read(build_id) or {}
        jobs = [j for j in b.get("jobs_in") or [] if isinstance(j, dict)]
        if st is None or not callable(getattr(st, "sources", None)) or b.get("books_only") \
                or (jobs and all(j.get("pasted") for j in jobs)):
            return
        try:
            entry = st.sources()[0]
            if not st.saved_fresh(entry, store_index.PLAN_FRESH_S):
                host = urllib.parse.urlsplit(str(entry["source"])).hostname or ""
                peek, decide = getattr(self.ports, "bridge_peek", None), getattr(self.ports, "bridge_decision", None)
                if host and callable(peek) and callable(decide) and peek(STORE_SUBJECT, host) is True \
                        and decide(STORE_SUBJECT, host) == "allow":
                    th = threading.Thread(target=st.index, args=(entry,), name=f"store-first-{build_id}", daemon=True)
                    th.start()
                    th.join(STORE_WAIT_S)
            saved = st.saved_index(entry)
            read = saved.get("ok") is True
            old = saved.get("fetched_at") if read and not st.saved_fresh(entry, store_index.PLAN_FRESH_S) else None
        except Exception:  # noqa: BLE001 - can't tell: the plan goes on, and says the store was not read
            logger.exception("the PuffPAI store's list was not brought up to date for build %s", build_id)
            read, old = False, None
        self.store.change(build_id, lambda x: x.update(store_read=read, **({"store_old": str(old)} if old else {})))

    def _store_rows(self) -> list[dict]:
        """The PuffPAI store's apps (built in, kind app, not installed; ``GET /v1/packages/available``'s list), with
        what their tools do from their manifests (lane I10c), then the official store's verified rows from its
        saved copy, never the network (D96; D242: :meth:`_store_first` brought it up to date before the plan began).
        [] when there is no Registry to tell."""
        if self.registry is None:
            return []
        from ...packages.store_apps import store_apps
        try:
            return store_apps(self.registry, getattr(getattr(self.ports, "packages", None), "store", None))
        except Exception:  # noqa: BLE001 - no store list: no store suggestion
            logger.exception("the PuffPAI store's list could not be read")
            return []

    def store_adds(self, build_id: str) -> list[dict]:
        """The store apps she ticked on this build's plan card (fixed at her Yes) that are not installed yet:
        ``[{package, name, job_name}]``, ``package`` as the add takes it (an id, or ``store:<id>``, D96). The wizard
        adds each with its own Yes card before the build starts."""
        b = self.store.read(build_id)
        if b is None:
            raise KeyError(build_id)
        fixed = b.get("use_fixed") if isinstance(b.get("use_fixed"), dict) else {}
        ticked = fixed.get("jobs") if isinstance(fixed.get("jobs"), dict) else {}
        # D189: her Yes on the store card, read live: each app that card listed.
        said = set(((b.get("parts") or {}).get("store") or {}).get("packages") or []) \
            if self._part_record(b, "store") is not None else set()
        out, seen = [], set()
        for j in b.get("jobs") or []:
            shop = j["plan"].get("store") or {}
            pkg = shop.get("package")
            if pkg and (ticked.get(j["id"]) == pkg or pkg in said) and pkg not in seen \
                    and (self.registry is None or self.registry.get(store.bare_id(pkg)) is None):
                seen.add(pkg)
                out.append({"package": pkg, "name": shop.get("name") or pkg, "job_name": j["name"]})
        return out

    def _examples(self, pkg_id: str) -> dict:
        """The sample asks in an installed package's manifest (the Core's one reader), or {}."""
        read = getattr(getattr(self.ports, "steward", None), "read_manifest", None)
        try:
            m = read(pkg_id) if callable(read) and pkg_id else None
        except Exception:  # noqa: BLE001 - no manifest: no examples
            m = None
        got = ((m or {}).get("abilities") or {}).get("examples") if isinstance(m, dict) else None
        if not isinstance(got, dict):
            return {}
        return {str(k): [str(x) for x in v][:5] for k, v in got.items() if isinstance(v, list)}

    def agent_read(self, build_id: str, body: dict) -> dict:
        """One public page for this cloud build (D121, :mod:`.public_read`). Plain words where it says no."""
        self._refuse_if_paused()
        return public_read.read(self, self._build(build_id, after_yes=False), body if isinstance(body, dict) else {})

    def agent_web(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        # One plain form for every address, before any check, and only that form is sent (lane I15 re-check).
        url = address.canonical(body.get("url"))
        if url is None:
            raise Refused(NOT_PLAIN_LINE)
        # A search place takes only addresses shaped like its row, so every word is in the one place screened below.
        # An API she added counts only with her Yes checked right now (owner_apis).
        owner = self._owner_rows()
        read = address.row_read(url, owner=owner, prefer=body.get("web_key") if isinstance(body.get("web_key"), str) else "")
        if read is address.REFUSED:
            raise Refused(NOT_PLAIN_LINE)
        mine = owner.get(read.row) if read is not None else None
        if mine is not None and not b.get("planning") and not self._keys_after_plan(b):
            raise Refused(OWNER_API_NOT_NOW_LINE)
        most = read.max_bytes if read is not None and read.kind == "list" and read.max_bytes else WEB_MAX_BYTES
        most = min(most, int(mine["max_bytes"])) if mine is not None else most
        try:
            limit = max(1, min(int(body.get("max_bytes") or 2_000_000), most))
        except (TypeError, ValueError):
            limit = 2_000_000
        if self._address_held(build_id, url, owner):
            raise Refused(SEARCH_HELD_LINE)
        web_key = self._web_key_row(b, url, read, body.get("web_key"), owner)
        keyed = body.get("keyed") is True and github_keyed_url(url)
        if web_key is not None:
            extra, key_state = self._web_key(build_id, web_key)
            if not extra:
                raise Refused(WEB_KEY_NEEDED_LINE.format(name=web_key.get("name") or "That place"))
            secrets = self._key_forms(extra[web_key["header"]])
        else:
            extra, key_state = self._github_key(build_id) if keyed else ({}, "")
            secrets = [extra["Authorization"][len("Bearer "):]] if extra else []
            if not extra and own_list_url(url):        # D135: read with her key or not at all, so nothing is sent
                return {"status": 0, "text": "", **({"key": key_state} if key_state else {})}
        timeout_s = _timeout_s(body.get("timeout_s"))
        accept = body.get("accept") if isinstance(body.get("accept"), str) and body["accept"] in WEB_ACCEPTS else ""
        try:
            try:
                if mine is not None:
                    status, headers, data = self._owner_get(mine, url, extra, accept=accept, max_bytes=limit,
                                                            timeout_s=timeout_s)
                else:
                    status, headers, data = self.ports.http_get(url, accept=accept, max_bytes=limit,
                                                                **({"headers": extra} if extra else {}),
                                                                **({} if timeout_s is None else {"timeout_s": timeout_s}))
            except Refused as exc:
                # The Core's own line (the Bridge closed, a redirect): no header in it, scrubbed all the same.
                raise Refused(redact.scrub(str(exc), secrets)) from None
            except (OSError, http.client.HTTPException) as exc:
                # Sent, but no answer: the plain reason (fixed words, never the error's own text) and the error's
                # class go back for the build log (lane I15).
                why = find_mod.net_reason(exc)
                out = {"status": 0, "text": "", "error": type(exc).__name__,
                       "said": "That address could not be reached" + (f": {why}." if why else ".")}
            except Exception as exc:  # noqa: BLE001 - e.g. http.client's "Invalid header value b'...'": never echoed
                out = {"status": 0, "text": "", "error": type(exc).__name__,
                       "said": "That address could not be reached."}
            else:
                if web_key is not None and int(status) in WEB_KEY_NO_MORE:
                    key_state, data = "refused", b""       # that row is off for the plan: never a second send
                    self.store.change(build_id, lambda x: x.update(web_off=sorted({*(x.get("web_off") or []), read.row})))
                elif keyed and key_state == "sent" and int(status) == 200:
                    # A keyed answer can see the owner's private projects: none of them ever reaches Toolsmith.
                    path = urllib.parse.urlsplit(url).path
                    keep = find_mod.public_search if path == "/search/repositories" else \
                        find_mod.public_list if own_list_url(url) else find_mod.public_repo
                    data = keep(data)
                if mine is not None and secrets:
                    data = owner_apis.clean_reply(data, secrets[0])
                out = {"status": int(status), "text": data.decode("utf-8", errors="replace"),
                       "headers": find_mod.rate_headers(headers)}
        finally:
            extra.clear()
        if key_state:
            out["key"] = key_state                 # "sent", "unusable" or "refused": never the key itself
        self._note_searches(build_id, url, read)
        return redact.scrub(out, secrets, bearer=mine is None)

    @staticmethod
    def _key_forms(key: str) -> list[str]:
        """The forms the plain scrub cuts: the bare key, and as it goes in an address. Never a row's ``key_prefix``: the
        scrub also cuts a secret's long pieces, and that would take the word "Bearer" out of every answer. A key's
        strict shape holds no space, so the last word is the bare key, first in the list. The sent form goes whole in
        ``owner_apis.clean_reply``."""
        bare = key.rsplit(" ", 1)[-1]
        return list(dict.fromkeys([bare, urllib.parse.quote(bare, safe=""), urllib.parse.quote_plus(bare)]))

    def _owner_get(self, row: dict, url: str, extra: dict, *, accept: str = "", max_bytes: int = 1_000_000,
                   timeout_s: float | None = None, **more: Any) -> tuple[int, dict, bytes]:
        """One search on an API she added, its address checked and pinned (``Ports.owner_get``). Her key goes where the
        row says: on a query place it is added past this point, so Toolsmith's process never sees it. No such send here:
        nothing is sent."""
        send = getattr(self.ports, "owner_get", None)
        if not callable(send):
            raise Refused(OWNER_API_CANT_SEND_LINE)
        in_query = row["key_in"] == "query"
        return send(url, accept=accept, max_bytes=min(max_bytes, int(row["max_bytes"])),
                    timeout_s=float(row["timeout_s"]) if timeout_s is None else timeout_s,
                    **({"key_query": extra} if in_query and extra else {"headers": extra} if extra else {}), **more)

    def _web_key_row(self, b: dict, url: str, read: Any, asked: Any, owner: dict | None = None) -> dict | None:
        """The ``web`` row whose key this send may carry, or None when it carries none. A web row's host takes only
        its search with its key: no key asked, another row's key, a key off for this plan, a build past its plan or
        a closed Bridge is refused here, before the vault lends anything."""
        if read is not None and read.keyed and read.row != asked:
            raise Refused(WEB_KEY_NEEDED_LINE.format(name="That place"))
        if asked in (None, ""):
            return None
        if read is None or not read.keyed or not isinstance(asked, str):
            raise Refused(WEB_KEY_NO_ROW_LINE)
        mine = (owner or {}).get(asked)
        shipped = address.key_rows().get(asked)
        row = shipped if mine is None else mine
        if row is None or urllib.parse.urlsplit(url).hostname != row["host"]:
            raise Refused(WEB_KEY_NO_ROW_LINE)
        if not b.get("planning") and not self._keys_after_plan(b):
            raise Refused(WEB_KEY_NOT_NOW_LINE)
        if asked in (b.get("web_off") or []):
            raise Refused(WEB_KEY_REFUSED_LINE.format(name=row.get("name") or asked))
        peek = getattr(self.ports, "bridge_peek", None)
        try:
            open_now = callable(peek) and peek("toolsmith:search", row["host"]) is True \
                and (mine is not None or self._shipped_key_yes(row))
        except Exception:  # noqa: BLE001 - no decision means no
            open_now = False
        if not open_now:
            raise Refused(WEB_KEY_BRIDGE_LINE.format(host=row["host"]))
        return row

    def _web_key(self, build_id: str, row: dict) -> tuple[dict, str]:
        """``({<the row's header>: key}, "sent")`` when the vault lends her key for this row's one host and it has a
        key's strict shape; ``({}, "unusable")`` or ``({}, "")`` otherwise. Lent for this one search, ended at once;
        the value is never logged or returned. A row she added lends only on the host its key was saved for."""
        lend, use, end = (getattr(self.ports, n, None) for n in ("lend_key", "key_value", "end_lease"))
        if not (callable(lend) and callable(use)) or (row.get("_owner") and not owner_apis.key_bound(row)):
            return {}, ""
        purpose = _web_purpose(row)
        try:
            handle = lend(row["key"], "toolsmith", purpose, hosts=(row["host"],), job=build_id)
        except Exception:  # noqa: BLE001 - none saved, the vault locked: nothing is sent
            return {}, ""
        try:
            key = use(handle, borrower="toolsmith", purpose=purpose, host=row["host"])
        except Exception:  # noqa: BLE001
            key = ""
        finally:
            self._end_quietly(end, handle)
        if not isinstance(key, str) or not key:
            return {}, ""
        if not web_key_ok(key):                        # the bare key: its shape holds no space, with a prefix or without
            return {}, "unusable"
        # Only a row she added has a prefix, one of owner_apis.KEY_PREFIXES: a shipped row's data can't add one.
        prefix = row.get("key_prefix") if row.get("_owner") else ""
        return {row["header"]: f"{prefix} {key}" if prefix else key}, "sent"

    def _web_key_lends(self, build_id: str, row: dict, any_host: bool = False) -> bool:
        """Does the vault lend this row's key now? The lease ends at once and its bytes are never read. *any_host*: only
        whether a key is kept at all, wherever it was saved for, so she reads the right line. Nothing is sent on it."""
        lend, end = getattr(self.ports, "lend_key", None), getattr(self.ports, "end_lease", None)
        if not callable(lend) or (row.get("_owner") and not any_host and not owner_apis.key_bound(row)):
            return False
        try:
            handle = lend(row["key"], "toolsmith", _web_purpose(row), hosts=(row["host"],), job=build_id)
        except Exception:  # noqa: BLE001 - none saved, the vault locked: that row is off
            return False
        self._end_quietly(end, handle)
        return True

    @staticmethod
    def _end_quietly(end: Any, handle: Any) -> None:
        if callable(end):
            try:
                end(handle)
            except Exception:  # noqa: BLE001
                pass

    def _note_searches(self, build_id: str, url: str, read: Any = None) -> None:
        """A search the Core sent while this build plans: its words go on the plan card (lane I15), so the owner sees
        every search before the Yes. GitHub's in ``github_searches``; another place's in ``searches_by_place`` by its
        row's id; a ``list`` row read whole (no words at all) in ``read_whole``."""
        if read is not None and read.kind in ("search", "list"):
            def by_place(x: dict) -> None:
                if not x.get("planning"):
                    return
                if read.kind == "list":
                    if read.row not in x.setdefault("read_whole", []):
                        x["read_whole"].append(read.row)
                    return
                seen = x.setdefault("searches_by_place", {}).setdefault(read.row, [])
                for w in read.words:
                    if w not in seen and len(seen) < 40:
                        seen.append(w)
            self.store.change(build_id, by_place)
            return
        parts = urllib.parse.urlsplit(url)
        if parts.hostname not in address.SCREENED_HOSTS or not parts.path.startswith("/search"):
            return
        words = address.searches_of(url)
        if not words:
            return

        def fn(x: dict) -> None:
            if not x.get("planning"):
                return
            seen = x.setdefault("github_searches", [])
            for w in words:
                if w not in seen and len(seen) < 40:
                    seen.append(w)
        self.store.change(build_id, fn)

    def _household(self) -> list[str] | None:
        """The household's names (the people list, the owner's own name and what the owner is called), or None
        when they can't be read."""
        names = getattr(self.ports, "household_names", None)
        try:
            return list(names()) if callable(names) else []
        except Exception:  # noqa: BLE001
            return None

    def _address_held(self, build_id: str, url: str, owner: dict | None = None) -> bool:
        """True when canonical *url*, on a search place (a GitHub host or a row's), holds a search whose words the
        Core's screen would not send, whoever built it (Toolsmith's search or a try's docs read). Only the owner's
        own words are screened: a search's ``q`` (any case) or its row's words, made from the goal, the job names and
        the brain's queries. The rest of the address (a repository's owner and name, a README path) comes from the
        place's own answers, is public, and is never screened for names (lane I15 rebalance). A word sent with hyphens
        (a PyPI name, a one-word row) is screened with them as spaces too: "jane-at-example-dot-com" is an address."""
        github = urllib.parse.urlsplit(url).hostname in address.SCREENED_HOSTS
        if not github and address.row_read(url, owner=owner) is None:
            return False
        for q in address.searches_of(url, owner):
            forms = [q] + ([q.replace("-", " ")] if not github and "-" in q else [])
            if any(self._screened(build_id, [f], held_as="searches") != [f] for f in forms):
                return True
        return False

    def test_owner_api(self, api_id: str, word: Any, by: str = "owner") -> dict:
        """Her Test of one API she added: one search, with her own typed word, under her own act of pressing it. No plan and
        no search Yes: her press is her Yes for that one request (``Ports.one_send_yes``), and the Bridge still decides.
        ``{ok, line, rows}``, at most 5 rows, and ``answered: true`` only when it answered 200 and nothing read. KeyError:
        no such row. Only a Test that read results turns ``tested`` on."""
        self._refuse_if_paused()
        got = owner_apis.rows(self.state)[api_id]
        row = dict(got, header=got["key_name"], _owner=True, _live=True)
        name, sha = row["name"], owner_apis.row_sha(row)

        def said(line: str) -> dict:
            return {"ok": False, "line": line, "rows": []}
        text = " ".join(word.split()).strip(" .,:;'-") if isinstance(word, str) else ""
        if not text or len(text) > OWNER_API_TEST_WORDS:
            return said(OWNER_API_WORD_LINE)
        # The same screen as a plan's words, a word with hyphens as spaces too. Her own word is its own context.
        screen, household = getattr(self.ports, "screen_outbound", None), self._household()
        if not callable(screen) or household is None:
            return said(OWNER_API_WORD_HELD_LINE)
        url = address.canonical(shelves.search_url(row, text))
        read = address.row_read(url, owner={api_id: row}, prefer=api_id) if url else address.REFUSED
        if read is None or read is address.REFUSED or read.row != api_id:
            return said(OWNER_API_WORD_SHAPE_LINE)
        for q in read.words:
            for form in {q, q.replace("-", " ")}:
                if knowledge_mod.clean_topics([form], screen, household=household, context=form) != [form]:
                    return said(OWNER_API_WORD_HELD_LINE)
        extra: dict = {}
        secrets: list[str] = []
        if row["key"] and not owner_apis.key_bound(row):
            kept = row["key_host"] or self._web_key_lends("owner-test", row, any_host=True)
            return said(owner_apis.MOVED_KEY_LINE if kept else OWNER_API_NO_KEY_LINE.format(name=name))
        if row["key"]:
            extra, state = self._web_key("owner-test", row)
            if not extra:
                return said(OWNER_API_BAD_KEY_LINE if state == "unusable" else OWNER_API_NO_KEY_LINE.format(name=name))
            secrets = self._key_forms(extra[row["header"]])
        try:
            one_send = getattr(self.ports, "one_send_yes", None)
            if not callable(one_send):
                return said(OWNER_API_CANT_SEND_LINE)
            with one_send(row["host"], by) as subject:
                status, _headers, data = self._owner_get(row, url, extra, accept="application/json", subject=subject,
                                                         phase="run")
        except Refused as exc:
            return said(redact.scrub(str(exc), secrets))
        except (OSError, http.client.HTTPException) as exc:
            why = find_mod.net_reason(exc)              # fixed words, never the error's own text
            return said("That address could not be reached" + (f": {why}." if why else "."))
        except Exception:  # noqa: BLE001 - e.g. a consent store that can't write: never echoed
            return said("That address could not be reached.")
        finally:
            extra.clear()
        if int(status) in (401, 403) and row["key"]:
            return said(OWNER_API_KEY_SAID_NO_LINE.format(name=name, status=int(status)))
        if int(status) != 200:
            return said(OWNER_API_SAID_NO_LINE.format(name=name, status=int(status)))
        if secrets:
            data = owner_apis.clean_reply(data, secrets[0])    # before the reader cuts anything
        try:
            found = shelves.READERS["generic"](api_id, dict(row, _url=url), data)
        except Exception:  # noqa: BLE001 - an answer nobody can read reads as nothing
            found = []
        shown = owner_apis.shown_rows(found)                   # the card's own screen: nothing passes here it wouldn't
        owner_apis.set_tested(self.state, api_id, sha, bool(shown))
        if not shown:                                  # it answered 200: the one case naming the fields can help
            return {**said(OWNER_API_NO_READ_LINE), "answered": True}
        count = f"{len(shown)} result" + ("" if len(shown) == 1 else "s")
        return redact.scrub({"ok": True, "line": OWNER_API_READ_LINE.format(count=count, name=name), "rows": shown[:5]},
                            secrets, bearer=False)

    def _agent_route(self, build_id: str, known: dict, body: dict) -> dict | None:
        """D249: what Toolsmith's ask loop decided for her ask (``agent``). ``read``: its model searched; a reading-only
        build whose topics are the searches the Core's screen kept, and whose offers are its picks (none picked: all
        found). ``apps``: the app path as planned, and the topics searched on the way read on the same card (its own
        searches before it chose apps, or her words' phrases when no model answered). The build, or None."""
        said = body.get("agent") if isinstance(body.get("agent"), dict) else {}
        route = said.get("route")
        if not known.get("agent_ask") or route not in ("read", "apps"):
            return None
        topics = [str(t) for t in (body.get("knowledge") or {}).get("topics") or [] if isinstance(t, str)]

        def fn(x: dict) -> None:
            if route == "read":
                x.update(books_only=True, read_ask=True, read_subjects=[])
                say = knowledge_mod._safe_title(" ".join(str(said.get("say") or "").split())[:300], "")
                x.update({"agent_say": say} if say else {})   # its own sentence, screened as a title on her card is
                if said.get("by") != "words":
                    x.pop("read_dropped", None)        # its model wrote the searches, not her words
                had = x.get("knowledge_finds")
                x["knowledge_finds"] = knowledge_mod.picked_finds(had, said.get("picks"))
                x["agent_picked"] = x["knowledge_finds"] is not had      # its picks, as it judged them
            else:
                x["read_subjects"] = knowledge_mod.merged_subjects(topics)
        self.store.change(build_id, fn)
        return self.store.read(build_id) or known

    def _screened(self, build_id: str, words: Any, held_as: str = "", mixed: bool | None = None) -> list[str]:
        """Words that are sent out as searches (knowledge topics, app search queries), as the screen keeps them:
        one the outbound privacy screen would change (a key, a personal detail) is never kept; no screen here
        keeps none (fail closed). A name from the household (the people list, her own name and what she is
        called) is never sent, nor a capitalised word her goal never used where the model's style makes it a
        name. Can't read the household: none at all (fail closed)."""
        screen = getattr(self.ports, "screen_outbound", None)
        household = self._household()
        if not callable(screen) or household is None:
            return []
        known = self.store.read(build_id) or {}
        context = " ".join([str(known.get("goal") or "")] + [f"{j.get('name') or ''} {j.get('does') or ''}"
                                                             for j in known.get("jobs_in") or []
                                                             if isinstance(j, dict)])
        held: list[str] = []
        # D177: app search words may hold a short word with a digit ("3d printer"); knowledge topics stay letters only.
        kept = knowledge_mod.clean_topics(words, screen, household=household, context=context, held=held,
                                          mixed=held_as == "searches" if mixed is None else mixed)
        if held_as and held:
            self._note_held(build_id, held_as, held)
        return kept

    def _note_held(self, build_id: str, kind: str, words: list[str]) -> None:
        """Searches or topics held because they used a household or You name, kept on the build (``held_names``)
        for the owner's own plan card only: never in a Core reply to Toolsmith after the screen (``agent_build``
        and ``/queries`` do not carry it; ``/brain/json`` is the local brain's own answer, from before the screen),
        never in an address, never in the Bridge's outside log, never to a cloud model (lane I15)."""
        def fn(x: dict) -> None:
            if not x.get("planning"):
                return
            got = x.setdefault("held_names", {}).setdefault(kind, [])
            for w in words:
                w = " ".join(str(w).split())[:80]
                if w and w.lower() not in {g.lower() for g in got} and len(got) < 20:
                    got.append(w)
        self.store.change(build_id, fn)

    def agent_queries(self, build_id: str, body: dict) -> dict:
        """The app search queries the brain gave, screened like the knowledge topics (lane I15)."""
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        allowed = QUERIES_PER_JOB * len(find_mod.jobs_for(str(b.get("goal") or ""), b.get("jobs_in")))
        with self._lock:
            asked = self._queries_asked.get(build_id, 0) + 1
            self._queries_asked[build_id] = asked
        if asked > allowed and not self._cloud_for(b, self.settings()):    # D121: a cloud build has no such cap
            return {"queries": []}                 # over the cap: none kept (fail closed), nothing said why
        raw = body.get("queries") if isinstance(body, dict) else None
        return {"queries": self._screened(build_id, raw[:15] if isinstance(raw, list) else [], held_as="searches")}

    def _github_key(self, build_id: str) -> tuple[dict, str]:
        """``({"Authorization": ...}, "sent")`` when a GitHub key is saved, the vault lends it and it has a key's
        strict shape (:func:`github_key_ok`); ``({}, "unusable")`` when the saved one has not; ``({}, "")`` when
        none is saved or the vault is locked (searches go unkeyed). Lent for api.github.com only: after her Yes
        from the build's own lease (D68, kept for the build), before it (planning) per search and ended at once;
        the value is never logged or returned."""
        lend, use, end = (getattr(self.ports, n, None) for n in ("lend_key", "key_value", "end_lease"))
        if not (callable(lend) and callable(use)):
            return {}, ""
        key = ""
        with self._lock:
            kept = self._gh_leases.get(build_id)
        if kept:                                       # the build's own lease, from her Yes (D68)
            try:
                key = use(kept, borrower="toolsmith", purpose=GITHUB_PURPOSE, host=GITHUB_API_HOST)
            except Exception:  # noqa: BLE001 - ended (a hand lock, 3 hours): let it go, borrow per search
                with self._lock:
                    if self._gh_leases.get(build_id) == kept:
                        self._gh_leases.pop(build_id, None)
                self._end_handle(kept)
                key = ""
        if not key:
            try:
                handle = lend(GITHUB_KEY_NAME, "toolsmith", GITHUB_PURPOSE, hosts=(GITHUB_API_HOST,), job=build_id)
            except Exception:  # noqa: BLE001 - none saved, the vault locked: unkeyed
                return {}, ""
            try:
                key = use(handle, borrower="toolsmith", purpose=GITHUB_PURPOSE, host=GITHUB_API_HOST)
            except Exception:  # noqa: BLE001
                key = ""
            finally:
                if callable(end):
                    try:
                        end(handle)
                    except Exception:  # noqa: BLE001
                        pass
        key = key if isinstance(key, str) else ""
        if not key:
            return {}, ""
        if not github_key_ok(key):
            return {}, "unusable"                  # never sent, never shown: "the saved GitHub key is not usable"
        return {"Authorization": f"Bearer {key}"}, "sent"

    def agent_knowledge_find(self, build_id: str, body: Any) -> dict:
        """While planning: the Core looks for downloads about these topics (D99), each topic through the same screen
        as every other outbound word, under her search Yes, within its own time (``knowledge.Fetcher.find``). Only while
        planning and once per build; otherwise nothing is sent."""
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        if not knowledge_mod.wanted(b):                # D233: a build not about knowledge sends no topic anywhere
            return {"ok": True, "found": {}}
        first: list[bool] = []

        def once(x: dict) -> None:
            if x.get("planning") and not x.get("knowledge_find_asked"):
                x["knowledge_find_asked"] = True
                first.append(True)
        self.store.change(build_id, once)
        if not first:
            return {"ok": True, "found": {}}
        raw = body.get("topics") if isinstance(body, dict) else None
        fixed = knowledge_mod.fixed_subjects(b)
        if fixed is not None:
            raw = list(fixed)                          # D233 (reading form): only her own subjects are ever searched
        elif isinstance(b.get("replan_topics"), list):
            raw = list(b["replan_topics"])             # D233 (setup re-plan): the old build's topics only
        kept = self._screened(build_id, raw[:15] if isinstance(raw, list) else [], held_as="topics")
        if not kept:
            return {"ok": True, "found": {}}
        tags, _cap = knowledge_mod.offer_rules(b, store.build_subject(b)[0])   # D237: the catalog tags it asks
        got = self.knowledge.find(build_id, kept, tags) if tags else self.knowledge.find(build_id, kept)
        return {"ok": True, "found": got.get("found") or {}}

    def agent_knowledge_search(self, build_id: str, body: Any) -> dict:
        """D249: one search_materials call of Toolsmith's ask loop, while her ask's plan is made: the query through the
        same screen as every other outbound word (``_screened``: none kept, nothing sent), then the knowledge sources
        (``knowledge.Fetcher.find``, adding to what this plan found). ``{sent, items}``: what it found, without addresses.
        At most ``AGENT_CALLS`` per plan run."""
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        with self._lock:
            n = self._searches.get(build_id, 0) + 1
            self._searches[build_id] = n
        if not b.get("agent_ask") or not b.get("planning") or n > AGENT_CALLS:
            return {"sent": False, "items": []}
        raw = body.get("query") if isinstance(body, dict) else None
        kept = self._screened(build_id, [raw] if isinstance(raw, str) else [], held_as="topics")
        if not kept:
            return {"sent": False, "items": []}
        tags = [] if b.get("tag_asks") else [t for t in b.get("read_tags") or [] if isinstance(t, str)]
        got = self.knowledge.find(build_id, kept[:1], tags) if tags else self.knowledge.find(build_id, kept[:1])
        out = {"sent": True, "query": kept[0], "items": knowledge_mod.found_list(got.get("items"))}
        with self._lock:                               # D251: kept for her company's next loop turn, when it is in play
            rec = self._words.get(build_id)
            if rec is not None and isinstance(rec.get("searched"), dict):
                rec["searched"].setdefault(" ".join(raw.split())[:100].casefold(), copy.deepcopy(out))
        return out

    def agent_knowledge(self, build_id: str) -> dict:
        """One step of the build's knowledge fetch (lane I11), only after her Yes: one search or one article or
        book, read by the Core itself through the Bridge (``knowledge.Fetcher``). ``{done, now, line, stop?}``."""
        self._refuse_if_paused()
        self._build(build_id)                          # no Yes: refused
        return self.knowledge.step(build_id)

    def agent_library(self, build_id: str, job_id: str) -> dict:
        """Lane I19e (D71, 03 Part 4 "Knowledge"): once the build's jobs and its knowledge fetch have ended, a job
        no app works for is proved by the library: the brain's own search, over this build's fetched items only,
        with the job's own words. Real passages: the Core marks the job working, and every screen says no app yet, your library has
        some reading on this (D123: :func:`store.library_job`). None: the
        job stays as it is. Never a job she pasted or ticked an app for; local only, nothing goes out."""
        self._refuse_if_paused()
        b = self._build(build_id)
        job = self._job_of(b, job_id)
        search = getattr(self.ports, "knowledge_search", None)
        if self._stopping or not callable(search) or not knowledge_mod.provable(job):
            return {"ok": True, "working": False}
        from ...zone1 import fetched
        run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
        index = getattr(self.ports, "knowledge_index", None)
        for item in run.get("items") or []:
            if isinstance(item, dict) and item.get("indexed") is False and callable(index):
                try:                               # kept but not searchable yet: indexed now, if it can be
                    index(fetched.root(self.state) / str(item.get("source")) / str(item.get("file")))
                except Exception:  # noqa: BLE001 - it stays out of this search
                    pass
        try:
            got = knowledge_mod.library_proof(b, job, search, fetched.root(self.state))
        except Exception:  # noqa: BLE001 - no proof: the job keeps its own line
            logger.exception("the library check for job %s could not run", job_id)
            return {"ok": True, "working": False}
        if not got:
            return {"ok": True, "working": False}
        if not knowledge_mod.enough(got):
            # Too thin to call it working: the job keeps its state and its line, plus one honest line.
            thin = knowledge_mod.thin_line(got)
            old = str((job.get("run") or {}).get("line") or "")
            if thin not in old:
                self.store.job_update(build_id, job_id, {"state": job["run"]["state"],
                                                         "line": f"{old[:599 - len(thin)]} {thin}".strip()})
            return {"ok": True, "working": False, "line": thin}
        line = knowledge_mod.proof_line(job, got)
        tried = [str(t.get("name")) for t in (job.get("run") or {}).get("tried") or [] if isinstance(t, dict)]
        if tried:
            line += f" Apps tried first: {', '.join(dict.fromkeys(tried))}."
        worth = recommend.short_line(job.get("plan"))
        if worth:                                      # D231: what was recommended stays said when the library proves it
            line = f"{line} {worth}"
        result = {"by": "knowledge", "count": got["count"], "sources": got["sources"], "titles": got["titles"],
                  "proof": {"result": "working", "search": got["query"]}}
        self.store.job_update(build_id, job_id, {"state": "working", "line": line[:600], "trying": None,
                                                 "result": result})
        return {"ok": True, "working": True, "line": line[:600]}

    def _hide(self, text: Any) -> str:
        text = "" if text is None else str(text)
        if not text:
            return text
        key = hashlib.sha256(text.encode("utf-8")).hexdigest()
        got = self._hidden.get(key)
        if got is None:
            got = self.ports.hide_ai_lines(text)
            if len(self._hidden) > 4000:
                self._hidden.clear()
            self._hidden[key] = got
        return got

    def _hide_messages(self, messages: Any) -> list[dict]:
        """Lines aimed at AIs hidden from every user-side text and tool result (Drawbridge, 09 section 3)."""
        out = []
        for m in messages if isinstance(messages, list) else []:
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
                raise ValueError("A message is {role: user | assistant, content: [blocks]}.")
            blocks = [b for b in (m.get("content") or []) if isinstance(b, dict)]
            if m["role"] == "user":
                shown = []
                for b in blocks:
                    if b.get("type") == "text":
                        shown.append({**b, "text": self._hide(b.get("text"))})
                    elif b.get("type") == "tool_result":
                        c = b.get("content")
                        shown.append({**b, "content": self._hide(c if isinstance(c, str) else json.dumps(c))})
                    else:
                        shown.append(b)
                blocks = shown
            out.append({"role": m["role"], "content": blocks})
        return out

    def _ledger(self, build_id: str) -> sender.Ledger:
        with self._lock:
            if build_id not in self._ledgers:
                self._ledgers[build_id] = sender.Ledger(self.store.dir(build_id) / "usage.json")
            return self._ledgers[build_id]

    def _sender(self, build_id: str) -> sender.FrontierSender:
        """The build's sender, made again when her choice changes (a lower cap holds at once)."""
        with self._lock:
            st = self.settings()
            key = (st.get("provider"), st.get("model"), st.get("cost_cap_usd"), (st.get("consent") or {}).get("sha"))
            got = self._senders.get(build_id)
            if got is not None and getattr(got, "choice_key", None) == key:
                return got
            got = self._new_sender(build_id, st)
            old = self._senders.get(build_id)
            if old is not None:
                old.close()
            got.choice_key = key
            self._senders[build_id] = got
            return got

    def _new_sender(self, build_id: str, st: dict) -> sender.FrontierSender:
        """A sender for her saved choice *st*, only with her Bridge cloud Yes on record for its company and sentence."""
        prov = self.providers().get(str(st.get("provider") or ""))
        if prov is None:
            raise CloudHeld("provider", "The provider you picked for Toolsmith is not installed.")
        live = getattr(self.ports, "cloud_live", None)
        if callable(live) and not live(prov["id"], (st.get("consent") or {}).get("sha")):
            # A choice from before lane I8a (or one taken back): no Yes on record, so nothing is sent.
            company = str((prov.get("toolsmith_model") or {}).get("company") or prov["id"])
            raise CloudHeld("consent", NO_CLOUD_YES_LINE.format(company=company))
        return sender.FrontierSender(self.ports, prov, model=str(st.get("model") or ""), build_id=build_id,
                                     cap_usd=st["cost_cap_usd"], ledger=self._ledger(build_id),
                                     consent_given=st["consent"]["sha"], sleep=self.sleep, opaque=self._opaque)

    def agent_model(self, build_id: str, body: dict) -> dict:
        """One model turn for Toolsmith: this computer's model, or lend and send (09 section 4)."""
        self._refuse_if_paused()
        b = self._build(build_id)
        if len(json.dumps(body, ensure_ascii=False)) > MAX_REQUEST_BYTES:
            raise Refused("This app's notes grew too long for one try.")
        st = self.settings()
        cloud = self._cloud_for(b, st) and not body.get("local_only")
        if body.get("probe"):
            if not cloud:
                return {"ok": True}
            self._sender(build_id).probe()
            return {"ok": True}
        # The list decides the tools, since both have a read_page. A job's look (D121) and a try's done for a service
        # (D124) run only on the company's model.
        listed = body.get("tool_list")
        if (listed in ("cloud_try", "make") or (listed == "find" and not self._local_goal().get("talks"))) and not cloud:
            raise Refused("A job looks for what it needs only with a model that can use tools.")
        allowed = (scout.TOOLS if listed == "find" else agent_tries.CLOUD_TOOLS if listed == "cloud_try"
                   else agent_make.TOOLS if listed == "make" else agent_tries.TOOLS)     # D177: a made app's own steps
        names = [str(t.get("name")) for t in body.get("tools") or [] if isinstance(t, dict)]
        if any(n not in {t["name"] for t in allowed} for n in names):
            raise Refused("A model may only get Toolsmith's own tools.")
        tools = [t for t in allowed if t["name"] in names]
        system = str(body.get("system") or "")[:20_000]
        messages = self._hide_messages(body.get("messages"))
        s = self._sender(build_id) if cloud else None
        # D173: what the owner ticked on the plan she said Yes to, supplied here by the Core (never by Toolsmith's
        # process, the adapter or the model), screened, and picked by the job's words. Can't tell: none (X26).
        tools = tools + self._open_specs(b, str(body.get("job") or ""), s)
        messages = self._with_skills(b, str(body.get("job") or ""), messages)
        if cloud:
            # A try's calls count against its job's share of the cap; one job alone may use it all (lane t11-cost).
            live = [j["id"] for j in b["jobs"] if (j.get("run") or {}).get("state") != "said_no"]
            job = str(body.get("job") or "")
            job = job if job in live else ""
            share = 1.0 if len(live) <= 1 else (st.get("budgets") or {}).get("job_share", 1.0)
            got = s.turn(system, messages, tools, max_tokens=body.get("max_tokens") or sender.MAX_TOKENS,
                         purpose=str(body.get("purpose") or "build"), job=job, share=share)
            return {**got, "built_with": f"{s.company}:{s.model}"}
        try:
            got = self.ports.local_turn(system, messages, tools)
        except Exception as exc:  # noqa: BLE001 - a slow or absent brain is said as such (D182); the rest as before
            raise _brain_busy(exc) or exc
        return {**(got if isinstance(got, dict) else {}), "built_with": "local"}

    def connect_turn(self, flow_id: str, folder: Path | str, system: str, messages: list[dict],
                     max_tokens: int = 4096) -> dict:
        """D226: one call to her cloud model for a connect flow (``connect.integrate``), through a build's own sender:
        the company she picked with her live Yes to its consent sentence, the cost cap (counted in the flow's own
        ``usage.json``), the key lent for this call, both screens, subject ``toolsmith:cloud``. The Bridge's build grants
        are open for this call only. No tools. Raises the sender's CloudError kinds; Refused when she picked this
        computer."""
        self._refuse_if_paused()
        if self.settings().get("where") != "cloud":
            raise Refused("Toolsmith uses the model on this computer, so nothing was sent.")
        bid = f"connect-{flow_id}"
        with self._lock:
            self._ledgers[bid] = sender.Ledger(Path(folder) / "usage.json")
        self._bridge("bridge_build_open", bid, None, False)
        try:
            return self._sender(bid).turn(str(system)[:20_000], messages, [], max_tokens=max_tokens, purpose="connect")
        finally:
            with self._lock:
                used = self._senders.pop(bid, None)
                self._ledgers.pop(bid, None)
            if used is not None:
                used.close()
            self._bridge("bridge_build_end", bid)

    # -- D173: what Toolsmith may also use (the owner's ticks on the plan she said Yes to) ---------------------------

    def _manifest_of(self, pkg_id: str) -> dict | None:
        """The Core's one reader of an installed package's manifest (Steward's, by her Yes's sha). None: can't read."""
        read = getattr(getattr(self.ports, "steward", None), "read_manifest", None)
        try:
            got = read(pkg_id) if callable(read) else None
        except Exception:  # noqa: BLE001 - unreadable: the careful side
            return None
        return got if isinstance(got, dict) else None

    def _tool_offers(self) -> list[dict]:
        """What the plan card offers Toolsmith (``open_tools.offers``). Can't read: nothing offered."""
        from ... import tool_servers
        try:
            rows = self.registry.list() if self.registry is not None else []
            return open_tools.offers(rows, tool_servers.rows(self.state), self._manifest_of)
        except Exception:  # noqa: BLE001 - nothing offered, the plan goes on
            logger.exception("Toolsmith's extra tools were not read for the plan card")
            return []

    def _open_grants(self, b: dict) -> dict[str, str]:
        """``{package: group}`` Toolsmith may use right now, or raises Refused with the plain reason. Every check reads
        fresh: her Yes is this plan's (``_yes_ok``), the envelope is the one ``plan_sha`` names, the granted list is the
        one her Yes fixed (``tools_sha``), the build still runs, and each package is still on her bot and still in the
        same group (never one X16 keeps out), with the installed manifest sha her Yes recorded. A package whose sha
        changed (updated, replaced or added again under the same id) is off for the rest of the build, said once in
        the build's ``notes``."""
        yes = b.get("yes") if isinstance(b.get("yes"), dict) else {}
        env = b.get("envelope") if isinstance(b.get("envelope"), dict) else {}
        if not env.get("tools") or "tools" not in yes:
            return {}
        if not any((j.get("run") or {}).get("state") in store.ACTIVE for j in b.get("jobs") or []):
            raise Refused(open_tools.GRANTS_ENDED_LINE)
        pairs = yes.get("tools") if isinstance(yes.get("tools"), list) else []
        if (store.sha_of(env) != b.get("plan_sha") or self._yes_ok(b, str(yes.get("consent_id") or ""))
                or not all(isinstance(x, list) and len(x) == 2 for x in pairs)
                or [x[0] for x in pairs] != open_tools.granted(env, b.get("use_fixed"))
                or yes.get("tools_sha") != store.sha_of({"plan_sha": b.get("plan_sha"), "consent_id": yes.get("consent_id"),
                                                         "tools": pairs})):
            raise Refused(open_tools.GRANTS_CHANGED_LINE)
        now = {o["package"]: o for o in self._tool_offers()}
        offered = open_tools.groups(env)
        off = set(b.get("tools_off") or [])
        out, swapped = {}, []
        for pkg, sha in pairs:
            live = now.get(pkg)
            if pkg in off or live is None or live["group"] != offered.get(pkg):
                continue
            if not sha or live.get("sha") != sha:
                swapped.append(pkg)
                continue
            out[pkg] = offered[pkg]
        if swapped:
            self._tools_swapped(b["id"], swapped, {p: now[p]["name"] for p in swapped})
        return out

    def _tools_swapped(self, build_id: str, pkgs: list[str], names: dict[str, str]) -> None:
        """Packages that changed under the same id after her Yes: off for the rest of this build, one line each."""
        def fn(x: dict) -> None:
            off = x.setdefault("tools_off", [])
            notes = x.setdefault("notes", [])
            for p in pkgs:
                if p not in off:
                    off.append(p)
                    notes.append(open_tools.SWAPPED_LINE.format(name=names.get(p) or p))
            x["notes"] = notes[-20:]
        self.store.change(build_id, fn)

    def _job_words(self, b: dict, job_id: str) -> str:
        jobs = [j for j in b.get("jobs") or [] if j.get("id") == job_id] or list(b.get("jobs") or [])
        return " ".join([str(b.get("goal") or "")] + [f"{j.get('name', '')} {j.get('does', '')}" for j in jobs])

    def _open_specs(self, b: dict, job_id: str, s: Any) -> list[dict]:
        """The granted tools for this turn: read live from each package by the Core, descriptions through Drawbridge's
        text rules (and the outbound screen for a cloud model), schemas cut to names and types, picked by the job's
        words. Any doubt: none, and the build goes on with its fixed tools."""
        try:
            grants = [p for p, g in self._open_grants(b).items() if g != "skills"]
            listed = self.ports.open_tools(grants) if grants else []
            specs = []
            for t in listed if isinstance(listed, list) else []:
                name = str(t.get("name") or "") if isinstance(t, dict) else ""
                if (open_tools.package_of(name) not in grants or name in agent_tries.TOOL_NAMES or name in scout.TOOL_NAMES
                        or name in agent_make.TOOL_NAMES):
                    continue
                desc = self._hide(str(t.get("description") or ""))[:open_tools.DESC_MAX]
                desc = s.clean(desc) if s is not None else desc
                specs.append({"name": name, "description": desc or name,
                              "input_schema": open_tools.bare_schema(t.get("input_schema"))})
            return open_tools.pick(specs, self._job_words(b, job_id))
        except CloudError:
            raise                                      # the privacy screen could not run: nothing is sent at all
        except Exception:  # noqa: BLE001 - no extra tools this turn (X26)
            logger.info("no extra tools for build %s this turn", b.get("id"))
            return []

    def _with_skills(self, b: dict, job_id: str, messages: list[dict]) -> list[dict]:
        """The skills she installed that match the job, added to the first message as fenced reference text (never to
        the system prompt), through Drawbridge's text rules like any other text. Any doubt: none."""
        try:
            ids = [p for p, g in self._open_grants(b).items() if g == "skills"]
            found = self.ports.open_skills(ids) if ids and messages else []
            picked = open_tools.pick_skills([f for f in found if isinstance(f, dict) and f.get("id") in ids],
                                            self._job_words(b, job_id))
        except Exception:  # noqa: BLE001 - no skills this turn
            return messages
        if not picked:
            return messages
        blocks = [{"type": "text", "text": self._hide(open_tools.fence(str(f.get("name") or f["id"]), str(f.get("text") or "")))}
                  for f in picked]
        first = messages[0]
        return [{**first, "content": list(first.get("content") or []) + blocks}] + messages[1:] \
            if first.get("role") == "user" else messages

    def agent_tool_call(self, build_id: str, body: dict) -> dict:
        """One call of a tool the owner let Toolsmith use (D173). The Core makes it through the Brain's tool path, with
        Drawbridge's review and her Yes card for any change (Toolsmith can't answer it). The result comes back cut,
        with lines aimed at an AI hidden; the outbound screen runs on it again before any cloud send."""
        self._refuse_if_paused()
        b = self._build(build_id)
        body = body if isinstance(body, dict) else {}
        name = str(body.get("name") or "")
        args = body.get("args") if isinstance(body.get("args"), dict) else {}
        if len(json.dumps(args, ensure_ascii=False, default=str)) > 20_000:
            raise Refused("Those arguments are too long for one call.")
        pkg = open_tools.package_of(name)
        grants = self._open_grants(b)
        if not pkg or grants.get(pkg) in (None, "skills"):
            if pkg and pkg in ((self.store.read(build_id) or {}).get("tools_off") or []):
                raise Refused(open_tools.SWAPPED_LINE.format(name=pkg))
            raise Refused(open_tools.NOT_GRANTED_LINE.format(name=name[:80] or "that"))
        got = self.ports.open_tool_call(name, args)
        got = got if isinstance(got, dict) else {}
        raw = got.get("result") if got.get("ok") else (got.get("error") or "It did not run.")
        text = self._hide(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str))
        if len(text) > open_tools.RESULT_MAX:
            text = text[:open_tools.RESULT_MAX] + " ...(cut short)"
        return {"ok": got.get("ok") is True, "said": text, "asked": got.get("asked") is True}

    def agent_brain_json(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id, after_yes=False)
        # D241, the one place: a search word or knowledge topic ask of this build's plan (D251: or a turn of its ask loop)
        # goes to her company model when she chose one (:meth:`_words_by_cloud`); anything else, and any reason it can't,
        # is this computer's, as before.
        words = cloud_words.ask_of(b, str(body.get("system") or ""), str(body.get("user") or ""))
        got = self._words_by_cloud(b, *words) if words is not None else None
        if got is not None:
            return got
        try:
            user = self._hide(str(body.get("user") or "")[:50_000])
        except NotBuilt:
            return {"answer": None}             # never a veto: the caller's fallback
        # D175: the finder's short asks carry an answer-length limit and thinking off; others send neither.
        cap = body.get("max_tokens")
        limits = {"max_tokens": cap} if isinstance(cap, int) and not isinstance(cap, bool) and 0 < cap <= 4096 else {}
        if isinstance(body.get("think"), bool):
            limits["think"] = body["think"]
        system = str(body.get("system") or "")[:5000]
        try:
            got = self.ports.brain_json(system, user, **limits)
        except TypeError:                          # a port that takes no limits
            got = self.ports.brain_json(system, user)
        if words is not None:                      # D245 round 3: who chose this ask's words, for the card
            self._words_out(str(b["id"]), words[0],
                            cloud_words.BY_LOCAL if cloud_words.usable(words[0], got) else cloud_words.BY_OWN)
        return {"answer": got}

    def _words_out(self, bid: str, kind: str, who: str) -> None:
        """D245 round 3: record who answered one word ask of this plan run (only when her company was in play)."""
        with self._lock:
            rec = self._words.get(bid)
            if rec is not None:
                rec["out"][kind].append(who)

    def _words_by_cloud(self, b: dict, kind: str, ask: dict) -> dict | None:
        """D241: one search word or topic ask (``cloud_words.ask_of`` checked it is one, for this build) answered by her
        company model: her setting is a company that passes ``provider_problems``, her Yes is for its sentence now, the
        Bridge holds her cloud Yes (:meth:`_new_sender`), the build's cap has room, and she typed the goal herself
        (``cloud_words.hers``). Each field's own text (goal, job, does) goes through the sender's ``clean`` before the
        ask is written, so this is never looser than the cloud path on the same text. One send, no retry, no wait, 20
        seconds at most; the key is lent for it and given back at once. Each ask goes once per plan: a repeat gets the
        answer kept for it, or (while it is still out) this computer's. ``{answer, by}``, or None: this computer answers,
        and the reason is kept for the plan card (after the first one, the rest of this plan stays on this computer).
        D251: a turn of the ask loop (*kind* ``LOOP``) by the same gates and the same send; its text is the Core's own
        (``cloud_words.loop_text``), screened whole; its answer is the one tool call (``cloud_words.loop_call``)."""
        began = self._now()                            # D245 round 2: its answer counts only by began + answer_by
        st = self.settings()
        if st.get("where") != "cloud":
            return None                                # her choice is this computer: exactly as before
        bid = str(b["id"])
        loop = kind == cloud_words.LOOP
        if loop:
            # D251: only her own ask as she typed it (none held, as on a re-plan: nothing), and only when it names no one
            # of her household (the names screen her search words pass; can't read the household: nothing)
            with self._lock:
                asked = self._asks.get(bid, "")
            household = self._household() if asked else None
            if not asked or household is None \
                    or knowledge_mod.names_a_household_name(asked, knowledge_mod.name_words(household)):
                return None
        company = self._company(st)
        key = (kind, json.dumps(ask, sort_keys=True))
        with self._lock:
            rec = self._words.setdefault(bid, {"cloud": 0, "why": "", "company": company, "cap": st.get("cost_cap_usd"),
                                               "sent": {}, "loop": [], "searched": {},
                                               "out": {cloud_words.QUERIES: [], cloud_words.TOPICS: [],
                                                       cloud_words.LOOP: []}})
            if rec["why"] or (loop and len(rec["loop"]) >= AGENT_CALLS):
                return None
            if loop:
                # D251: her company's loop turn is written here, from her ask and the Core's own record of what her
                # company called and what the Core's searches gave, never from the process's text
                told = cloud_words.loop_text(asked, rec["loop"],
                                             rec["searched"], AGENT_CALLS - len(rec["loop"]))
                key = (kind, hashlib.sha256(told.encode("utf-8")).hexdigest())
            if key in rec["sent"]:                     # asked before in this plan: never a second send
                kept = rec["sent"][key]
                return None if kept is None else {"answer": copy.deepcopy(kept), "by": "cloud"}
            rec["sent"][key] = None                    # out now: a repeat meanwhile is this computer's
        prov = self.providers().get(str(st.get("provider") or ""))
        given = (st.get("consent") or {}).get("sha")
        why, change = "", ""
        if b.get("words_local"):
            why = "picked"                             # D245: she picked this computer's model for this plan
        elif not cloud_words.hers(b):
            why = "not_seen" if b.get("not_seen") else "not_hers"   # X31: only a goal she typed herself asks her company
        elif prov is None or sender.provider_problems(prov):
            why = "other"
        elif given != sender.consent_sha(prov):
            why = "consent"                            # her Yes is for an earlier sentence: nothing goes (D118)
            change = sender.consent_change(prov, given) or sender.CHANGED_LINE.format(company=company)
        reply = None
        if not why:
            system = cloud_words.topics_mod.LOOP_SYSTEM if loop else find_mod.QUERIES_SYSTEM \
                if kind == cloud_words.QUERIES else cloud_words.topics_mod.system_for(len(cloud_words.expected(b, kind)))
            s = None
            try:
                s = self._new_sender(bid, st)
                if loop:
                    # D251: the whole turn screened as the cloud path screens any text (keys and personal details out),
                    # and it must stay as it is (``clean(t) == t``)
                    text = s.clean(self._hide(told))
                    if s.clean(text) != text:
                        raise CloudError("privacy_check", sender.PRIVACY_LINE.format(company=company))
                else:
                    # each field from the build's own text: screened as the cloud path screens any text, THEN split and
                    # cut as Toolsmith's ask does, then screened once more; it must stay as it is (``clean(f) == f``)
                    raw = cloud_words.raw_fields(b, kind, ask)
                    clean = {k: s.clean(cloud_words.shape(kind, k, s.clean(self._hide(raw[k]))))
                             for k in ("goal", "job", "does")}
                    if any(s.clean(v) != v for v in clean.values()):
                        raise CloudError("privacy_check", sender.PRIVACY_LINE.format(company=company))
                    text = json.dumps(clean, ensure_ascii=False)
                by = cloud_words.answer_by(kind)
                reply = s.turn(system, [{"role": "user", "content": [{"type": "text", "text": text}]}], [],
                               max_tokens=sender.FIND_MAX_TOKENS, purpose=f"plan:{kind}",
                               timeout=max(1.0, min(by, began + by - self._now())), retries=0)
                if self._now() - began > by:
                    # D245 round 2: too late for Toolsmith to use: this computer answers, and the record says so
                    why, reply = "slow", None
            except CloudWaitVault:
                why = "locked"
            except CloudOffline:                       # its own timeout at the deadline is "not in time" (D245)
                why = "slow" if self._now() - began >= cloud_words.answer_by(kind) - 0.5 else "offline"
            except CloudHeld as exc:
                why = {"key": "no_key", "cap": "cap", "share": "cap", "consent": "no_yes"}.get(exc.code, "other")
            except CloudError as exc:
                why = {"key": "key", "busy": "busy"}.get(exc.code, "other")
            except Exception as exc:  # noqa: BLE001 - this computer answers; said on the card (NotBuilt: no AI-line screen)
                logger.info("plan words for build %s: %s", bid, type(exc).__name__)
                why = "other"
            finally:
                if s is not None:
                    s.close()                          # the key goes back now: nothing else of a plan uses it
        answer = None if why else cloud_words.answer_of(kind, reply)
        if not why and not loop and cloud_words.usable(kind, answer):
            # D248: after the Core's own screen (D251: a loop's query goes through it when it is searched, ``_screened``)
            answer = self._cloud_kept(bid, kind, answer)
        unusable = not why and not cloud_words.usable(kind, answer)
        if unusable:
            # D245 round 3: not JSON, an empty list, the wrong shape: not used, said so. D248 (item 6): this computer's
            # model answers the same ask, as for any other reason (then the job's own words), and the record says whose
            why, answer = "unusable", None
        with self._lock:
            if why:
                rec.update(why=why, change=change)
            else:
                rec["cloud"] += 1
                rec["out"][kind].append(cloud_words.BY_CLOUD)
                rec["sent"][key] = answer
                if loop:
                    rec["loop"].append(copy.deepcopy(answer))   # D251: its call, for its next turn's text
        # The log (D84): who answered, kinds only, never the words.
        logger.info("plan words for build %s: %s answered a %s ask%s", bid, company if not why else "this computer",
                    kind, f" ({why})" if why else "")
        if why:
            return None
        return {"answer": copy.deepcopy(answer), "by": "cloud"}

    def _cloud_kept(self, bid: str, kind: str, answer: dict) -> dict | None:
        """D248 (item 6): what of her company's answer the Core's screen keeps (a household name, an address, digits go),
        without a word that searches nothing (only "mcp", "server" or generic words; topics of only "online", "free"):
        ``{key: kept}``, or None when nothing is left, so this computer's model answers the same ask."""
        key = "queries" if kind == cloud_words.QUERIES else "topics"
        items = [x for x in answer.get(key) or [] if isinstance(x, str)]
        if kind == cloud_words.QUERIES:
            empty = set(find_mod.GENERIC) | {"mcp", "server", "servers"}
            kept = [q for q in self._screened(bid, items, mixed=True)
                    if {find_mod.stem(w) for w in find_mod.query_words(q)} - empty]
        else:
            kept = [t for t in self._screened(bid, items) if not set(t.lower().split()) <= knowledge_mod.TOOL_WORDS]
        return {key: kept} if kept else None

    def _words_said(self, build_id: str, used: dict | None = None) -> dict | None:
        """D241: what this plan run says about who chose its words (``cloud_words.said``), taken once. D245 round 4:
        *used* is whose words the plan really used (``cloud_words.used``); her company is credited for a kind only when
        the Core itself gave a company answer for it, so the process can never claim one that was not sent."""
        with self._lock:
            rec = self._words.pop(build_id, None)
        if isinstance(rec, dict) and isinstance(used, dict):
            sent = rec.get("out") if isinstance(rec.get("out"), dict) else {}
            rec["out"] = {k: [w if w != cloud_words.BY_CLOUD or cloud_words.BY_CLOUD in (sent.get(k) or [])
                              else cloud_words.BY_LOCAL for w in used.get(k) or []] for k in used}
            rec["out"][cloud_words.LOOP] = list(sent.get(cloud_words.LOOP) or [])   # D251: the Core's own record only
        return cloud_words.said(rec)

    def agent_answer(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        self._build(build_id)
        question = self._hide(str(body.get("question") or "")[:1000])
        context = self._hide(str(body.get("context") or "")[:20_000])
        try:
            return {"answer": self.ports.brain_answer(question, context)}
        except Exception as exc:  # noqa: BLE001 - a slow or absent brain is said as such (D182); the rest as before
            raise _brain_busy(exc) or exc

    def agent_found(self, build_id: str, job_id: str, body: dict) -> dict:
        """D121: a project found after her Yes, or an app to build, kept under ``job.run.found``: never in the plan or the
        envelope, so ``plan_sha`` and ``plan_cover`` are as they were and keeping it asks on its own card."""
        self._refuse_if_paused()
        b = self._build(build_id)
        self._job_of(b, job_id)
        body = body if isinstance(body, dict) else {}
        # D189: a found app needs her Yes on the tries card, an app to build her Yes on the make card. A skill her plan Yes
        # kept (its address on the Core's own list of them, use_fixed) is the plan's, written from its own file.
        skill = str(body.get("skill_url") or "") if body.get("made") else ""
        kept = {str(s.get("url") or "") for s in (b.get("use_fixed") or {}).get("skills") or [] if isinstance(s, dict)}
        skill = skill if skill and skill in kept else ""
        why = public_read.found_why_not(self, b, "plan" if skill else "make" if body.get("made") else "tries")
        if why:
            raise Refused(why)
        cand = self._made_cand(body) if body.get("made") else self._found_cand(body)
        if skill:
            cand["plan_skill"] = skill
        got: dict = {}

        def fn(x: dict) -> None:
            run = next(j for j in x["jobs"] if j["id"] == job_id)["run"]
            kept = run.setdefault("found", [])
            got.update(next((c for c in kept if c["ref"] == cand["ref"]), None) or cand)
            if not any(c["ref"] == cand["ref"] for c in kept):
                kept.append(cand)
        self.store.change(build_id, fn)
        return {"ok": True, "cand": got}

    @staticmethod
    def _found_cand(body: dict) -> dict:
        """A found project as the Core keeps it: a plain project address, past the junk filters."""
        host, full = find_mod.project_of(body.get("url"))
        if not full:
            raise Refused("That is not a plain project address on GitHub or Codeberg.")
        item = {"name": str(body.get("name") or ""), "description": str(body.get("description") or ""),
                "language": str(body.get("language") or ""), "archived": body.get("archived") is True,
                "fork": body.get("fork") is True, "topics": [str(t) for t in body.get("topics") or []][:20],
                "listed": body.get("listed") is True or body.get("known") is not True}   # no facts: tried, as a pasted one
        why = find_mod.not_an_app({**item, "full_name": full, "host": host})   # D221: by its address too (a whole bot)
        if why:
            raise Refused(f"That is {why}, so it is not tried." + (" Read it with read_page and follow its links."
                                                                   if why in find_mod.LIST_WHYS else ""))
        lang = item["language"]
        cand = store._candidate({**item, "full_name": full, "host": host, "stars": body.get("stars"),
                                 "branch": body.get("branch"), "source": "codeberg" if host == "codeberg.org" else "github",
                                 "runtime": find_mod.LANGUAGE_RUNTIMES.get(lang, "")})
        if cand is None:
            raise Refused("That is not a plain project address on GitHub or Codeberg.")
        return {**cand, "found": True}

    @staticmethod
    def _made_cand(body: dict) -> dict:
        """An app Toolsmith builds itself: nothing to download, and always its own card (``origin: made``)."""
        what = store._s(body.get("what"), 2000)
        name = short_name(what, 6, 60)
        if not name:
            raise Refused("Say in plain words what to build.")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "app"
        return {"ref": f"made:{slug}-{os.urandom(2).hex()}", "name": name, "full_name": f"toolsmith/{slug}", "url": "",
                "host": "", "stars": 0, "description": what, "language": "", "license": None, "branch": "", "readme_steps": [],
                "runtime": "", "readme_port": None, "docker_file": "", "tries_in": "native", "programs": [], "source": "made"}

    def agent_store_add(self, build_id: str, job_id: str, body: dict) -> dict:
        """D152: the goal's conversation asks for a store app. Only a row of the store list, through the same add and the
        same Yes card as a store app ticked on a plan (``store_phase``). Nothing more is covered by this: she answers."""
        self._refuse_if_paused()
        b = self._build(build_id)
        self._job_of(b, job_id)
        why = self.part_why_not(b, "store")            # D189: her Yes on this build's store card, live
        if why:
            raise Refused(why)
        pid = str((body if isinstance(body, dict) else {}).get("id") or "")
        row = next((r for r in self._store_rows() if r.get("id") == pid), None)
        if row is None:
            raise Refused("That is not in the PuffPAI store.")
        pkg, name = str(row.get("package") or pid), str(row.get("name") or pid)
        listed = ((b.get("parts") or {}).get("store") or {}).get("packages") if isinstance(b.get("parts"), dict) else None
        if listed is not None and pkg not in listed and store.bare_id(pkg) not in {store.bare_id(p) for p in listed}                 and ((self._part_record(b, "store") or {}).get("covers") or {}).get("store_more") is not True:
            raise Refused(f"{name} was not on the store card you said Yes to, so it is not added.")
        gone = self.store_phase._no_longer_offered(name, pkg)
        if gone:
            raise Refused(gone)
        self._refuse_if_stopped(build_id)
        staged = self.ports.packages_add(pkg, official_only=pkg.startswith("store:"), for_build=build_id)
        cid = str(staged["consent_id"])
        if self.stopped(build_id):                     # D212: stopped while it was staged: its card closes now
            self._expire([cid])
            raise Refused(OWNER_STOPPED_LINE)
        with self._lock:
            self._store_cards.setdefault(build_id, {})[cid] = {"name": name, "id": store.bare_id(pkg)}
        return {"ok": True, "consent_id": cid, "name": name}

    def store_cards(self, build_id: str) -> list[str]:
        """The Yes cards the goal's conversation raised for store apps, for the build's card list."""
        with self._lock:
            return list(self._store_cards.get(build_id) or {})

    def agent_store_state(self, build_id: str, consent_id: str) -> dict:
        """Her answer to that card and how its install went, in the store phase's own words."""
        self._refuse_if_paused()
        self._build(build_id)
        with self._lock:
            mine = (self._store_cards.get(build_id) or {}).get(consent_id)
        if mine is None:
            raise Refused("This build did not raise that card.")
        name = mine["name"]
        status = str((self.ports.consent_state(consent_id) or {}).get("status") or "gone")
        if status == "pending":
            return {"waiting": True}
        if status == "declined":
            return {"ok": False, "said": f"You said No. {name} was not added."}
        if status != "granted":
            return {"ok": False, "said": STORE_NO_ANSWER.format(name=name)}
        got = self.ports.packages_wait(consent_id, 0.0) or {}
        if got.get("status") == "pending":
            return {"waiting": True}
        if got.get("status") != "installed":
            problems = " ".join(map(str, got.get("problems") or [])) or "the install did not finish."
            return {"ok": False, "said": STORE_FAILED.format(name=name, why=problems)}
        row = self.registry.get(mine["id"]) if self.registry is not None else None
        status = (row or {}).get("status")
        if status == "installing":
            return {"waiting": True}
        if status not in STORE_FINAL:
            return {"ok": False, "said": STORE_FAILED.format(name=name, why=f"it is {status or 'not there'}.")}
        return {"ok": True, "said": f"You said Yes. {name} is added."}

    def agent_page(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id)
        ours = self.trials.installed_ids(build_id) | {j["plan"]["reuse"] for j in b["jobs"] if j["plan"]["reuse"]}
        return self.trials.page(build_id, str(body.get("url") or ""), self.trials.app_ports(ours))

    def agent_read_app(self, build_id: str, pkg_id: str) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id)
        ours = self.trials.installed_ids(build_id) | {j["plan"]["reuse"] for j in b["jobs"] if j["plan"]["reuse"]}
        if pkg_id not in ours:
            raise Refused("Toolsmith reads only the apps of its own build.")
        got = self.ports.read_app(pkg_id)
        return got if isinstance(got, dict) else {"ok": False, "said": "no answer"}

    # tries

    def agent_try_open(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id)
        self._job_of(b, str(body.get("job_id") or ""))
        if body.get("resume") is True:             # D177: the made app kept for this job, or {}
            return self.trials.resume(build_id, str(body["job_id"]))
        return self.trials.open(build_id, str(body["job_id"]), str(body.get("ref") or ""))

    def _try(self, build_id: str, try_id: str) -> trials.TryRecord:
        self._build(build_id)
        return self.trials.get(build_id, try_id)

    def _doing(self, build_id: str, try_id: str) -> trials.TryRecord:
        """A try step that downloads, runs, writes or adds: her Yes for this try's kind is read again first (D189), so a
        Yes taken back stops the next step, not only the next try. Looking, stopping and ending need no Yes."""
        rec = self._try(build_id, try_id)
        self.trials.still_may(rec)
        return rec

    def agent_try_download(self, build_id: str, try_id: str) -> dict:
        self._refuse_if_paused()
        return self.trials.download(self._doing(build_id, try_id))

    def agent_try_check(self, build_id: str, try_id: str) -> dict:
        self._refuse_if_paused()
        return self.trials.check(self._doing(build_id, try_id))

    def agent_try_run(self, build_id: str, try_id: str, body: dict) -> dict:
        """``{program, args, cwd}`` (or one plain ``command`` line): no shell, the allowlist (D60, D61)."""
        self._refuse_if_paused()
        return self.trials.run(self._doing(build_id, try_id), _program(body))

    def agent_try_start(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        return self.trials.start(self._doing(build_id, try_id), _program(body))

    def agent_try_mcp(self, build_id: str, try_id: str, body: dict) -> dict:
        """D124: one program of the try as an MCP server over stdio: its tools and one real call. Only on a cloud build."""
        self._refuse_if_paused()
        rec = self._doing(build_id, try_id)
        if not self._cloud_for(self.store.read(build_id) or {}, self.settings()):
            raise Refused("Toolsmith keeps a service with no page only on a cloud build.")
        body = body if isinstance(body, dict) else {}
        return self.trials.mcp(rec, _program(body), str(body.get("tool") or ""), body.get("tool_args"))

    def agent_try_fs(self, build_id: str, try_id: str, body: dict) -> dict:
        """The Core's file tools for the try folder only: read, list, copy, move, mkdir, delete (D60)."""
        self._refuse_if_paused()
        return self.trials.fs(self._try(build_id, try_id), body if isinstance(body, dict) else {})

    def agent_try_stop(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()                # paused: every try was already ended by its jobs
        return self.trials.stop(self._try(build_id, try_id), body.get("pid"))

    def agent_try_log(self, build_id: str, try_id: str) -> dict:
        self._refuse_if_paused()
        return self.trials.log(self._try(build_id, try_id))

    def agent_try_write(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        return self.trials.write(self._doing(build_id, try_id), str(body.get("path") or ""),
                                 str(body.get("text") or ""))

    def agent_try_end(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        return self.trials.end(self._try(build_id, try_id), remove=body.get("remove", True) is not False)

    def agent_try_keep(self, build_id: str, try_id: str) -> dict:
        self._refuse_if_paused()
        return self.trials.keep(self._try(build_id, try_id))

    def agent_try_made_check(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        body = body if isinstance(body, dict) else {}
        return self.trials.made_check(self._doing(build_id, try_id), body.get("manifest"), body.get("calls"))

    def agent_try_add(self, build_id: str, try_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        return self.trials.add(self._doing(build_id, try_id), str(body.get("built_with") or "local"),
                               body.get("manifest"))

    def agent_try_add_state(self, build_id: str, try_id: str) -> dict:
        self._refuse_if_paused()
        return self.trials.add_state(self._try(build_id, try_id))

    # Checklist steps

    def agent_step_add(self, build_id: str, body: dict) -> dict:
        self._refuse_if_paused()
        b = self._build(build_id)
        job = self._job_of(b, str(body.get("job_id") or ""))
        raw = body.get("step") if isinstance(body.get("step"), dict) else {}
        step = _step(raw)
        if step["kind"] == "run_command":
            rec = None
            if body.get("try_id"):
                try:
                    rec = self.trials.get(build_id, str(body["try_id"]))
                except KeyError:
                    rec = None
            folder = rec.folder if rec is not None and rec.folder is not None else self.state / "packages"
            # X23: her steps pass the check too. A change to the computer is allowed here (she runs it herself,
            # 03 3.5); stopping a process is not (Toolsmith stops its own servers with stop_server).
            answer = self.ports.zone_check(step.get("text", ""), kind="command", folder=folder, cwd=folder,
                                           owner_step=True)
            if answer.verdict == "deny":
                raise Refused(answer.line or "That is outside what Toolsmith may touch.")
        stored = self.ports.checklist_add(step, "toolsmith", [f"job:{job['id']}"])
        step_id = str((stored or {}).get("id") or step["id"])
        with self._lock:
            self._steps.setdefault(build_id, set()).add(step_id)
        return {"id": step_id}

    def agent_step_state(self, build_id: str, step_id: str) -> dict:
        self._refuse_if_paused()
        self._build(build_id)
        ours = self._steps.get(build_id, set()) | {sid for rec in self.trials.of_build(build_id)
                                                   for sid in rec.approvals.values()}
        if step_id not in ours:
            raise KeyError(step_id)
        card = setup_programs.step_state(self.trials, build_id, step_id)     # D194: a try's setup-programs card
        return {"state": card if card is not None else self.ports.checklist_state(step_id)}

    def fetch_repo(self, url: str, dest: Path) -> str:
        """The download, through the broker (a test may give its ports a recorded one)."""
        fetch = getattr(self.ports, "fetch_repo", None)
        return fetch(url, dest) if callable(fetch) else broker.fetch_repo(url, dest)


def _count(value: Any) -> int:
    """A small count from Toolsmith's process (0 when it is not one)."""
    return min(int(value), 999) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _program(body: Any) -> dict:
    """The run request from a route body: only its program fields (never anything else a body carries)."""
    body = body if isinstance(body, dict) else {}
    if body.get("program") is not None:
        return {"program": body.get("program"), "args": body.get("args"), "cwd": body.get("cwd") or ""}
    return {"command": str(body.get("command") or ""), "cwd": body.get("cwd") or ""}


def _step(raw: dict) -> dict:
    """A "Your turn" step in the one step shape (02 "Setup steps"), its fields checked."""
    kind = raw.get("kind") if raw.get("kind") in STEP_KINDS else "confirm"
    step_id = "".join(ch for ch in str(raw.get("id") or "") if ch.isalnum() or ch in "-_")[:60] or "ts-step"
    step: dict = {"id": step_id, "kind": kind, "title": " ".join(str(raw.get("title") or "A step for you").split())[:120]}
    for k in ("why", "text", "key"):
        if raw.get(k):
            step[k] = str(raw[k])[:2000]
    if str(raw.get("get_it") or "").startswith("https://"):
        step["get_it"] = str(raw["get_it"])[:500]
    if isinstance(raw.get("admin"), bool):
        step["admin"] = raw["admin"]
    if kind == "run_command":
        step["shell"] = "powershell" if os.name == "nt" else "bash"
    # A check runs a program when she ticks Done, so only the Core's own fixed install steps keep one
    # (``programs.step_for``); Toolsmith's process never picks a program for the Core to run.
    known = programs.step_for(str(raw.get("id") or "").removeprefix("install-")) if kind == "run_command" else None
    if known is not None and known.get("text") == step.get("text") and isinstance(raw.get("check"), dict):
        step["check"] = known["check"]
    return step


__all__ = ["AGAIN_NOTHING_LINE", "AGAIN_NO_YES_LINE", "AGAIN_RUNNING_LINE", "AGAIN_VAULT_LINE", "CRASHED_LINE",
           "DEFAULT_API", "NO_PLAN_LINE", "PAUSED_LINE", "Paused", "STOPPED_BY_LINE", "STOPPED_LINE",
           "ToolsmithHost"]
