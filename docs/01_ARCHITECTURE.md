# BuildBotv2 architecture: the bare metal

Status: written as the design on 2026-10-14; v2 is now built from it. Where this page and the code differ, the code is right. Decisions referenced as D1-D44 are in `00_INTENT_AND_DECISIONS.md`. Zone provider details: `zones/` (section "Zone providers" below).

## In one sentence

**A small Core that never changes from bot to bot, and everything else is a package.**

The Core is the three zones, the seven agents, and five pieces of plumbing. Every app, tool, skill, page, UI, avatar, extra agent, knowledge set and bundle is a package with one `puffpai.json`. The Core reads that file. It never imports package code.

## The Linux picture

| Linux | PuffPAI BuildBotv2 |
|---|---|
| Kernel: memory, processes, permissions | **Core**: Vault, Brain, Bridge; the 7 agents; Registry, Bus, Package Manager, Checklist, Core API |
| System calls | **Core API** (HTTP on 127.0.0.1, and for paired devices on her home network, D130) and the **Core MCP server** |
| `.deb` package + `apt install` | **Package** (`puffpai.json`) + `puffpai add` / Add page / "add this" in chat |
| dpkg database | **Registry** |
| systemd: start, stop, watch services | **Steward** (runs packages) + **Caretaker** (health checks, restarts) |
| Users and permissions | **Drawbridge** review + **Bridge** open/closed + vault scopes |
| GNOME / KDE | **Desktop** (a `ui` package; the default is PuffPAI Desktop) |
| Ubuntu, Fedora | **Bundles** (e.g. a public HomeBot bundle) |
| apt repos, PPAs, AUR | **Store**: Community and Verified tiers |
| The installer (Anaconda, Ubiquity) | **Wizard**, which ships as a package whose steps a bundle can change |
| A sysadmin who reads docs and installs things | **Toolsmith** |

## Layers

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │  DESKTOP (ui package, swappable)        other UIs: kiosk, phone, CLI │
 │  tray, pages, widgets, avatar, chat box   all speak the same Core API│
 └───────────────▲─────────────────────────────────────────────────────┘
                 │ Core API (HTTP on 127.0.0.1; paired devices on her home network, D130) + events
 ┌───────────────┴─────────────────────────────────────────────────────┐
 │  PACKAGES  (each runs as its own process or is plain files)         │
 │  app · tool · skill · page · avatar · agent · knowledge · bundle    │
 │  ui · wizard        abilities exposed to the brain over MCP         │
 └───────────────▲─────────────────────────────────────────────────────┘
                 │ MCP (tools)  ·  puffpai.json (everything else)
 ┌───────────────┴─────────────────────────────────────────────────────┐
 │  CORE  (identical in every bot)                                     │
 │                                                                     │
 │  Zone 1 VAULT        Zone 2 BRAIN              Zone 3 BRIDGE        │
 │  secrets, PII hold,  model slot (any local     open/closed egress,  │
 │  owner data index    LLM), tool loop, memory   per-host ledger      │
 │                                                                     │
 │  providers: store,   providers: runtime,       providers: enforcer, │
 │  unlock, backup,     embedder, reranker        device, monitor,     │
 │  detector, labels,                             feed                 │
 │  retention           (see Zone providers)                           │
 │                                                                     │
 │  7 AGENTS: Concierge · Steward · Drawbridge · Archivist ·           │
 │            Majordomo · Caretaker · Toolsmith (only cloud option)    │
 │                                                                     │
 │  REGISTRY · BUS · PACKAGE MANAGER · CHECKLIST · CORE API / MCP      │
 └─────────────────────────────────────────────────────────────────────┘
                 │
          Windows today, Linux, Mac and Jetson required (D128): processes, Docker Desktop, PowerShell
```

## The one rule that makes everything modular

> **The Core never imports, edits or special-cases package code. Packages talk to the Core only through the Core API, and to the brain only through MCP.**

This is the line v1 never drew, and it is why v1 is hard to customize. In v1 the five apps have their logic hand-written inside the core (`app_data.py`, parsers inside the 14,000-line `api_server.py`, a hard-coded action allowlist, five hard-coded nav entries). Adding one HomeBot ability touches 6 to 8 core files. In v2, adding anything touches zero core files. (Evidence: `recon/RECON_2026-10-14.md`, R2 and R4.)

Test for every future change: *if a feature needs a core edit to add one specific app, the design is wrong.*

## The Core, part by part

### Zone 1: Vault
- Holds secrets (API keys, tokens, the Toolsmith cloud key), personal data found in the owner's files, and the PIN and recovery code.
- Owns the **data folder** (chosen in the wizard) and **linked folders**, which are indexed in place, watched, and never copied or changed. Books and downloads go with the data folder unless she keeps them in a folder or drive of her own (D103).
- Packages never read the vault. A package declares the keys it needs, and at start the Core injects only those, as environment variables for that process. They are never written into the package folder. The injection is a lease that ends when the package stops; after a restart, before her PIN, a package gets its key only if she ticked that key (D27, D41), and otherwise waits for the unlock.
- **Every key and every encryption stays in the Core** (Archivist). Vault providers hold ciphertext only, or add an unlock factor that can't open the vault alone (`zones/Z1_VAULT_PROVIDERS.md` section 1, D20).
- **The gate before Zone 2.** Every chat turn, tool result and file chunk is classified first; held values become handles (`{{vault:<ref>}}`) in the index, the chat store, the logs and anything that leaves this computer. The local brain on this computer gets the real values for a turn only while the vault is open (D25); locked, it gets handles. One exception, her choice per package: a package she let send its words as written (`needs.brain.as_written`, D244) has its own words reach the brain on this computer unchanged, after her PIN Yes, with the floor values and keys the check spots still taken out. Keys, tokens and passwords never reach the brain, even with the vault open (D31(b); `zones/Z1_CLASSIFY_AND_LABEL.md`, X6).
- Slots (D19): `zone1.detector`, `zone1.label-pack`, `zone1.retention`, `zone1.vault-store`, `zone1.vault-unlock`, `zone1.vault-backup` (see "Zone providers").
- Parts bin: `zones/Z1_VAULT_PROVIDERS.md` section 6 and `zones/Z1_CLASSIFY_AND_LABEL.md` section 6 (rows in `06_HARVEST_MAP.md`): `security/vault.py` (Fernet + PBKDF2 600k today, moving to AES-256-GCM + Argon2id; scrypt + AES-GCM for the machine key), the data-folder lane, `turn_scope.py` / `turn_writes.py` (HomeBot per-turn PII scoping).

### Zone 2: Brain
- **Model slot.** Any local LLM, of any size, through one adapter interface (Ollama, llama.cpp, or any OpenAI-compatible local server). One file holds the model settings: name, address, context size, tool budget. v1 scattered these over three files and two ports.
- **Model profile** decides what a model can handle: context size, **tool budget** (how many tools it can see at once), and **thinking**. A 1B model might get 8 tools at a time, a 30B model 60. Parts bin: `model_catalog.py`, `model_profile.py`, `hardware_census.py`.
- **Thinking models.** Some models (qwen3.5) spend the whole reply budget thinking and answer nothing. The adapter sends `think: false` on answer calls unless the profile says the model needs thinking on. An empty reply is reported as empty ("The brain gave no answer"), never replaced by a canned line. (v1 lesson `d49d5b96`: the fix sits only in `api_server._ollama_chat`; `inference/ollama_backend.py`, which 06 harvests, has no `think` field.)
- **No rewriting the brain's sentences.** No filter, regex or backstop may change or replace what the brain said. What the bot changed is reported from the tool-call log (the `changes: true` calls that really ran), not guessed from the text. (v1 lesson: `integrate/chat.py` `guard_app_claims` replaced a real dashboard summary with "I have not changed anything in your apps.")
- **Tool loop.** One loop for chat, voice and routines. Parts bin: `brain_loop.py` + `brain_tools.py`. The model slot needs a runtime that supports tool calling (Ollama and OpenAI-compatible servers do; v1's llama.cpp adapter does not, per `06_HARVEST_MAP.md`).
- **Memory and knowledge index** over the data folder (Archivist runs it). Archivist is the one writer per index; everything else asks it, so learning never stops with "database is locked" (v1 NEXT_FIXES 7; the v1 writer retry `f9f3ad3e` is not proven live). When it reads (D227, `zone1/folders.py` `index_soon`): each fetched item as it is kept; a whole pass in the background, one at a time, when a build's knowledge fetch ends, a folder is linked, a library move ends, and at the first status read after the Core starts; and at a search, at most once a minute. `GET /v1/knowledge/index` and chat's `search_knowledge` (its `indexed` line) say the same numbers.
- Local only, always (standing rule). Only Toolsmith may use a cloud model. A runtime on another computer in the home counts as local when the owner adds it by its exact address (D28(19)); it gets handles only, never real values (D25: only on this computer).
- **Search by meaning** (D187, PROPOSED, not yet tested by the owner): the Core's own `zone2.embedder` (`zone2/embedder.py`, Ollama's `/api/embed` on this computer only) makes one vector per piece of the knowledge index, only from that index's own gated text (`zone1/meaning.py`, table `vectors` in `knowledge.db`). Search blends closeness in meaning with her words; off, absent or slow, it is word search. The vectors come from one background job, started when a file is indexed, a search finds pieces without one, or she turns it on; it stops at a batch the model can't do, and the Knowledge page says it is reading only while that job runs (D203). Off until she turns it on; its model downloads after its own Yes card, the same card as any model.
- Slots (D19): `zone2.runtime`, `zone2.embedder` (filled by the Core's own Ollama embedder, D187), `zone2.reranker`, `zone2.speech-in` and `zone2.speech-out` (built, D190: voice in the chat, through the Core's `/v1/voice/*` routes; what is heard is sent like typed chat); later `zone2.vision` (see "Zone providers").

### Zone 3: Bridge
- The only way out to the internet. It is open or closed, with a per-host allow list and a ledger of what went out.
- A package declares the hosts it needs. The owner sees them on the Yes card. Allowing them opens exactly those hosts for that package.
- Packages bind to 127.0.0.1 only. Opening a package to the home network is a separate owner choice. After start, Steward checks what really got published (02 "How the Core runs a package").
- **Toolsmith works in zone 3, with Drawbridge** (D32; see "Toolsmith's zone" below): it is the agent that touches the outside, so it never sees zone 1 or the Core's internals. It runs in its own process and can never change, skip or argue with Drawbridge's checks (`09_AGENT_SECURITY.md` section 3).
- **One decision point, kept by the Core.** Drawbridge runs one rules-only decision (`decide()`, no LLM) for every send. Providers enforce, watch or feed blocks; they never open anything. The Core's own in-process check and the built-in proxy always run, whatever is installed (D10, `zones/Z3_BRIDGE_PROVIDERS.md` sections 2 and 3).
- **Real devices: watch first, a Yes per change** (D22). A router, firewall or DNS-filter provider starts read-and-report; each change shows what changes and how to undo it, and needs its own Yes.
- Slots (D19): `zone3.bridge-enforcer`, `zone3.network-device`, `zone3.net-monitor`, `zone3.policy-feed` (see "Zone providers").
- **Packages around the proxy.** Native package processes use the proxy by cooperation; one caught connecting around it is stopped at once, with a card offering Start again or Remove (D26). **Docker packages run behind the Docker wall in the first release** (D30): a private network per package whose only way out is the Bridge proxy (`zones/Z3_BRIDGE_PROVIDERS.md` section 6.1). Some apps that expect open internet need extra allow steps. Docker Desktop downloads and builds a Docker app's parts itself, outside the Bridge, while the app installs; its install card names every place and her Yes allows it (D183). An enforcer's "held" is checked by the Core's own test connection, never taken on its word (D31(e)).
- **Main-router DNS and DHCP are never automated** (D31(f)); they are always the owner's own "Your turn" step.
- Parts bin: `zones/Z3_BRIDGE_PROVIDERS.md` section 6 (rows in `06_HARVEST_MAP.md`): `security/egress_doors.py`, `egress_ledger.py`, `box/assets/egress_proxy.py`, `security/bridge_guard.py`, the 127.0.0.1 compose fix (`improve/compose-local`), and for the Docker wall v1's compose checks (`integrate/run_here.py`) and proxy names (`box/jail.py`).

### Zone providers (D19 to D23; two kinds run today, D185)
Each zone has a small fixed contract kept by the Core, and slots that **provider** packages fill (`kind: "provider"`, `"provides": [{ "slot": "zone<N>.<slot>", "contract": 1 }]`, 02). Providers install like any package (D21) and plug in beside the Core's own parts, never in place of them. The first release ships one default provider per zone, built on the contract (D23): today's vault as `vault-store-local`, today's classifier as the default label pack, today's proxy as `core-proxy`.

**What runs today (D185, `core/puffpai_core/zone_providers/`):** a **labels provider** (`zone1.detector`, process form) and a **bridge provider** (`zone3.net-monitor`). Each is its own program the Core starts in a job (no token, no keys) and asks over stdin and stdout. `zone1.classify` runs the floor first and only adds a labels provider's hits (floor spans masked before it sees the text); `zone3.policy.decide` answers first and shows a bridge provider only a send it would allow, which it may only turn into a block, and only after the owner's own Yes (until then it watches and its would-have-blocked count is shown). Both are off until she turns each on (a PIN card), and only after the floor suite passed. Every other slot below is a contract only: NOT BUILT, nothing in the Core calls it (04, quick start 10).

| Zone | Slots | Details |
|---|---|---|
| 1 Vault | `zone1.detector`, `zone1.label-pack`, `zone1.retention`, `zone1.vault-store` (one active), `zone1.vault-unlock`, `zone1.vault-backup` | `zones/Z1_CLASSIFY_AND_LABEL.md`, `zones/Z1_VAULT_PROVIDERS.md` |
| 2 Brain | `zone2.runtime` (one active), `zone2.embedder` (one active), `zone2.reranker`, `zone2.speech-in`, `zone2.speech-out` (one each, D190); later `zone2.vision` | this doc, Zone 2 |
| 3 Bridge | `zone3.bridge-enforcer`, `zone3.network-device`, `zone3.net-monitor`, `zone3.policy-feed` | `zones/Z3_BRIDGE_PROVIDERS.md` |

- **The floor, in one line:** data encrypted at rest by the Core, nothing leaves without consent, keys never leave as text, the gate runs before Zone 2, only the owner grants, providers only narrow, never a lockout. The numbered list (X1 to X31: X1 to X20 from the zones, X21 to X31 the agent deny rules from `09_AGENT_SECURITY.md`) and its tests are in `zones/ZONES_TOGETHER.md` section 4; the slot table is section 1.
- **Core-only events.** Only the Core publishes `vault.*`, `egress.decision`, `consent.*` and `provider.*`. Providers return results to the Core and the Core publishes, so no provider can forge an unlock, a consent or an allow. Event fields: `zones/ZONES_TOGETHER.md` section 2.
- **Raw readers** see real values, so they get no network, no token and no keys (X13): `zone1.detector` (process form), `zone2.runtime` (while the vault is open, D25), `zone2.speech-in`, `zone2.speech-out` (D190), and later `zone2.vision` (D31(c)). Community raw readers stay off until the owner turns each one on (D28(4), D31(c)). Every other provider sees handles or ciphertext only.
- **Floor-level Yes cards need the PIN or Windows Hello** (D29): private data leaving, a change to a real device, installing a provider that reads raw data or needs admin, relaxing a label. Everyday Yes cards stay one tap. `needs.admin` is for Verified providers only (D31(d)).

### The seven agents (fixed, D4)
Generic jobs only. Nothing household-specific stays in the Core. **`09_AGENT_SECURITY.md` is part of this doc for the full access table** (every column: zone, keys, vault, folders, settings, network, tools, start and stop, what needs a Yes), the deny rules X21 to X31, and the checker and the checked. Short version:

| Agent | Zone | Job in v2 | Keys | Network | Model |
|---|---|---|---|---|---|
| **Concierge** | 2 Brain | The front desk. Every chat, voice and routine turn goes through it. It picks which packages' tools the brain needs this turn ("How the brain sees everything"). **One answer path** (v1 had two). It passes the brain's answer through unchanged (Zone 2). | none | 127.0.0.1 only | Local brain |
| **Steward** | 2 Brain | Runs packages: start, stop, restart, ports, Docker, Windows job objects, the Docker wall, raw readers walled off (detail below). The "systemd" of the bot. **Runs the smart-home and media packages; it does not hold their tokens**: a package's keys go from Archivist straight into that package's process at start, as a lease that ends when the package stops; before her PIN, only keys she ticked (D27, D33, D41, X21). | none; it borrows none itself | 127.0.0.1 only | No LLM |
| **Drawbridge** | 3 Bridge (in the Core process) | Checks every package before install and every `changes` action; runs the Bridge decision by rules only; writes the consent cards; appends its verdicts to the audit log; hides AI-instruction lines (detail below). Never goes out itself. | none | none | Rules decide; the local brain only words the cards, after the verdict |
| **Archivist** | 1 Vault | Vault, data folder, linked folders, knowledge index (the one writer), PII hold, the gate before Zone 2. **The only agent that holds keys and tokens**, Home Assistant and media included; it lends one as a lease (a handle, never the bytes), with her permission, and the Core adds it at the moment of use (D33, D41). | holds all | none | Local embedder + brain |
| **Majordomo** | 2 Brain | Routines, schedules, reminders, briefings. **Owns the Checklist**. | none | 127.0.0.1 only | Local brain |
| **Caretaker** | 2 Brain | Health checks, restarts what breaks (through Steward), flags updates (the Package Manager fetches them through the Bridge under `core:update`; Caretaker never goes out), marks rows `broken` with a plain reason, reruns the floor suite daily and after provider changes, and checks Drawbridge (`09` section 3). | none | 127.0.0.1 only | No LLM |
| **Toolsmith** | 3 Bridge (its own process) | Finds, installs, **adopts** and **makes** packages; reads READMEs; runs commands in the try folder through the Core; asks for a "Your turn" step when a human must act ("Toolsmith's zone" below). | none held; borrows its cloud model key from Archivist as a session lease handle, 3 hours at most (D35, D41) | internet only through the Bridge; never the home network | Local by default, cloud by owner choice (the only one) |

**Steward, in detail.** Every server and shell in its own job object, so a stop ends what it started even behind an exited `npm`. On Core start it starts again every package whose last state was running, one at a time, in the background; the owner can turn that off in `settings\`. No console windows on Windows (02). Starts raw-reader providers walled off (no network, no token, no keys; X13). Runs Docker packages behind the Docker wall: a private network per package, the Bridge proxy its only way out (D30). Stops a native package caught connecting around the proxy at once (D26). Stopping the Core stops every package it started (D18; v1 left them running, NEXT_FIXES 5). v1's Home Assistant job moves into a package. Steward never reads package data or the vault, and `spawn` gives it a handle to a package's keys, never the values. (v1 Steward "holds" the HA and media tokens, `agents/steward.py:3-4`; v1 actually reads them from a plain config file, `09` section 5.)

**Drawbridge, in detail.** Owns the Bridge: runs `decide()` (rules, no LLM) and the Core publishes `egress.decision`. Its verdicts come from fixed rules with closed reason codes; check requests carry no free text; a missing, failed or timed-out check is a no (X25, X26). Its built-in rules ship read-only in `core\`; the owner's policy in `settings\bridge\` is written only by the Core from her Yes; the audit log has one writer, the Core, with a hash chain (X14, X24). Hides AI-instruction lines found in READMEs, in every tool answer to the model. **Every `changes` call is reviewed without slowing everyday control:** a rules check under 50 ms; calls inside what she approved for that package pass with no card and are logged; a call outside that scope, a floor-level one (D29) or one it can't classify asks; a missing or broken check refuses at once with a plain message (`09` section 3, "Everyday changes"; X27). **Blocks only** hidden loaders (a large non-media encoded blob plus a runtime decoder plus an `eval` / `Function` / `document.write` / `innerHTML` sink; bundles, source maps, data-URL media and wasm pass), clearly hostile README text (the same text in a file under `docs/` stops too under Locked down, and asks her under Normal, D105), and a disk bound (4 GB; a note above 1 GB). **A tunnel tool in code** (ngrok, localtunnel, `cloudflared tunnel`) **asks her** on one plain card, under both of her settings, her Yes bound to those bytes, and with any block it is still a block (D117). **Code shaped like known malware** (encoded code unpacked and run, code downloaded and run, secrets read and sent out, a drop point with who-she-is details, a coin miner, start-up persistence, antivirus or firewall turned off; in Python, JavaScript, TypeScript, HTML and shell files) **asks her** the same way, with each file, line and a plain sentence on the card; install hooks (`package.json` install scripts, a busy `setup.py`) are a warn naming the script; and the Core scans what a try's install steps brought in (`.venv`, `node_modules`) the same way before the try's own code first runs (D197, `09` section 6), and what an install's setup brought in the same way before the app first starts (D198). After install, a daily check of each app's packages against the public known bad list (her Yes on its card) stops an app with a known malicious package and never deletes it, and the bypass watch ends a native try that goes around the Bridge (D198, `packages/safety.py`). **Never blocks** on size, `curl \| sh` or install lines (`git clone`, `make`, `sudo make install`), or a missing licence. (v1 `990484d5`, `c2b9633b`; gpredict was wrongly blocked before.) A scan stops known dangers; it is not a promise that an outside app is safe (`09` section 6).

**Archivist, in detail.** Holds every vault key and does every encryption (Zone 1). A loan is a lease (D41): one holder, one key, one purpose, its hosts and an end time. It ends at the first of a hand lock, the job or build finishing, the package stopping, or 3 hours; the idle lock does not end it (X22). A key is decrypted in memory only while its lease is live. Honest: during a lease, and whenever the vault is open, a program running as her Windows user can read Core memory (`09` section 3). The three ways a key reaches its use are X5's: injection into an approved package at start, a lease to its holder, or a per-action hand-off to a device provider. Runs the gate before Zone 2 and publishes `data.labeled` and `data.wiped` (zone providers). Never goes online.

### Toolsmith's zone
The owner: "Toolsmith shouldn't have access to the internal parts, as it's the agent that touches the outside." So Toolsmith works in zone 3 and never sees zone 1 or the Core's internals. This is v1 code already built and tested (`security/toolsmith_zone.py`, 765 lines, `tests/test_toolsmith_zone.py`; commits `4f32cd74`, `34749477`, `0a769a06`), not a new layer.
- **One allow list:** the try folder (`packages\<id>`, or a linked folder's `.buildbot\`), its own scratch folder (`logs\toolsmith\<id>\scratch`, exactly that one and never through a link, where its `/tmp` and `%TEMP%` point; D70), and read-only toolchain caches. Its server logs are read through `server_log`, not as files (D70).
- **One deny list, even with her Yes:** the bot's state (`registry.db`, `settings\`, `checklist.json`), the vault, the data folder and linked folders (other than a linked package's own folder), the Core's code, other packages' folders, `~/.ssh` and similar key folders, browser profiles, startup items, personal folders, the Docker engine socket (never mounted), `--privileged` and `pid: host`.
- **Checked in every Toolsmith tool:** `run`, `start_server`, `stop_server`, the file tools, every compose file it runs, `write_file`, `server_log`, `install_program`, and every restart. Harvest `zone_for` `:271`, `command_check` `:496`, `compose_refusal` `:594`, `folder_problem` `:307`.
- **No shell (D60, D61).** The broker starts one program and its arguments directly (`{program, args, cwd}`), never through bash, cmd or PowerShell. The program is matched by the file it resolves to, against an allowlist: the try's own `.venv` python and `python -m pip` (a venv the Core made), node, npm and npx (run as node with npm's own script, never a `.cmd` file), `docker compose` behind the Docker wall, and programs from a download Drawbridge checked. Inline code (`python -c`, `node -e`) is refused. Anything else comes back as "not run" and becomes a "Your turn" step or a Yes card. File work (read, list, copy, move, make folder, delete) is Core tools inside the try folder, which never follow a link out. A try stops only what it started, through `stop_server`. The environment the broker builds has no `PUFFPAI_*` names (`shell_env` `:709`).
- **Packages' setup programs off (D194).** In a try and in every installed package's setup, start and health (`steward/install_scripts.py`, applied in `jobs.Job.spawn`): npm runs no install scripts, npx and `npm exec` run only what the app installed, pip installs only wheels (the app's own folder still builds). Each tool is known by the program's own name (bare `npm`, `npm.cmd`, `node <npm-cli.js>`, `pip`, `python -m pip`), npm's own abbreviations of its options are read, and uv, bun, poetry, pipx, pdm, hatch, pipenv and conda are refused; in a Docker box the same variables are set inside the box. A try that needs one asks with `npm rebuild <names>` or `--no-binary <names>`; the Core raises ONE card for the try naming exactly those packages, the try waits in place, and her Yes lets only those run, only in that try. The Core writes her Yes into the manifest (`setup_programs`), so the install runs the same ones and its card says she allowed them (`toolsmith_host/setup_programs.py`, `packages/plan_cover.py`).
- **The owner's name is never sent to the model.** Her account name is replaced with "you" in everything sent, and put back in what comes back (`scrub` `:671`, `unscrub` `:688`).
- **Checked twice (PROPOSED, `09_AGENT_SECURITY.md` sections 2 and 3):** Toolsmith runs as its own process with a Toolsmith token that opens only its own Core API routes (no route to `settings\`, the Bridge policy, consent, providers or the audit log). The Core's exec broker spawns every command it asks for, with an environment the Core builds, and re-runs the deny checks; "Your turn" steps Toolsmith raises pass the same checks. The deny list is built fail-closed: a place that can't be read refuses everything (v1 drops it, `09` section 5). The Package Manager, not Toolsmith, calls Drawbridge, and installs only what was checked at that exact tree hash (X23, X24).
- **Keys:** Toolsmith holds none. Its cloud model key is held by Archivist and lent as a session lease (D41: ends on a hand lock, when the build finishes, or after 3 hours); Toolsmith gets a handle, and the Core adds the key to each call. A `zone3.toolsmith-model` adapter gets no network, token, keys or proxy variables; the Core adds the key and sends only to its declared hosts (D35, X29).
- **Honest limit:** native scripts Toolsmith runs still run as her Windows user, the same user as the Core. They could read her files, edit the Bridge policy, the audit log and `core\`, and open the Core process to read its memory (leased key bytes included) or load code into it. The lists stop Toolsmith's own tools and the broker (the allowlist decides which program starts, not what a script file, an npm package script or something `npx` fetches then does); they do not sandbox the scripts. The Core detects edits to the policy, the log and the release files (`09` section 3); it does not prevent them. So tries run in Docker behind the wall whenever the app has a Docker path (D30), a native try says "runs as you" on the Yes card, and leases last 3 hours at most (D41). **D193 (PROPOSED, built, run once on Docker Desktop 29.6.2):** when a Docker engine answers while the plan is made, a found Python or Node.js app's native try runs in a Docker box instead (`zone3/toolsmith_host/try_box.py`): only its folder mounted, an internal network whose one way out is a gate to the Bridge proxy with the try's credential, `cap_drop ALL`, `no-new-privileges`, user 1000, a process and memory limit, pinned official images. Every check above still runs first, on the host line. The card says per app which of the two is true; a try whose card said box does not run at all without Docker. **D199 (PROPOSED):** an app tried in a box is installed to run in one (`zone3/box_app.py`, the same `try_box.Box`): its setup (D196's pinned replay), its start, its health command and its MCP server over stdio all run in a box with the try's limits, seeing only its own folder (its `.buildbot` read-only) and its data folder, and it does not start at all without Docker ("Start Docker to run this app."). An app tried as a program here still runs as her once installed; its install card says which. A made app is not boxed. A separate limited Windows account (N7, `07`) or AppContainer is later.

**Extra agents** install as `agent` packages. An extra agent has a name, a job, the intents it handles and a declared scope. It lives in Zone 2 as a package process. It can never hold or borrow a key, use a cloud model, or call vault or Core-state routes (X30). Drawbridge reviews its `changes` actions like any other. In v1 the roster is a hard-coded tuple, and the scopes are a closed enum. In v2 the seven fixed agents are built in, and the Registry adds the rest.

### Registry: the single list of everything
One store, one row per installed package, and every consumer reads it:
- the **brain** (which tools exist),
- the **Desktop** (what goes in the tray, which pages exist),
- **Drawbridge** (what each package may do),
- **Caretaker** (what to health-check),
- the **wizard** and **Toolsmith** (what's already here, before searching),
- outside AIs, through the Core MCP server (`list_apps`: names and one line each, D184).

v1 has five separate lists of "installed things" (`installed.py`, `app_registry.py`, `skills.py`, `finding/install.py`, `mcp_client.py`) and three routing maps. In v2 there is one.

Row shape (modeled on HomeBot's `capability_registry.py`, which got this right):
```
id, kind, name, version, description
origin:   core | store:verified | store:community | github:<url> | local:<path> | adopted:<url> | made
status:   installing | running | stopped | needs_you | broken | removed
health:   { ok, checked_at, reason }          # probed by Caretaker, never declared
abilities:[ { tool: "<pkg>.<name>", description, changes: bool, needs_yes: bool } ]
ui:       { pages: [...], tray: [...], widgets: [...] }
needs:    { packages, hosts, install_hosts, keys, hardware, brain }   # copied from puffpai.json
port:     assigned by the Core at start (not declared by the package)
built_with: the model Toolsmith used (local model name or cloud model id)   # adopted and made packages only
provides: [ { slot, contract } ]               # providers only (02)
reads:    raw | gated | ciphertext | none      # providers only
floor:    { suite: pass | fail, checked_at }   # providers only; run after each install and update (D185); fail where no suite exists
taint:    [ labels the Core delivered to this package ]   # for egress.request.carries
data_dir, installed_at, yes_record
```
A row's `health` is always probed, never trusted from the manifest, so the brain and the tray never offer something that's down. A `validate()` check fails when a row claims a tool its MCP server doesn't expose. This is the same honesty test HomeBot has (`capability_registry.validate`).
`built_with` lets the owner see which jobs were built on the local model, and lets Toolsmith offer "Check all again" after she switches it to cloud (03 Part 5; v1 `895fdc5b`).

### The owner's own programs (PROPOSED, D16, D138, not tested by the owner)
Programs already on her computer have no `puffpai.json`, so they are a Core feature, not packages. They live in one list, `programs.json` in the bot's folder (D138, as v1), not in the Registry. The brain still sees them automatically: `list_installed` and the installed list in its prompt show them as `kind: program` and `kind: desktop` rows, and `run_command`'s description names them. Code: `zone2/programs.py`, `zone2/program_help.py`; routes `/v1/programs` (paired device only); the "A program on this computer" tile on the Developer page.
- **Command-line programs.** Added once by full path or by a name on PATH. Their `--help` is read once (10 s, no shell; for git, docker and npm also up to 25 subcommand helps). Shells and interpreters are never run for help. The brain runs them with `run_command`, not a tool of their own (D138): a plain call (no shell features) is an argument list by full path, never a shell, with a Yes per call that shows the argument list, or no card if she set "Always allow" for that program and is chatting from her own paired device (D16). Every run writes an `own_program_run` audit line, or does not run; the line holds names and a count, never the arguments (X14). Anything with shell features is an ordinary `run_command` and asks. A Windows batch file runs only through `cmd.exe`, a shell, so it is never a plain call and Always allow can't be on for it. Always allow and `open_yes` carry a seal under the machine key (X10); a list that fails it asks again.
- **Look at this computer** (D208). Nothing on this computer is read until she presses it (`GET /v1/programs/look`, `programs.look`): the Start Menu's shortcuts (Windows; only those whose own bytes say plainly which program file they start, and then that file is the row, never the shortcut, and its arguments are not kept), `/Applications` (Mac) or the app menu's `.desktop` files (Linux), and a closed list of well-known tool names on PATH (`zone2/data/look_tools.json`; real program files only, never a batch file). It runs nothing, never reaches the network, leaves out uninstallers, installers, help, web links, shells, script hosts, interpreters and remote tools (`zone2/data/look_hosts.json`, by file name and by the version resource's own names) and the bot's own folders and vault, and stops at 400 rows or 4 seconds (the clock read per file). A program name must pass the name rule (`programs.name_problem`: the owner-text screen, 40 characters, 5 words, plain characters, one alphabet per word, no brain tool's name, no look-alike of a name on her list); a found name that fails is flagged and added only under a name she types. The manual add uses the same rule, keeps a typed `.lnk` as the program it plainly starts, and refuses a program in the bot's own folders or a vault. Every name the brain or an error gets goes through `programs.shown_name`. The rows go to the page only (the audit line holds a count; the brain never sees them); she ticks rows and each one is added with its own `POST /v1/programs`. Only on this computer itself, never through the home-network listener.
- **What chat says about her computer** (D207). The brain's prompt says every turn that it sees only the programs on her list (by name, a flagged name as "a program you added") and points her to Look at this computer; `/programs` says the same with no model (the terminal asks its Core, `GET /v1/programs/said`).
- **What chat says about builds** (D213, D215). While a build is open, the prompt and `list_installed` carry Core facts from the build store (read only), and her goal only when the record says she set it (`goal_by`, NOT WIRED yet at the places that make builds) and it holds no address; never a found app's name or any other internet text; `/builds` shows the names to her on their own lines. The claim guard's patterns are as on base; the Core's own status sentences pass only when repeated whole, and when it fires during a build it answers with the Core's status.
- **A file that can run as code** (D208). `open_in_program` asks every time, on its own card, before it opens a script, program, shortcut or macro file in any program (`programs.CODE_EXTS`); in the file's own app such files stay refused.
- **Desktop programs** (Windows shortcuts and programs, Mac `.app`, Linux `.desktop`). Open starts the program in its own window. `open_in_program` opens a file from her folders in one and asks once per program, and is offered only on a bot with a desktop program added. With no file it starts the program on its own ("open Proton Mail", D234): its own Yes the first time per program, which never covers opening a file in it. Her exact name for a program wins, then a loose name, then a file name; a tie starts nothing and asks which. The card names the program's file, and the Yes counts for that file only. A command shell, interpreter or terminal asks every time. `default` (the file's own app) is one Yes shared by every file.
- A desktop app that Toolsmith installs is different: it is an ordinary `app` package with `ui.open` (02 "Field reference").

### The owner's own code folder (PROPOSED)
The Add page's "A folder of my code" calls `add(<folder>, link=true)`: the same Package Manager path as `puffpai add <folder> --link` (02, 04), made an owner feature. The folder runs in place and is read like a download. Full paths only. Refused for the vault, the bot's state, the data folder, system folders, a whole drive and BuildBot's own code. When the folder has no `puffpai.json`, Toolsmith writes one into `<folder>\.buildbot\`, never into her folder's root, and keeps its own try files there too. Remove never deletes her folder. Parts bin: `build/apps.py` `local_folder_problem` `:743`, `_data_folder_refusal` `:778`, `_own_code_refusal` `:836`; `toolsmith_run.own_files` `:186`.

### People (D12)
A small shared list: `{ id, name, emoji, role: adult | child }`, kept by the Core and read through the Core API `people` route. The current speaker is passed in each tool call's context, so a package knows who "me" is. Apps never keep their own people list. Child profiles (what a child may use) come later.

### Bus
How agents talk: one envelope (`intent, payload, requester, budget, changes, id`). A `changes: true` envelope goes through Drawbridge, and no reviewer means deny. **One bus per bot, built once.** v1 builds the agent team (and its bus) at three call sites (`api_server.py`, `routines.py`, `cli.py`). Parts bin: `agents/bus.py`, `envelope.py`, `base.py`.
On top of the envelope, two typed forms (PROPOSED, `zones/ZONES_TOGETHER.md` section 2): an **event** (fire and forget) and a **check** (asks and waits, with a deadline; **no reply by the deadline = the safe answer**). Payloads are schema-locked: ids, enums, counts, hashes and fixed reason codes, never values or free text; a key-shaped string drops the message. **Namespaces have owners:** only the Core publishes `vault.*`, `egress.decision`, `consent.*` and `provider.*`. Packages and providers see only what their token grants.

### Package Manager
Every way of adding something ends in the same call:
```
add(source, link=false)   source = folder path | git URL | store id | "adopt <app URL>"
                          link=true runs a folder in place (her own code, "The owner's own code folder")
  1. fetch into a staging folder
  2. validate puffpai.json            (the "Works on PuffPAI" checks, 02_PACKAGE_CONTRACT.md)
  3. Drawbridge check                 (code scan, hosts, keys, README AI-instruction lines)
  4. ONE Yes card                     (what it is, what it needs, hosts, keys, Checklist steps)
  5. install in place: the staging folder IS packages/<id> (never moved; venvs and compose paths break when moved),
     run setup, raise Checklist steps if any
  6. Steward starts it; Caretaker health-checks it
  7. Registry row written -> brain, tray, Drawbridge, Caretaker all see it at once
remove(id)     reverse order; the owner chooses whether to keep the package's data; a linked folder is never deleted
update(id)     fetch (through the Bridge under core:update), re-check, show what changed, Yes, swap, keep data
```
The GUI Add page, the CLI (`puffpai add`), chat ("add this repo"), the wizard and Toolsmith all call this. There is no second install path.

### Checklist ("Your turn")
A Core primitive, because v1 has no general way to ask a human for a step (only one-off strings).
```
step: { id, package, title, why,
        kind: run_command | open_url | enter_secret | plug_in | confirm,
        shell: powershell | cmd | bash,                   # Windows first: powershell
        text: "winget install -e --id Docker.DockerDesktop",  # with a Copy button
        admin: false,                                     # true adds "Run as administrator" (UAC)
        get_it, key,                                      # for enter_secret: where to get it, vault name
        check: { command | url | file },                  # optional: how the bot verifies it's done
        blocks: [tool ids or install stage] }             # package + blocks are filled in by the Core
```
The canonical field list lives in `02_PACKAGE_CONTRACT.md` ("Setup steps").
- It shows as a card in the Desktop and in the CLI, with Copy, Done and Skip buttons (plus "Run as administrator" when `admin` is true).
- Toolsmith **pauses in place** while a step is open, and resumes when it's done (v1 burned candidates instead). The `check`, when present, confirms the step really happened.
- `enter_secret` steps open a vault field. The secret never passes through chat.
- Any package or agent can raise a step. Majordomo keeps the list.

### Core API and Core MCP server
- **Core API**: versioned HTTP (`/v1/...`) on 127.0.0.1 (and for a paired browser on her home network, once she turns it on: D130, D168, under "The home network" below). Groups: `registry`, `packages`, `chat`, `vault` (owner routes, `zones/Z1_VAULT_PROVIDERS.md` section 8: `status`, `unlock`, `lock`, `recover`, `pin`, `recovery-code`, `ways-in`, `ways-in/{id}` delete (never the recovery code or the last way in, X3), `secrets/{name}` write and delete only, `store/move`, `backup`; no route ever returns a secret value), `bridge`, `providers` (`GET /v1/providers`, `PUT /v1/providers/{slot}`), `consent` (list, revoke, and `POST /v1/consent/{id}/answer`, how the owner answers a Core Yes card: from a paired device only, never an API key or a package token; floor-level cards also need the PIN or Windows Hello, D29, and a tap on one is refused. No route lets a program grant on its own), `audit` (read only, values-free), `checklist`, `events` (stream, filtered by the caller's token grant), `model` (the owner's model-slot settings), `wizard`, `settings` (active Desktop `PUT /v1/settings/ui`, avatar `PUT /v1/settings/avatar`, Bridge posture), `notify` (a package asks the Core to tell the owner something: Desktop card, sound, later phone), `brain` (`POST /v1/brain/chat`: packages ask the local model for text or image reading, never calling the model server directly), `theme` (look tokens so package pages can match the Desktop), `people` (`GET /v1/people`, D12; packages read it with their token, 02). A paired device or an API key is required. Every UI, including the default Desktop, uses only this API. Described in one OpenAPI file, so any AI or developer can read it.
- **Core MCP server** (new in v2; D11, D184; built and tested in code and by a real stdio client against a test bot, not yet tested by the owner): `puffpai mcp`, a stdio MCP server that Claude Desktop, an AI in a code editor or any MCP client starts. **It is off by default**, and read-only. Settings, Outside AI apps (or `puffpai mcp --setup`) raises a floor-level card (her PIN, D29) that says plainly: the app can ask the bot questions and search its public library; what it reads goes to that app, and leaves the computer if that app uses a company's model; it cannot change anything, read the vault or see logs without asking each time. Only her Yes makes the outside-AI token (`ppo_`, its own access level `outside_ai` and `Caller.kind`), kept in `settings\outside_ai.key` beside `terminal.json`; the setup she pastes names the program and the bot's folder, never the token. Off takes the token, the file and her Yes back at once. `puffpai mcp` holds no power: it forwards each call to the running Core on 127.0.0.1 with that token (never the terminal key, an owner key or a proxy), and says one plain sentence when it is off or the bot is not running. Four tools, four routes (`/v1/outside-ai/...`), which no other credential opens and outside which the token opens nothing: `ask_bot` (one turn of the routine turn's read-only copy of the brain, narrowed to `list_installed` and a public-only `search_knowledge`, never real held values; the answer in the locked form, X6), `search_library` (only text the Core's own fetch wrote, checked against its record of the bytes; never her files), `list_apps` (names and one line), `read_logs` (the last lines of the audit record, after her Yes with her PIN on a card for that one request, once). Every call is written to the audit record (`actor: outside_ai`) before anything is read, and at most 20 a minute, one `ask_bot` at a time. Not built yet: the Checklist, proposing an `add`, or any tool that changes something. It is the owner's own choice, not a built-in agent (D11).
- v1 has one 14,000-line `api_server.py` mixing base and feature routes. In v2 the Core API holds base routes only. Feature routes belong to the package that owns the feature.

### Core start (PROPOSED)
First (D247, built): a bot that a newer build last ran is refused before anything starts (`buildmark.check`, from the bot's `settings\build.json`), and this build is recorded there (`buildmark.record`). At every start the Core runs a fast self-test of the floor items it owns (`core.selftest`; includes the cipher known-answer test). If one fails, the Core starts in **safe mode**: vault locked, Bridge closed, Toolsmith paused, chat on the local brain, one plain card that says why. Never a dead end: the PIN and the recovery code always work in safe mode (`zones/ZONES_TOGETHER.md` section 4, Q5 there).

## How the brain sees everything (any size model)

Requirement: "once a model is picked, it has access to the bot itself and all the tools, skills and apps the owner adds" (the owner). A 1B model can't read 300 tool descriptions. So:

1. **Always present** (every turn): a small set of core tools: `list_installed`, `open_package(id)`, `search_knowledge`, `checklist_add`, `ask_toolsmith` (not on a turn about connecting something she has, D229), `run_command` (D138, PROPOSED, not tested by the owner: one command after one Yes, in `zone2/commands.py`; the card shows the exact command and folder; it runs as her, outside the Bridge, the same as the Developer shell), plus any package abilities the owner pinned, `read_pinned` on a bot with a document pinned (D125), and `skill_view` on a bot with a skill installed (D149, PROPOSED, not tested by the owner: the prompt lists each skill by name and one line, and the tool reads that package's own `SKILL.md`).
2. **Concierge picks the rest per turn.** It matches the request against Registry descriptions (a local embedding search, cheap) and loads the top packages' tools, up to the model profile's **tool budget**.
3. **`open_package(id)`** lets the brain pull in any other package's tools mid-turn when it decides it needs them.
4. **Skills** load the same way (name and one line always visible; full text on demand), which is the agentskills pattern v1 already uses.
5. **Apps without an MCP server** (adopted outside apps) still get two generic abilities from the Core: `read_app(id)` (read its page through the local browser; v1's page reader, now proven on Windows) and `open_app(id)`. `read_app` on a stopped package asks once (the same Yes as "start"), then Steward starts it. A shown address never carries a sign-in. (v1 `7fca4f2f`, `8364d899`.) Later options: Toolsmith writes a small MCP adapter for the app's API, or the Core turns the app's own OpenAPI file into tools (`use_app_api`, 03 "Later option").
6. **Her own programs** appear as `kind: program` and `kind: desktop` rows ("The owner's own programs") and reach the brain through `run_command` and `open_in_program` (D16, D138, PROPOSED).
7. **Stopping a build from chat** (D216, PROPOSED): `stop_build` is offered while a build is open, or when her words are about stopping or a build. It never stops anything by itself: for one build it raises ONE Yes card the Core writes ("Stop this build?", her goal, when it was planned or started, its jobs, D212's words on what stops and what stays, and one fixed line on why it asks), and only her Yes on that card calls D212's `stop_by_owner` for exactly that build (`zone2/building.py`, `wiring.stop_build`). D230: her own words pick the build by its goal, in code ("stop the comfyui build" raises the card of the build whose goal is "Connect my ComfyUI"); with several builds and words that fit none or more than one, it asks her which, by each build's goal (her own typed goal, else when it started), never by a code alone. The brain hears Core facts only. A turn with no `stop_build` (a routine's, an outside AI's) is told only how to stop one by hand.
8. **How to do anything on the Developer page** (D235, PROPOSED): `how_do_i` is offered when her words ask how or where, or name a Developer thing. It picks the entry of ONE table (`zone2/howto.py`) from her words, in code, and answers with the exact steps by hand and, when a chat tool does it (`connect_thing`, `add_tool_server`, `run_command`, `ask_toolsmith`), how to ask chat for it. Anything with a key or a PIN is done on the page, never in chat.

Result: install anything, and the brain can use it on the next turn, with no prompt editing and no core edit, on any model size.

## How the UI works (D3)

- The **Desktop** is a `ui` package. It reads the Registry through the Core API and draws the tray, pages, widgets and the active avatar from it. Nothing in the Desktop is hard-coded per app. (v1's `menuAside.ts`, `surfaceMap.ts` and the `AppName` union go away.)
- A package adds UI three ways, all declared in `puffpai.json`:
  - **page**: a screen the package serves itself (its own process, or static files the Core serves). The Desktop loads it through the Core's separate pages address (`<id>.localhost:8422`, the package's own origin (D53)), where it has only its own package's rights and never the owner's login (D49; `02`, "How the Core runs a package"). Pages from packages built for PuffPAI show inside the Desktop frame (D13).
  - **tray item**: an icon + label that opens a page, an app or an action.
  - **widget**: a small card for the Desktop home, rendered from a URL the package serves, or from a standard widget type (list, number, image, feed).
- **Outside apps** (adopted) open in the owner's real browser, in a new tab (standing rule). Their tray item just says Open. A desktop app (`ui.open`, 02) says Open, "Opens in its own window". On Home (PROPOSED, D82) an outside app gets a tile with its name, icon and Open (a new tab), never its page inside (D83).
- **Her layout** (pin, hide, move, rename on the home page and tray) is the Desktop package's own data, one file (`data\<ui-id>\layout.json`). The Desktop's MCP tool `arrange` lets the brain change it ("put WorldMonitor first"). As built: the file is `data\desktop\layout.json` (`core/puffpai_core/layout.py`), and the brain changes it with the Core tool `arrange_home` (PROPOSED, D82). Home always has Your apps, one launcher per installed app, on every look; an app's own page gets its own tile when she puts it there (Arrange, Apps, or chat: "put World Monitor on my dashboard") or picks "Apps on Home: their pages". Parts bin: `dashboard_widgets.py` `get_layout` `:754`, `save_layout` `:776`, `arrange` `:842`.
- **The Desktop's address (D79)**: `http://puffpai.localhost:8420`. The Desktop is served, and its `puffpai_device` cookie (`puffpai_device_<port>` for a bot not on 8420, D129) set (host-only) and read, only when `Host` is exactly `puffpai.localhost:<the Core's port>`; `127.0.0.1:8420` and `localhost:8420` only send her browser there (no cookie set or read) and refuse pairing. Programs keep calling `127.0.0.1` with bearer tokens. Her browser login has two halves: the cookie, and a second secret pairing returns in its JSON body, which the Desktop keeps in its own origin's localStorage and sends as `X-PuffPAI-Device` on every call (its event streams too). Cookies are not split by port but localStorage is, so an outside app that sends her browser to `puffpai.localhost:<its own port>` can get the cookie but never the second half; a cookie without it is no cookie, the one-tap Yes included. At worst such an app overwrites the cookie and she pairs again. Each `puffpai_device` cookie in a request is checked, never only the first; the package id `puffpai` is reserved; both listeners refuse any other `Host` (421, DNS rebinding).
- **The home network (D130, built, not yet tested by her)**: off by default (`DEFAULT_ON` in `api/network.py`, D168, the owner's decision 11-11, which replaced D130's on); she turns it on in one step (Settings, Your home network, with the consent line beside the switch, or `puffpai network on`) and off the same way, and a saved choice wins either way, per bot in `settings\network.json`. Setup gives no code for another device while it is off, only one line on where to turn it on. Off means no listener and no socket. It stays open in safe mode, so a bot with no screen can still be reached (never a dead end); the routes keep their own safe-mode answers. If it can't bind, the Core still starts and says so. On Windows the first listen can show a firewall prompt; BuildBot changes no firewall setting. On means one more listener on the bot's Core port + 3, beside the two on 127.0.0.1, which do not change. A device there must be a home-network or link-local peer (the socket's own, no forwarded header), and name this computer's own home-network address, `<hostname>` or `<hostname>.local` in `Host` (else 421). An unpaired device gets a pair screen and no data. It types a code made on this computer (`puffpai pair`, which also prints the address, or Settings; 12 characters, one use, 10 minutes), with a limit on wrong tries, and gets the same two halves as D79, with the cookie host-only on that address and named for that port, so two bots on one address stay apart. A paired browser's two halves count there, and (D147, PROPOSED, built and tested in code, not yet tested by her) a key made with `puffpai apikey` counts on `/openai/v1` and `/ollama/api` and nowhere else, so a program on another computer can use the bot. It needs no cookie and a cookie beside it is not read. A turn there is the same full turn as on this computer: the bot's tools, her persona, her pinned documents and knowledge, and real values while the vault is open. The one difference in what a turn can reach: on another computer a key's conversations are its own, so it can't name her chat, and on this computer it can. At most 8 such turns run at once (`KEY_TURNS`, so the pair screen and paired devices keep workers), with a plain 429 over that. On those routes a wrong key or any other key gets one refusal and counts with wrong pairing codes; on any other route every key gets that refusal, not counted. Owner keys, package tokens, Toolsmith tokens and the terminal key are refused on every route. Past that a paired device gets everything the owner gets on this computer, the vault, keys, floor-level Yes, the command line and shutdown included (the owner's decision for now; roles come later). What must happen on a screen differs: a file comes to that browser as a download, the window is `/window/` in that browser, and the command line is the Developer page's. Each package page has its own port (19100 and up, 100 per bot), so its own origin and localStorage, and needs a page pass: an HttpOnly cookie for that one package, signed with that device's binding. Adopted apps and tries stay on this computer and say so. There is no TLS: anyone watching the network can see PINs, keys, the code and the login, and act as that device, the command line included. That is the owner's choice for now. A file comes from the device she is at through the browser's own file input (D134, built, not yet tested by her): `POST /v1/knowledge/upload` saves it in her data folder's `uploads` folder, at most 50 MB, under the same check as a pinned file, no client path ever used, and a second upload of one name replaces the first. Pin and Send to... work on that copy. There is no sync: she sends it again to bring back her changes.
- **Replace the whole UI**: install another `ui` package and pick it (`PUT /v1/settings/ui`). The active UI is served at the Core's root address; a static `ui` package is served by the Core, a `ui` package with its own process is forwarded like any page. A kiosk UI, a phone UI or a voice-only UI are all just `ui` packages over the same API.
- **Avatars** are `avatar` packages (a `.glb` + optional voice + name). The Desktop shows the active one. v1 allows only one uploaded `custom.glb`.

## Where things live (Windows first)

```
%LOCALAPPDATA%\PuffPAI\<bot-name>\        one folder per bot (v1's shared state folder caused collisions); <bot-name> comes from PUFFPAI_BOT, default buildbot
  core\                Core code, read-only at runtime, replaced on update
  packages\<id>\       each package's files, as installed
  data\<id>\           each package's own data (the only place it may write)
  registry.db          the Registry
  settings\            owner choices: model, Bridge, Toolsmith's model, active Desktop/avatar, wizard progress
  vault\               Zone 1
  checklist.json       open "Your turn" steps
  logs\                one log per package + core.log
<owner's data folder>  chosen in the wizard; owner data, and knowledge downloads unless the next line is set
<a folder she chose>\knowledge\   books and downloads, when she keeps them apart (D103, settings\folders.json "knowledge")
<linked folders>       indexed in place, never copied
```
- **The bot's name** picks the folder: `PUFFPAI_BOT` (default `buildbot`). Tests and developers may point the Core at another whole folder with `PUFFPAI_STATE`.
- **A new bot always gets a new folder.** The installer never reuses or moves an old bot's folder (v1 moved one and failed on its ACLs).
- **Removing a bot deletes only its own folder.** Nothing outside it is shared between bots, so nothing else is deleted (v1's remover could delete shared `box` and `apps` folders and Credential Manager entries; NEXT_FIXES 2, 2b, 3).
- Every installer run keeps `install-log.txt` and waits for Enter when it stops on an error (v1 `39ad954b`).

## What the Core does NOT do

- No app logic, no feature routes, no per-app parsers, no per-app nav.
- No Home Assistant, media, household, weather, maps or voice hardware. Those are packages (in a public HomeBot bundle, D8).
- No search-source tuning for particular goals (v1's SpaceBot/WorldNews special cases). Finding things is Toolsmith's job, and its search sources are themselves data.
- No second install path, no second registry, no second answer path, no second bus.
- No choice of storage backend, detector, unlock device, enforcer, router or feed beyond the floor. Those are providers. (Ciphers and KDFs stay Core code from a vetted list, `zones/Z1_VAULT_PROVIDERS.md` section 2.)

## Size budget

v1 is 240,461 lines of Python in `src/puffpai` (399 files). The v2 Core target is **small enough for a frontier model to read whole in one sitting**. That's a goal to measure against, not a promise. Everything over the budget must justify itself or move into a package.

## What changes from v1, and why

| v1 today (recon evidence) | v2 | Why |
|---|---|---|
| App logic hand-written in core; manifest is words only | Package brings its own process; abilities over MCP | Anyone can build a real app without core edits |
| 5 lists of installed things, 3 routing maps | One Registry | Brain, UI, Drawbridge and Caretaker never disagree |
| Chat bypasses the agent team; team and bus built at 3 call sites | Concierge handles every turn; one bus | One answer path |
| Model settings in 3 files, ports 11434 and 11435 hard-coded | One model slot + profile with a tool budget | Any model size really works |
| Tray/nav hard-coded to five apps | Desktop draws everything from the Registry; the UI is swappable | Custom UIs, pages and avatars |
| No human checklist | Checklist primitive; Toolsmith pauses in place | "Open PowerShell and run this" |
| Outside apps live in a separate side list | Toolsmith **adopts** them into packages | One kind of thing to manage |
| Two wizard engines | Wizard is a package with data-defined steps | Bundles customize the wizard |
| 14k-line `api_server.py` | Small versioned Core API + OpenAPI file + Core MCP server | Readable by people and AIs |
| Docs drift from code; legacy layers unmarked | `AGENTS.md` + templates + `puffpai check` as the contract | "Exactly what I need to do" |

Next: `02_PACKAGE_CONTRACT.md` (what a package must be), `03_WIZARD_AND_TOOLSMITH.md`, `04_DEVELOPERS.md`, `05_FIVE_APPS_AS_PACKAGES.md`, `06_HARVEST_MAP.md`.
