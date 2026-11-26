"""Which provider fills each zone slot (``GET /v1/providers``, ``PUT /v1/providers/{slot}``).

Installed providers come from Registry rows with ``provides``. For a slot that
holds one at a time (``one`` or ``zero_or_one`` in ``slots.SLOTS``) the owner
picks the active one; the pick raises a Yes card (scope ``provider_swap``) and
is written to ``settings\\providers.json`` only after her Yes, then the Core
publishes ``provider.changed``. Moving the vault (``zone1.vault-store``) has its
own route, ``/v1/vault/store/move`` (lane L3), because it copies data.

Labels and bridge providers (D185, :mod:`..zone_providers`) start off. ``PUT /v1/providers/{slot}`` with
``{"id", "on": true|false}`` turns one on or off, and for a bridge provider ``{"id", "may_block": true|false}``
lets it block or puts it back to watching. Each is its own ``provider_swap`` card (the PIN, D29). Turning on
needs a passed floor suite. ``providers.json`` keeps, per provider, the id of the Yes that turned it on and the
one that let it block; each counts only while that Yes is still live in the consent store (so a revoked or
edited one is off). After each answer the running providers are refreshed (``live``, set at Core start).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from ..bus import Bus, Source
from ..consent import ConsentStore
from ..registry import Registry
from ..slots import CORE_OWN_SLOTS, SLOTS
from ..zone2 import voice
from ..zone_providers import kind_of
from .manager import AddError

CORE = Source("core", "core:providers")
ADDON_SLOTS = {"labels": "zone1.detector", "bridge": "zone3.net-monitor"}


class Providers:
    def __init__(self, state: Path | str, registry: Registry, consent: ConsentStore, bus: Bus, steward=None) -> None:
        self.path = Path(state) / "settings" / "providers.json"
        self.registry = registry
        self.consent = consent
        self.bus = bus
        self.steward = steward                   # reads a provider's manifest as she said Yes to it
        self.live = None                         # zone_providers.Live, from Core start (go_live)
        self._pending: dict[str, tuple] = {}
        consent.on_answer(self._answered)
        # A removed provider stops; an updated one (its own change) starts again on its new code.
        bus.subscribe("provider.changed", lambda m: self.refresh(restart=(m.get("payload") or {}).get("to")), "core")
        # A Yes taken back (on, or may block) stops or un-blocks it at once, not at the next change.
        bus.subscribe("consent.revoked", lambda m: self.refresh() if (((m.get("payload") or {}).get("scope") or {})
                                                                      .get("kind") == "provider_swap") else None, "core")

    def active(self) -> dict[str, str]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.path)

    # -- labels and bridge providers (D185) -------------------------------------
    def addon_state(self, id: str) -> dict:
        """``{"on", "may_block"}``: each true only while the Yes behind it is live and was for exactly this."""
        saved = (self.active().get("addons") or {}).get(id) or {}
        def yes(cid, target):
            rec = self.consent.granted(cid) if isinstance(cid, str) else None
            return bool(rec and rec["scope"] == {"kind": "provider_swap", "target": target})
        on = yes(saved.get("on"), id)
        return {"on": on, "may_block": on and yes(saved.get("may_block"), id + ":block")}

    def _manifest(self, id: str) -> dict | None:
        try:
            return self.steward.manifest(id) if self.steward is not None else None
        except Exception:  # noqa: BLE001 - not the file she said Yes to: nothing here runs it
            return None

    def addons(self, slot: str) -> list[dict]:
        out = []
        for row in self.registry.list(kind="provider"):
            if not any(p["slot"] == slot for p in row.get("provides", [])):
                continue
            kind = kind_of(self._manifest(row["id"]))
            if kind is None or ADDON_SLOTS[kind] != slot:
                continue
            item = {"id": row["id"], "name": row["name"], "kind": kind, **self.addon_state(row["id"]),
                    "floor_suite": (row.get("floor") or {}).get("suite", "fail")}
            if kind == "labels":
                item.pop("may_block")
            item.update(self.live.status(row["id"]) if self.live is not None else {"running": False})
            out.append(item)
        return out

    def switch(self, slot: str, id: str, what: str, value: bool) -> dict:
        """Turn a labels or bridge provider on or off (*what* ``on``), or let a bridge provider block (``may_block``)."""
        row = self.registry.get(id)
        manifest = self._manifest(id)
        kind = kind_of(manifest)
        if row is None or kind is None or ADDON_SLOTS[kind] != slot:
            raise AddError(f"{id!r} is not an installed labels or bridge provider for {slot}.", 404)
        state = self.addon_state(id)
        name = row["name"]
        if what == "may_block" and kind != "bridge":
            raise AddError("Only a bridge provider can be let to block.", 409)
        if what == "on" and value and (row.get("floor") or {}).get("suite") != "pass":
            raise AddError(f"{name} did not pass the floor suite, so it can't be turned on.", 409)
        if what == "may_block" and value and not state["on"]:
            raise AddError(f"Turn {name} on first. It watches before it may block.", 409)
        if state[what] == value:
            raise AddError(f"{name} is already {'on' if value else 'off'}." if what == "on" else
                           f"{name} {'may already' if value else 'already does not'} block.", 409)
        card = {"title": _title(name, what, value), "slot": slot, "id": id, "name": name,
                "lines": _lines(name, kind, what, value, manifest or {}, self.live.status(id) if self.live else {})}
        target = id + {("on", True): "", ("on", False): ":off", ("may_block", True): ":block",
                       ("may_block", False): ":watch"}[(what, value)]
        cid = self.consent.request({"kind": "provider_swap", "target": target}, card, True)
        self._pending[cid] = ("addon", slot, id, what, value)
        from ..consent import card_sha
        return {"consent_id": cid, "card": card, "card_sha": card_sha(card)}

    def refresh(self, restart: str | None = None) -> None:
        if self.live is not None:
            self.live.refresh(restart)

    def go_live(self, policy=None) -> None:
        """At Core start: the providers she turned on start, and the two hooks are set."""
        from ..zone_providers import Live
        self.live = Live(self, self.steward, policy)
        self.live.refresh()

    def stop_live(self) -> None:
        if self.live is not None:
            self.live.stop()
            self.live = None

    # -- one-at-a-time slots ------------------------------------------------------
    def list(self) -> list[dict]:
        rows = self.registry.list(kind="provider")
        active = self.active()
        out = []
        for slot, spec in SLOTS.items():
            ids = [r["id"] for r in rows if any(p["slot"] == slot for p in r.get("provides", []))]
            one = spec.how_many in ("one", "zero_or_one")
            item = {"slot": slot, "contract": spec.contract, "how_many": spec.how_many, "installed": ids,
                    "active": (active.get(slot) if one else ids), "own": slot in CORE_OWN_SLOTS}
            if slot in (voice.SLOT_IN, voice.SLOT_OUT):      # what voice really uses: the running one, else none
                try:
                    item["active"] = voice.provider_for(SimpleNamespace(registry=self.registry, steward=self.steward,
                                                                        providers=self), slot)[0]
                except voice.VoiceOff:
                    item["active"] = None
            if slot in ADDON_SLOTS.values():
                item["addons"] = self.addons(slot)
            out.append(item)
        return out

    def pick(self, slot: str, id: str) -> dict:
        spec = SLOTS.get(slot)
        if spec is None:
            raise AddError(f"There is no slot {slot!r}.", 404)
        if slot == "zone1.vault-store":
            raise AddError("Moving the vault copies your data; use /v1/vault/store/move.", 409)
        if spec.how_many == "many":
            raise AddError(f"{slot} takes many providers at once; there is nothing to pick.", 409)
        row = self.registry.get(id)
        if row is None or not any(p["slot"] == slot for p in row.get("provides", [])):
            raise AddError(f"{id!r} is not an installed provider for {slot}.", 404)
        card = {"title": f"Use {row['name']} for {slot}?", "slot": slot, "id": id, "name": row["name"],
                "from": self.active().get(slot)}
        cid = self.consent.request({"kind": "provider_swap", "target": id}, card, False)
        self._pending[cid] = ("pick", slot, id)
        from ..consent import card_sha
        return {"consent_id": cid, "card": card, "card_sha": card_sha(card)}

    def recover_after_restart(self) -> list[str]:
        """At Core start: provider-swap cards left from the last run expire (their plan was in memory)."""
        from .manager import EXPIRED_LINE, _expire
        gone = []
        for record in self.consent.list(status="pending"):
            if record["scope"].get("kind") == "provider_swap" and record["consent_id"] not in self._pending:
                _expire(self.consent, record["consent_id"], EXPIRED_LINE)
                gone.append(record["consent_id"])
        return gone

    def _answered(self, record: dict) -> None:
        pick = self._pending.pop(record["consent_id"], None)
        if pick is None or record["status"] != "granted":
            return
        if pick[0] == "addon":
            self._addon_yes(record, *pick[1:])
            return
        _, slot, id = pick
        active = self.active()
        before = active.get(slot)
        active[slot] = id
        self._save(active)
        self.bus.publish(Bus.message("provider.changed", {"slot": slot, "from": before, "to": id,
                                                          "migration": "none"}, CORE))

    def _addon_yes(self, record: dict, slot: str, id: str, what: str, value: bool) -> None:
        data = self.active()
        addons = data.setdefault("addons", {})
        saved = addons.setdefault(id, {})
        old = [saved.get("on"), saved.get("may_block")] if what == "on" else [saved.get("may_block")]
        if value:
            saved[what] = record["consent_id"]
        else:
            saved.pop("may_block", None)
            if what == "on":
                saved.pop("on", None)
        self._save(data)
        if not value:
            for cid in old:                      # the Yes that turned it on (or let it block) is taken back
                if isinstance(cid, str):
                    try:
                        self.consent.revoke(cid)
                    except Exception:  # noqa: BLE001 - its entry is gone from the file already
                        pass
        self.refresh(restart=id if value and what == "on" else None)
        if what == "on":
            self.bus.publish(Bus.message("provider.changed", {"slot": slot, "from": None if value else id,
                                                              "to": id if value else None, "migration": "none"}, CORE))


def _title(name: str, what: str, value: bool) -> str:
    if what == "on":
        return f"Turn on {name}?" if value else f"Turn off {name}?"
    return f"Let {name} block?" if value else f"Stop {name} blocking?"


def _lines(name: str, kind: str, what: str, value: bool, manifest: dict, status: dict) -> list[str]:
    """What her Yes does, in plain words (shown on the card, and covered by its fingerprint)."""
    hosts = list((manifest.get("needs") or {}).get("hosts") or [])
    if what == "on" and value and kind == "labels":
        return [f"{name} reads the text BuildBot checks for private details: your chats, files, app data and "
                "what is about to leave. Keys, passwords, ID, card and bank numbers are hidden from it first.",
                "It can only add private labels. It can never remove or lower one.",
                "It runs on this computer with no internet, no key and no BuildBot sign-in.",
                "If it is slow or stops, BuildBot's own check still runs and the text is marked not fully "
                "checked. Anything about to leave is not sent while it can't be checked."]
    if what == "on" and value:
        reach = ("It may reach: " + ", ".join(hosts) + " (from its install card).") if hosts else "It has no internet."
        return [f"{name} is told each time an app or BuildBot is about to reach a place your Bridge allows: "
                "the place, its port, the method and which app. Never what is sent, and never a key.",
                "It starts by watching only. What it would block is counted and shown here. It blocks "
                "nothing until you say Yes to that separately.",
                "It can never let through anything your Bridge refuses.", reach]
    if what == "on":
        return [f"{name} stops. BuildBot's own checks keep running."]
    if value:
        n = int(status.get("would_block") or 0)
        return [f"From now on, when {name} says a place should be blocked, BuildBot refuses that connection.",
                f"So far it would have blocked {n} connection{'' if n == 1 else 's'} since BuildBot started.",
                "It still can never let through anything your Bridge refuses. You can take this back here."]
    return [f"{name} goes back to watching only. It blocks nothing."]


__all__ = ["ADDON_SLOTS", "Providers"]
