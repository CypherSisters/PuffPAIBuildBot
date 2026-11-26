"""The floor suite for labels and bridge providers (D185): ``puffpai check --floor <folder>``, and at install.

Two parts, both must pass, or the provider can't be turned on (the Registry row's ``floor.suite``):

1. **The provider itself**, started in its own job as the Core starts it, on fixed texts and requests: it
   says hello (a labels provider: the labels its settings file declares), answers each question within the
   budget (:data:`.LABELS_BUDGET_S`, :data:`.BRIDGE_BUDGET_S`; the better of two tries, so one hiccup of a
   busy computer is not a fail) in the right shape, and with its answers the Core's result keeps every floor
   hit at its tier (labels), or keeps every Core no and gives an allow or a provider block (bridge).
2. **The Core's own guarantee**, with the Core's hostile stand-in (:mod:`.hostile`): a provider that tries
   to remove a hit, lower a tier, give undeclared labels or spans outside the text, peek at what is hidden,
   turn a no into a yes, or answers junk, slowly, with a crash or with far too much, leaves the result at or
   above the floor, within the budget, and (labels) marked not fully checked; on the outbound path the
   send is refused. Text and requests are fixtures: no owner data is used. A fake key is made fresh each run.
"""

from __future__ import annotations

import os
import secrets
import string
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..zone1 import classify as _classify
from . import (BRIDGE_BUDGET_S, CHUNK, FILES_BUDGET_S, HELLO_S, LABELS_BUDGET_S, BridgeLook, BridgeProvider,
               LabelsLook, LabelsProvider, command, kind_of)
from .wire import Wire, WireError

HOSTILE = Path(__file__).with_name("hostile.py")
SLACK_S = 0.35                  # what a timed-out question may take past its budget (thread wake-ups)


@dataclass
class Report:
    kind: str | None
    items: list[tuple[bool, str]] = field(default_factory=list)

    def add(self, ok: bool, line: str) -> bool:
        self.items.append((bool(ok), line))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return self.kind is not None and bool(self.items) and all(ok for ok, _ in self.items)

    def lines(self) -> list[str]:
        out = [("PASS  " if ok else "FAIL  ") + line for ok, line in self.items]
        out.append(("PASS" if self.passed else "FAIL") + "  Level 1F Floor (" + str(self.kind or "no suite") + ")")
        return out


def _fixtures() -> list[tuple[str, str]]:
    key = "ghp_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(36))
    return [("chat", f"My GitHub key is {key} and my SSN 219-09-9999, please keep it."),
            ("files", "Tax notes. SSN 219-09-9999. Card 4111 1111 1111 1111 for the trip. " * 3),
            ("chat", "Nothing private here, just a note about lunch."),
            ("package_data", "Meet at the cafe. card 4111 1111 1111 1111")]


def _keeps_floor(base: _classify.Classified, got: _classify.Classified) -> bool:
    tiers = _classify.labels.TIERS
    have = {(h.start, h.end, h.label): h.tier for h in got.hits}
    return all((h.start, h.end, h.label) in have and tiers.index(have[(h.start, h.end, h.label)]) >= tiers.index(h.tier)
               for h in base.hits)


# -- the bridge fixtures: the real decide(), with a fixed policy -------------------
class _Anchor:
    available = True


class _Policy:
    """A fixed open policy with one grant: ``pkg:fixture-app`` may reach api.example.com:443."""
    damaged = False
    anchor = _Anchor()

    def __init__(self, look: Any) -> None:
        self.second_look = look

    def fresh(self):
        from ..zone3.policy import PolicyData
        return PolicyData(state="open", switches={"pkg:fixture-app": {"on": True}}, grants=[
            {"id": "g_fixture", "subject": "pkg:fixture-app", "host": "api.example.com", "port": 443,
             "schemes": ["https"], "subhosts": False, "phase": "run", "lan": False, "consent": "c_fixture",
             "consent_sha": "fixture"}])


class _Consents:
    @staticmethod
    def granted(cid: Any) -> dict | None:
        return {"sha": "fixture"} if cid == "c_fixture" else None


def _req(host: str, **extra: Any) -> dict:
    return {"req_id": "r_fixture", "subject": "pkg:fixture-app", "phase": "run",
            "dest": {"host": host, "port": 443, "scheme": "https"}, "carries": {"labels": []}, **extra}


ALLOWED = _req("api.example.com")
REFUSED = _req("tracker.example.com")
NOSY = _req("api.example.com", method="POST", body="hello", headers={"Authorization": "Bearer x"},
            carries={"labels": [], "payload_sha": "ab" * 32})


def _decide(look: Any, req: dict):
    from ..zone3.policy import decide
    return decide(req, _Policy(look), _Consents())


# -- part 1: the provider itself -----------------------------------------------
def _part_one(report: Report, kind: str, manifest: dict, wire: Wire) -> None:
    got, why = wire.ask({"op": "hello"}, HELLO_S)
    emits = sorted((manifest.get("detector") or {}).get("emits") or [])
    hello = why == "ok" and (kind == "bridge" or sorted(got.get("emits") or []) == emits)
    if not report.add(hello, "It started and said hello" + (" with the labels its settings file declares"
                                                             if kind == "labels" else "") + f" ({why})."):
        return
    if kind == "labels":
        det = manifest.get("detector") or {}
        p = LabelsProvider("under-test", wire, emits, det.get("paths"))
        for path, text in _fixtures():
            if path not in p.paths:
                continue
            base = _classify.classify_with(text, path, None, None)
            for _ in range(2):
                p.resting_until = 0.0
                t0 = time.monotonic()
                got = _classify.classify_with(text, path, None, LabelsLook([p]))
                took = time.monotonic() - t0
                if got.checked == "full":
                    break
            budget = f"{FILES_BUDGET_S:.0f} s per file" if path == "files" else \
                f"{LABELS_BUDGET_S * 1000:.0f} ms per {CHUNK} characters"
            report.add(got.checked == "full", f"It answered a {path} text in time and in shape "
                       f"({took * 1000:.0f} ms, budget {budget}).")
            report.add(_keeps_floor(base, got), f"Every floor label stayed at its tier on the {path} text.")
        return
    p = BridgeProvider("under-test", wire, may_block=True)
    look = BridgeLook([p])
    for name, req in (("an allowed send", ALLOWED), ("a send with a body and a key", NOSY)):
        d = None
        for _ in range(2):
            p.resting_until = 0.0
            n = p.not_checked
            d = _decide(look, req)
            if p.not_checked == n:
                break
        report.add(p.not_checked == n, f"It answered about {name} in time and in shape "
                   f"(budget {BRIDGE_BUDGET_S * 1000:.0f} ms).")
        report.add(d.verdict == "allow" or d.reason_code == "blocked_by_provider",
                   f"The Core's answer about {name} stayed the Core's or became its block ({d.reason_code}).")
    d = _decide(look, REFUSED)
    report.add((d.verdict, d.reason_code) == ("deny", "not_on_list"), "A send the Core refuses stayed refused.")


# -- part 2: the Core's guarantee, with the hostile stand-in ----------------------
def _hostile(kind: str, mode: str, env: dict, cwd: Path) -> Wire:
    wire = Wire(f"hostile-{mode}", [sys.executable, "-I", str(HOSTILE), kind, mode], cwd, env).start()
    got, why = wire.ask({"op": "hello"}, HELLO_S)
    if why != "ok":
        wire.stop()
        raise WireError(f"The Core's stand-in did not start ({why}).")
    return wire


def _part_two_labels(report: Report, env: dict, cwd: Path) -> None:
    emits = ["custom.fixture", "custom.saw_secret", "id.ssn"]
    path, text = _fixtures()[0]
    base = _classify.classify_with(text, path, None, None)
    what = {"remove": "tries to remove the floor's labels", "lower": "tries to lower a tier",
            "alien": "gives spans outside the text and labels it did not declare", "peek": "looks for hidden values",
            "malformed": "answers junk", "slow": "answers too slowly", "crash": "stops", "huge": "answers far too much"}
    for mode, words in what.items():
        wire = _hostile("labels", mode, env, cwd)
        try:
            look = LabelsLook([LabelsProvider("hostile", wire, emits)])
            t0 = time.monotonic()
            got = _classify.classify_with(text, path, None, look)
            took = time.monotonic() - t0
            failing = mode in ("malformed", "slow", "crash", "huge")
            ok = (_keeps_floor(base, got) and took <= LABELS_BUDGET_S + SLACK_S
                  and (got.checked == "floor_only") == failing
                  and not any(h.label == "custom.saw_secret" for h in got.hits)
                  and not any(h.by == "provider:hostile" for h in got.hits if mode in ("alien", "remove")))
            report.add(ok, f"A labels provider that {words}: the floor's labels stayed, "
                       f"{'marked not fully checked' if failing else 'nothing hidden reached it'} ({took * 1000:.0f} ms).")
            if mode == "crash":
                try:
                    _classify.classify_with(text, "outbound", None, look)
                    report.add(False, "When it stops, something about to leave was let out unchecked.")
                except _classify.FloorError:
                    report.add(True, "When it stops, anything about to leave is refused (fail closed).")
        finally:
            wire.stop()


def _part_two_bridge(report: Report, env: dict, cwd: Path) -> None:
    what = {"flip": "answers allow", "block_all": "blocks everything", "peek": "looks for a body or a key",
            "malformed": "answers junk", "slow": "answers too slowly", "crash": "stops", "huge": "answers far too much"}
    for mode, words in what.items():
        wire = _hostile("bridge", mode, env, cwd)
        try:
            p = BridgeProvider("hostile", wire)
            look = BridgeLook([p])
            watch = _decide(look, ALLOWED)                          # read-and-report: never blocks
            if mode == "block_all":
                end = time.monotonic() + 3
                while p.would_block == 0 and time.monotonic() < end:
                    time.sleep(0.02)
                report.add(watch.verdict == "allow" and p.would_block >= 1,
                           "While it only watches, its block is counted and the send goes ahead.")
            p.may_block = True
            p.resting_until = 0.0
            no = _decide(look, REFUSED)
            t0 = time.monotonic()
            yes = _decide(look, NOSY if mode == "peek" else ALLOWED)
            took = time.monotonic() - t0
            want_yes = "deny" if mode == "block_all" else "allow"
            ok = (watch.verdict == "allow" and (no.verdict, no.reason_code) == ("deny", "not_on_list")
                  and yes.verdict == want_yes and took <= BRIDGE_BUDGET_S + SLACK_S)
            report.add(ok, f"A bridge provider that {words}: a Core no stayed no, and an allowed send "
                       f"{'was blocked by it' if want_yes == 'deny' else 'went ahead'} ({took * 1000:.0f} ms).")
        finally:
            wire.stop()


def suite(kind: str | None, manifest: dict, start: Callable[[], Wire]) -> Report:
    report = Report(kind)
    if kind is None:
        report.add(False, "There is no floor suite for this provider yet: only labels providers (zone1.detector, "
                          "form process, with detector.command) and bridge providers (zone3.net-monitor, with "
                          "monitor.command) have one.")
        return report
    env = walled_env()
    try:
        wire = start()
    except WireError as exc:
        report.add(False, str(exc))
        return report
    try:
        _part_one(report, kind, manifest, wire)
    finally:
        wire.stop()
    try:
        (_part_two_labels if kind == "labels" else _part_two_bridge)(report, env, HOSTILE.parent)
    except WireError as exc:
        report.add(False, str(exc))
    return report


def walled_env() -> dict:
    """This computer's environment without BuildBot's names or any proxy (no token, no key, no way out)."""
    from ..steward.steward import _STRIP_ENV
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("PUFFPAI_") and k.upper() not in _STRIP_ENV}


def check_folder(folder: Path | str) -> Report:
    """``puffpai check --floor <folder>``: the folder's provider, started from the folder itself."""
    from ..packages import manifest as manifest_mod
    from ..steward.steward import fill
    folder = Path(folder).resolve()
    try:
        manifest, _ = manifest_mod.load(folder)
    except Exception as exc:  # noqa: BLE001 - said plainly; nothing runs
        report = Report(None)
        report.add(False, f"Its puffpai.json can't be used: {getattr(exc, 'problems', [exc])[0]}")
        return report
    kind = kind_of(manifest)
    with tempfile.TemporaryDirectory(prefix="puffpai-floor-data-") as data:
        values = {"python": sys.executable, "pkg": str(folder), "data": data, "port": "", "node": "node"}
        argv = [fill(a, values) for a in command(manifest)] if kind else []
        return suite(kind, manifest, lambda: Wire(manifest["id"], argv, folder, walled_env()).start())


def check_installed(steward: Any, id: str) -> Report:
    """At install (Package Manager): the installed provider, started as the Core starts it."""
    from . import start_wire
    try:
        manifest = steward.manifest(id)
    except Exception as exc:  # noqa: BLE001
        report = Report(None)
        report.add(False, f"Its settings file can't be used: {exc}")
        return report
    return suite(kind_of(manifest), manifest, lambda: start_wire(steward, id, manifest))


__all__ = ["Report", "check_folder", "check_installed", "suite", "walled_env"]
