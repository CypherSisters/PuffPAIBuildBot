"""A try's ONE card for setup programs (D194): when a package truly needs its own, it waits for her Yes.

Setup programs are off in every try (``steward.install_scripts``). When the app needs one, Toolsmith asks for it
the way a person would: ``npm rebuild <names>`` (their npm install scripts) or a pip command with ``--no-binary
<names>`` (a build from source). The Core does not run that; it raises ONE consent card for this try naming exactly
those packages, in plain words, with no default answer, and the try waits in place (Toolsmith's ``run`` reply
carries ``ask``, as a place outside the app's folder does; the card's state is read as a step's). Then:

- her Yes: the same command runs again, with those packages' setup programs on, and only theirs, only in this try
  (``Broker.allowed``). The Core keeps her Yes (``TryRecord.scripts_yes``) and writes it into the manifest it
  writes (``setup_programs``), so the install replays the same ones and its card says she allowed them
  (``packages.plan_cover`` reads the Yes back from the consent store);
- her No, or no answer in 10 minutes: the try ends ("Skipped by you") and the next app is tried;
- a Yes she takes back stops counting at the next command;
- a second ask in the same try, for packages not on her card, is not run: one card per try.
"""

from __future__ import annotations

from typing import Any

from ...steward import install_scripts
from ..toolsmith.errors import NotBuilt

ASK_LINE = ("Some packages want to run their own setup program, so this waits for the owner's Yes on a card. It "
            "runs once she says Yes.")
NO_LINE = "The owner did not let these packages run their setup program, so this app is not tried further."
ONE_CARD = ("This try had its one card for setup programs, and {names} was not on it, so it was not run. Use a way "
            "that needs only the packages the owner allowed, or give_up with the real reason.")
NO_CARD = "No card could be shown to ask the owner ({why}), so it was not run."
_STEP = {"pending": "open", "granted": "done"}


def _status(trials: Any, cid: str) -> dict:
    try:
        return trials.ports.consent_state(cid) or {}
    except NotBuilt:
        return {"status": "gone"}


def still_live(trials: Any, rec: Any) -> None:
    """Her Yes for this try's setup programs counts only while it is live: one taken back allows nothing more."""
    yes = getattr(rec, "scripts_yes", None)
    if yes and trials.host._consent_status(str(yes.get("consent_id") or "")) != "granted":
        rec.scripts_yes = None
        if rec.broker is not None:
            rec.broker.allowed = {}


def ask(trials: Any, rec: Any, planned: Any) -> dict | None:
    """None when *planned* may go on (it asks for no setup program she has not allowed); else the reply: the
    pause for her card, her No, or a refusal."""
    still_live(trials, rec)
    asked = install_scripts.wants(getattr(planned, "argv", []) or [])
    if not asked or rec.broker is None:
        return None
    have = install_scripts.allowed(rec.broker.allowed)
    missing = {eco: [n for n in names if n not in have.get(eco, [])] for eco, names in asked.items()}
    missing = {eco: names for eco, names in missing.items() if names}
    if not missing:
        return None
    card = getattr(rec, "scripts_card", None)
    if card is None:
        return _raise(trials, rec, missing)
    st = _status(trials, card["consent_id"])
    status = str(st.get("status") or "gone")
    if status == "pending":
        return {"ok": False, "ask": {"step_id": card["consent_id"], "title": card["title"]}, "said": ASK_LINE}
    if status == "granted" and st.get("card_sha") == card["card_sha"]:
        on_card = card["names"]
        left = [n for eco, names in missing.items() for n in names if n not in on_card.get(eco, [])]
        if left:
            return {"ok": False, "said": ONE_CARD.format(names=", ".join(left[:10]))}
        rec.scripts_yes = {"consent_id": card["consent_id"], **{k: list(v) for k, v in on_card.items()}}
        rec.broker.allowed = install_scripts.allowed(rec.scripts_yes)
        return None
    return {"ok": False, "skipped": True, "said": NO_LINE}


def _raise(trials: Any, rec: Any, names: dict) -> dict:
    from .store import bridge_target
    shown = install_scripts.card(str(rec.cand.get("name") or rec.pkg_id or "this app"), names)
    shown["for_build"] = str(rec.build_id)          # D212: whose card it is, by its full id
    target = f"{bridge_target(rec.build_id)}.scripts-{rec.id}"
    try:
        got = trials.ports.consent_card({"kind": "package", "target": target}, shown, False)
    except (NotBuilt, ValueError, OSError) as exc:
        return {"ok": False, "said": NO_CARD.format(why=str(exc) if isinstance(exc, NotBuilt) else "the card store said no")}
    cid = str(got["consent_id"])
    rec.scripts_card = {"consent_id": cid, "card_sha": str(got["card_sha"]), "title": shown["title"],
                        "names": {k: list(v) for k, v in names.items()}}
    rec.approvals["setup_programs"] = cid            # the try's own: Toolsmith may read its state as a step's
    return {"ok": False, "ask": {"step_id": cid, "title": shown["title"]}, "said": ASK_LINE}


def step_state(trials: Any, build_id: str, step_id: str) -> str | None:
    """The state Toolsmith reads for this build's setup-programs card, as a step's: ``open`` while it waits,
    ``done`` for her Yes, ``skipped`` for anything else. None when *step_id* is not such a card."""
    for rec in trials.of_build(build_id):
        card = getattr(rec, "scripts_card", None)
        if card is not None and card["consent_id"] == step_id:
            st = _status(trials, step_id)
            status = str(st.get("status") or "gone")
            if status == "granted" and st.get("card_sha") != card["card_sha"]:
                return "skipped"
            return _STEP.get(status, "skipped")
    return None


def close(trials: Any, rec: Any) -> None:
    """The try ended: its card still waiting closes (nothing would run on her Yes now)."""
    card = getattr(rec, "scripts_card", None)
    if card is not None and str(_status(trials, card["consent_id"]).get("status")) == "pending":
        try:
            trials.ports.consent_expire(card["consent_id"], "Toolsmith stopped trying this app, so this card is closed.")
        except Exception:  # noqa: BLE001 - the card closes by itself after 10 minutes
            pass


def told(planned: Any, got: Any) -> Any:
    """*got* with one line for Toolsmith after an npm or pip command: which setup programs did not run, which
    package has no wheel, or why npx fetched nothing."""
    if not isinstance(got, dict) or getattr(planned, "kind", "") != "run":
        return got
    line = install_scripts.told(list(planned.argv), got, planned.cwd)
    if line:
        got["said"] = (str(got.get("said") or "") + "\n\n" + line).strip()
    return got


__all__ = ["ASK_LINE", "NO_LINE", "ONE_CARD", "ask", "still_live", "step_state", "told"]
