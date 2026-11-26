"""Zone providers that run (D185): a Zone 1 labels provider and a Zone 3 bridge provider.

Two kinds, each a package of ``kind: provider`` with one program the Core talks to over stdin and stdout
(one JSON object per line, :mod:`.wire`). Both are safe by construction: the Core answers first and
combines, so whatever a provider returns, the result is never below the Core's own (D20).

**Labels** (slot ``zone1.detector``, ``detector.form: process``, ``detector.command``). The Core's floor
classifier runs first (``zone1.classify``). Then each labels provider that is on gets the same text with
every floor span (keys, passwords, ID, card and bank numbers, child names) replaced by ``*`` of the same
length, as ``{"op": "scan", "path", "lang", "text", "labels_wanted"}`` in pieces of :data:`CHUNK`
characters. Its hits are added (union): a hit may only add a label it declared in ``detector.emits``, and
an optional ``tier`` may only raise the label's own tier. Nothing it says removes or lowers a floor hit.
A timeout, crash, junk or oversize answer keeps the floor's result and marks the text "not fully checked
by <id>" (``checked: floor_only``); on the ``outbound`` path that refuses the send (Z1C 3.4: fail closed).
Budget: :data:`LABELS_BUDGET_S` per :data:`CHUNK` characters on chat, package data and outbound;
:data:`FILES_BUDGET_S` per file. After a timeout a provider rests for :data:`REST_S` (marked, not asked).

**Bridge** (slot ``zone3.net-monitor``, ``monitor.command``). ``zone3.policy.decide`` answers first. Only
a send the Core would ALLOW is shown to a bridge provider, as ``{"op": "check", "host", "port", "method",
"from", "phase"}`` (``from``: the package id, or the Core's own subject); never a body, a header or a key.
It answers ``{"answer": "fine"}`` or ``{"answer": "block", "reason": "<short>"}``. It starts read-and-report
(D22): a "block" is counted and shown, on a thread of its own, so the send never waits. Only after the
owner's own Yes to let it block is it asked before the send (:data:`BRIDGE_BUDGET_S`), and then its "block"
refuses it (``blocked_by_provider``, rule ``provider:<id>``). It can never turn a Core no into a yes:
``decide`` takes only the Core's own allow or a deny from it. Failure or timeout: the Core's answer stands.
A provider is never asked about its own connections.

**On and off.** Everything installed starts off. The owner turns one on, and separately lets a bridge
provider block, each with a Yes card (scope ``provider_swap``, so the PIN, D29), only when its floor suite
passed (:mod:`.floor`). The Yes record is checked live at every refresh, so a revoked or edited one is off.
With no provider on, ``classify`` and ``decide`` do one ``is None`` check and nothing else.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from ..zone1 import classify as _classify
from ..zone1 import labels as _labels
from .wire import Wire, WireError

logger = logging.getLogger(__name__)

CHUNK = 8000                   # characters in one scan question (Z1C 3.1)
LABELS_BUDGET_S = 0.150        # per CHUNK characters, on chat, package_data and outbound
FILES_BUDGET_S = 30.0          # per file
BRIDGE_BUDGET_S = 0.100        # per question, only once she let it block
HELLO_S = 10.0                 # its first answer, after it starts
REST_S = 30.0                  # not asked again for this long after a timeout
MAX_HITS = 1000                # hits in one answer; more is junk
WATCH_QUEUE = 256              # read-and-report questions waiting; more are counted as not checked
TIERS = _labels.TIERS
NOT_FULLY = "not fully checked by"
_REASON = re.compile(r"[^ -~]")


def kind_of(manifest: Any) -> str | None:
    """``labels``, ``bridge`` or None (a provider of any other slot or form: nothing here runs it)."""
    if not isinstance(manifest, dict) or manifest.get("kind") != "provider":
        return None
    slots = {p.get("slot") for p in manifest.get("provides") or [] if isinstance(p, dict)}
    det = manifest.get("detector") if isinstance(manifest.get("detector"), dict) else {}
    mon = manifest.get("monitor") if isinstance(manifest.get("monitor"), dict) else {}
    labels = "zone1.detector" in slots and det.get("form") == "process" and bool(det.get("command"))
    bridge = "zone3.net-monitor" in slots and bool(mon.get("command"))
    if labels == bridge:
        return None
    return "labels" if labels else "bridge"


def command(manifest: dict) -> list[str]:
    block = manifest.get("detector") if kind_of(manifest) == "labels" else manifest.get("monitor")
    return [str(x) for x in (block or {}).get("command") or []]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# -- labels ---------------------------------------------------------------------
def masked(text: str, hits: list) -> str:
    """*text* with every floor span (and every secret) as ``*`` of the same length: offsets stay true."""
    spans = sorted((h.start, h.end) for h in hits if _labels.is_floor(h.label) or _labels.is_secret(h.label))
    if not spans:
        return text
    parts, at = [], 0
    for s, e in spans:
        if e <= at:
            continue
        s = max(s, at)
        parts += [text[at:s], "*" * (e - s)]
        at = e
    parts.append(text[at:])
    return "".join(parts)


class LabelsProvider:
    kind = "labels"

    def __init__(self, id: str, wire: Wire, emits: list[str], paths: list[str] | None = None) -> None:
        self.id, self.wire = id, wire
        self.emits = frozenset(str(x) for x in emits)
        self.paths = frozenset(paths or _classify.PATHS)
        self.resting_until = 0.0
        self.not_checked = 0
        self.dropped = 0

    def scan(self, text: str, path: str) -> list | None:
        """Its extra hits for *text* (already masked), or None: not checked (then the floor's result stands)."""
        if not text:
            return []
        if time.monotonic() < self.resting_until:
            return None
        n = -(-len(text) // CHUNK)
        end = time.monotonic() + (FILES_BUDGET_S if path == "files" else LABELS_BUDGET_S * n)
        out = []
        for at in range(0, len(text), CHUNK):
            piece = text[at:at + CHUNK]
            got, why = self.wire.ask({"op": "scan", "path": path, "lang": "en", "text": piece,
                                      "labels_wanted": sorted(self.emits)}, end - time.monotonic())
            if why == "timeout":
                self.resting_until = time.monotonic() + REST_S
            hits = self._hits(got, len(piece)) if why == "ok" else None
            if hits is None:
                return None
            out += [_classify.Hit(s + at, e + at, lab, tier, conf, conf < _classify.ACT_AT, "provider:" + self.id)
                    for s, e, lab, tier, conf in hits]
        return out

    def _hits(self, got: Any, size: int) -> list[tuple] | None:
        hits = got.get("hits") if isinstance(got, dict) and "error" not in got else None
        if not isinstance(hits, list) or len(hits) > MAX_HITS:
            return None
        out = []
        for h in hits:
            s, e = (h.get("start"), h.get("end")) if isinstance(h, dict) else (None, None)
            lab, conf = (h.get("label"), h.get("confidence", 1.0)) if isinstance(h, dict) else (None, None)
            ok = (type(s) is int and type(e) is int and 0 <= s < e <= size and lab in self.emits
                  and isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1)
            if not ok:
                self.dropped += 1                  # a span outside the text, a label it did not declare: dropped
                continue
            if conf < _classify.REVIEW_AT:
                continue
            tier = _labels.tier_of(lab)
            asked = h.get("tier")
            if asked in TIERS and TIERS.index(asked) > TIERS.index(tier):
                tier = asked                       # a provider may raise a tier, never lower one
            out.append((s, e, lab, tier, float(conf)))
        return out


class LabelsLook:
    """What ``zone1.classify`` calls when a labels provider is on: ``scan(text, path, floor_hits)``."""

    def __init__(self, providers: list[LabelsProvider]) -> None:
        self.providers = list(providers)

    def scan(self, text: str, path: str, hits: list) -> tuple[list, list[str]]:
        extra: list = []
        missed: list[str] = []
        try:
            shown = masked(text, hits)
        except Exception:  # noqa: BLE001 - no masked text, nothing sent: every provider counts as not checked
            return [], [p.id for p in self.providers]
        for p in self.providers:
            if path not in p.paths:
                continue
            try:
                got = p.scan(shown, path)
            except Exception:  # noqa: BLE001 - a Core bug here is never a pass and never stops the floor
                logger.exception("labels provider %s", p.id)
                got = None
            if got is None:
                p.not_checked += 1
                missed.append(p.id)
            else:
                extra += got
        return extra, missed


# -- bridge ---------------------------------------------------------------------
def _ask_of(req: dict) -> dict:
    dest = req.get("dest") if isinstance(req.get("dest"), dict) else {}
    scheme = "http" if dest.get("scheme") == "http" else "https"
    subject = str(req.get("subject") or "")
    method = req.get("method") if isinstance(req.get("method"), str) else ("CONNECT" if scheme == "https" else "GET")
    return {"op": "check", "host": str(dest.get("host") or ""), "port": dest.get("port") if isinstance(
            dest.get("port"), int) else (80 if scheme == "http" else 443), "method": method[:10],
            "from": subject[4:] if subject.startswith("pkg:") else subject, "phase": str(req.get("phase") or "run")}


def reason_of(got: dict) -> str:
    text = _REASON.sub("", str(got.get("reason") or "")).strip()[:80]
    return text or "no reason given"


class BridgeProvider:
    kind = "bridge"

    def __init__(self, id: str, wire: Wire, may_block: bool = False) -> None:
        self.id, self.wire, self.may_block = id, wire, may_block
        self.would_block = 0
        self.blocked = 0
        self.not_checked = 0
        self.recent: deque = deque(maxlen=10)
        self._q: queue.Queue = queue.Queue(WATCH_QUEUE)
        self._worker: threading.Thread | None = None
        self.resting_until = 0.0

    def check(self, ask: dict, budget_s: float = BRIDGE_BUDGET_S) -> tuple[str, str]:
        """``("fine" | "block" | "failed", reason)``."""
        if time.monotonic() < self.resting_until:
            return "failed", ""
        got, why = self.wire.ask(ask, budget_s)
        if why == "timeout":
            self.resting_until = time.monotonic() + REST_S
        if why == "ok" and got.get("answer") == "fine":
            return "fine", ""
        if why == "ok" and got.get("answer") == "block":
            return "block", reason_of(got)
        self.not_checked += 1
        return "failed", ""

    def note(self, ask: dict, reason: str, blocked: bool) -> None:
        if blocked:
            self.blocked += 1
        else:
            self.would_block += 1
        self.recent.appendleft({"at": _now(), "host": ask["host"], "port": ask["port"], "from": ask["from"],
                                "reason": reason, "blocked": blocked})

    def watch(self, ask: dict) -> None:
        """Read and report: asked on its own thread; the send never waits."""
        if not self.wire.alive():
            self.not_checked += 1
            return
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._watching, name=f"provider-watch-{self.id}", daemon=True)
            self._worker.start()
        try:
            self._q.put_nowait(ask)
        except queue.Full:
            self.not_checked += 1

    def _watching(self) -> None:
        while self.wire.alive():
            try:
                ask = self._q.get(timeout=1.0)
            except queue.Empty:
                continue
            verdict, reason = self.check(ask, budget_s=1.0)
            if verdict == "block":
                self.note(ask, reason, blocked=False)


class BridgeLook:
    """What ``zone3.policy.decide`` calls with a Core allow: the same Decision, or a deny. Never an allow."""

    def __init__(self, providers: list[BridgeProvider]) -> None:
        self.providers = list(providers)

    def __call__(self, req: dict, decision: Any) -> Any:
        from ..zone3.policy import Decision
        subject = str(req.get("subject") or "")
        real = "req_id" in req                     # a send, not a look ahead (Bridge.peek)
        ask = None
        for p in self.providers:
            if subject == "pkg:" + p.id:
                continue                           # never asked about its own connections
            ask = ask or _ask_of(req)
            if not p.may_block:
                if real:
                    p.watch(ask)
                continue
            verdict, reason = p.check(ask)
            if verdict == "block":
                if real:
                    p.note(ask, reason, blocked=True)
                return Decision("deny", "policy", "blocked_by_provider", rule="provider:" + p.id)
        return decision


# -- live: which providers run now ------------------------------------------------
class Live:
    """The providers the owner turned on, running, and the two hooks. ``refresh()`` after any change."""

    def __init__(self, providers: Any, steward: Any, policy: Any = None) -> None:
        self.providers = providers               # packages.providers.Providers: the registry, her Yes records
        self.steward = steward
        self.policy = policy
        self.running: dict[str, LabelsProvider | BridgeProvider] = {}
        self.problems: dict[str, str] = {}
        self._lock = threading.RLock()
        self._labels: LabelsLook | None = None

    def refresh(self, restart: str | None = None) -> None:
        """Start what she turned on, stop what she turned off, set the hooks. A provider whose program ended
        (it crashed, or the bypass watch stopped it, D26) stays down, still counted as not checked, until its
        own change (*restart*: turned on again, updated) or the next Core start."""
        with self._lock:
            want = {}
            for row in self.providers.registry.list(kind="provider"):
                id = row["id"]
                try:
                    manifest = self.steward.manifest(id)
                except Exception:  # noqa: BLE001 - not the file she said Yes to, or gone: not run
                    continue
                kind = kind_of(manifest)
                state = self.providers.addon_state(id)
                if kind is None or not state["on"] or (row.get("floor") or {}).get("suite") != "pass":
                    continue
                want[id] = (kind, manifest, state)
            for id in [i for i in self.running if i not in want]:
                self._stop(id)
            for id, (kind, manifest, state) in want.items():
                p = self.running.get(id)
                if p is not None and not p.wire.alive() and id != restart:
                    self.problems[id] = "It stopped. Turn it off and on again to start it."
                elif p is None or not p.wire.alive():
                    if p is not None:
                        self._stop(id)
                    try:
                        p = self._start(id, kind, manifest)
                        self.problems.pop(id, None)
                    except WireError as exc:     # on, but not running: still counted (labels: not fully checked)
                        self.problems[id] = str(exc)
                        p = _make(id, kind, manifest, _Down())
                    self.running[id] = p
                if isinstance(p, BridgeProvider):
                    p.may_block = state["may_block"]
            self._hook()

    def _start(self, id: str, kind: str, manifest: dict) -> LabelsProvider | BridgeProvider:
        wire = start_wire(self.steward, id, manifest)
        got, why = wire.ask({"op": "hello"}, HELLO_S)
        emits = sorted((manifest.get("detector") or {}).get("emits") or [])
        if why != "ok" or (kind == "labels" and sorted(got.get("emits") or []) != emits):
            wire.stop()
            raise WireError("It did not answer hello as its settings file says, so it is off.")
        hold = getattr(self.steward, "hold", None)
        if callable(hold):
            hold(id, wire.job)                     # Stop, the bypass watch and Core stop reach it like any app
        return _make(id, kind, manifest, wire)

    def _stop(self, id: str) -> None:
        p = self.running.pop(id, None)
        if p is None:
            return
        p.wire.stop()
        try:
            self.steward.stop(id, status=None)
        except Exception:  # noqa: BLE001 - its own process is already ended above
            pass

    def _hook(self) -> None:
        labels = [p for p in self.running.values() if isinstance(p, LabelsProvider)]
        bridge = [p for p in self.running.values() if isinstance(p, BridgeProvider)]
        if labels:
            self._labels = _classify.PROVIDERS = LabelsLook(labels)
        elif _classify.PROVIDERS is not None and _classify.PROVIDERS is self._labels:
            self._labels = _classify.PROVIDERS = None
        if self.policy is not None:
            self.policy.second_look = BridgeLook(bridge) if bridge else None

    def stop(self) -> None:
        with self._lock:
            for id in list(self.running):
                self._stop(id)
            self._hook()

    def status(self, id: str) -> dict:
        p = self.running.get(id)
        out: dict = {"running": bool(p and p.wire.alive()), "problem": self.problems.get(id),
                     "not_checked": p.not_checked if p else 0}
        if isinstance(p, BridgeProvider):
            out.update(would_block=p.would_block, blocked=p.blocked, recent=list(p.recent))
        return out


class _Down:
    """The wire of a provider that is on but could not start: every question is ``not_running``."""

    def alive(self) -> bool:
        return False

    def ask(self, req: dict, timeout_s: float) -> tuple[None, str]:
        return None, "not_running"

    def stop(self) -> None:
        pass


def _make(id: str, kind: str, manifest: dict, wire: Any) -> LabelsProvider | BridgeProvider:
    if kind == "labels":
        det = manifest.get("detector") or {}
        return LabelsProvider(id, wire, det.get("emits") or [], det.get("paths"))
    return BridgeProvider(id, wire)


def start_wire(steward: Any, id: str, manifest: dict) -> Wire:
    """Its program, started as Steward starts any package program: in its folder, no shell, no token, no
    keys; a labels provider (a raw reader) never gets proxy variables, a bridge provider only when its
    install card granted hosts."""
    folder = steward.folder(id)
    values = steward.values(id, folder, {}, None)
    from ..steward.steward import fill
    argv = [fill(a, values) for a in command(manifest)]
    hosts = (manifest.get("needs") or {}).get("hosts") or []
    shape = manifest if (kind_of(manifest) == "bridge" and hosts) else {"kind": "provider", "reads": "raw"}
    env = steward.env(id, shape, None, None, {})
    return Wire(id, argv, folder, env).start()


__all__ = ["BRIDGE_BUDGET_S", "BridgeLook", "BridgeProvider", "CHUNK", "FILES_BUDGET_S", "LABELS_BUDGET_S",
           "LabelsLook", "LabelsProvider", "Live", "NOT_FULLY", "command", "kind_of", "masked", "start_wire"]
