# Open questions

Status: 2026-10-14. These are the things the design can't settle without the owner. When she answers, the answer moves into `00_INTENT_AND_DECISIONS.md` as a new decision with a date, and the question is struck here.

## Answered 2026-10-14 (now in 00)

Q-BRIDGE -> D10 (proxy now; the Docker wall was brought into the first release by D30). Q-OUTSIDE-AI -> D11 (off by default, the owner's choice). Q-PEOPLE -> D12 (a shared Core people list). Q-PAGES -> D13 (PuffPAI-built pages inside the Desktop). From `08_V1_LESSONS.md` section 3: R1 -> D14 (cloud Toolsmith may see the screened goal text), R2 -> D15 (the cloud rank may drop off-subject and spam results, shown as "Not used" with the reason), R3 -> D16 ("Always allow" per program), R4 -> D17 (Office tools in the default bundle, removable), R5 -> D18 (stopping the bot stops its apps; the recommended answer).

Zone questions (10-15, from `docs/zones/`): answered as D24-D27; the rest settled by default as D28. Each zone doc keeps its own question list for history; 00 wins.

## Needs the owner's call

**Q-FIRST: what is the first working milestone?**
Proposed "walking skeleton" on Windows, before anything else is built:
1. Fresh install. The wizard picks a local model, sets the PIN and data folder, and asks the goal.
2. **FreshTable ported as a real package** (`05` recommends it first: 135 lines of logic, a working page, and it exercises the brain and file-import parts of the contract). The brain adds a shopping item from chat, which today's BuildBot can't do.
3. Toolsmith **adopts** one GitHub app for the goal (WorldMonitor is the known-good case), and the brain summarizes it with `read_app`.
4. The owner drops in her own page package and her own avatar package, and both appear with no core edit.
5. One "Your turn" step shows (e.g. install Docker) with Copy and Done, and Toolsmith resumes after it.
6. `puffpai check` passes FreshTable at Level 3.
Trivia is the second port. AlarmFlow waits for the notify route. Calendar and FitFam come after the Core people list (D12).

**Q-SIZE: hold the Core to a hard size budget?**
The harvest map (`06`, section 3) estimates a 15,000-20,000 line Core, against 240,527 in v1. It suggests a hard cap of **15,000 lines of Python, tests excluded**, with any file over 1,000 lines justifying itself. That cap keeps it readable for people and AIs. Confirm the number.

**Q-WORDS: are the glossary names right?**
Core, Package, Registry, Desktop, Tray, Bundle, Adopted, Checklist ("Your turn"), Store (`00`). Rename anything that doesn't sound like PuffPAI.

## Later questions (not for the first milestone)

**N7: a separate limited Windows account for Toolsmith's native runs?**
Native scripts Toolsmith runs still run as her Windows user and could read her files (01 "Toolsmith's zone", honest limit). v1 names a separate limited account as "an owner choice not yet built" (bb-next `AGENTS.md` 3c). Left out of the first milestone ("works over hardening").

## Found in today's BuildBot (not v2 work; for the BuildBot chat)

From `05`, section 2. These were found by reading the code, not by running it, and nothing was changed:
- **The brain can't use any of the five apps from chat.** They're excluded from the generic list path by name (`app_fastpath.py:71`), the repair handlers have no callers, and no brain tool calls the app functions.
- FreshTable recipe import calls an action that isn't on the allowlist, so it gets a 403 that the page hides.
- The FreshTable page saves without `recipes`, which deletes recipes added by file upload.
- Alarms ring only while a dashboard tab is open.

## Settled by default unless the owner objects

- Zone fixes (10-15): turning on Docker `privileged` or mounting the Docker socket is a floor-level Yes (D29) and the app shows "not held"; model downloads happen only in a download window the owner starts; P4 data never gets "always" (D31(a)).
- An app that needs traffic the proxy can't carry (UDP, SMTP, mDNS) runs inside the Docker wall without that feature until the owner lets that one app out with a floor-level Yes; it then shows "not held".
- **To prove before building (spikes):** the Compose `!reset` override and containers reaching the host's proxy port on Docker Desktop for Windows (D30); which host the Core's own "held" test connects to (D31(e)); the AppContainer wall for raw readers (X13).

- Tools are shown as `freshtable.add_recipe` and sent to models as `freshtable__add_recipe` (dots break many model APIs).
- A Core `notify` route (Desktop card, sound, later phone/voice), so alarms and reminders can work without an open tab.
- Core `brain` and `theme` routes, so packages can use the local model and match the Desktop look without reaching around the Core.
- Adopted apps install in place in `packages/<id>` and are never moved.
- The One Yes covers the build plan. A Toolsmith manifest that stays inside the approved plan installs with no new card; anything outside it gets a Yes for only the difference (`03`).
- The model slot requires a runtime with tool calling (Ollama or an OpenAI-compatible server).

## Queued: updating (the owner 10-22: design it into v2, not patched into v1; hold until more outside-tester notes, then fold in together)

Facts from v1 at `b8012b94` (from the merge chat, read from code, not run):
- v1 has no update command and no "new version" notice. `git pull` in place, then re-running the installer with Keep, is safe; installer-written files are gitignored.
- Bot state lives outside the clone (`%LOCALAPPDATA%\PuffPAI`, `~/.local/state/puffpai`), but the DATA dir defaults to the clone itself (`config.py:41`), so `vault_data` and `data/` sit inside it.
- The trap: the README says "Download ZIP, Extract All". A new version extracted into a NEW folder gets an empty vault and data while the state still points at the old install, so the bot looks broken or loses its vault.
- Nothing stops a running bot before a rebuild (locked venv and `.next` files on Windows give "not built"). On `-NewBot`, Linux moves the old state aside but Windows makes `state-2`.

Already in the v2 design: owner data and the vault never live in the code folder (01 "Where things live": `core\` is read-only and replaced on update); the Package Manager has `update` for packages; Core updates are fetched by the Package Manager through a Bridge subject (09, `core:update`).
To design when the notes are in: a Core `update` (stop the bot, back up, replace the code, keep state, roll back on failure); a "new version available" notice behind a Bridge switch, off by default (checking goes out to the internet); identical behaviour on every OS; what a ZIP-download owner does.
