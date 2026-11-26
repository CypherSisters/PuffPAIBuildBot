"""Which app may use which key (D174): the Core's joins around the Archivist's pairs.

The owner's Yes on an install card that names a key is her choice (D27) for THAT app and THOSE key names. Only the
Archivist keeps the pairs (X21: it is the one key holder, and they are sealed in the vault); this module only decides,
from the Core's own records, which pairs her Yes made, and when to ask the Archivist to record them:

- :func:`approved`: the key names on the card of the app's own Yes (``yes_record``), granted, for this app, that the
  manifest it runs still names. A card she did not see, a Yes for another app, or a system part's quiet update (which
  keeps its old Yes) adds no name.
- :func:`record`: the Package Manager calls it after an install or update under a Yes, before the app starts. Vault
  locked: nothing is recorded now, the app starts with no key and its log says "Waiting for your PIN".
- :func:`wire`: at every unlock, the pairs of every installed app are recorded (her switch stays as she left it),
  the pairs of removed apps go, and an app that waited for the PIN restarts through Steward.
- :func:`after_save`: a key she saves reaches an already-allowed app at once: Steward restarts it.
- :func:`view`: names only, for Settings, Keys and APIs and the app's own card ("Needs a key", "Used by").

Never a value here: every function works with names and ids.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

WAITING_PIN_LINE = "Waiting for your PIN: its keys are given once you unlock your vault."


def _archivist(state: Any, bus: Any = None) -> Any:
    from .zone1 import archivist
    return archivist.for_state(state, bus)


def manifest_keys(manifest: Any) -> list[str]:
    """The key names a manifest asks to get at start (not the ``per_action`` ones, which are handed per use)."""
    needs = manifest.get("needs") if isinstance(manifest, dict) else None
    listed = needs.get("keys") if isinstance(needs, dict) else None
    out = []
    for k in listed if isinstance(listed, list) else []:
        name = k.get("name") if isinstance(k, dict) else k
        if isinstance(name, str) and name and not (isinstance(k, dict) and k.get("hand") == "per_action"):
            out.append(name)
    return out


def own_yes(consent: Any, row: dict | None) -> dict | None:
    """Her live Yes on this app's own card (the row's ``yes_record``), or None: no Yes, a damaged, void, revoked or
    expired card, or a card for another app (X26). The one check; ``approved`` and D244's as-written grant read it."""
    if not isinstance(row, dict) or not row.get("id"):
        return None
    try:
        rec = consent.granted(row.get("yes_record"))
    except Exception:  # noqa: BLE001 - can't read her Yes: nothing is allowed
        logger.exception("the Yes of %s could not be read", row.get("id"))
        return None
    if not isinstance(rec, dict):
        return None
    scope = rec.get("scope") if isinstance(rec.get("scope"), dict) else {}
    card = rec.get("card") if isinstance(rec.get("card"), dict) else {}
    if scope.get("kind") != "package" or scope.get("target") != row["id"] or card.get("id") != row["id"]:
        return None
    return rec


def approved(consent: Any, row: dict | None, manifest: Any) -> list[str]:
    """The key names her Yes on this app's own card allowed, that its manifest still names. Anything that can't be
    confirmed (no Yes, a damaged or revoked card, a card for another app) is none (X26)."""
    rec = own_yes(consent, row)
    if rec is None:
        return []
    card = rec["card"]
    named = {k for k in card.get("keys") or [] if isinstance(k, str)}
    return [k for k in manifest_keys(manifest) if k in named]


def record(state: Any, bus: Any, consent: Any, row: dict | None, manifest: Any) -> list[str]:
    """After an install or update under her Yes: the Archivist records each (app, key) pair her card named. Vault
    locked or no names: nothing now (the next unlock records them). Returns the names newly allowed."""
    names = approved(consent, row, manifest)
    if not names:
        return []
    a = _archivist(state, bus)
    if not a.is_open():
        return []
    try:
        return a.allow_for_app(row["id"], names)
    except Exception:  # noqa: BLE001 - not recorded: the app gets no key, and the next unlock tries again
        logger.exception("the keys of %s were not recorded", row["id"])
        return []


def forget(state: Any, bus: Any, package_id: str) -> None:
    """The app was removed: its pairs go (while locked, at the next unlock)."""
    try:
        _archivist(state, bus).forget_app(package_id)
    except Exception:  # noqa: BLE001 - the next unlock drops pairs of apps no longer installed
        logger.exception("the keys of %s were not forgotten", package_id)


def _manifest(core: Any, pid: str) -> dict:
    try:
        return core.steward.manifest(pid)
    except Exception:  # noqa: BLE001 - a manifest that changed or can't be read names no key
        return {}


def reconcile(core: Any) -> None:
    """At unlock: record the pairs her Yes cards made for every installed app (her switches stay), and drop the
    pairs of apps no longer installed."""
    a = _archivist(core.state, core.bus)
    rows = core.registry.list()
    for row in rows:
        names = approved(core.consent, row, _manifest(core, row["id"]))
        if names:
            try:
                a.allow_for_app(row["id"], names)
            except Exception:  # noqa: BLE001
                logger.exception("the keys of %s were not recorded at unlock", row["id"])
    a.keep_apps({r["id"] for r in rows})


def _restart(core: Any, ids: list[str], why: str) -> None:
    for pid in ids:
        try:
            core.steward.say(pid, why)
            core.steward.restart(pid)
        except Exception as exc:  # noqa: BLE001 - said in its log; Caretaker and the owner see its status
            logger.warning("%s did not restart after its keys changed (%s)", pid, type(exc).__name__)


def _later(core: Any, ids: list[str], why: str) -> threading.Thread | None:
    if not ids:
        return None
    t = threading.Thread(target=_restart, args=(core, ids, why), daemon=True, name="app-keys-restart")
    t.start()
    return t


def _restartable(core: Any, pid: str) -> bool:
    """Running as a program or in Docker (a stdio tool gets its keys at each start already), or broken."""
    info = core.steward.info(pid)
    if info is not None and core.steward.alive(pid):
        return info.kind in ("command", "docker_compose")
    return (core.registry.get(pid) or {}).get("status") == "broken"


def after_save(core: Any, name: str) -> list[str]:
    """She saved key *name*: every app already allowed it that runs (or broke for want of it) restarts through
    Steward's normal restart and gets it at that start. Returns the ids restarted."""
    a = _archivist(core.state, core.bus)
    try:
        pairs = a.app_keys()
    except Exception:  # noqa: BLE001 - locked: it is sealed for the vault and reaches them at the next unlock
        return []
    ids = [pid for pid, keys in pairs.items() if keys.get(name) is True and _restartable(core, pid)]
    _later(core, ids, f"restart: the key {name} was saved")
    return ids


def wire(core: Any) -> None:
    """At every real unlock: record pairs, then restart what waited for the PIN (in the background: the unlock
    never waits on an app)."""
    a = _archivist(core.state, core.bus)

    def unlocked(_a: Any) -> None:
        try:
            reconcile(core)
        except Exception:  # noqa: BLE001 - logged; pairs already recorded still hold
            logger.exception("app keys were not checked at unlock")
        waiting = sorted(getattr(core.steward, "waiting_pin", set()))
        _later(core, [p for p in waiting if core.steward.alive(p)], "restart: your vault is open, so it gets its keys")
    a.on_unlock(unlocked)


def view(core: Any) -> dict:
    """Names only: each key an installed app's card named, whether it is saved, and which apps may use it; and per
    app, what it still needs. Locked: ``vault: locked`` and every app that names a key is waiting for the PIN."""
    a = _archivist(core.state, core.bus)
    try:
        state = "open" if a.is_open() else ("locked" if a.vault.is_set_up() else "not_set_up")
    except Exception:  # noqa: BLE001
        state = "locked"
    pairs: dict = {}
    if state == "open":
        try:
            pairs = a.app_keys()
        except Exception:  # noqa: BLE001
            state = "locked"
    keys: dict[str, dict] = {}
    apps = []
    for row in core.registry.list():
        names = manifest_keys({"needs": row.get("needs") or {}})
        if not names:
            continue
        mine = pairs.get(row["id"], {})
        need, allowed = [], []
        for n in names:
            saved = None
            if state == "open":
                try:
                    saved = a.vault.meta(n, touch=False) is not None
                except Exception:  # noqa: BLE001
                    saved = None
            k = keys.setdefault(n, {"name": n, "saved": saved, "apps": []})
            if n in mine:
                k["apps"].append({"id": row["id"], "name": row.get("name") or row["id"], "on": mine[n] is True})
            if mine.get(n) is True:
                allowed.append(n)
                if saved is False:
                    need.append(n)
        apps.append({"id": row["id"], "name": row.get("name") or row["id"], "keys": names, "allowed": allowed,
                     "needs": need, "waiting_pin": state != "open"})
    return {"vault": state, "keys": sorted(keys.values(), key=lambda k: k["name"]), "apps": apps}
