"""Why a job waits or is held, in the owner's words (D182). The one place that maps a cause to its heading and line.

Toolsmith's process and the Core both read it: the process says the cause with each "held" status write
(``cause``), and the Core keeps the cause and its heading on the job (``run.cause``, ``run.heading``) and says,
once, at the top of the build, what to do when every job left waits on her (``todo``). The technical name of an
error goes to the agent log and to the job's ``detail``, never to her main line.
"""

from __future__ import annotations

from typing import Any

#: The causes a held job can have. Anything else reads as ``other``.
DRAWBRIDGE, BRAIN, VAULT, BRIDGE, CAP, OTHER = "drawbridge", "brain", "vault", "bridge", "cap", "other"
CAUSES = (DRAWBRIDGE, BRAIN, VAULT, BRIDGE, CAP, OTHER)

#: Each cause's heading on the Builder page. Drawbridge's words only when Drawbridge really set an app aside.
HEADINGS = {
    DRAWBRIDGE: "Held: Drawbridge set an app aside",
    BRAIN: "Held: your bot's brain did not answer",
    VAULT: "Held: waiting for your PIN",
    BRIDGE: "Held: the Bridge was closed",
    CAP: "Held: the cost limit was reached",
    OTHER: "Held",
}

#: The brain did not answer one ask: the job waits and asks again.
BRAIN_RETRY_LINE = "Your bot's brain did not answer in time. Toolsmith will try again."
#: ... and after the named total it stops.
BRAIN_GAVE_UP_LINE = "Your bot's brain did not answer in time. It stopped after {n} tries. Check again to retry."
#: A step that needs her vault found it locked: the job waits, and goes on by itself when she unlocks.
VAULT_WAIT_LINE = "Waiting for your PIN. Unlock your vault and this job carries on."
#: Her vault opened again.
VAULT_BACK_LINE = "Your vault is open again, so Toolsmith carries on."
#: Anything Toolsmith did not expect. Its technical name goes to the log and to the job's detail only.
UNEXPECTED_LINE = "Toolsmith hit a problem it did not expect. Check again to retry."

#: D189: a job that got nothing because she said No on one of the build's cards (the Core and the process say the same).
TRIES_NO_LINE = "Found apps were not tried: you said No to trying them."
MAKE_NO_LINE = "Nothing ready-made found; you said no to making one."


def said_no_line(job: dict, info: dict) -> str:
    """D189: the line for a job that ends with nothing because of her No: its apps were not tried (the Core marks the job
    ``tries_said_no`` at her Yes), or no app may be written for it (``make_said_no`` in the build's info). "" otherwise."""
    if ((job.get("plan") or {}).get("tries_said_no")) is True:
        return TRIES_NO_LINE + (f" {MAKE_NO_LINE}" if info.get("make_said_no") is True and not job.get("pasted") else "")
    return MAKE_NO_LINE if info.get("make_said_no") is True and not job.get("pasted") else ""


#: The one line at the top of a build whose every job left waits on her (D182), instead of one paragraph per job.
TODO_UNLOCK = "Unlock your vault, and the jobs waiting for your PIN carry on by themselves."
TODO_AGAIN = "Every job left is held. Press Check again to retry them."
TODO_UNLOCK_AGAIN = "Unlock your vault first, then press Check again to retry the held jobs."

#: ``JobHeld`` codes and their cause. The cloud codes (cap, share, key, consent, model, provider) are the spend rules.
_CODES = {"brain": BRAIN, "vault": VAULT, "locked": VAULT, "cap": CAP, "share": CAP, "bridge": BRIDGE,
          "closed": BRIDGE, "drawbridge": DRAWBRIDGE, "holds": DRAWBRIDGE}


def cause_of_code(code: Any) -> str:
    """The cause a ``JobHeld`` code stands for; ``other`` for any code not listed."""
    return _CODES.get(str(code or ""), OTHER)


def cause(value: Any) -> str:
    """A cause as written by Toolsmith's process, checked: one of :data:`CAUSES`, else ``other``."""
    return value if isinstance(value, str) and value in CAUSES else OTHER


def heading(value: Any) -> str:
    return HEADINGS[cause(value)]


def todo(jobs: list[dict]) -> str:
    """One line for the top of the build: what to do when every job with no answer left waits on her, else "".

    *jobs*: the build's jobs, each with ``run.state`` and ``run.cause``. A job working, planned or answered (working,
    not yet, nothing found, her No) does not ask anything of her here."""
    waiting = [j for j in jobs if isinstance(j, dict)
               and str((j.get("run") or {}).get("state") or "") in ("held", "waiting_vault", "building", "planned",
                                                                      "waiting_you")]
    if not waiting:
        return ""
    states = [str((j.get("run") or {}).get("state") or "") for j in waiting]
    if any(s in ("building", "planned", "waiting_you") for s in states):
        return ""                                  # something still works, or one of her cards says what to do
    pin = any(s == "waiting_vault" or cause((j.get("run") or {}).get("cause")) == VAULT
              for s, j in zip(states, waiting))
    held = any(s == "held" for s in states)
    if pin and held:
        return TODO_UNLOCK_AGAIN
    return TODO_UNLOCK if pin else TODO_AGAIN


__all__ = ["BRAIN", "BRAIN_GAVE_UP_LINE", "BRAIN_RETRY_LINE", "BRIDGE", "CAP", "CAUSES", "DRAWBRIDGE", "HEADINGS", "OTHER",
           "TODO_AGAIN", "TODO_UNLOCK", "TODO_UNLOCK_AGAIN", "UNEXPECTED_LINE", "VAULT", "VAULT_BACK_LINE",
           "VAULT_WAIT_LINE", "MAKE_NO_LINE", "TRIES_NO_LINE", "cause", "cause_of_code", "heading", "said_no_line", "todo"]
