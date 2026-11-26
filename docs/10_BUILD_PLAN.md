# Build plan: the first testable v2 build (one week)

Status: started 2026-10-21 (D37). Windows only (D38). No line cap, no bloat (D39). Glossary locked (D40).
Owner of this plan: the BuildBotv2 architecture chat (orchestrator). Lanes are agents; each works on its own branch in its own worktree and is merged by the orchestrator.

## What "done" means this week (the owner's test)

On a Windows PC, from a fresh clone:
1. **Install.** `install.ps1` sets up Python, the Core and its packages. One command, with plain output.
2. **Wizard.** It runs in the browser Desktop and in the terminal (`puffpai setup`), from the same step definitions (D36f). It scans the device, picks a local model (Ollama), sets the PIN, recovery code and data folder, sets the Bridge posture, picks Toolsmith's model (local, or a frontier provider, D35), asks the goal, shows one plan, and takes one Yes.
3. **FreshTable** works as a real package: its own process, its page in the Desktop, tray item, MCP tools. **"Put milk on the shopping list" in chat adds milk**, which v1 can't do.
4. **Toolsmith adopts one GitHub app** for the goal (WorldMonitor is the known-good case), writes its `puffpai.json`, installs it through the Package Manager, and the brain summarizes it with `read_app`.
5. **Her own page and avatar**: dropping a `page` package and an `avatar` package in makes them appear with no Core edit.
6. **"Your turn"**: one Checklist step (e.g. install Docker Desktop) shows with Copy and Done, and Toolsmith resumes after it.
7. **`puffpai check`** passes FreshTable at Level 3.
8. **Acceptance tests PB-001 to PB-005** (D36) pass in both wizard renderers where they apply.
9. **Floor tests** for the deny rules in `09_AGENT_SECURITY.md` and the X list pass.

Not in this week (stated so nobody builds it): store, Mac/Linux/Jetson, Windows Hello (PIN only for floor-level Yes this week), Office tools, router and DNS providers, backup provider, voice, the people list UI (the Core list exists), the AppContainer wall.

## Technical choices

| Choice | Pick | Why |
|---|---|---|
| Language | Python 3.11, venv at `BuildBotv2\.venv` made from a Python 3.11 base interpreter | Matches v1, so harvested code fits |
| Core API | Flask + waitress on 127.0.0.1 | v1 is Flask; harvest without rewrites; waitress runs on Windows |
| Registry | SQLite (stdlib `sqlite3`), one file `registry.db` | No server, readable, one writer (the Core) |
| Manifest checks | `jsonschema` against `contracts/puffpai-package.schema.json` | The contract is a file anyone and any AI can read |
| MCP | the official `mcp` Python SDK (client in the Core, servers in packages) | D5 |
| Desktop (default `ui` package) | Plain HTML, CSS and JS with no build step, served by the Core | Swappable (D3), readable, fast; v1's Next.js dashboard is too tied to v1's routes |
| Model runtime | Ollama adapter (`zone2.runtime` default provider) | Installed here; tool calling; `think: false` for thinking models |
| Vault | v1 `security/vault.py` re-expressed on `zone1.vault-store`, with records bound to names and one item per blob (Z1V) | D23 default provider |
| Bridge | v1 egress proxy re-expressed on `zone3.bridge-enforcer`, plus the Docker wall (D30) | D23, D30 |
| Processes | Windows Job Objects (harvest from v1 `toolsmith_run.py`) | Stop leaves nothing running (D18) |
| Tests | pytest; a `tests/floor/` suite; wizard acceptance tests run against both renderers | D36f |

Ports (chosen to never collide with v1 or the owner's test bots): Core API **127.0.0.1:8420**; package ports assigned from **18420-18999**; Bridge proxy **127.0.0.1:8421**; Ollama is whatever the model slot setting says (this PC runs 11435; never hard-code it).

## Repo layout

```
contracts/        puffpai-package.schema.json, registry.schema.json, events.json, openapi.yaml
core/puffpai_core/
  api/            Core API (Flask blueprints per route group from 01)
  registry/       Registry store + validate()
  packages/       Package Manager (add, remove, update, staging, install in place, venv)
  steward/        start, stop, ports, Job Objects
  caretaker/      health checks, restart, safe mode
  bus/            events + checks (ZONES_TOGETHER section 2)
  checklist/      "Your turn" steps
  zone1/          vault default provider, Archivist, classify gate, vault inbox
  zone2/          model slot, brain loop, Concierge tool picking, MCP client, read_app
  zone3/          Bridge policy, proxy, Docker wall, Drawbridge, Toolsmith
  wizard/         wizard engine + terminal renderer
  cli.py          puffpai add|remove|list|check|new|logs|start|stop|setup
packages/         built-in packages: desktop (ui), wizard (wizard), freshtable (app),
                  example-page (page), cloud-avatar (avatar)
tests/            unit, floor/, acceptance/
install.ps1
```

Every harvested file starts with `# Harvested from <repo>@<commit>:<path> (<mode>)` (06 section 4).

## Lanes and order

| Day | Lane | Role | Builds | Depends on |
|---|---|---|---|---|
| 1 | **L0 Contracts + skeleton** | executor | contracts/, Registry, Bus, Core API skeleton + auth, CLI skeleton, test harness, `.venv` | 00 to 02, ZONES_TOGETHER |
| 1 | Security pass (D34) | security-executor | `09_AGENT_SECURITY.md`, deny rules as floor tests (spec) | (running) |
| 2-4 | **L1 Packages** | executor | Package Manager, Steward, Caretaker, `puffpai check` Levels 1-3 | L0 |
| 2-4 | **L2 Brain** | executor | model slot, brain loop, Concierge tool picking, MCP client, chat API, `read_app` | L0 |
| 2-4 | **L3 Vault** | security-executor | vault provider, Archivist key lending (D33), classify gate, vault inbox (D36a), PIN for floor-level Yes (D29) | L0, 09 |
| 2-4 | **L4 Bridge** | security-executor | Bridge policy, proxy, stop-on-bypass (D26), Docker wall (D30), Drawbridge rules-first checks | L0, 09 |
| 2-5 | **L5 Desktop + wizard** | executor | Desktop package (tray, pages via `/pkg/`, chat, Yes and Checklist cards), wizard engine + both renderers, PB acceptance tests | L0 (mocks until L1-L4 land) |
| 3-5 | **L6 Toolsmith** | executor | find, adopt, run loop (harvest `toolsmith_run.py`, `runbook.py`, `toolsmith_zone.py`), frontier provider slot (Anthropic first, D35) | L1, L4, 09 |
| 3-5 | **L7 Packages** | executor | FreshTable port, example page, cloud avatar | L1, L2 |
| 6 | Integration | orchestrator + verifier + capability-validator | merge, fresh-install live run on this PC, every "done" item proven | all |
| 7 | Fix + hand to the owner | lanes as needed | fixes, `TEST_STEPS` for the owner | 6 |

## Rules for every lane

- Work only in your own worktree of BuildBotv2 on your branch (`lane/<name>`). Never touch v1 trees, the owner's HomeBot, the Orin, `C:\bbtest*`, or her running services and ports.
- Harvest by copying from v1 at `63c8a037` (`git -C <v1 checkout> show 63c8a037:<path>`), with the provenance header. Never edit v1.
- Python only through `BuildBotv2\.venv` (made from a Python 3.11 base interpreter).
- Start nothing that outlives your turn. Stop every server and test process you start. Use your lane's ports only.
- **Kill only processes you started, by the PID you recorded.** Never kill by name or pattern (`taskkill /IM`, `pkill -f`, `Stop-Process -Name`, matching a command line): other chats run servers on this PC too.
- **Use only your own scratch subfolder** (`scratchpad/<lane>/`). Never delete or overwrite anything outside it.
- **Leave nothing behind.** Keep test temp folders short (`C:\tmp\<lane>\t`), and when your lane or check is done, delete your own `C:\tmp\<lane>` folder: remove any junctions in it first (check that each one points inside your folder), then the folder. Never touch another lane's folder.
- **No real keyring writes:** set `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring`, and put DPAPI behind an interface tests replace.
- **Before you report, run the WHOLE suite** from the worktree root (`.venv\Scripts\python -m pytest -q`).
- Check free space on C: before installs and large tests; stop and report under 30 GB.
- Run only the tests for what you changed, plus the floor suite. One verify loop.
- Commit on your branch with explicit paths. Never push. The orchestrator merges; pushes go through the owner's go and the merge chat's tracking.
- Writing rules from AGENTS.md apply to code comments and UI text.
- Report: branch, head sha, tests run and passing, files touched, anything not proven.

## Release rule: how v2 goes public

- **A fresh repo with one clean root commit.** When the owner says v2 goes public, the merge chat publishes the tree as it is at that moment into a new public repository, as one root commit. It never pushes main's working history. This is how HomeBot was published.
- **Why:** the working history holds things that must not be public: lane commit messages, internal notes, and test data that was later replaced (for example a copied third-party README, removed in 57cfd5c4 but still in history since aaf1921c).
- **Before that commit:** the tree has no copied third-party text without its license and credit, no keys or tokens, no personal identifiers, and no internal-only notes. The whole suite passes on the exact tree being published.
- **No names in the public tree.** The owner is never named in public material, file names included. The public root commit carries `docs/` with every personal name taken out. The release gate runs the name scan over the WHOLE tree being published, and the day-to-day floor test covers docs/ too. A hit stops the release.
- The private CypherSisters/BuildBotv2 repo keeps the full history for the team.
