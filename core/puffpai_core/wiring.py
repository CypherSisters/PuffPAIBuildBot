"""Where the lanes meet in a running Core (integration lane I1). One join per thing.

``wire(app)`` runs once per app, after Zone 3 is made:

- **Drawbridge** (lane L4) checks every install: the Package Manager gets the Core's own
  ``Zone3.drawbridge`` (with the audit log), through ``seams.drawbridge_check``.
- **Proxy credentials** (lane L4): Steward gets ``Zone3.package_env`` for every start and setup, and
  the Docker wall (``zone3.docker_wall.override``) gets the proxy's real port; no proxy, no Docker start.
- **The one PIN check** (lane L3, D29): ``seams.check_pin``. The consent store (a floor-level Yes)
  calls it; lane L5's ``app.extensions["puffpai.pin_check"]`` (run as administrator) is the same
  function unless the caller passed its own.
- **Every package tool call from chat** (09 section 3, X27): the Brain's ``review(call)`` is
  :func:`tool_review`, Drawbridge's ``review_action`` for each call. Whether a tool changes things is
  Drawbridge's one rule (``zone3.drawbridge.tool_changes``: the manifest, the tool's MCP annotations,
  its name rule; unknown counts as changing). Inside what the install Yes approved: it runs, no card,
  logged. Outside it: a ``tool_call`` Yes card for that one call, and the turn waits for her answer.
- **The wizard** (lane L5's engine): ``core.vault`` (lane L3's Archivist), ``core.bridge``
  (lane L4's posture), ``core.models`` (lane L2's fit, state and the one model setting), and
  ``core.toolsmith`` (lane L6's host, :class:`WizardToolsmith`, integration lane I2a): Toolsmith's
  model, the goal (on the local brain), the plan, the ONE Yes, the build and its "Your turn" steps,
  and the results.

``wire(app)`` runs in ``api.app.wire_core`` (Zone 3 made, then the joins); ``api.app.start_core``
(what ``serve`` calls) runs it first. ``create_app`` builds the app only: a bare app has no Zone 3
wiring, so installs there use a fresh Drawbridge with no audit log, and chat has no review (a
changing tool does not run without a Yes it can't get).

``start(core)`` and ``stop(core)`` run inside ``api.app.start_core`` / ``stop_core``: the Bridge
proxy (on ``core.proxy_port``, 0 = any free port) and the bypass watch (D26) start with the Core,
and Drawbridge gets the everyday scope of every installed package.

**Cards** (integration lane I2b): Caretaker's (``exposed``, ``listen_unknown``, ``safe_mode``) and Zone 3's
own (``Zone3.cards``: ``bridge_damaged``, ``ledger_damaged``, ``audit_damaged``, ``vault_mismatch``,
``proxy_down``, ``bypass``, ``watch_not_running``, ``watch_blind``, ``no_machine_key``,
``grant_refused``) go to lane L5's notices (the Desktop shows them) and are printed in the terminal that
runs ``puffpai serve`` (``puffpai notices`` lists them later).

**Safe mode** (01 "Core start", D28(18)): ``wire`` gives Caretaker its ``safe_steps`` (close the Bridge,
lock the vault, pause Toolsmith), so ``core.caretaker.safe_mode(reason)`` is the one call. The Bridge's
tamper cards (``bridge_damaged``, ``ledger_damaged``, ``audit_damaged``) call it. In safe mode, opening the
Bridge again is a floor-level action (orchestrator decision, I2b): ``bridge_guard`` is the Bridge's
``open_guard``, so ``/v1/bridge/open``, the Desktop and ``puffpai bridge open`` need the PIN (D29) and say
the safe-mode reason first; without it the Bridge stays closed (the wizard has no PIN field, so its
"search" posture is refused). Safe mode itself lasts until restart. DECIDED HERE:
``vault_mismatch`` does not, since it comes while she unlocks: the Bridge is already closed, and locking
the vault she just opened would leave her no way to check and open the Bridge again.

**Chat asks Toolsmith** (``ask_toolsmith``, 03 Part 5): :func:`chat_toolsmith` is the Brain's ``toolsmith``. It makes
a one-job plan with the same host calls as ``POST /v1/toolsmith/plan``, shows the plan's ONE Yes card in chat
(the turn waits for her answer), starts the build after her Yes (``/start``'s own check), and when the build
ends says the result in the same conversation and as a notice. A new ask while a build she started in the same
conversation is still open joins that build, unless she says the new one comes first (D77).

**A core tool's own question** (``read_app`` on a stopped app, ``run_command``, D138): ``core_question(core)`` is the Brain's
``consent``. It raises a ``tool_call`` Yes card for that one start ("May I start <app>?") and the turn
waits for her answer, like a package tool's card; with no card, the tool says so in plain words.

**Chat stops a build** (``stop_build``, D216): ``core_question`` raises ONE ``tool_call`` card the Core writes for one
build, and :func:`stop_build` is the Brain's seam to D212's ``stop_by_owner``, called only after her Yes on that card.
A stop card left waiting when the Core stopped closes at the next start (:func:`close_stop_cards_left`).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import owner_files, seams
from .consent.store import CHAT_PLAN_LIFE
from .zone3.bridge import SEARCH_PLACES
from .zone3.policy import SEARCH_HOSTS

logger = logging.getLogger(__name__)
PLAN_JOIN_S = 600.0                                # the most WizardToolsmith.plan waits for plan_start's own run


# -- the wizard's three parts ---------------------------------------------------------------------
class WizardVault:
    """Lane L3's Archivist for this bot folder, in the shape the wizard engine uses (``wizard.services.Vault``)."""

    def __init__(self, state: Path, bus: Any = None) -> None:
        self.state, self.bus = Path(state), bus

    def _a(self) -> Any:
        a = seams.archivist(self.state, self.bus)
        if a is None:
            raise ValueError("The vault is not here, so this can't be done.")
        return a

    @staticmethod
    def _plain(exc: Exception) -> ValueError:
        return ValueError(getattr(exc, "message", "") or str(exc))

    def status(self) -> str:
        v = self._a().vault
        if not v.is_set_up():
            return "missing"
        return "open" if v.is_open() else "locked"

    def create(self, where: str, folder: str | None, pin: str) -> str:
        if where not in ("here", None, ""):
            raise ValueError("A vault in a folder of your choice is not built yet. Pick This computer for now.")
        from .zone1.vault import VaultError
        try:
            return self._a().setup(pin)
        except VaultError as exc:
            raise self._plain(exc) from None

    @staticmethod
    def check_pin(pin: str) -> str:
        """The vault's own PIN rule, before she types it again: the plain reason, or "" when it is fine."""
        from .zone1.pin_rules import validate_vault_secret
        ok, why = validate_vault_secret(pin)
        return "" if ok else why

    def open_existing(self, folder: str | None, pin: str) -> None:
        from .zone1.vault import VaultError
        if folder and Path(folder).resolve() != self.state.resolve():
            raise ValueError("Opening a vault from another bot folder is not built yet.")
        try:
            self._a().unlock("pin", pin)
        except VaultError as exc:
            raise self._plain(exc) from None

    def confirm_open(self, folder: str | None, pin: str) -> None:
        from .zone1.vault import VaultError, WrongSecret
        if folder and Path(folder).resolve() != self.state.resolve():
            raise ValueError("Opening a vault from another bot folder is not built yet.")
        try:
            matched = self._a().vault.verify_pin(pin)
        except VaultError as exc:
            raise self._plain(exc) from None
        if not matched:
            raise ValueError(WrongSecret.__doc__)

    def test_recovery(self, code: str) -> bool:
        from .zone1.vault import VaultError
        try:
            return self._a().vault.test_recovery(code) is True
        except VaultError as exc:                  # too many tries
            raise self._plain(exc) from None

    def rotate_recovery(self, pin: str, may_open: bool = False) -> str:
        """The vault's own rotate (the same as ``POST /v1/vault/recovery-code/rotate``), for setup's typed-back step
        (D106). A locked vault is refused unless *may_open*, for the vault this setup is finishing: then her usual
        unlock runs first, with its throttle. Never the safe-mode repair the vault also allows: that unlock raises
        ``SafeMode`` here, so the rotate is not reached."""
        from .wizard import lines as L
        from .zone1.vault import SafeMode, VaultError, WrongSecret
        vault = self._a().vault
        was_open = vault.is_open()
        if not was_open and not may_open:
            raise ValueError(L.NEW_CODE_LOCKED)
        try:
            if not was_open:
                vault.unlock("pin", pin)
            return vault.rotate_recovery(pin)
        except WrongSecret:
            raise ValueError(L.NEW_CODE_WRONG_PIN) from None
        except SafeMode:
            raise ValueError(L.NEW_CODE_SAFE_MODE) from None
        except VaultError as exc:
            raise self._plain(exc) from None
        except OSError:                            # the keyring is replaced whole, so the old one still stands
            opened_now = not was_open and vault.is_open()
            raise ValueError(L.NEW_CODE_NOT_SAVED_OPENED if opened_now else L.NEW_CODE_NOT_SAVED) from None

    def new_code_problem(self) -> str:
        """Why setup can't make a new code even with the PIN, in her words, or "" (open, or simply locked)."""
        from .wizard import lines as L
        from .zone1.vault import StoreMissing
        vault = self._a().vault
        seen = vault.status()
        state = seen["state"]
        if state == "not_set_up":
            return L.NEW_CODE_NO_VAULT
        if state == "safe_mode":
            return L.NEW_CODE_UNREADABLE if seen.get("why") == "unreadable" else L.NEW_CODE_SAFE_MODE
        if state == "missing" and not vault.is_open():
            return StoreMissing.__doc__
        return ""

    def put_secret(self, name: str, value: str) -> None:
        from .zone1.vault import VaultError
        try:
            self._a().put_secret(name, value)
        except VaultError as exc:
            raise self._plain(exc) from None

    def deposit(self, name: str, value: str) -> None:
        self._a().inbox.seal(name, value)


def search_card() -> dict:
    """The search Yes in her words: every place by name (the card lists every host under them)."""
    return {"title": "Let Toolsmith search while it builds?",
            "sentence": f"While Toolsmith builds, it may search {SEARCH_PLACES} for apps and knowledge, and read "
                        "project pages there. It sends search words like \"world news map\", nothing else.",
            "lines": ["HACS, the Hermes skills index and GitHub's skill collections are read whole, with no words "
                      "from you.",
                      "Only while a build you said Yes to runs. The rest of the time, nothing goes out.",
                      "You can turn it off on the Bridge page at any time."]}


class WizardBridge:
    """Lane L4's Bridge posture (``wizard.services.Bridge``): ``search`` opens the Bridge with
    Toolsmith's search switch on and grants it exactly the search hosts; ``closed`` closes it and turns
    the switch off (off beats any grant).

    The grant (integration lane I2a): the switch alone lets nothing through (lane L4's ``decide`` needs a
    grant per host from a Yes record), so without it every search and README read of a real build was
    refused. Her choice on step 4 (its words name every place) is the Yes: one ``host`` record for
    ``toolsmith:search`` covering :data:`SEARCH_HOSTS` in the ``build`` phase, made once and answered
    ``by: owner (setup)``. Nothing else is covered: an app's own hosts are on its card.

    A bot's older search Yes named only GitHub's hosts. It stays good for those and is never widened: nothing
    makes the wider record but her own answer on step 4, or her Yes on the card :func:`search_card` words."""

    SEARCH = "toolsmith:search"
    #: GitHub (its search API, raw files and clones), then the other places. A fixed list: ``policy.SEARCH_HOSTS``.
    SEARCH_HOSTS = SEARCH_HOSTS

    def __init__(self, zone3: Any) -> None:
        self.zone3 = zone3

    def _grant_search(self) -> None:
        store = self.zone3.consents
        for rec in store.live("host"):
            if rec["scope"].get("target") == self.SEARCH and \
                    set((rec.get("covers") or {}).get("hosts") or []) >= set(self.SEARCH_HOSTS):
                return
        # D179: the card is the words she answered on the plan screen (or Home's banner, the Bridge page),
        # ``zone3.bridge.online_card``; her own click on Yes there is the answer (X10). Nothing else calls this.
        from .zone3.bridge import online_card
        card = store.ask("host", self.SEARCH, {"hosts": list(self.SEARCH_HOSTS), "phase": "build",
                                               "card": online_card()})
        store.answer(card["consent_id"], "yes", "tap", by="owner (setup)", card_sha=card["card_sha"])

    def said(self) -> list[str]:
        """The Bridge as it is now, in her words (``zone3.bridge.plain``, the same as puffpai bridge status)."""
        registry = getattr(self.zone3, "registry", None)
        names = {r["id"]: r["name"] for r in registry.list()} if registry is not None else {}
        return list(self.zone3.bridge.view(names)["said"])

    def search_on(self) -> bool:
        """May Toolsmith's search go out now: the Bridge open, its switch on, a live search Yes (``Bridge.view``)."""
        return bool(self.zone3.bridge.view({}).get("search"))

    def set_posture(self, posture: str) -> None:
        bridge = self.zone3.bridge
        if posture == "search":
            from .zone3.bridge import OpenRefused
            bridge.set_switch(self.SEARCH, True)
            try:
                got = bridge.open(by="owner")      # no PIN here: in safe mode this is refused
            except OpenRefused as exc:
                bridge.set_switch(self.SEARCH, False)
                raise ValueError(str(exc)) from None
            if got.get("state") != "open":
                raise ValueError("The Bridge could not open on this computer, so it stays closed.")
            self._grant_search()
        else:
            bridge.set_switch(self.SEARCH, False)
            bridge.close(by="owner")


class WizardModels:
    """Lane L2's model slot for this bot folder (``wizard.services.Models``); ``choose`` writes the one
    model setting (``zone2.settings``)."""

    def __init__(self, state: Path) -> None:
        self.dir = Path(state)          # not .state: that name is the method below

    def fit(self, census: dict) -> dict:
        from .zone2 import models
        return models.fit(census, state=self.dir)

    def menu(self, census: dict) -> list:
        return self.fit(census).get("options") or []

    def state(self, name: str) -> dict:
        from .zone2 import models
        return models.state(name, self.dir)

    def pull(self, name: str) -> str | None:
        """Start the download; the plain refusal instead when X12 refuses the address (nothing is asked)."""
        from .zone2 import models
        try:
            rt = models.runtime(self.dir)
        except ValueError as exc:
            return str(exc)
        threading.Thread(target=rt.pull, args=(name,), name=f"model-pull-{name}", daemon=True).start()
        return None

    def choose(self, name: str) -> None:
        from .zone2 import settings as model_settings
        model_settings.save(self.dir, model=name)

    def is_remote(self, name: str) -> bool:
        """Ollama's own ``/api/show`` says *name* is a hosted model (lane I17). A model not here yet can't be
        asked: False (its name was checked already)."""
        from .zone2 import models, roles
        try:
            return roles.is_remote(models.runtime(self.dir).show(name))
        except (OSError, ValueError):
            return False

    def find_runtime(self) -> str:
        """The scan: the Ollama running on this computer, kept as the model slot's address; "" when none answers."""
        from . import jsonfile
        from .zone2 import settings as model_settings
        picked = model_settings.load(self.dir).model or \
            str((jsonfile.read(model_settings.path(self.dir), {}) or {}).get("name") or "")
        found = model_settings.find_local_ollama(model=picked)     # the one that has her model, if she picked
        if found:
            model_settings.save(self.dir, address=found)
        return found


#: A pasted project that is not a GitHub project address (the wizard's plan step asks again with this).
NOT_GITHUB_LINE = ("That is not a GitHub project address. Paste one like https://github.com/owner/project, or "
                   "leave it empty to use the plan as it is.")


class WizardToolsmith:
    """Lane L6's Toolsmith host for this Core, in the shape the wizard engine uses (``wizard.services.Toolsmith``).

    - ``providers`` / ``choose``: step 5. Each installed ``zone3.toolsmith-model`` provider with its own
      consent sentence and its sha; ``choose`` is the host's own check (the sha she said yes to, a model
      of that company, a cost cap). Her key goes to the vault by the field's ``home`` (the engine).
    - ``interpret``: step 6, on the brain on THIS computer only (``toolsmith_host.interpret``); a draft
      build with her jobs.
    - ``plan``: step 7, the owner's four questions in Toolsmith's process (``ToolsmithHost.plan_build``), once
      per build; a pasted project makes a new draft with it first. The summary and lines are the plan
      card's own (what her Yes covers), plus the places it reaches while it installs.
    - ``results``: how each job ended, for an older wizard's Done step. D172 removed the wizard's own Yes, build and
      proof (``yes``, ``start``, ``progress``, ``answer_step``, ``answer_card``, ``offers``, ``store_adds``): her
      Yes is on the plan card in the window (D165).
    """

    AGAIN = "Open this step again to let Toolsmith try again."

    def __init__(self, app: Any) -> None:
        self.app = app
        self._lock = threading.Lock()
        self._planning: dict[str, threading.Thread] = {}

    def host(self) -> Any:
        from .api.app import start_toolsmith
        got = start_toolsmith(self.app)
        if got is None:
            raise RuntimeError("Toolsmith is not part of this Core")
        return got

    @property
    def consent(self) -> Any:
        return self.app.extensions["puffpai"].consent

    # step 5
    def providers(self) -> list[dict]:
        from .zone3.toolsmith_host import sender
        return [sender.describe(p) for p in self.host().providers().values() if not sender.provider_problems(p)]

    def choose(self, choice: dict) -> dict:
        try:
            self.host().choose(dict(choice), by="owner")
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}
        return {"ok": True}

    # step 6
    def interpret(self, goal: str, use_brain: bool) -> dict:
        from .zone3.toolsmith_host import interpret
        host = self.host()
        jobs, problem, left = interpret.jobs_for_goal(goal, host.ports.brain_json, use_brain)
        b = host.draft(goal, jobs, left_out=left)
        out: dict = {"build": b["id"], "jobs": [{"name": j["name"], "ask": j["sample_ask"]} for j in jobs]}
        if left:                                   # D84: what she asked for that is not a job, said plainly
            out.update(left_out=list(left), left_out_line=interpret.left_out_line(left))
        if problem:
            out.update(brain="error", reason=problem)
        return out

    # step 7
    def plan(self, build: str, project: str | None = None) -> dict:
        host = self.host()
        with self._lock:
            th = self._planning.get(build)
        if th is not None and th.is_alive():
            # plan_start's run is still going: wait for it (a limit, then as before) rather than start a second plan
            # process for the same build, whose end would revoke the first one's token mid-plan.
            th.join(PLAN_JOIN_S)
        b = host.view(build)
        new = None
        if project:
            from .zone3.toolsmith import recommend
            from .zone3.toolsmith_host import settings as toolsmith_settings
            urls = recommend.repo_in(project)  # D231: the strict reader, as every other way she names a project
            if len(urls) != 1:                # not one project on github.com itself: nothing is planned or added
                return {"summary": None, "items": [recommend.TWO_REPOS_LINE if urls else NOT_GITHUB_LINE]}
            project = urls[0]
            if not recommend.tries_on(toolsmith_settings.read(host.state)):
                # D231: HER project is added as `puffpai add <git url>` adds it, with its own card; once per build
                kept = b.get("her_project") if isinstance(b.get("her_project"), dict) else {}
                if kept.get("url") == project and kept.get("line"):
                    return {"summary": None, "items": [kept["line"]], "repo_add": True}
                got = host.her_repo(project, by="owner")     # Setup's box: she named it
                host.store.change(build, lambda x: x.update(her_project={"url": project, "line": got["line"],
                                                                         "consent_id": got.get("consent_id")}))
                return {"summary": None, "items": [got["line"]], "repo_add": True,
                        **({"consent_id": got["consent_id"]} if got.get("consent_id") else {})}
            jobs = [dict(j) for j in b.get("jobs_in") or []] or [{"name": b["goal"][:80], "does": b["goal"]}]
            jobs[0]["pasted"] = [project] + [u for u in jobs[0].get("pasted") or [] if u != project]
            new = host.draft(b["goal"], jobs, left_out=b.get("left_out"))["id"]
            host.replace(build, new)          # the old plan's card closes: a Yes there can't start a second build
            b = host.plan_build(new)
        elif not b.get("plan_sha") and not b.get("said") and not b.get("yes"):
            b = host.plan_build(build)
            self.write_persona(build)
        card = b.get("card") or {}
        if not card:
            said = b.get("said") or (b.get("consent") or {}).get("said") or "Toolsmith has no plan yet."
            out = {"summary": None, "items": [said, self.AGAIN] + self.persona_lines(b.get("goal"), "will be")}
            return dict(out, build=new) if new else out
        items = list(card.get("lines") or []) + self.persona_lines(b.get("goal"), "will be")
        hosts = (b.get("envelope") or {}).get("install_hosts") or []
        if hosts:
            items.append("While it installs, Toolsmith reaches only: " + ", ".join(hosts) + ".")
        reads = (b.get("knowledge_plan") or {}).get("hosts") or []
        if reads:
            items.append("While it builds, the Core reads knowledge only from: " + ", ".join(reads) + ".")
        if not (b.get("consent") or {}).get("id"):
            items.append((b.get("consent") or {}).get("said") or "This plan can't get its Yes yet.")
        out = {"summary": card.get("sentence"), "items": items}
        if new:
            out["build"] = new
        return out

    def plan_start(self, build: str) -> dict:
        """Plan in the background (the plan step shows what Toolsmith does now): ``{ready, now}``."""
        host = self.host()
        b = host.view(build)
        # A plan is kept a moment before its Yes card is made: the step waits for the card, or for why there is none.
        consent = b.get("consent") or {}
        if b.get("said") or b.get("yes") or (b.get("plan_sha") and (consent.get("id") or consent.get("said"))):
            return {"ready": True}
        with self._lock:
            th = self._planning.get(build)
            if th is None and b.get("plan_sha"):
                return {"ready": True}             # planned before this Core started: nothing here will add a card
            if th is not None and not th.is_alive():
                return {"ready": True}             # it ended: the plan step shows the plan or why not
            if th is None:
                th = self._planning[build] = threading.Thread(target=self._plan_and_persona, args=(build,),
                                                              name=f"plan-{build}", daemon=True)
                th.start()
        return {"ready": False, "now": str(b.get("now") or "")}

    def _plan_and_persona(self, build: str) -> None:
        """The plan step's background work: Toolsmith plans, then the brain writes who the bot is (lane I12)."""
        try:
            self.host().plan_build(build)
        finally:
            self.write_persona(build)

    # who the bot is (lane I12): written at the end of the plan step, shown on the plan card and at Done
    def write_persona(self, build: str, *, again: bool = False) -> dict:
        """Write the persona from this build's goal, unless one for the same goal is kept (``again``: always).
        Always on this computer's brain (``ToolsmithHost.persona_ask``; nothing is sent before her plan Yes, D66).
        Never raises: ``{"text": "", "said"}``."""
        from .zone2 import persona
        try:
            host = self.host()
            b = host.view(build)
            goal = str(b.get("goal") or "")
            if not goal.strip():
                return {"text": "", "said": "There is no goal yet. Answer the goal step first."}
            if not again and not persona.needs_writing(self.app.extensions["puffpai"].state, goal):
                return persona.load(self.app.extensions["puffpai"].state)
            # D84: written from the jobs as kept (name and what it does), never promising one left out.
            jobs = [": ".join(x for x in (str(j.get("name") or ""), str(j.get("does") or "")) if x)
                    for j in b.get("jobs_in") or [] if isinstance(j, dict)]
            return persona.write_from_goal(self.app.extensions["puffpai"].state, goal, build,
                                           lambda system, user: host.persona_ask(build, system, user), jobs,
                                           left_out=[str(x) for x in b.get("left_out") or []])
        except Exception as exc:  # noqa: BLE001 - never stops the plan: said plainly
            logger.info("persona not written for %s: %s", build, type(exc).__name__)
            return {"text": "", "said": persona.NOT_WRITTEN}

    def persona_lines(self, goal: Any = None, verb: str = "is") -> list[str]:
        """``Your bot will be: <role>.`` and what it knows, for the plan card and the Done step."""
        from .zone2 import persona
        state = self.app.extensions["puffpai"].state
        rec = persona.load(state)
        if not rec.get("text") or (goal is not None and rec.get("goal_sha") != persona.goal_sha(str(goal))):
            return [persona.NOT_WRITTEN] if goal and verb == "will be" else []
        seen = persona.view(state)
        if seen["in_use"] != "persona":
            return [f"Your bot {verb}: a plain helper. Its role was not used because {seen['flag']}. Change it "
                    "in Settings."]
        out = [f"Your bot {verb}: {seen['role']}." if seen["role"] else f"Your bot {verb} what Settings says."]
        if seen["knows"]:
            out.append("It can help with: " + "; ".join(seen["knows"]) + ".")
        if seen["first_question"]:
            out.append(f"It starts by asking: {seen['first_question']}")
        return out

    def done_lines(self) -> list[str]:
        """The Done step's lines on who the bot is (read or change it in Settings)."""
        lines = self.persona_lines()
        return lines + ["Read or change who your bot is in Settings."] if lines else []

    def again(self, build: str) -> str:
        """A plan that did not come: a new draft with the same goal and jobs, so the next open plans again."""
        b = self.host().view(build)
        return self.host().draft(b["goal"], b.get("jobs_in"), left_out=b.get("left_out"))["id"]

    # the Done step of an older wizard (D172: the build runs from the window's plan card, D165)
    def results(self, build: str) -> list[dict]:
        host = self.host()
        b = host.view(build)
        out = [job_result(j) for j in b["jobs"]]
        got = knowledge_view(b, host.running(build))
        if got is not None:
            # Not a job: its own line on the Prove and Done steps (``kind: knowledge``), never counted as one.
            out.append({"kind": "knowledge", "name": got["name"], "state": got["status"], "reason": got["line"],
                        "tried": []})
        return out


KNOWLEDGE_NAME = "Knowledge"
KNOWLEDGE_WAITING = "Knowledge is read after your Yes, while Toolsmith builds."
KNOWLEDGE_STOPPED = "Toolsmith stopped before it read the knowledge on your plan."


def knowledge_view(b: dict, running: bool) -> dict | None:
    """The build's knowledge fetch as one progress row (``{id, name, status, line, lines, now}``), or None when
    the plan reads none. Its last line says what was read and why a source failed (lane I11)."""
    kp = b.get("knowledge_plan") or {}
    if not kp.get("topics"):
        return None
    run = b.get("knowledge_run") if isinstance(b.get("knowledge_run"), dict) else {}
    state = run.get("state")
    counts = run.get("counts") or {}
    if state == "done":
        status = "working" if any(int(v or 0) for v in counts.values()) and not run.get("retry") else "not_yet"
        line = str(run.get("line") or "")
    elif b.get("yes") and (state == "fetching" or running):
        status, line = "building", ""
    elif b.get("yes"):
        status, line = "held", KNOWLEDGE_STOPPED
    else:
        status, line = "planned", KNOWLEDGE_WAITING
    return {"id": "knowledge", "name": KNOWLEDGE_NAME, "status": status, "line": line,
            "lines": [str(x) for x in run.get("lines") or []], "now": str(run.get("now") or ""), "kind": "knowledge"}


def job_result(j: dict) -> dict:
    """One job's end for the Prove and Done steps and chat: its state, its line, and each app it tried."""
    tried = [{"name": str(t.get("name")), "why": str(t.get("why") or "")}
             for t in (j.get("run") or {}).get("tried") or [] if isinstance(t, dict) and t.get("name")]
    return {"name": j["name"], "state": j["status"], "reason": (j.get("run") or {}).get("line") or "", "tried": tried,
            **({"library": True} if j.get("library") else {})}     # D123: no app, only some reading


# -- every package tool call from chat (09 section 3, X27) ----------------------------------------
#: Why a tool_call card asks, in plain words, by Drawbridge's reason code.
ASK_WHY = {
    "needs_yes": "{tool} changes things and was not on {app}'s install card as a change it makes without "
                 "asking, so it asks each time.",
    "unclassified": "Drawbridge could not tell whether {tool} changes things, so it asks each time.",
    "outside_scope": "This goes outside what you approved for {app}.",
}
SAID_NO = "You said No, so {app}'s {tool} did not run. Nothing was changed."
EXPIRED = "The Yes card for {app}'s {tool} got no answer in time, so it did not run. Nothing was changed."
NO_CARD = "{app}'s {tool} needs your Yes, and no Yes card can be shown right now, so it did not run."
CARD_WAIT_S = 10 * 60 + 5                           # the store's card life (CARD_TTL), and a little more
#: D250: how long a chat turn waits on its own card; still up then, the turn ends and her answer carries on later.
CHAT_TURN_WAIT_S = 5.0


def _plain_tool(tool: str) -> str:
    return tool.replace("_", " ")


def _manifest_of(core: Any, package: str) -> tuple[dict | None, str]:
    """The manifest and origin Drawbridge's scope reads: the Core's one reader (her Yes, by its sha256), or for an
    outside tool server she added (D137, ``outside-<id>``) the one its record makes. Never a file it names."""
    manifest = core.steward.read_manifest(package)
    if manifest is not None:
        return manifest, (core.registry.get(package) or {}).get("origin") or "local"
    from . import tool_servers
    return tool_servers.manifest_for(core.state, package), tool_servers.ORIGIN


def _see(core: Any, drawbridge: Any, package: str, row: dict, entry: dict | None) -> None:
    if entry is None:
        return
    manifest, origin = _manifest_of(core, package)
    if manifest is None:
        return
    try:
        drawbridge.see_tools(package, manifest, [entry], origin)
    except Exception as exc:  # noqa: BLE001 - not seen: the tool stays as classified (unknown: it asks)
        logger.info("live tools of %s not classified: %s", package, type(exc).__name__)


def tool_review(core: Any, drawbridge: Any, *, wait_s: float = CARD_WAIT_S, turn_s: float = CHAT_TURN_WAIT_S):
    """The Brain's ``review(call) -> verdict``: Drawbridge's ``review_action`` for EVERY package tool call.

    *call* is ``{package, name, args (locked form), summary, entry, notify}`` (``zone2.brain``). The
    verdict is ``{run, changing, asked, line, end, review_id}``:
    - inside her approved scope (or a read-only tool): it runs, no card (Drawbridge logs it);
    - ``ask``: a ``tool_call`` Yes card for THIS one call (the package, the tool, the gated summary of
      its arguments, why; floor-level, so the PIN, when Drawbridge says so, D29). The call waits for her
      answer; a Yes runs it once, a No or an expired card ends the turn with a plain line. D252: in a chat turn
      (the call's ``later``) it waits *turn_s*; still up, the turn ends and ``later`` gets her answer when it comes;
    - ``deny`` or a broken check: it does not run, and the turn ends with Drawbridge's line.
    ``changing`` is Drawbridge's own classification, so the reply's ``changed`` lists every tool that
    changed something."""
    def review(call: dict) -> dict:
        package = str(call.get("package") or "")
        name = str(call.get("name") or "")
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        row = core.registry.get(package) or {}
        outside = None if row else _outside_record(core, package)      # a tool server she added (D137)
        app = str(row.get("name") or (outside or {}).get("name") or package)
        words = {"app": app, "tool": name}
        entry = call.get("entry") if isinstance(call.get("entry"), dict) else None
        _see(core, drawbridge, package, row, entry)
        labels = call.get("labels") or ()                 # a file she hands over (D127): what it holds, by kind
        # D173: a call Toolsmith asked for. Same review, logged as Toolsmith's, and a change always asks her.
        by_toolsmith = call.get("caller") == "toolsmith"
        caller = "toolsmith" if by_toolsmith else "concierge"
        verdict = drawbridge.review_action(package, name, args, labels=labels, caller=caller)
        if verdict.get("reason_code") == "unclassified" or (outside and verdict.get("reason_code") == "not_installed"):
            refresh_scope(core, package)              # the tools were read after the install: once more
            _see(core, drawbridge, package, row, entry)
            verdict = drawbridge.review_action(package, name, args, labels=labels, caller=caller)
        word = verdict.get("verdict")
        out = {"changing": verdict.get("changing") is not False, "review_id": verdict.get("review_id"),
               "asked": False}
        if word not in ("allow", "ask"):
            return dict(out, run=False, end=True,
                        line=str(verdict.get("line") or "Drawbridge said no, so nothing was changed."))
        # A package that changes her own files (02 needs.owner_files, D136): this only ever adds a refusal or a Yes.
        mine = _her_file(core, package, name, args)
        if mine and mine.get("line"):
            return dict(out, run=False, end=True, line=mine["line"])
        if word == "allow" and not mine and not (by_toolsmith and out["changing"]):
            return dict(out, run=True)
        return dict(out, **_ask(core, package, name, app, args, call, verdict, words, wait_s, mine, turn_s))
    return review


#: The line on a Yes card for a change Toolsmith asked for (D173).
TOOLSMITH_ASKED = "Toolsmith asked for this while it builds your apps. It did not come from your own chat."


def _her_file(core: Any, package: str, name: str, args: dict) -> dict | None:
    if not owner_files.names_a_file(args):
        return None
    try:
        return owner_files.question(core.state, core.steward.read_manifest(package), name, args)
    except Exception as exc:  # noqa: BLE001 - not checked: it does not run
        logger.warning("owner file not checked: %s", type(exc).__name__)
        return {"line": owner_files.OUTSIDE}


def _outside_record(core: Any, package: str) -> dict | None:
    from . import tool_servers
    if not package.startswith(tool_servers.PREFIX):
        return None
    return tool_servers.rows(core.state).get(package[len(tool_servers.PREFIX):])


def _ask(core: Any, package: str, name: str, app: str, args: dict, call: dict, verdict: dict, words: dict,
         wait_s: float, mine: dict | None = None, turn_s: float = CHAT_TURN_WAIT_S) -> dict:
    """One ``tool_call`` Yes card for this call, and her answer (the turn waits for it; in chat, D252: *turn_s* only)."""
    from .anchor import sha
    from .consent import card_sha
    store = getattr(core, "consent", None)
    summary = [str(x) for x in call.get("summary") or [] if isinstance(x, str)][:12] or ["(no details)"]
    why = ASK_WHY.get(str(verdict.get("reason_code")), "") or str(verdict.get("line") or "")
    mine = mine or {}
    card = {"title": mine.get("title") or f"Let {app} {_plain_tool(name)}?",
            "what": mine.get("what") or "One change from chat, this time only.",
            "package": package, "package_name": app, "tool": name, "arguments": summary,
            "why": f"{app} asks before it changes this file." if mine else why.format(**words),
            "review_id": str(verdict.get("review_id") or ""),
            "args_sha": sha(args)}
    card = _said_by(card, call.get("asked_by"))
    if call.get("caller") == "toolsmith":
        card = {**card, "what": f"One change, this time only. {TOOLSMITH_ASKED}"}
    floor = verdict.get("floor") is True
    try:
        if store is None:
            raise RuntimeError("no consent store")
        cid = store.request({"kind": "tool_call", "target": f"{package}.{name}"}, card, floor)
    except Exception as exc:  # noqa: BLE001 - no card means no Yes: it does not run
        logger.warning("tool_call card not raised: %s", type(exc).__name__)
        return {"run": False, "end": True, "line": NO_CARD.format(**words)}
    notify = call.get("notify")
    if callable(notify):
        try:
            notify({"consent_id": cid, "card": card, "card_sha": card_sha(card), "floor": floor})
        except Exception:  # noqa: BLE001 - the card is in the store; the Desktop shows it from there
            pass
    def answer(rec: Any) -> dict:
        if rec is not None and rec.get("status") == "pending":
            store.expire(cid, EXPIRED.format(**words))
            rec = store.get(cid)
        status = (rec or {}).get("status")
        if status == "granted" and store.granted(cid) is not None and rec.get("card_sha") == card_sha(card) \
                and (rec.get("card") or {}).get("args_sha") == sha(args):
            return {"run": True, "asked": True}   # her Yes, for exactly this call, once
        if status == "declined":
            return {"run": False, "asked": True, "end": True, "line": SAID_NO.format(**words)}
        return {"run": False, "asked": True, "end": True, "line": EXPIRED.format(**words)}
    # D252, as D250's core cards: in a chat turn (*later*), the turn waits only *turn_s*; the card keeps its life
    later = call.get("later")
    first = turn_s if callable(later) and turn_s < wait_s else wait_s
    rec = store.wait(cid, timeout_s=first)
    if first < wait_s and rec is not None and rec.get("status") == "pending":
        from .zone2.tools import CARD_UP_LINE
        threading.Thread(target=lambda: later(dict(answer(store.wait(cid, timeout_s=wait_s - first)),
                                                   review_id=verdict.get("review_id"))),
                         name="chat-tool-card-later", daemon=True).start()
        return {"run": False, "asked": True, "end": True, "line": CARD_UP_LINE}
    return answer(rec)


def refresh_scope(core: Any, package_id: str) -> None:
    manifest, origin = _manifest_of(core, package_id)
    if manifest is None:
        return                                    # no scope: every change asks (Drawbridge's rule)
    try:
        core.packages.set_scope(package_id, manifest, origin)
    except Exception as exc:  # noqa: BLE001 - no scope: every change asks (Drawbridge's rule)
        logger.info("scope for %s not set: %s", package_id, type(exc).__name__)


# -- create_app ---------------------------------------------------------------------------------
NO_PROXY_URL = "http://127.0.0.1:9"           # nothing listens there: no proxy means no way out


def proxy_env(zone3: Any, package_id: str, phase: str = "run") -> dict[str, str]:
    """A fresh proxy credential for this package when the Core's proxy runs; else an address where
    nothing listens, so a credential never goes to another program on 8421 and nothing gets out."""
    if zone3.proxy is None:
        from .zone3.proxy import proxy_env as env_of
        return env_of(NO_PROXY_URL)
    return zone3.package_env(package_id, phase=phase)



def wire(app: Any) -> None:
    core = app.extensions["puffpai"]
    zone3 = app.extensions.get("puffpai.zone3")
    core.zone3 = zone3
    core.caretaker.on_card.append(lambda card: route_card(core, card))
    core.caretaker.safe_steps.extend(safe_steps(core, app))
    app.extensions["puffpai.core_question"] = core_question(core)
    app.extensions["puffpai.ask_toolsmith"] = chat_toolsmith(core, app)
    app.extensions["puffpai.builds_now"] = builds_now(app)
    app.extensions["puffpai.stop_build"] = stop_build(app)
    app.extensions["puffpai.connect"] = chat_connect(app)
    close_stop_cards_left(core)                       # D216: a stop card from an earlier run would stop nothing
    if app.extensions.get("puffpai.pin_check") is None:
        app.extensions["puffpai.pin_check"] = seams.pin_check(core.state, core.bus)
    core.vault = WizardVault(core.state, core.bus)
    core.models = WizardModels(core.state)
    core.toolsmith = WizardToolsmith(app)
    from .zone1.archivist import set_hold
    set_hold(core.state, vault_hold(core, app), vault_working(core, app))
    from . import app_keys
    app_keys.wire(core)                               # D174: at each unlock, the keys her Yes cards allowed per app
    if zone3 is None:
        return                                        # no Zone 3: nothing installs, nothing leaves (X26)
    if getattr(zone3, "bridge", None) is not None:
        zone3.bridge.open_guard = bridge_guard(core, app)   # safe mode: opening the Bridge needs the PIN
    core.packages.drawbridge = zone3.drawbridge
    if getattr(zone3, "bridge", None) is not None:
        core.packages.on_install_end = zone3.bridge.end_install   # install grants close when the install ends
        core.packages.drop_address_grant = zone3.bridge.drop_consent   # a removed package's address grants go (D110)
        from .zone3.toolsmith_host.ports import Ports    # D188: a pack's downloads go through the Core's own sender
        core.packages.pack_send = Ports(core.state, registry=core.registry, consent=core.consent, bus=core.bus,
                                        zone=lambda: app.extensions.get("puffpai.zone3")).http_send
        from .packages.safety import Safety              # D198: the daily known bad check, through the same sender
        core.safety = Safety(core.state, core.registry, core.consent, core.steward, core.installs,
                             http_send=core.packages.pack_send,
                             bridge=lambda: getattr(app.extensions.get("puffpai.zone3"), "bridge", None),
                             on_card=lambda card: route_card(core, card), mark_broken=core.caretaker.mark_broken)
        core.steward.fresh_check = core.safety.fresh_check   # D198 (b): an update of a held app asks the list again
    core.steward.proxy_env = lambda id, phase="run": proxy_env(zone3, id, phase)
    if getattr(zone3, "credentials", None) is not None:
        core.steward.proxy_revoke = zone3.credentials.revoke     # D183: a stopped app's Bridge credential ends
    core.steward.docker_wall_kw = lambda id: docker_wall_kw(zone3)
    core.bridge = WizardBridge(zone3)
    app.extensions["puffpai.tool_review"] = tool_review(core, zone3.drawbridge)


def vault_working(core: Any, app: Any):
    """What the vault asks to know whether a build is actively working now (D182): Toolsmith's process at work on jobs
    that are not all waiting on the owner (``ToolsmithHost.works_now``). Never in safe mode or on a paused or stopping
    host. It runs with the vault's lock held, so it waits on no lock; a failure in it is No (``Vault._works``)."""
    def working() -> bool:
        if core.caretaker.in_safe_mode:
            return False
        host = app.extensions.get("puffpai_toolsmith")
        return host is not None and not host.halted() and host.works_now() is True
    return working


#: How often the vault's hold reads ``wizard.json`` at most. On Windows a reader with the file open makes the wizard's
#: ``os.replace`` fail, so the file is read as little as can be (D153).
SETUP_READ_S = 5.0


def vault_hold(core: Any, app: Any, now: Any = time.monotonic):
    """What the vault asks when it decides its idle timer (D153): a live build or unfinished setup. Never in safe mode
    or on a paused or stopping host. It runs with the vault's lock held, so it waits on no lock
    (:meth:`ToolsmithHost.holds_vault`), and a failure in it holds nothing (``Vault._held``).

    Setup counts while ``wizard.json`` says plainly ``complete: false``: no file, or one with anything else in it, holds
    nothing, and a finished bot running a step again stays complete. The file is read only when no live build already
    answers, at most once per :data:`SETUP_READ_S`, and never again in this Core's run once it says complete, since
    nothing sets that back. A read that fails (a Windows sharing clash) keeps the last answer."""
    from . import jsonfile
    progress = Path(core.state) / "settings" / "wizard.json"
    seen: dict[str, Any] = {"complete": False, "unfinished": False, "at": None}

    def setup_unfinished() -> bool:
        if seen["complete"]:
            return False
        at = now()
        if seen["at"] is not None and at - seen["at"] < SETUP_READ_S:
            return seen["unfinished"]
        seen["at"] = at
        try:
            wizard = jsonfile.read(progress, {})
        except OSError:
            return seen["unfinished"]
        complete = wizard.get("complete") if isinstance(wizard, dict) else None
        seen["complete"], seen["unfinished"] = complete is True, complete is False
        return seen["unfinished"]

    def hold() -> bool:
        if core.caretaker.in_safe_mode:
            return False
        host = app.extensions.get("puffpai_toolsmith")
        if host is not None:
            if host.halted():
                return False
            if host.holds_vault() is True:
                return True
        return setup_unfinished()
    return hold


def docker_wall_kw(zone3: Any) -> dict:
    """The Docker wall's containers reach the Core's own proxy port (lane L4's ``host_proxy_port``). With no
    proxy running, a Docker app does not start: its traffic would have no way out but a stranger's port.
    Called at each Docker app's start: on plain Linux Docker it also brings up the proxy's second listener."""
    if zone3.proxy is None:
        raise RuntimeError("the Bridge proxy is not running")
    from .zone3.docker_wall import wall_kw
    return wall_kw(zone3.proxy)


# -- cards: to the Desktop notices and the terminal ------------------------------------------------
CARD_TITLES = {
    "exposed": "An app was stopped", "listen_unknown": "An app could not be checked",
    "safe_mode": "BuildBot is in safe mode",
    "proxy_down": "The Bridge proxy is not running", "bridge_damaged": "Your Bridge settings were changed",
    "ledger_damaged": "The record of what left was changed", "audit_damaged": "The audit log was changed",
    "vault_mismatch": "The Bridge does not match your vault", "bypass": "An app went around the Bridge",
    "watch_not_running": "The Bridge watch is not running", "watch_blind": "BuildBot can't watch an app",
    "no_machine_key": "The Bridge has no machine key", "grant_refused": "A Yes was not used",
    "tool_words": "An app's tools are described in words aimed at an AI",
    "known_bad": "An app was stopped by the daily safety check",
    "known_bad_problem": "An app has a known problem with a fix",
}
#: The Bridge's tamper cards: each puts the Core in safe mode (see the module docstring).
TAMPER_CARDS = ("bridge_damaged", "ledger_damaged", "audit_damaged")
#: Zone 3 cards another card already says: Caretaker raises the safe-mode card itself, and a change to
#: the Core's own Python (HookGuard) calls safe mode, whose card says it.
SAID_ELSEWHERE = ("safe_mode", "core_hook_changed")


def _say(line: str) -> None:
    """The terminal that runs ``puffpai serve`` (the CLI) shows every card too."""
    try:
        print(line, flush=True)
    except (OSError, ValueError):  # no console (a service): the notice is still there
        pass


def route_card(core: Any, card: dict) -> None:
    """One card to lane L5's notices (the Desktop) and to the terminal."""
    kind = str(card.get("kind") or "")
    title = CARD_TITLES.get(kind, "BuildBot needs you")
    line = str(card.get("line") or "")
    _say(f"{title}: {line}")
    notices = getattr(core, "notices", None)
    if notices is None:
        return
    try:
        notices.post("core", {"title": title, "text": line[:600], "urgency": "high"})
    except Exception as exc:  # noqa: BLE001 - the card is still on its list
        logger.warning("card not posted as a notice: %s", type(exc).__name__)


def route_zone3_card(core: Any, card: dict) -> None:
    kind = str(card.get("kind") or "")
    if kind in SAID_ELSEWHERE:
        return
    route_card(core, card)
    if kind in TAMPER_CARDS:
        core.caretaker.safe_mode(str(card.get("line") or kind))


# -- safe mode: what entering it does ---------------------------------------------------------------
def safe_steps(core: Any, app: Any) -> list:
    """Caretaker's ``safe_steps``: close the Bridge, lock the vault, pause Toolsmith. Each says what it did.
    The steps are Caretaker's shared ``safe_mode_steps`` (the one fallback in Toolsmith's ports runs the same)."""
    from .caretaker.caretaker import safe_mode_steps
    ct = core.caretaker
    return safe_mode_steps(zone3=lambda: getattr(core, "zone3", None), state=core.state, bus=core.bus,
                           toolsmith=lambda: app.extensions.get("puffpai_toolsmith"),
                           reason=lambda: " ".join(ct.safe_reasons))


#: Opening the Bridge in safe mode (orchestrator decision, I2b): a floor-level action.
SAFE_OPEN_LINE = ("BuildBot is in safe mode: {why} Opening the Bridge now needs your PIN. "
                  "Safe mode itself lasts until you restart BuildBot.")


def bridge_guard(core: Any, app: Any):
    """The Bridge's ``open_guard(pin) -> None | (status, line, reasons)`` (lane L4's Bridge calls it first).

    Not in safe mode: None (opening is the owner's everyday choice). In safe mode: the PIN (D29, the one
    PIN check, ``app.extensions["puffpai.pin_check"]``) or a refusal that says the safe-mode reason first.
    A guard that can't tell, or no PIN check, is a refusal (fail closed)."""
    def guard(pin: Any) -> tuple[int, str, list[str]] | None:
        try:
            reasons = list(core.caretaker.safe_reasons)
        except Exception:  # noqa: BLE001 - can't tell: treat it as safe mode
            reasons = ["BuildBot could not tell whether it is in safe mode."]
        if not reasons:
            return None
        why = " ".join(r if r.endswith(".") else r + "." for r in reasons)
        line = SAFE_OPEN_LINE.format(why=why)
        if not isinstance(pin, str) or not pin:
            return 403, line, reasons
        check = app.extensions.get("puffpai.pin_check")
        if check is None:
            return 503, line + " The PIN check is not here, so the Bridge stays closed.", reasons
        try:
            refused = check(pin)
        except Exception:  # noqa: BLE001 - a crashing check is a no
            refused = (403, "The PIN check failed.")
        if refused:
            return int(refused[0]), f"{refused[1]} {line}", reasons
        return None
    return guard


# -- a core tool's own question (read_app on a stopped app) ----------------------------------------
START_WHAT = "Start {app} so I can read its page. It runs on this computer, bound to 127.0.0.1."


#: A Core tool in chat that changes the bot itself (D137: add_tool_server, remove_tool_server) asks with its own card.
CORE_CHANGE = "core_change"
CHANGE_EXPIRED = "This Yes card got no answer in time, so nothing was changed."


def _core_change_card(question: dict) -> tuple[dict, str]:
    tool = str(question.get("tool") or "core")
    said = [str(x)[:200] for x in question.get("arguments") or [] if isinstance(x, str)][:6] or ["(no details)"]
    return ({"title": str(question.get("title") or f"May I {tool.replace('_', ' ')}?")[:200],
             "what": str(question.get("what") or "One change to your bot, from chat, this time only.")[:300],
             "package": "core", "package_name": "BuildBot", "tool": tool, "arguments": said,
             "why": str(question.get("why") or "")[:300]}, f"core.{tool}")


COMMAND_EXPIRED = "The Yes card for that command got no answer in time, so it did not run."
STOP_EXPIRED = "The stop card got no answer in time, so nothing was stopped."
OPEN_EXPIRED = "The Yes card to open that file got no answer in time, so it was not opened."


#: One plain line on a Yes card a program key's turn raises (D147), by the label she gave the key.
ASKED_BY_KEY = "A program asked for this, using your key \"{label}\". It did not come from your own chat."


def _said_by(card: dict, label: Any) -> dict:
    """*card* with the line that says which key asked for it, part of what her Yes covers. No label: *card* as it is."""
    if not label:
        return card
    from .zone2.commands import visible
    return {**card, "what": f"{card.get('what') or ''} {ASKED_BY_KEY.format(label=visible(str(label)))}".strip()}


def _raise_or_join(store: Any, target: str, card: dict, join: Any) -> tuple[str, dict]:
    """A new card, or (D216, *join* ``(waiting, lock, key)``) the card still waiting for the same thing, so a second ask
    while one waits does not stack a second card. Joined: the stored card, the one she reads and answers."""
    if join is None:
        return store.request({"kind": "tool_call", "target": target}, card, False), card
    waiting, lock, key = join
    with lock:
        for k in [k for k, c in waiting.items() if (store.get(c) or {}).get("status") != "pending"]:
            waiting.pop(k, None)                       # answered or ended: the next ask raises a new card
        cid = waiting.get(key)
        rec = store.get(cid) if cid else None
        if rec is not None and isinstance(rec.get("card"), dict):
            return cid, rec["card"]
        cid = store.request({"kind": "tool_call", "target": target}, card, False)
        waiting[key] = cid
        return cid, card


def _one_card(store: Any, target: str, card: dict, expired: str, wait_s: float, notify: Any = None,
              join: Any = None, unraised: Any = None, later: Any = None, turn_s: float | None = None) -> Any:
    """One ``tool_call`` Yes card, and her answer (the turn waits). True only for a Yes on exactly this card.
    *unraised*: what to answer when no card could be raised (D216's stop says so apart from "no answer").
    D250, *later*: the turn waits only *turn_s*; a card still up then stays up for its life, ``tools.LATER`` is answered,
    and *later* gets her answer when it comes."""
    from .consent import card_sha
    try:
        cid, card = _raise_or_join(store, target, card, join)
    except Exception as exc:  # noqa: BLE001 - no card, no Yes
        logger.warning("core tool card not raised: %s", type(exc).__name__)
        return unraised
    if callable(notify):
        try:
            notify({"consent_id": cid, "card": card, "card_sha": card_sha(card), "floor": False})
        except Exception:  # noqa: BLE001 - the card is in the store; Your turn shows it from there
            pass
    first = turn_s if callable(later) and turn_s is not None and turn_s < wait_s else wait_s
    rec = store.wait(cid, timeout_s=first)
    if first < wait_s and rec is not None and rec.get("status") == "pending":
        from .zone2.tools import LATER

        def rest() -> None:
            later(_card_answer(store, cid, card, expired, store.wait(cid, timeout_s=wait_s - first)))
        threading.Thread(target=rest, name="chat-card-later", daemon=True).start()
        return LATER
    return _card_answer(store, cid, card, expired, rec)


def _card_answer(store: Any, cid: str, card: dict, expired: str, rec: Any) -> Any:
    from .consent import card_sha
    if rec is not None and rec.get("status") == "pending":
        store.expire(cid, expired)
        rec = store.get(cid)
    status = (rec or {}).get("status")
    if status == "granted" and store.granted(cid) is not None and rec.get("card_sha") == card_sha(card):
        return True
    if status == "declined":
        return False
    return None


def core_question(core: Any, *, wait_s: float = CARD_WAIT_S, turn_s: float | None = None):
    """The Brain's ``consent(question) -> True | False | None`` for a core tool's own question: ``read_app``
    starting a stopped app, and ``run_command`` (D138). One ``tool_call`` Yes card for that one start or that one
    command; the turn waits for her answer. None when no card can be raised or it got no answer (the tool says so
    plainly).

    D216, ``stop_build``: ONE card for one build, written by the Core (``building.stop_card``). While it waits, a second
    ask for the same build by the same asker joins it (no stacking); once it is answered or ended, the next ask raises a
    new card (no standing Yes)."""
    stops: dict = {}
    stops_lock = threading.Lock()
    turn = CHAT_TURN_WAIT_S if turn_s is None else turn_s

    def ask(question: dict) -> Any:
        from .zone2 import building
        from .zone2.tools import NO_CARD
        store = getattr(core, "consent", None)
        by = question.get("asked_by")
        if question.get("kind") == building.STOP_KIND:
            card = building.stop_card(question)
            if store is None or card is None:
                return NO_CARD                        # no card at all: said apart from "no answer"
            return _one_card(store, f"concierge.{building.STOP_TOOL}", _said_by(card, by), STOP_EXPIRED, wait_s,
                             question.get("notify"), join=(stops, stops_lock, (card["build"], str(by or ""))),
                             unraised=NO_CARD, later=question.get("later"), turn_s=turn)    # D252: as D250's
        if store is None:
            return None
        if question.get("kind") == "command":
            from .zone2 import commands
            if not str(question.get("command") or "").strip():
                return None
            return _one_card(store, f"concierge.{commands.TOOL}", _said_by(commands.card_for(question), by), COMMAND_EXPIRED,
                             wait_s, question.get("notify"), later=question.get("later"), turn_s=turn)
        if question.get("kind") == "open_program":
            from .zone2 import programs
            return _one_card(store, f"concierge.{programs.OPEN_TOOL}", _said_by(programs.open_card(question), by), OPEN_EXPIRED,
                             wait_s, question.get("notify"), later=question.get("later"), turn_s=turn)
        package = str(question.get("package") or "")
        if question.get("kind") == CORE_CHANGE:
            card, target = _core_change_card(question)
            return _one_card(store, target, _said_by(card, by), CHANGE_EXPIRED, wait_s, later=question.get("later"), turn_s=turn)
        if not package or question.get("kind") != "start":
            return None                               # only these ask here; anything else gets no Yes
        row = core.registry.get(package) or {}
        app = str(row.get("name") or package)
        card = {"title": str(question.get("title") or f"May I start {app}?"),
                "what": START_WHAT.format(app=app), "package": package, "package_name": app,
                "tool": str(question.get("tool") or "read_app"), "arguments": [f"start: {app}"],
                "why": "It is stopped, and reading its page needs it running."}
        return _one_card(store, f"{package}.start", _said_by(card, by),
                         f"The Yes card to start {app} got no answer in time, so it was not started.", wait_s,
                         later=question.get("later"), turn_s=turn)
    return ask


# -- ask_toolsmith from chat (03 Part 5 "Chat") ------------------------------------------------------
_ASKED_FOR = re.compile(r"(?i)^\s*(?:please\s+)?(?:can you\s+)?(?:add|install|get|find|make)\s+(?:me\s+)?"
                        r"(?:an?\s+|the\s+)?(?:(?:app|tool|program)\b)?\s*(?:(?:for|to|that)\b)?\s*")
NO_TOOLSMITH_LINE = "Toolsmith is not part of this Core, so nothing was looked for."
CHAT_SAID_NO = "You said No, so Toolsmith added nothing."
CHAT_EXPIRED = "The plan's Yes card got no answer in time, so Toolsmith added nothing. Ask again when you are ready."
CHAT_NOTHING = "Toolsmith found nothing it can install for that, so there is nothing to say Yes to."
CHAT_BUILDING = ("Toolsmith is building it now: {plan} When it is done, the result is said here in this chat "
                 "and shown as a notice.")
#: D189: her Yes to the plan is in, and its other cards (tries, make, store) still wait for her answer.
CHAT_PARTS = ("Your Yes to the plan is in: {plan} It starts after your answers on its other cards (on Builder). When it "
              "is done, the result is said here in this chat and shown as a notice.")
# D77: a new ask while a build she started in this chat is still open joins that build.
CHAT_ADDED = ("Added to the build that is running: {name} ({now}). Toolsmith finishes it first, then plans what "
              "you added. If that needs anything new, it gets its own Yes card; if the build already covers it, "
              "I say so here.")
CHAT_ADDED_TO_PLAN = "Added to the plan that was waiting for your Yes: {name}. It is one plan now, with its own Yes cards."
CHAT_FIRST = "Started a new build first, as you asked. The other build stays as it is: {name}."
CHAT_REPLACED = "This plan was replaced by a newer one with what you added, so say Yes on that card instead."
CHAT_NEXT = "Next, Toolsmith plans what you added while it ran: {words}"
CHAT_FOLLOW_CARD = "Toolsmith made a plan for what you added. Say Yes or No on its card in Your turn."
#: D250: her plan card is up and the chat turn has ended; her Yes later starts it.
CHAT_CARD_UP = ("Toolsmith's plan is on its Yes card now, waiting for your Yes; after your Yes it starts, and the "
                "result is said here in this chat.")
CHAT_ADDS_KEPT = 5                                 # her added asks kept on one build, at most
_NOW_WORDS = {"planned": "about to start", "waiting_yes": "waiting for your Yes", "building": "building",
              "waiting_you": "waiting for you", "waiting_vault": "waiting for your vault"}
WATCH_EVERY_S = 5.0
WATCH_MAX_S = 6 * 3600.0
#: D238: a chat turn waits on its plan card for the card's own life (30 minutes), and a little more; never hours.
CHAT_PLAN_WAIT_S = CHAT_PLAN_LIFE.total_seconds() + 5


def chat_job(text: str) -> dict:
    """One job from her words in chat: a GitHub address goes first as her pasted project (03 3.2 rule 6)."""
    text = " ".join(str(text or "").split())
    from .zone3.toolsmith.recommend import repo_in
    found = repo_in(text)                          # D231: github.com itself only, read as every route reads it
    if found:
        return {"name": found[0].rsplit("/", 1)[-1][:80], "does": text[:300], "pasted": [found[0]]}
    words = _ASKED_FOR.sub("", text).strip(" .!?") or text
    from .zone3.toolsmith.names import subject_name
    # D85: the name ends where the subject ends ("that", "which", "for", "with"), never mid-phrase; what it
    # does is her words without "add a" (so a fits ask reads "an app for recipe box that ...").
    name = subject_name(words) or "My app"
    return {"name": name[:1].upper() + name[1:], "does": words[:300]}


def builds_now(app: Any):
    """D213: the summary Builder reads (``GET /v1/toolsmith``), for the brain's prompt and the claim guard (D215). Truly
    read only: the build store's files are read and each job's state worked out (``store.job_status``, a pure
    function); nothing is settled or written, unlike ``ToolsmithHost.status``. Toolsmith is never started for it; no
    Toolsmith running here means no build is running either."""
    def read() -> dict:
        host = app.extensions.get("puffpai_toolsmith")
        if host is None:
            return {}
        from .zone3.toolsmith_host import store as build_store
        return {"builds": [{"id": b.get("id"), "goal": b.get("goal"), "goal_by": b.get("goal_by"),
                            "created_at": b.get("created_at"), "started": bool(b.get("yes")),   # D216: the stop card's words
                            "jobs": [{"status": build_store.job_status(b, j)} for j in b.get("jobs") or []
                                     if isinstance(j, dict)]}
                           for b in host.store.all() if isinstance(b, dict)]}
    return read


def stop_build(app: Any):
    """D216: the Brain's ``stop_build(build_id) -> "stopped" | "ended" | "gone" | "no_toolsmith"``, D212's own stop
    (``ToolsmithHost.stop_by_owner``, the Builder button's), called by ``stop_build`` in chat only after her Yes on the
    card that names this build. Only those words cross back: never the host's build view (it holds app and job names).
    Toolsmith is never started for it: none running here means no build is running either."""
    def stop(build_id: str) -> str:
        host = app.extensions.get("puffpai_toolsmith")
        if host is None:
            return "no_toolsmith"
        try:
            got = host.stop_by_owner(str(build_id))
        except KeyError:
            return "gone"
        return "stopped" if isinstance(got, dict) and got.get("stopped") is True else "ended"
    return stop


def chat_connect(app: Any):
    """D226: the Brain's ``connect() -> connect.integrate.Flows`` for ``connect_thing`` in chat: the same flows, Toolsmith
    host and audit log as ``POST /v1/connect``."""
    def connect() -> Any:
        from .api.groups.connect import flows
        return flows(app)
    return connect


#: D216: a stop card left waiting when the Core stopped: nothing waits on it now, so it closes at the next start.
STOP_RESTARTED = "BuildBot restarted before you answered, so nothing was stopped. Ask again in chat if you still want it."


def close_stop_cards_left(core: Any) -> int:
    """D216: every chat stop card still waiting from an earlier run closes (its Yes would stop nothing: the chat turn that
    asked is gone). Found by the card's own target. Returns how many."""
    store = getattr(core, "consent", None)
    if store is None:
        return 0
    from .zone2 import building
    n = 0
    try:
        for rec in store.list(status="pending"):
            if (rec.get("scope") or {}).get("target") == f"concierge.{building.STOP_TOOL}" \
                    and store.expire(rec["consent_id"], STOP_RESTARTED):
                n += 1
    except Exception as exc:  # noqa: BLE001 - such a card ends by itself after its 10 minutes
        logger.info("stop cards left not closed: %s", type(exc).__name__)
    return n


def chat_toolsmith(core: Any, app: Any, *, wait_s: float = CHAT_PLAN_WAIT_S, every_s: float = WATCH_EVERY_S,
                   turn_s: float = CHAT_TURN_WAIT_S):
    """The Brain's ``toolsmith(job, ctx)`` for ``ask_toolsmith``: a one-job plan, its ONE Yes card in chat, the
    build after her Yes, and the result in the same conversation (03 Part 5 "Chat").

    The same host calls as the owner's routes: ``plan`` (``POST /v1/toolsmith/plan``) and ``start`` with the
    plan's consent id (``POST /v1/toolsmith/builds/{id}/start``, which checks her Yes is for exactly this plan).
    The card is the plan's own card in the consent store, so the Desktop shows and answers it as any other; the
    chat turn waits for her answer like a ``tool_call`` card.

    D77: while a build she started in this conversation is still open, a new ask joins it instead of starting a
    second build. Waiting for her Yes: one new plan with its jobs and the new one takes its place (``replace``),
    so there is still one card. Running: her words are kept on the build, and when it ends they are planned
    (with its goal) on a plan of their own, whose Yes card shows only if something new is needed. ``ctx["first"]``
    (the brain's ``first``, only when she says this comes first) starts a new build as before; the other stays."""
    def ask(job_text: str, ctx: dict) -> dict:
        from .api.app import start_toolsmith
        host = start_toolsmith(app)
        if host is None:
            return {"ok": False, "error": NO_TOOLSMITH_LINE}
        ctx = ctx if isinstance(ctx, dict) else {}
        conv = str(ctx.get("conversation") or "main")
        from .zone3.toolsmith.recommend import NOT_HERS_LINE, repo_in
        from .zone3.toolsmith_host import knowledge as knowledge_mod
        # D233 (reading form): only the owner typing in her own chat is "her": the turn came from her paired device (the
        # window, the dashboard, the terminal; ``Brain.turn``'s ``personal``, set from the caller's token, never from
        # anything a caller sends). A program key, an outside AI, the OpenAI-compatible API, a routine or anything
        # unknown is not her: no reading, and no GitHub project is added or looked up.
        hers_turn = ctx.get("her_device") is True and isinstance(ctx.get("her_words"), str)
        her_text = ctx["her_words"] if hers_turn else ""      # in memory only: never kept on a build
        if not hers_turn and repo_in(job_text):
            return {"ok": False, "error": NOT_HERS_LINE}
        # D231: tries frozen, and the ask is a GitHub project she typed herself: added as `puffpai add <git url>` adds it
        mine = getattr(host, "her_repo_in", None)
        try:
            hers = mine(job_text, her_text, by="owner") if callable(mine) and her_text else None
        except Exception as exc:  # noqa: BLE001 - safe mode and friends carry a plain line
            return {"ok": False, "error": str(exc) or "That project was not added."}
        if hers is not None:
            rec = core.consent.get(hers["consent_id"]) if hers.get("consent_id") else None
            if rec and callable(ctx.get("notify")):
                try:
                    from .consent import card_sha
                    ctx["notify"]({"consent_id": hers["consent_id"], "card": rec.get("card"),
                                   "card_sha": rec.get("card_sha") or card_sha(rec.get("card") or {}),
                                   "floor": bool(rec.get("floor"))})
                except Exception:  # noqa: BLE001 - the card is in the store; the Desktop shows it from there
                    pass
            return {"ok": True, "said": hers["line"]} if hers.get("ok") else {"ok": False, "error": hers["line"]}
        try:
            open_b = _chat_open(host, conv)
        except Exception:  # noqa: BLE001 - can't tell: a new build, as before
            logger.exception("open chat builds not read")
            open_b = None
        goal, jobs, replaces, lead = job_text, [chat_job(job_text)], None, ""
        if jobs[0].get("pasted"):
            # D231, D233 (address minors): an address she did not type in this message of hers (only the model wrote
            # it) is never her project, and nothing is planned for it either: no plan could look it up.
            typed = {u.lower() for u in repo_in(her_text)}
            if not all(u.lower() in typed for u in jobs[0]["pasted"]):
                return {"ok": False, "error": NOT_HERS_LINE}
        # D233 (reading form): what this build reads is decided here, once, from her own message: only its subjects are
        # kept. A build with a GitHub project in it reads nothing.
        # D233 (fourth round): screened BEFORE they are stored (a household name never is), by the host's own screen
        mine_subjects = getattr(host, "her_subjects", None)
        subjects, dropped = ([], False) if jobs[0].get("pasted") else (
            mine_subjects(her_text) if callable(mine_subjects) else (knowledge_mod.reading_subjects(her_text), False))
        # D239: her own words name her bot's library as where they go: a reading-only build of its own, which always asks
        # the knowledge sources. Any other words plan exactly as before.
        mine_reading = getattr(host, "her_reading", None)
        # D249: Toolsmith's ask loop decides reading or apps, whether chat's model asked it or the Core handed her ask on
        loop = getattr(host, "agent_fields", None)
        agent = loop(her_text) if callable(loop) and her_text and not jobs[0].get("pasted") else None
        if agent is not None and ctx.get("reading_in_code"):
            # the Core's own hand-off: the job text is her message, so the goal is her kept subjects, never it (D233)
            kept = [str(t) for t in agent.get("read_fallback") or [] if t]
            goal = ", ".join(kept) if kept else "Reading for your library"
            jobs = [chat_job(goal)]
        reading = mine_reading(her_text) if callable(mine_reading) and her_text and not jobs[0].get("pasted") \
            and agent is None else None
        if reading:
            # D248: a reading build's goal is made of the topics her_reading kept (screened): never her message (D233), and
            # never the model's job text, which can be a filler word ("Materials")
            kept = [str(t) for t in (reading.get("read_subjects") or reading.get("read_fallback") or []) if t]
            goal = f"Reading about {', '.join(kept)}" if kept else "Reading for your library"
            jobs = [chat_job(goal)]
        if reading:
            return go(host, goal, jobs, ctx, conv, subjects=reading.get("read_subjects"), reading=reading)
        # D242: her own message asks for several things ("a weather app and a calendar app, plus agents ..."): one job each,
        # from her words, screened before they are kept; one thing (or not her turn): the model's one job, as before
        mine_jobs = getattr(host, "her_jobs", None)
        split, left = mine_jobs(her_text) if callable(mine_jobs) and her_text and not jobs[0].get("pasted") else ([], [])
        if split:
            jobs = split
        if open_b is not None:
            name = _build_name(open_b)
            if ctx.get("first") is True:
                lead = CHAT_FIRST.format(name=name)
            elif open_b.get("yes") or open_b.get("store_adds"):
                if _add_to_running(host, open_b["id"], job_text, subjects):
                    return {"ok": True, "build": open_b["id"], "joined": True,
                            "said": CHAT_ADDED.format(name=name, now=_now_of(open_b))}
            else:
                replaces, lead = open_b, CHAT_ADDED_TO_PLAN.format(name=name)
                goal = f"{str(open_b.get('goal') or '').rstrip(' .')}. {job_text}"
                kept = [dict(j) for j in open_b.get("jobs_in") or [] if isinstance(j, dict)]
                had = {str(j.get("name") or "").strip().lower() for j in kept}
                # a job already on the waiting plan is not added twice (D242: one message can name it again)
                jobs = kept + [j for j in jobs if str(j.get("name") or "").strip().lower() not in had]
                # the waiting plan's subjects (from her earlier message) and this message's, at most three
                subjects = knowledge_mod.merged_subjects(open_b.get("read_subjects"), subjects)
        return go(host, goal, jobs, ctx, conv, replaces, lead, subjects, dropped=dropped and not subjects, left=left,
                  reading=agent)

    def follow(host: Any, done: dict, adds: list[str], ctx: dict, conv: str, reads: Any = None) -> None:
        """D77: what she added while a chat build ran, planned once it ended (her Yes only if something new)."""
        words = " ".join(" ".join(str(a).split()) for a in adds)[:300]
        goal = f"{str(done.get('goal') or '').rstrip(' .')}. {words}"
        job = chat_job(words)
        job["does"] = goal[:300]
        say = ctx.get("say_later")

        def tell(text: str) -> None:
            _tell_owner(core, say, text)

        tell(CHAT_NEXT.format(words=words))
        # D233 (reading form): the subjects kept when each added message of hers was first read; nothing recomputed
        got = go(host, goal, [job], {"conversation": conv, "say_later": say,
                                     "notify": lambda _card: tell(CHAT_FOLLOW_CARD)}, conv, subjects=reads)
        tell(got.get("said") if got.get("ok") else str(got.get("error") or ""))

    def go(host: Any, goal: str, jobs: list[dict], ctx: dict, conv: str, replaces: dict | None = None,
           lead: str = "", subjects: Any = None, dropped: bool = False, reading: dict | None = None,
           left: Any = None) -> dict:
        from .consent import card_sha
        from .zone3.toolsmith_host import knowledge as knowledge_mod
        # D233 (reading form): only the subjects of her words are kept (never her message); a GitHub project: none
        reads = [] if any(isinstance(j, dict) and j.get("pasted") for j in jobs) else knowledge_mod.merged_subjects(subjects)
        # D241 (X31): only a turn from her own paired device is hers, so only its plan may ask her company model; a plan
        # that takes in a waiting one (D77) is hers only when that one was too
        from .zone3.toolsmith_host.cloud_words import hers as typed_by_her
        hers = isinstance(ctx, dict) and ctx.get("her_device") is True and isinstance(ctx.get("her_words"), str) \
            and (replaces is None or typed_by_her(replaces))
        try:
            b = host.draft(goal, jobs)
            if (reading or {}).get("agent_ask") and callable(getattr(host, "hold_ask", None)):
                host.hold_ask(b["id"], ctx.get("her_words"))   # D249: her message, for the ask loop, in memory only
            host.store.change(b["id"], lambda x: x.update({"chat": {"conversation": conv, "adds": [], "closed": False,
                                                                    "hers": hers},
                                                           "read_subjects": reads,
                                                           **({"read_dropped": True} if dropped and not reads else {}),
                                                           **({"asks_left": list(left)} if left else {}),   # D242
                                                           **(reading or {})}))    # D239: reading only
            b = host.plan_build(b["id"])
        except Exception as exc:  # noqa: BLE001 - safe mode and friends carry a plain line
            return {"ok": False, "error": str(exc) or "Toolsmith could not make a plan this time."}
        if replaces is not None and b.get("plan_sha"):
            host.replace(replaces["id"], b["id"])         # one plan, one card: the waiting one closes (D77)
        jobs = b.get("jobs") or []
        # Knowledge topics (lane I11) and a PuffPAI store app (lane I10c) are covered by the plan's Yes too, so
        # their card stays open, as on the wizard's path (lane I14). Only an installed app's offer is closed:
        # chat has no tick for it, so the line says how to use it instead.
        topics = ((b.get("knowledge_plan") or {}).get("topics") or [])
        # D121, D143, D154: a job with no app on its plan still looks further after her Yes, so its card stays open.
        looks = ((b.get("model") or {}).get("where") == "cloud" or b.get("looks_after_yes")) and any(not j["plan"].get("reuse") and not j.get("pasted") for j in jobs)
        if jobs and not topics and not looks and not any(j["plan"].get("reuse") or j["plan"].get("candidates")
                                                         or j["plan"].get("store") for j in jobs):
            from .zone3.toolsmith.find import nothing_line, pasted_any
            left = str((b.get("consent") or {}).get("id") or "")
            if left:                                   # only an offer: chat has no tick, so no card is left open
                core.consent.expire(left, "Toolsmith found nothing to install, so this card is closed.")
            offers = [o for o in (b.get("card") or {}).get("offers") or [] if isinstance(o, dict)]
            hint = " ".join(f"{o.get('name')} may already do this: ask me to use it, for example "
                            f"\"{(j['plan'].get('offer') or {}).get('ask') or ''}\"."
                            for o in offers for j in jobs if j.get("n") == o.get("job"))
            words = b.get("words_by") if isinstance(b.get("words_by"), dict) else {}
            # D241: who chose the words, said either way (D245: her company's turn was never said here, so a plan
            # her company helped looked like this computer's alone)
            why = str(words.get("line") or "")
            from .zone3.toolsmith_host.store import STORE_UNREAD_LINE
            unread = STORE_UNREAD_LINE if b.get("store_read") is False and not b.get("read_ask") else ""   # D242
            from .zone3.toolsmith_host.store import asks_left_line
            unread = " ".join(x for x in (unread, asks_left_line(b.get("asks_left"))) if x)    # D242, D84
            from .zone3.toolsmith import recommend as _rec
            nxt = _rec.CONNECT_NEXT if _rec.any_items(jobs) else ""     # D243: her next step, once per reply
            # D248: finds worth a look but nothing to say Yes to is said as such, never as "found nothing"
            lead_line = _rec.LOOKS_ONLY_LINE if _rec.any_items(jobs) else CHAT_NOTHING
            return {"ok": False, "error": " ".join(x for x in (lead_line, " ".join(nothing_line(j, pasted_any(jobs)) for j in jobs),
                                                               nxt, unread, hint, why,
                                                               str(b.get("places_down") or "")) if x)}
        cid = str((b.get("consent") or {}).get("id") or "")
        if not cid:
            return {"ok": False, "error": b.get("said") or (b.get("consent") or {}).get("said")
                    or "Toolsmith could not make a plan this time."}
        store = core.consent
        rec = store.get(cid) or {}
        notify = ctx.get("notify") if isinstance(ctx, dict) else None
        if callable(notify):
            try:
                notify({"consent_id": cid, "card": rec.get("card"), "card_sha": rec.get("card_sha") or
                        card_sha(rec.get("card") or {}), "floor": bool(rec.get("floor"))})
            except Exception:  # noqa: BLE001 - the card is in the store; the Desktop shows it from there
                pass

        def answered(rec: Any) -> dict:
            if rec is not None and rec.get("status") == "pending":
                store.expire(cid, CHAT_EXPIRED)
                rec = store.get(cid)
            status = (rec or {}).get("status")
            if (host.store.read(b["id"]) or {}).get("replaced_by"):
                return {"ok": False, "error": CHAT_REPLACED}   # she added to it meanwhile (D77)
            if status == "declined":
                return {"ok": False, "error": CHAT_SAID_NO}
            if status != "granted":
                return {"ok": False, "error": CHAT_EXPIRED}
            try:
                started = host.start(b["id"], cid)
            except Exception as exc:  # noqa: BLE001 - a Yes for another plan, safe mode: the plain line
                return {"ok": False, "error": str(exc) or "The build did not start."}
            _watch_build(core, host, b["id"], ctx.get("say_later"), every_s,
                         then=lambda done, adds, reads: follow(host, done, adds, ctx, conv, reads))
            plan = f"{_build_name(b).rstrip('.')}."      # D249: her card said the rest; one short line after her Yes
            waits = isinstance(started, dict) and not started.get("yes") and bool(started.get("parts_waiting"))
            said = (CHAT_PARTS if waits else CHAT_BUILDING).format(plan=plan)
            return {"ok": True, "build": b["id"], "said": f"{lead} {said}" if lead else said}

        first = min(wait_s, turn_s)
        rec = store.wait(cid, timeout_s=first)
        if first < wait_s and rec is not None and rec.get("status") == "pending":
            # D250: the card stays up for its own life; this turn ends now, and her answer carries the work on
            def rest() -> None:
                got = answered(store.wait(cid, timeout_s=wait_s - first))
                _tell_owner(core, ctx.get("say_later"), str((got.get("said") if got.get("ok") else got.get("error")) or ""))
            threading.Thread(target=rest, name=f"chat-plan-{b['id']}", daemon=True).start()
            return {"ok": True, "build": b["id"], "card_up": True, "end_turn": True,
                    "said": f"{lead} {CHAT_CARD_UP}" if lead else CHAT_CARD_UP}
        return answered(rec)

    def told(job_text: str, ctx: dict) -> dict:
        """D248: an ask that ends with no card for her (nothing to say Yes to, a locked vault, no plan, her words joined
        to a running build) also says the Core's own sentence word for word, in her chat and as a Toolsmith notice, so the
        model is never its only carrier."""
        got = ask(job_text, ctx)
        if isinstance(got, dict):
            line = got.get("error") if got.get("ok") is False else got.get("said") if got.get("joined") else ""
            if isinstance(line, str) and line.strip():
                # in this turn's reply, after the model's words (``Brain.turn``'s ``core_lines``); else said later
                lines = ctx.get("core_lines") if isinstance(ctx, dict) else None
                say = lines.append if isinstance(lines, list) else None if not isinstance(ctx, dict) \
                    or ctx.get("reading_in_code") is True else ctx.get("say_later")   # in code: the reply is the line
                _tell_owner(core, say, line)
        return got
    return told


#: A notice's text limit (``notices.Notices.post``).
NOTICE_MAX = 600


def notice_text(text: str) -> str:
    """D248: the Core's sentence for a notice: whole when it fits; else whole sentences from the start, cut at a sentence
    end, with the locked-vault line (D241) always kept, then "More in chat." Never cut inside a sentence."""
    text = " ".join(str(text or "").split())
    if len(text) <= NOTICE_MAX:
        return text
    import re as _re
    parts = [s for s in _re.split(r"(?<=[.!?])\s+", text) if s]
    lock = [s for s in parts if s.startswith("Your vault is locked") or s.startswith("Unlock your vault")
            or s.startswith("The model on this computer chose")] if "Your vault is locked" in text else []
    more = "More in chat."
    room = NOTICE_MAX - len(more) - sum(len(s) + 1 for s in lock) - 1
    out: list[str] = []
    for s in parts:
        if s in lock:
            continue
        if len(" ".join(out + [s])) > room:
            break
        out.append(s)
    return " ".join(out + lock + [more])[:NOTICE_MAX]


def _tell_owner(core: Any, say: Any, text: str) -> None:
    """D248 (D77's own way of telling her later): *text* said in her chat (*say*, the turn's ``say_later``) and posted as
    a Toolsmith notice, word for word."""
    if callable(say):
        try:
            say(text)
        except Exception:  # noqa: BLE001 - the notice still says it
            pass
    notices = getattr(core, "notices", None)
    if notices is not None:
        try:
            notices.post("toolsmith", {"title": "Toolsmith", "text": notice_text(text)})
        except Exception:  # noqa: BLE001
            pass


def _chat_open(host: Any, conversation: str) -> dict | None:
    """D77: the newest build she started in this chat conversation that is still open (planning, waiting for
    her Yes, its store apps being added, or building), else None. A build from the wizard or Apps > Add has no
    ``chat`` mark, so it is never joined; a build whose chat watch ended (``closed``) is never joined either."""
    from .zone3.toolsmith_host.store import ACTIVE
    for raw in reversed(host.store.all()):
        chat = raw.get("chat") if isinstance(raw.get("chat"), dict) else None
        if chat is None or chat.get("conversation") != conversation or chat.get("closed") or raw.get("replaced_by"):
            continue
        try:
            b = host.view(raw["id"])
        except KeyError:
            continue
        adding = (b.get("store_adds") or {}).get("state") in ("adding", "starting")
        if b.get("planning") or adding or host.running(b["id"]) or any(
                str(j.get("status") or "").split(":")[0] in ACTIVE + ("waiting_yes",) for j in b.get("jobs") or []):
            return b
    return None


def _add_to_running(host: Any, build_id: str, words: str, subjects: Any = None) -> bool:
    """Keep her added words on a running chat build (D77), unless its chat watch ended meanwhile. *subjects*: what her
    message asked to read (D233, reading form), kept as ``adds_read`` (at most three) for the plan made when it ends."""
    from .zone3.toolsmith_host import knowledge as knowledge_mod
    kept: dict = {}

    def fn(x: dict) -> None:
        chat = x.get("chat") if isinstance(x.get("chat"), dict) else None
        if chat is None or chat.get("closed"):
            return
        chat["adds"] = (list(chat.get("adds") or []) + [" ".join(str(words).split())[:300]])[-CHAT_ADDS_KEPT:]
        chat["adds_read"] = knowledge_mod.merged_subjects(chat.get("adds_read"), subjects)
        kept["ok"] = True
    host.store.change(build_id, fn)
    return bool(kept)


def _build_name(b: dict) -> str:
    names = [str(j.get("name") or "") for j in b.get("jobs") or b.get("jobs_in") or [] if isinstance(j, dict)]
    return ", ".join(n for n in names if n) or str(b.get("goal") or "")[:80]


def _now_of(b: dict) -> str:
    """What an open build does right now, in a few plain words."""
    if (b.get("store_adds") or {}).get("state") in ("adding", "starting"):
        return "adding store apps first"
    if b.get("planning"):
        return "planning"
    states = [str(j.get("status") or "") for j in b.get("jobs") or []]
    for s in states:
        if s.startswith("building: "):
            return "trying " + s.split(": ", 1)[1]
    for word in ("building", "waiting_you", "waiting_vault", "waiting_yes", "planned"):
        if word in states:
            return _NOW_WORDS[word]
    return "building"


def chat_result_lines(jobs: list[dict]) -> list[str]:
    """What a chat build did, job by job. A job that did not work gets one plain line per candidate tried,
    each with its reason, in the order tried (her pasted project first), never a name said twice."""
    from .wizard.lines import prove_lines
    from .zone3.toolsmith.agent import why_of
    out: list[str] = []
    for j in jobs:
        tried = [t for t in (j.get("run") or {}).get("tried") or [] if isinstance(t, dict) and t.get("name")]
        state = str(j.get("status") or "")
        if state.split(":")[0] in ("working", "free_site") or not tried:
            # The whole reason, in the Prove step's words (one chat message): never a raw state word.
            out += prove_lines([{"name": j["name"], "state": state, "reason": (j.get("run") or {}).get("line") or "",
                                  "library": j.get("library")}])
            continue
        out.append(f"{j['name']}: not working yet. Toolsmith tried {len(tried)} app{'s' if len(tried) != 1 else ''}:")
        out += [f"{t['name']}: {why_of(t['name'], t.get('why') or '').rstrip('.')}." for t in tried]
    return out


def _watch_build(core: Any, host: Any, build_id: str, say: Any, every_s: float, then: Any = None) -> None:
    """When the chat's build ends, its result goes into the same conversation and to the Desktop's notices.
    D77: then its chat watch closes (no new ask joins it any more), and *then(build, adds, reads)* plans what she
    added while it ran (*reads*: the subjects her added messages asked to read, D233 reading form)."""
    reads: list[str] = []

    def close() -> list[str]:
        taken: list[str] = []

        def fn(x: dict) -> None:
            chat = x.get("chat") if isinstance(x.get("chat"), dict) else None
            if chat is not None and not chat.get("closed"):
                chat["closed"] = True
                taken.extend(str(a) for a in chat.get("adds") or [])
                reads.extend(str(r) for r in chat.get("adds_read") or [] if isinstance(r, str))
        try:
            host.store.change(build_id, fn)
        except Exception as exc:  # noqa: BLE001 - nothing more joins it either way
            logger.warning("chat build not closed: %s", type(exc).__name__)
        return taken

    def run() -> None:
        import time
        from .zone3.toolsmith_host.store import ACTIVE
        end = time.monotonic() + WATCH_MAX_S
        b = None
        while time.monotonic() < end:
            time.sleep(every_s)
            try:
                b = host.view(build_id)
            except KeyError:
                return
            adding = (b.get("store_adds") or {}).get("state") in ("adding", "starting")   # store apps first (I16)
            adding = adding or bool(b.get("parts_waiting"))     # D189: its other cards still wait for her answer
            if not adding and not host.running(build_id) and not any(j["status"].split(":")[0] in ACTIVE for j in b["jobs"]):
                break
        else:
            close()
            return
        adds = close()
        lines = chat_result_lines((b or {}).get("jobs") or [])
        known = knowledge_view(b or {}, False)
        if known is not None and known.get("line"):
            lines.append(known["line"])                # what it read into her bot's knowledge (lane I11)
        text = "Toolsmith finished. " + "\n".join(lines)
        if callable(say):
            try:
                say(text)
            except Exception as exc:  # noqa: BLE001 - the notice still says it
                logger.warning("chat result not kept: %s", type(exc).__name__)
        notices = getattr(core, "notices", None)
        if notices is not None:
            try:
                notices.post("toolsmith", {"title": "Toolsmith finished", "text": text[:600]})
            except Exception as exc:  # noqa: BLE001
                logger.warning("chat result not posted: %s", type(exc).__name__)
        if adds and callable(then):
            try:
                then(b or {}, adds, list(reads))
            except Exception:  # noqa: BLE001 - her words stay on the build file
                logger.exception("what she added to build %s was not planned", build_id)
        try:
            _say_ready(core, host, b or {}, say, every_s, end)
        except Exception:  # noqa: BLE001 - the Knowledge page still says it
            logger.exception("ready libraries of build %s not said", build_id)
    threading.Thread(target=run, name=f"chat-build-{build_id}", daemon=True).start()


#: D252: a library she said Yes to in chat, said in that chat (and as a notice) once its indexing ends.
CHAT_READY = "{title} is ready: ask me about it."


def _say_ready(core: Any, host: Any, b: dict, say: Any, every_s: float, end: float) -> None:
    """D252: the libraries this build downloaded that are still being indexed (``zone1.books``, D250's tracker) are
    watched on the build's own watch thread; each one that becomes ready is said once with :func:`_tell_owner`. One that
    fails, waits or is removed is said by the Knowledge page, as before."""
    from .zone1 import books
    from .zone3.toolsmith_host.knowledge_downloads import package_id
    offers = (b.get("knowledge_plan") or {}).get("offers") or []
    mine = {package_id(str(o["source"]), str(o["id"])) for o in offers if isinstance(o, dict) and o.get("source") and o.get("id")}
    state = getattr(host, "state", None) or core.state
    watch = {r["source"] for r in books.libraries(state) if r["source"] in mine and r["stage"] == "indexing"}
    while watch and time.monotonic() < end:
        time.sleep(every_s)
        rows = {r["source"]: r for r in books.libraries(state)}
        for source in list(watch):
            row = rows.get(source)
            if row is None or row["stage"] != "indexing":
                watch.discard(source)
                if row is not None and row["stage"] == "ready":
                    _tell_owner(core, say, CHAT_READY.format(title=row["title"]))


# -- search_knowledge: lane L3's folders index -------------------------------------------------------
SCAN_EVERY_S = 60.0


def knowledge_search(core: Any):
    """The Brain's ``search(query, limit)``: lane L3's ``zone1.folders.Library`` for this bot folder (the
    data folder and her linked folders). FTS over the index only (and, with search by meaning on, D187, vectors
    made from that same index), which holds the gated text: every held
    value is its handle there, never the value (the loop's gate gives the local brain the real value
    only while the vault is open, D25). Before a search the Library's scan runs (files that did not
    change are skipped), at most once a minute; the Archivist stays the index's one writer."""
    last: dict = {"at": None}

    def search(query: str, limit: int) -> list[dict]:
        import time
        from .zone1.folders import SCAN_LOCK, Library
        a = seams.archivist(core.state, core.bus)
        if a is None:
            raise RuntimeError("the vault is not here, so the index can't be read")
        library = Library(a, core.state)
        now = time.monotonic()
        # A scan running now (a folder she just linked, D126) goes on by itself: search what is read so far.
        if (last["at"] is None or now - last["at"] >= SCAN_EVERY_S) and SCAN_LOCK.acquire(blocking=False):
            try:
                library.scan()
                last["at"] = now
            finally:
                SCAN_LOCK.release()
        from .zone1.fetched import meta_for
        from .zone1.gate import OwnWords
        out = []
        for h in library.search(query, limit):
            snippet = OwnWords(h["snippet"]) if library.is_fiction(h["path"]) else h["snippet"]   # D146
            hit = {"file": Path(h["path"]).name, "path": h["path"], "snippet": snippet}
            if h.get("by"):
                hit["by"] = h["by"]            # D187: found by meaning, not by her words
            credit = meta_for(core.state, h["path"])
            if credit:
                hit["from"] = credit           # fetched knowledge: its source, title, address and license
            out.append(hit)
        tell_knowledge_away(core)
        return out

    def away() -> str:
        from .zone1.fetched import away_line
        return away_line(core.state)
    search.away = away

    def status() -> str:
        """D227: what is indexed now, from the same numbers as the Knowledge page (``GET /v1/knowledge/index``)."""
        from .api.groups.knowledge import index_said, index_status
        return index_said(index_status(core.state, core.bus))
    search.status = status
    return search


class PinnedDocuments:
    """The Brain's ``read_pinned`` (D125): the documents she pinned to this bot, by name, read in parts through
    ``zone1.pinned``. ``names()`` runs every turn and reads one settings file."""

    def __init__(self, core: Any, review: Any = None) -> None:
        self.core = core
        self.review = review

    def names(self) -> list[str]:
        from .zone1 import pinned
        from .zone1.folders import pinned_paths
        return list(pinned.names(pinned_paths(self.core.state)))

    def show(self, name: str, passage: str, suggestion: str, why: str, part: int, real: bool) -> dict:
        """``show_passage`` (D140): reads only."""
        from .zone1 import pinned
        from .zone1.folders import Library
        a = seams.archivist(self.core.state, self.core.bus)
        if a is None:
            return {"ok": False, "error": "The vault is not here, so a document can't be read."}
        return pinned.show(Library(a, self.core.state), name, passage, suggestion, why, part, real=real)

    def apps_take_files(self) -> bool:
        """Is there anything for ``send_document`` to do: a package that takes files (D127)?"""
        from .send_file import sendable
        return bool(sendable(self.core))

    def send(self, name: str, app: str) -> dict:
        """``send_document`` (D127): a file on her list or one she linked, by its name, never a path, to a package by its id."""
        from .send_file import SendRefused, hand, sendable
        from .zone1 import pinned
        from .zone1.folders import Library
        a = seams.archivist(self.core.state, self.core.bus)
        if a is None:
            return {"ok": False, "error": "The vault is not here, so a document can't be read."}
        lib = Library(a, self.core.state)
        known = lib.known_documents()
        path = pinned.named(known, name)
        if path is None or lib.handable(path) is None:
            return {"ok": False, "error": "No one file on her list or in a folder she linked is called that. She adds "
                                          "documents on the Knowledge page, with the Add documents button."}
        want = str(app or "").strip().lower()
        fit = [t for t in sendable(self.core) if want in (t["id"].lower(), t["name"].lower())]
        if not fit:
            return {"ok": False, "error": "No app that takes files is called that. list_installed shows the apps."}
        try:
            return {"ok": True, "said": hand(self.core, self.review, fit[0]["id"], path.name, path.read_bytes())}
        except SendRefused as exc:
            return {"ok": False, "error": str(exc)}
        except OSError:
            return {"ok": False, "error": f"{path.name} can't be read right now."}

    def read(self, name: str, part: int, find: str, real: bool) -> Any:
        from .zone1 import pinned
        from .zone1.folders import Library
        a = seams.archivist(self.core.state, self.core.bus)
        if a is None:
            return {"ok": False, "error": "The vault is not here, so a pinned document can't be read."}
        return pinned.read(Library(a, self.core.state), name, part, find, real=real)


def tell_knowledge_away(core: Any) -> None:
    """The one plain line when the place for her books and downloads is gone or full (D103): a notice, once per
    problem. Everything else keeps working, so it is a line and never a stop."""
    from .zone1.fetched import away_line
    try:
        line = away_line(core.state)
    except Exception:  # noqa: BLE001 - a line that can't be made is no reason to stop anything
        logger.exception("the knowledge place could not be checked")
        return
    if line == getattr(core, "_knowledge_away", ""):
        return
    core._knowledge_away = line
    notices = getattr(core, "notices", None)
    if line and notices is not None:
        notices.post("core", {"title": "Your books and downloads", "text": line[:600], "urgency": "high"})


# -- start_core / stop_core ---------------------------------------------------------------------
def start(core: Any, notices: Any = None) -> None:
    """With the Core: Zone 3's cards routed, the Bridge proxy, the bypass watch, every package's scope."""
    if notices is not None:
        core.notices = notices
    # A slow or gone network drive never holds the start up (D103).
    threading.Thread(target=tell_knowledge_away, args=(core,), name="knowledge-place", daemon=True).start()
    from .routines import scheduler as routine_clock
    routine_clock.start(core)                          # Majordomo's routines (D169): one thread, stopped below
    zone3 = getattr(core, "zone3", None)
    if zone3 is None:
        return
    listeners = getattr(zone3.cards, "listeners", None)
    if isinstance(listeners, list) and getattr(core, "_zone3_listener", None) not in listeners:
        # Once per Core: a stop and a start again in the same process never routes a card twice.
        listen = core._zone3_listener = lambda card: route_zone3_card(core, card)
        listeners.append(listen)
        for card in list(zone3.cards):                # raised while Zone 3 was made (a damaged Bridge at start)
            route_zone3_card(core, card)
    close_stale_grants(zone3, "start")                 # a crash or a hard kill left build or install grants
    want = getattr(core, "proxy_port", 8421)
    try:
        port = zone3.start_proxy(want)
        logger.info("Bridge proxy on 127.0.0.1:%s", port)
    except (OSError, RuntimeError) as exc:
        zone3.proxy = None
        why = getattr(exc, "strerror", None) or str(exc)
        line = (f"The Bridge proxy could not start on port {want} ({why}), so no app can "
                "reach the internet. Stop what uses that port, or start the Core with another --proxy-port.")
        logger.warning(line)
        zone3.cards.append({"kind": "proxy_down", "line": line})   # routed to the notices (above)
    for row in core.registry.list():
        refresh_scope(core, row["id"])
    from . import tool_servers
    for rec in tool_servers.rows(core.state).values():      # the tool servers she added (D137)
        refresh_scope(core, tool_servers.PREFIX + rec["id"])
    zone3.start_watch(core.steward)
    if getattr(core, "safety", None) is not None:
        core.safety.start(core.caretaker)              # D198: the daily known bad check's clock, on Caretaker's tick


def stop(core: Any) -> None:
    from .routines import scheduler as routine_clock
    routine_clock.stop(core)                           # no routine runs after a stop (D169)
    if getattr(core, "safety", None) is not None:
        core.safety.halt()                             # D198: no check starts or sends after a stop
    zone3 = getattr(core, "zone3", None)
    if zone3 is not None:
        close_stale_grants(zone3, "stop")              # no build and no install goes on after a stop
        zone3.stop()


def close_stale_grants(zone3: Any, when: str) -> int:
    """No build and no install runs at Core start or after its stop, so the Bridge's build and install
    grants close (Z3 section 2). Her Yes records stay; the next build opens its grants from them again."""
    bridge = getattr(zone3, "bridge", None)
    fn = getattr(bridge, "close_stale", None)
    if not callable(fn):
        return 0
    try:
        n = int(fn() or 0)
    except Exception:  # noqa: BLE001 - logged; a policy that can't be saved reads closed anyway
        logger.exception("stale Bridge grants not closed at %s", when)
        return 0
    if n:
        logger.info("closed %d build or install grant(s) left on the Bridge at %s", n, when)
    return n


__all__ = ["CARD_TITLES", "NO_PROXY_URL", "SAFE_OPEN_LINE", "TAMPER_CARDS", "bridge_guard", "WizardBridge", "WizardModels",
           "WizardToolsmith", "WizardVault", "chat_job", "chat_result_lines", "chat_toolsmith", "close_stale_grants", "core_question",
           "docker_wall_kw", "knowledge_search", "proxy_env",
           "refresh_scope", "route_card", "route_zone3_card", "safe_steps", "start", "stop", "tool_review", "wire"]
