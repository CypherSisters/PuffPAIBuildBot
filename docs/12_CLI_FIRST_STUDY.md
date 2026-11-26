# 12: CLI-first study

Status: a design study from 2026-10-28, kept as the record. Much of it is now built. `00_INTENT_AND_DECISIONS.md` holds what was decided.

The question (the owner, 10-28): what if there were no dashboard web page? What would the command line and the file structure look like, could it be a small desktop app like Claude's, and would it be easy to use?

Short answer: the CLI is already half built, the Core API does not care what draws it, and a CLI-first BuildBot is a few weeks of work on top of what exists, not a rewrite. But a terminal alone loses the non-technical owner. The best shape is a chat-first REPL for people who like terminals, plus the same chat-first look in a small window for everyone else, both on the one Core API.

## 1. What BuildBot does today through the Desktop

Every owner action in `packages/desktop/web/pages/*.js` (and `desktop.js`, `github.js`), the Core route it calls, and whether the `puffpai` CLI (`core/puffpai_core/cli.py`, entry point in `pyproject.toml:23`) already does it. Page refs are under `packages/desktop/web/`; route refs under `core/puffpai_core/api/groups/`.

**The CLI today** (`cli.py:505-579`): `serve`, `shutdown`, `list`, `check`, `add` (with its one Yes card), `remove`, `update`, `start`, `stop`, `logs`, `notices` (read only), `bridge status|open|close` (PIN in safe mode), `setup` (the whole wizard in the terminal, same steps as the Desktop, D36(f)), `pair`, and a `new` stub. Commands that need the running Core use the terminal key in `settings\terminal.json` (`cli.py:43-72`), a paired-device token.

| Area | Owner actions | Core routes | CLI today |
|---|---|---|---|
| Wizard | scan, brain, vault and PIN, Bridge, Toolsmith's model, goal, name, look, plan, One Yes, build, prove (`packages/wizard/puffpai.json:12-112`) | `GET /v1/wizard`, `POST /v1/wizard/<step>` (`wizard.py:42,50`) | **yes**, `puffpai setup` |
| Plan card and the ONE Yes | ask for something new (GitHub address or words), see the plan, tick, Yes (`apps.js:147-182`, `desktop.js:162-242`) | `POST /v1/toolsmith/plan` (`toolsmith.py:85`), `PUT <ticks route>`, `POST /v1/consent/<id>/answer` with `card_sha` (`consent.py:51`), `POST /v1/toolsmith/builds/<id>/start` (`toolsmith.py:105`) | **partial**: Yes cards for `add` and `update` only; no plan, no ticks |
| Building | live builds, try next app, check again (`building.js:18-114`) | `GET /v1/toolsmith` polled every 4 s, `GET /v1/events` (SSE), `.../jobs/<id>/next`, `.../builds/<id>/again` | **no** |
| Your turn | pending Yes cards, checklist Done, Skip, Run as administrator (PIN), save a secret to the vault, notices (`yourturn.js:16-40`, `desktop.js:135-152`) | `GET /v1/consent?status=pending`, `POST /v1/checklist/<id>/done\|skip\|run-admin` (`checklist.py:82-103`), `PUT /v1/vault/secrets/<name>` | **partial**: `notices` read only |
| Apps | installed list, open, start, stop, update, logs, remove, store list, add from the store, add a folder (`apps.js:14-174`) | `/v1/registry`, `/v1/packages...` (`packages.py:38-278`) | **mostly**: all but open and the store list |
| Add code from GitHub, GitHub link | link, replace, unlink a GitHub key; add code from GitHub (`github.js:87-151`) | `/v1/github/key`, `POST /v1/github/code` (`github.py:74-125`) | **no** |
| Knowledge | search, what builds read, link a folder (placeholder) (`knowledge.js:16-65`) | `POST /v1/chat/tool` (search), `GET /v1/knowledge/sources` | **no** |
| Vault | status, set up PIN (recovery code once), lock, unlock, change PIN, new or test recovery code, recover, ways in, inbox (`vault.js:31-123`) | `/v1/vault/...` (`vault.py:79-180`); move and backup are 501 stubs (`vault.py:207-212`) | **no** (wizard sets it up) |
| Bridge | open or closed (Home, Settings, Outside), Toolsmith search switch, what went out (`desktop.js:526-557`, `developer.js:406-453`, `outside.js:8-32`) | `POST /v1/bridge/open\|close` (`bridge.py:44,58`), `POST /v1/bridge/search` (`zones.py:359`), `GET /v1/bridge/ledger` | **partial**: open and close; no search switch, no ledger |
| Developer zones | folders, local models (download Yes, roles), Toolsmith model, cap and keys, audit log, Drawbridge checks, a full command line (`developer.js:98-549`) | `/v1/folders`, `/v1/models`, `/v1/toolsmith/...`, `/v1/audit`, `/v1/dev/shell` | **no** (the command line is not needed in a terminal) |
| Settings | brain (read only; no `PUT /v1/model`), zone providers, persona, "You", avatar, Desktop choice, name and look, paired devices (placeholder) (`settings.js:11-316`) | `/v1/model`, `/v1/providers`, `/v1/settings/...` | **no** |
| People | list, add, remove (`people.js:7-46`) | `GET`, `PUT /v1/people` | **no** |
| Chat | send, streamed answer, Yes card in chat (`chat.js:29-99`) | `POST /v1/chat/stream` (NDJSON, `chat.py:103-135`) | **no** |
| Home | tiles: pin, hide, move, rename; store card (`home.js:121-202`) | `/v1/settings/layout` | **no** (a tile grid has no CLI meaning) |
| Stop BuildBot | no Desktop button | `POST /v1/shutdown` | **yes**, `puffpai shutdown` and `Stop BuildBot.cmd` (`install.ps1:384-397`) |
| Outside AIs (D11) | none in the Desktop | no route found (grep only) | **no** at the time of this study; built since (D184) |

What this means: the Core API already has a route for almost every action, so the CLI gap is client code, not Core work. The wizard and package management are done in the terminal today. Chat, builds, Your turn, the vault and settings are Desktop-only. Live progress reaches the Desktop through `GET /v1/events` (SSE, `events.py:34-64`) plus polling, which a terminal client can use the same way.

## 2. A CLI-first BuildBot

### 2.1 What the good terminal AI tools do today

Looked up 2026-10-28 (official docs unless marked). Short, because the point is the feel, not the details.

| Tool | How it starts | How it asks before acting | Plain files |
|---|---|---|---|
| **Claude Code** | `claude` opens a chat; `claude -p "..."` answers once for scripts; `-c` continues | Each command or edit asks "Do you want to proceed?": Yes / Yes, and don't ask again for this / No; modes Manual, Accept edits, Plan, Auto, set with Shift+Tab | `CLAUDE.md` (user, project, personal), `~/.claude/settings.json` and `.claude/settings.local.json`, `.claude/skills/<name>/SKILL.md` become `/<name>`, `.mcp.json`, hooks in settings |
| **Aider** | `aider` opens a chat on a git repo | Edits land as git commits; `/undo` takes the last one back | `.aider.conf.yml` (home, repo, folder) |
| **Codex CLI** (OpenAI) | `codex` opens a full-screen chat; `codex exec` for scripts | A sandbox (read-only, workspace, full) plus an approval rule (ask, never); network off by default | `~/.codex/config.toml`, `AGENTS.md` per folder |
| **Gemini CLI** (Google; replaced by Antigravity CLI `agy` for consumer users since 2026-06-18) | `gemini` opens a chat | Asks before each tool by default; an "always allow" choice | `GEMINI.md`, `~/.gemini/settings.json`; `!cmd` runs a shell line, `@file` pulls a file in |
| **Ollama** | `ollama run <model>` opens a `>>>` prompt | Nothing to ask; it only chats | Modelfile |
| **Open Interpreter** | `interpreter` | "By default, you'll be asked to approve code before it's run" | settings profile |

Sources: [Claude Code CLI](https://code.claude.com/docs/en/cli-reference), [permissions](https://code.claude.com/docs/en/permissions), [memory](https://code.claude.com/docs/en/memory), [commands](https://code.claude.com/docs/en/commands); [Aider commands](https://aider.chat/docs/usage/commands.html), [git](https://aider.chat/docs/git.html); [Codex CLI](https://learn.chatgpt.com/docs/codex/cli), [approvals](https://learn.chatgpt.com/docs/agent-approvals-security); [Gemini CLI config](https://geminicli.com/docs/reference/configuration), [the move to Antigravity CLI](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/); [Ollama CLI](https://docs.ollama.com/cli); [Open Interpreter](https://github.com/endolith/open-interpreter).

What we copy from them:
- **One word starts it.** `claude`, `codex`, `gemini`, `aider` each open a chat REPL in the current folder. `puffpai` should too.
- **Slash commands inside the chat**, and the same verbs as plain shell commands for scripts (`claude -p`, `codex exec`).
- **Asking before acting**, inline, as a small card with a few keys (Claude Code's "Yes / Yes, and don't ask again / No"; Codex's approval modes). This is our Yes card, already a rule (One Yes, D57).
- **Plain files the owner can read and edit**: `CLAUDE.md`, `AGENTS.md`, `GEMINI.md` for "how to behave", a settings file, a folder of custom commands. This is the part people like most, and BuildBot has none of it visible today (its state lives in `%LOCALAPPDATA%`).
- **A status line**: model, folder, mode, cost. Ours: brain, vault, Bridge, builds, Your turn.

What we do not copy: their default of working on a code folder in the current directory. A bot is not a code project. `puffpai` opens the owner's bot wherever she types it.

### 2.2 The command set

`puffpai` with no words opens the bot's chat (the REPL). Everything else is a verb. Every verb is a thin client of the existing Core API (`/v1/...`) using the terminal key the running Core already writes (`settings\terminal.json`, `core/puffpai_core/cli.py:45`, a paired-device token). No new Core parts, no second path.

Shell verbs (for scripts, shortcuts and people who like typing):

| Command | Does | Today |
|---|---|---|
| `puffpai` | Chat with the bot (REPL). It does not start the Core: with none running it says so and how to start it (D86) | built (D86), `core/puffpai_core/termchat.py` |
| `puffpai setup` | The wizard in the terminal (same steps as the Desktop, D36(f)) | built, `cli.py:564` |
| `puffpai build "<goal>"` | Start a build: Toolsmith plans, the plan card shows, waits for the Yes | built (D86) |
| `puffpai plan [build]` | Show the current plan card again, with its ticks | built (D86) |
| `puffpai yes <card>` / `puffpai no <card>` | Answer a Yes card by its short id (sends its `card_sha`, so a changed card is refused, D57). `yes` shows the card first and asks | built (D86) |
| `puffpai watch [build]` | Live progress of a build until it ends or needs her | built (D86), by asking `/v1/toolsmith/builds/<id>` each second |
| `puffpai turn` | "Your turn" steps: list, `turn done <n>`, `turn skip <n>`, `turn copy <n>` | built (D86) except `copy`: the command is printed whole to copy by hand |
| `puffpai apps` | Installed apps with status and health (today's `list`) | built as `list`, `cli.py:519` |
| `puffpai apps store` | Apps that already work on BuildBot, ready to turn on | PROPOSED (`GET /v1/packages/available`) |
| `puffpai add <folder\|git url\|id>` | Add a package (one Yes card) | built, `cli.py:529` |
| `puffpai open <app>` | Open an app in her real browser (new tab) or its own window | PROPOSED |
| `puffpai start\|stop\|remove\|update <app>` | Run an app | built, `cli.py:534-548` |
| `puffpai logs <app>` | An app's log | built, `cli.py:551` |
| `puffpai know` | Knowledge: `know add <file>`, `know link <folder>`, `know find "<words>"` | PROPOSED (API exists; linking has no control yet) |
| `puffpai vault` | `status`, `unlock`, `lock`, `pin`, `recover`, `backup` | `status`, `unlock`, `lock` built (D86); the rest PROPOSED (API exists except backup) |
| `puffpai bridge` | `status`, `open`, `close`, `log` (what went out) | built except `log`, `cli.py:560` |
| `puffpai brain` | Which local model; `brain list`, `brain use <model>` (a download is its own Yes, D67(d)) | PROPOSED; changing the brain has no route yet (no `PUT /v1/model`) |
| `puffpai notices` | The Core's cards and package notices | built, `cli.py:556` |
| `puffpai github link` | Link her GitHub key; `github add <url>` adds code from GitHub | PROPOSED (API exists) |
| `puffpai mcp --setup`, `--off` | Let an outside AI (Claude Desktop, Claude Code) reach the bot, with consent text (D11) | Built (D184): the same card as Settings, Outside AI apps; `puffpai mcp` alone is the stdio server the app starts |
| `puffpai desktop` | Open the Desktop page or window, if installed | PROPOSED (`pair` exists, `cli.py:571`) |
| `puffpai check <folder>`, `puffpai new ...` | Developer tools | `check` built; `new` stub, `cli.py:574` |
| `puffpai serve`, `puffpai shutdown` | Run or stop the bot and every app (D18, D65(f)) | built, `cli.py:509-515` |

Inside the chat, the same verbs are slash commands, so she never leaves it:

```
/build <goal>   /plan   /yes   /no   /watch   /turn
/apps   /open <app>   /add <source>   /know   /link <folder>
/vault   /unlock   /lock   /bridge   /brain   /people
/settings   /github   /outside   /log   /clear   /help   /quit
```

Built so far (D86): `/build`, `/plan`, `/yes`, `/no`, `/watch`, `/turn`, `/apps`, `/open`, `/bridge`, `/vault`, `/unlock`, `/lock`, `/brain`, `/clear`, `/help`, `/quit`. The rest are listed by `/help` as not yet.

Typing plain words is chat with the bot's brain (Concierge, the one answer path). "Add a reminder app" in chat starts a build the same way `/build` does (the brain's `ask_toolsmith` tool, 01). Her own commands are markdown files in `commands\` (2.4): `/morning` runs `commands\morning.md`, like Claude Code's custom commands.

### 2.3 What it looks like (mock transcripts)

**Start of a day.** A one-line status bar, then chat. Changes the bot made are listed from the tool log, never guessed (01 Zone 2, D57).

```
PS C:\> puffpai
 SpaceBot · brain qwen3:8b · vault open · Bridge closed · 1 build waiting on you
 Type to chat. /help for commands.

> what's on the shopping list?
  FreshTable has 4 items: eggs, oat milk, coffee, lemons.

> add basil
  Added basil to the shopping list.
  Changed: freshtable.add_shopping (1 item)

> /turn
  1  Install Docker Desktop (needed by WorldMonitor)
     Run in PowerShell:  winget install -e --id Docker.DockerDesktop
     [c] copy  [d] done  [s] skip  [Enter] later
```

**A build, its plan card and the one Yes.** The card shows exactly what the Yes covers (D57): what, hosts, keys, setup steps, changing tools, Drawbridge's notes.

```
> /build track the ISS and tell me when it passes over my town

  Toolsmith is planning (on this computer, qwen3:8b) ...
  Searched GitHub (the Bridge was open for this search only).

  ┌ Plan for "track the ISS"                              card 7f3a ┐
  │ 1  Adopt  open-notify-tracker   github.com/…/open-notify-tracker │
  │      runs as you (native Python app)                             │
  │      reaches: api.open-notify.org, celestrak.org                 │
  │      setup: python -m pip install -r requirements.txt  [x]       │
  │ 2  Reuse  AlarmFlow  for the "tell me" part           [ ] tick   │
  │ Drawbridge: checked 212 files, 0 held. No keys needed.           │
  │ Nothing leaves your computer without your consent.               │
  └──────────────────────────────────────────────────────────────────┘
  Build this plan?  [y] yes  [n] no  [e] edit ticks  [?] what does this mean
> y
  Yes recorded (card 7f3a). Building. /watch to follow, or keep chatting.
```

**Live progress.** `puffpai watch` (or `/watch`) streams the build's events; Ctrl+C leaves the build running.

```
PS C:\> puffpai watch
 Build b-0412 "track the ISS"                         started 10:42
  ✓ fetched open-notify-tracker (1.8 MB) through the Bridge
  ✓ Drawbridge check: pass
  ✓ venv made, 14 packages installed (in the try only)
  ⠋ starting the app ... listening on 127.0.0.1:51734
  ✓ page answers: "ISS Pass Times"
  ⠋ proving: asking the app for the next pass over your town
  ✓ proved. open-notify-tracker is installed and running.
  Next: /open open-notify-tracker
 Done in 3m 12s. Bridge closed again.
```

**A held job.** Toolsmith pauses in place on a Your turn step (01 Checklist) and the build waits, it does not burn candidates.

```
  ! b-0412 needs you: WorldMonitor wants Docker, which isn't installed.
    Toolsmith never installs machine-wide programs (D59). Your turn:

    Run in PowerShell (as you, not admin):
      winget install -e --id Docker.DockerDesktop
    [c] copy  [d] done, check it  [s] skip this app  [Enter] later

> d
  Checking: docker version ... found 27.3. Going on.
```

**Vault unlock.** The PIN is hidden, never echoed, never in chat history (D36(c)). Chat keeps working while the vault is locked, without vault content (D28(17)).

```
> what's my passport number?
  The vault is locked, so I can't see held values. /unlock to open it.

> /unlock
  PIN (hidden): ********
  Vault open. It locks again after 15 minutes idle, or with /lock.
```

**A floor-level card** (D29: private data leaving, a change to a real device, a raw-reader provider, relaxing a label) needs the PIN or Windows Hello, never a single key:

```
  ┌ Private data would leave this computer                card c219 ┐
  │ TripPlanner wants to send your passport number to                 │
  │   api.example-airline.com                                         │
  │ Once, for this booking.                                           │
  └───────────────────────────────────────────────────────────────────┘
  This needs your PIN or Windows Hello.  [h] Hello  [p] PIN  [n] no
```

**Bridge open warning.** The status bar and `bridge` show one reading, `Bridge.view()` (D64). Open is shown in color and in words, because color alone fails on some terminals and for some eyes.

```
PS C:\> puffpai bridge
 The Bridge is OPEN while Toolsmith builds: it may search GitHub; nothing else goes out.
 Open for: build b-0412 (until it ends)
 Last out: api.github.com 10:42 (search), codeload.github.com 10:43 (download)
 puffpai bridge close   closes it now (the build pauses)
 puffpai bridge log     everything that went out
```

### 2.4 The bot folder: plain files she can read and edit

Today every bot lives in `%LOCALAPPDATA%\PuffPAI\<bot>\` (`core/puffpai_core/paths.py:26-36`, 01 "Where things live"): `settings\*.json`, `registry.db`, `consent.db`, `checklist.json` and more. It works, but it is hidden, and much of it is machine state, not her choices. The CLI-first idea, like `~/.claude` plus `CLAUDE.md`: **split her words and choices from the machine's state, and put her part where she can see it.**

```
Documents\PuffPAI\SpaceBot\           her bot, visible, one per bot
  BOT.md              who the bot is and its house rules, read on every turn
                      (name, persona, "always answer short", "never book after 9 pm")
  GOAL.md             what she asked for, in her words; a change starts a new plan
  settings.toml       her choices: brain, Toolsmith's model and cost cap, look,
                      idle lock, start apps on boot
  people.toml         the people list (D12)
  commands\           her own slash commands, one markdown file each (morning.md)
  skills\             skills in plain markdown (name + one line + full text)
  knowledge\          her data folder: drop a file in, it is indexed
  links.txt           linked folders, one path per line, indexed in place
  apps\<id>.md        one short card per installed app: what it does, how to open,
                      its health; written by the Core, read-only
  builds\<id>\
    plan.md           the plan she said Yes to (read-only)
    log.md            the build's story in plain words
  turn.md             open "Your turn" steps (read-only view; answer with /turn)
  logs\               one log per app, plus core.log

%LOCALAPPDATA%\PuffPAI\SpaceBot\       the machine's state, unchanged, not hand-edited
  core\  packages\  data\  registry.db  consent.db  vault\
  settings\bridge\  audit.jsonl  tokens.db  terminal.json
```

Rules that keep the zones and consent intact:
- **Hand edits can only narrow.** Editing a file never grants anything. A change that would widen what goes out (a cloud model, a new host, a key, an app that runs as her) is read as a request: the next time she opens `puffpai`, she gets the normal Yes card for it. This is the same rule as providers (only narrow) and the Bridge policy (written only by the Core from her Yes, X14, X24).
- **The Bridge, consent records, the vault and the audit log never move into the visible folder.** They stay sealed where they are (D54, D56). `settings.toml` has no Bridge line that opens anything: `bridge = "closed"` closes it; there is no hand-typed way to open it.
- **Secrets never go in any file she edits.** A key typed into `settings.toml` is refused and pointed at `/vault` (D36(a): a secret is sealed into the vault, never dropped, never left in plain text).
- **The data folder stays one folder** (standing rule). `knowledge\` is the data folder; if she picked another one in the wizard, `knowledge\` is a link to it.
- `BOT.md` and `skills\` reach the brain like `CLAUDE.md` does for Claude Code, after the gate before Zone 2 (01), so a held value she typed into `BOT.md` is still held.
- Windows first (D7): `Documents\PuffPAI\` because she can find it; OneDrive may sync `Documents`, so the wizard says so and offers `%USERPROFILE%\PuffPAI\` instead. Not verified with OneDrive.

Mapping to today's files (all exist; the visible files are views or sources for them, no new state):

| Visible file | Today |
|---|---|
| `BOT.md` | `settings\bot.json` (name), `settings\persona.json` |
| `GOAL.md`, `builds\<id>\plan.md` | `builds\<id>\build.json` (wizard step `goal`, `packages/wizard/puffpai.json:86`) |
| `settings.toml` | `settings\model.json`, `models.json`, `toolsmith.json`, `theme.json`, `steward.json` |
| `people.toml` | `settings\people.json` |
| `links.txt` | `settings\folders.json` |
| `turn.md` | `checklist.json` |

### 2.5 What stays the same

The Core, the API, the three zones, the seven agents, the One Yes, the floor (X1 to X31). A CLI is a UI package in all but name (D3: "a kiosk UI, a phone UI or a voice-only UI are all just `ui` packages over the same API"). Dropping the web Desktop removes no safety part, because the Yes is answered through `POST /v1/consent/{id}/answer` from a paired device either way (01 Core API). The terminal key in `settings\terminal.json` already is that paired device for the CLI.

Honest limits:
- A program running as her can read `terminal.json` and answer an everyday card, exactly as it could use the Desktop's login. D29 (PIN or Hello on floor-level cards) is the line in both cases; nothing new is lost or gained.
- Package pages (D13, D49, D53) need a browser. In a CLI-only bot, `/open` sends them to her real browser like outside apps. The Desktop's frame goes away; the pages listener on 8422 stays.
- Terminals differ. Windows Terminal handles color, box lines and spinners; the old console host may not. The wizard's terminal renderer already handles this (`core/puffpai_core/wizard/terminal.py:49`). A plain fallback (no boxes, no color) is needed. Screen readers read plain lines better than boxes.

## 3. A desktop app option

### 3.1 What it would look like (mimic the Claude desktop app)

Chat first. One column of conversation, one input box, quiet colors, square-ish corners, no tile grid. A narrow left rail lists chats and builds; a right side pane opens only when needed.

```
┌──────────────┬─────────────────────────────────────────┬──────────────────────┐
│ SpaceBot     │                                         │ Building   Apps  You │
│              │  You: track the ISS and tell me when    │ ──────────────────── │
│ + New chat   │       it passes over my town            │ b-0412 track the ISS │
│              │                                         │ ✓ fetched            │
│ Today        │  SpaceBot: Here is the plan.            │ ✓ checked            │
│  ISS tracker │  ┌ Plan ─────────────────────────────┐  │ ⠋ starting app       │
│  Groceries   │  │ Adopt open-notify-tracker         │  │                      │
│ Builds       │  │ reaches api.open-notify.org ...   │  │ Your turn (1)        │
│  b-0412  ⠋   │  │ [ Build this plan ]   [ Not now ] │  │ Install Docker  Copy │
│              │  └───────────────────────────────────┘  │                      │
│ ──────────── │                                         │                      │
│ Vault: open  │ ┌─────────────────────────────────────┐ │                      │
│ Bridge: closed│ │ Ask SpaceBot...           /  ⏎     │ │                      │
└──────────────┴─────────────────────────────────────────┴──────────────────────┘
```

- **Chat is the home.** The Yes card, Your turn steps, vault unlock and Bridge warnings are cards in the chat, the same cards as the terminal, drawn from the same Core data.
- **Side pane, three tabs:** Building (live progress), Apps (installed and the store, Open sends outside apps to her real browser), You (Your turn, vault, Bridge, settings).
- **The other pages** (Knowledge, People, Developer, Settings) open in the side pane or as a full view from the rail, not as a home screen of tiles.
- The "very AI looking" problem is mostly CSS: large radii, glass tiles, gradient cards. A chat-first layout with small radii, one accent color and plain type fixes most of it without new code. D65(c) asked for v1's look, so a new look is her decision (a new D row).

### 3.2 The cheapest way there

The Desktop is plain HTML, JS and CSS on the Core API (17 JS files, about 4,800 lines with the one HTML and CSS file, 6.2 MB with fonts and images; `packages/desktop/web`). Any shell that shows a web page can host it.

Facts behind the table: WebView2 ships as part of Windows 11 ([Microsoft](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)); Tauri says an app can be as small as 600 KB and adds 0 MB on Windows when it uses the system WebView2 ([Tauri](https://v2.tauri.app/distribute/windows-installer/)); measured hello-world installers are about 3 to 4 MB for Tauri and 60 to 85 MB for Electron, with real Electron apps often 100 to 200 MB (blog numbers, not benchmarks: [1](https://dev.to/gethopp/tauri-vs-electron-performance-bundle-size-and-the-real-trade-offs-1el4), [2](https://www.levminer.com/blog/tauri-vs-electron)); pywebview uses WebView2 on Windows and needs .NET Framework 4.6.2 or later, which Windows 11 has ([pywebview](https://pywebview.flowrl.com/guide/web_engine.html)). The Claude desktop app is Electron by third-party reporting, not an Anthropic doc ([dbreunig](https://dbreunig.com/2026/02/21/why-is-claude-an-electron-app.html)). A rich terminal UI (Textual, Python, [textual.textualize.io](https://textual.textualize.io/)) is a fourth path: panes and buttons inside the terminal. It suits the coder, not the parent, so it is not in the table.

| Option | What it is | Size | Effort | Fit |
|---|---|---|---|---|
| **Keep the browser tab** | Today. `pair` opens it in her browser | 0 | 0 | Works now; looks like a web page, lives among her tabs |
| **pywebview** | A Python window around the page, using Edge WebView2 on Windows | a few MB of Python packages (not measured); WebView2 is already on Windows 11 | 2 to 4 days | Best: the Core is Python already, one more dependency, no new toolchain |
| **Tauri** | A Rust shell around the system webview, the Python Core as a side process | about 3 to 5 MB shell, plus the Core as today | 1 to 2 weeks | Smallest real app feel, but adds Rust to the build and a signing story |
| **Electron** | Chromium plus Node in every app | 60 to 200 MB | 1 to 2 weeks | What Claude desktop uses; too heavy for a bot that also runs local models |

What breaks or needs care in a window (all small, all need a test before anyone says they work):
- **Outside apps must still open in her real browser** (standing rule, D13). The window must catch new-window and `target=_blank` links and hand them to Windows. pywebview and Tauri both can; not verified here.
- **Sign-in.** The window has its own cookie store, separate from her browser. It pairs once, the way `puffpai pair` does today (`cli.py:571`).
- **Package pages** on `<id>.localhost:8422` (D53) inside frames: WebView2 is Chromium, which treats `*.localhost` as this computer, so the D49 and D53 origin checks should hold. Not verified.
- **Notifications, tray icon, start at login**: not in pywebview by itself (a small extra library); built into Tauri.
- **File pickers and drops** for Knowledge: work in both, behave a little differently from a browser.
- **Mac and Linux later** (D7): pywebview and Tauri use WebKit there; small CSS differences.

## 4. Is it easy to use?

| | Coder | Hobbyist | Non-technical parent |
|---|---|---|---|
| **CLI is better** | Fast, scriptable (`puffpai build` in a scheduled task), lives where they work; plain files go in git; feels like Claude Code, which they already like | Copy-paste steps from a guide or a video work exactly; Your turn steps are already terminal commands; files can be edited in Notepad | Hardly ever |
| **CLI is worse** | Package pages and app UIs still need a browser | Box drawing, colors and Unicode vary by terminal; a long build log scrolls away; errors feel scarier as text | Opening a terminal is the first wall; no buttons to find; typing a PIN into a black window feels unsafe; "what do I type?" with no menu; closing the window seems to stop the bot |
| **A chat-first window** | Fine, and the CLI is still there | Good: buttons plus the slash commands they learned | Best: looks like apps she knows; Yes cards are buttons; Open lands in her browser |
| **Would lose** | Nothing they use | The Desktop home and tray, if the window drops them | Everything visual: home tiles, avatar, theme, page frames (D13) |

The honest read: the people who are "digging CLI" are mostly coders and power users. Anthropic saw the same thing: people used Claude Code "for almost everything else", so they built Cowork, "a simpler way for anyone, not just developers" ([VentureBeat, 2026-01-12](https://venturebeat.com/technology/anthropic-launches-cowork-a-claude-desktop-agent-that-works-in-your-files-no)), and now ship Claude Code as a terminal tool, a desktop app, a web page and a phone app. A CLI-only BuildBot would serve the developer side of "anyone can build any bot" very well and lose the parent. A chat-first window costs little and keeps her.

What a CLI-first approach still wins for everyone: **the visible bot folder** (2.4). Plain files she can open, back up and hand to another AI help all three people, whatever draws the screen.

## 5. Recommendation

1. Keep the Core and the API exactly as they are; they are already UI-free (D3).
2. Make `puffpai` (no words) a chat REPL with slash commands and terminal Yes cards: the way in for coders and hobbyists.
3. Turn the web Desktop into a chat-first layout (chat, plus a side pane for Building, Apps and You), and wrap it in a pywebview window. Keep the browser tab as a fallback.
4. Add the visible bot folder (`BOT.md`, `settings.toml`, `commands\`, `knowledge\`) with the rule "hand edits only narrow".
5. Do not drop the window: the parent needs buttons.

Phased plan (smallest useful first):

| Phase | What | Size | Done means |
|---|---|---|---|
| P0 | `puffpai` chat REPL on `/v1/chat`, plus `yes`/`no`, `watch`, `turn`, `vault unlock/lock`, `build`; Yes cards drawn in text from the same card data as the Desktop | about 1 week | A build from goal to proof with no browser, in Windows Terminal and the old console. **Built (D86, lane term-chat), on `/v1/chat/stream`; reached with `Chat with BuildBot.cmd`.** Tested with a stub brain and stub Toolsmith host on a real Core; not yet by the owner, and not by hand in either console |
| P1 | Visible bot folder: `BOT.md`, `GOAL.md`, `settings.toml`, `commands\`, read-only `apps\`, `builds\`, `turn.md`; narrow-only edit rule with a floor test | about 1 week | Editing `settings.toml` changes the brain; editing it to add a cloud model brings a Yes card, never a silent change |
| P2 | Chat-first Desktop layout (CSS and one page), then a pywebview window with pairing, the browser hand-off and a tray icon | 1 to 2 weeks | Her test bot opens in a window; outside apps open in her browser; the D49/D53 checks pass inside the window |
| P3 | Her live test with both ways in, then decide: keep the browser tab or retire it | her time | A new D row |

### Questions for the owner

1. Is the visible bot folder in `Documents\PuffPAI\<bot>\` the right place, or `%USERPROFILE%\PuffPAI\`?
2. Should the new chat-first look replace v1's look (D65(c)), or ship as a second Desktop she can pick (D3)?
3. After setup, what opens by default: the window, or the terminal chat?

## 6. Follow-up (10-29): both at once, "show me", and finding commands

The owner asked for a mockup, whether the dashboard and the CLI can both be true, and for a window that looks like the Claude desktop app with the app open in a side pane, reached from chat with "show me", plus an "Open full dashboard" button. Mockup: `docs/mockups/12_window_mockup.html` (open it in a browser; sample data, clickable, with a Window and a Terminal view of the same moment).

### 6.1 Yes, both can be true, at the same time

The Core API draws nothing (D3). The full dashboard, the chat window and the terminal chat are three clients of the same API, the same Registry, the same Yes cards. So nobody has to choose one forever:
- **All three are installed** as system parts (D65(a) already installs the Desktop; changed by section 7 and D81: the desktop app is made when she picks it). The terminal chat is part of the `puffpai` command.
- **The wizard asks one question after "Pick its look"**: "How do you want to use your bot? (1) A window: chat, with your apps beside it (recommended). (2) The full dashboard in your browser. (3) The terminal." The answer only picks what opens first and what the Start menu shortcut does. She can switch any time in Settings or with `/settings`. Setup itself stays in the terminal (D65(b)).
- **One Yes, wherever she is.** A card answered in the window disappears from the terminal and the dashboard, because all three answer the same consent id (`POST /v1/consent/<id>/answer`, `consent.py:51`).
- **The window has an "Open full dashboard" button** (top of the side pane and bottom of the left rail). It opens today's Desktop page in her browser, with every page it has.

### 6.2 No conflict with apps on the dashboard

The side pane shows exactly what the dashboard shows, read from the same Registry: a package's `ui.pages` (framed from its own origin, `<id>.localhost:8422`, D49, D53) and its widgets. So the other lane's work, apps added to the dashboard, is what fills the side pane too. Nothing is added per app (the one rule). The looks lane (look packages, flat avatars, fewer tiles; merged to main as D76 per the I19 round log, not checked here) is the way the window gets its new look: the chat-first window is one more `ui` package next to the dashboard, not a replacement.

One real conflict: **outside (adopted) apps** must open in her real browser, never inside our own screen (standing rule, D13). The mockup's ISS tracker preview in the side pane breaks that rule and says so. **Update, later 10-29 (D83): outside apps stay in her real browser for now; D80 is parked, D13 stands.** The brain still reads them (`read_app`) and "show me" opens them in a new tab (`open_app`); the side pane shows what it read plus "Open in browser". What follows is kept as the way to do a preview later. Earlier the owner chose (10-29) to allow a side-pane preview for outside apps that only listen on 127.0.0.1. That is written up as **D80 (PROPOSED)** in `00`, after a security check (security-executor, read only, no browser test run). The short version:

- **First, a problem that exists today (D79, agreed by the owner 10-29, merged into main as `f95050c1`, in her test5 and test6 runs).** The Desktop's login cookie is host-only on `127.0.0.1` (`core/puffpai_core/api/groups/ui.py:110`). Cookies are not split by port, so every adopted app on `http://127.0.0.1:<port>` (`zone3/toolsmith/adopt.py:390`) gets her device token whenever she opens it in a tab. An app server holding it can fake the D49 headers and answer one-tap Yes cards; floor-level cards still need the PIN (D29). The fix is small: the Desktop moves to its own name, `http://puffpai.localhost:8420`, and the cookie lives only there. It is needed with or without the preview.
- **Why not frame through the pages listener** (`<id>.localhost:8422`, like built-for-PuffPAI pages): it strips cookies, websockets and streaming and rewrites `Host`, which breaks most outside apps. The preview frames the app's raw `127.0.0.1:<port>` instead, under the conditions below.
- **The eight conditions (D80):** D79 first; the address only from the app's own Registry row, checked live by Steward (its own process holds the port, no 0.0.0.0 or LAN bind, X17); `frame-src` lists exactly those ports; a tight sandbox (scripts, forms, its own origin; no popups, top navigation, downloads, camera or mic); a strip above the frame, drawn by the Desktop, saying "Outside app, not PuffPAI" with "Open in browser"; the frame goes inert while a Yes card or PIN prompt is open, and PIN prompts never appear inside an app; the pywebview window exposes no JS API and sends new windows to her browser; previews are off until she turns them on once, with a per-app "Always open in browser" switch.
- **What breaks in the pane:** apps that refuse framing, popups, OAuth sign-ins, downloads, and some apps' own logins. "Open in browser" covers each.
- **Honest limits that stay:** a native adopted app still runs as her (09); a fake PIN screen drawn inside an app can still fool her; the frame's traffic leaves from her browser, not the Bridge, as a tab's does; WebView2 behavior is not verified.

### 6.3 "Show me", from HomeBot

HomeBot already has this: "show me my calendar", "pull up FreshTable", "show me my training document" resolve to an app page, a knowledge item or an uploaded file, and an overlay frames it (`PUFFPAI_SHOW_ME_VIEWER_TURNOVER_2026-08-22.md`, outside this repo; read only). Its two lessons carry over: the viewer only worked once app pages allowed being framed by the dashboard itself, and the framed page needs an "embed mode" without its own rail so frames don't nest.

v2 version (PROPOSED):
- **One Core tool, `show(target)`**, always visible to the brain like `open_package` (01, "How the brain sees everything"), plus `/show <thing>` and `puffpai show <thing>`. Plain words work too: "show me freshtable".
- **It resolves against what already exists:** Registry pages (by name and description), knowledge hits (`search_knowledge`), files in the data folder, builds, and Your turn. No list of app names in the Core (HomeBot's `_APP_PAGES` was a hard-coded map; v2 reads the Registry).
- **It publishes one event, `ui.show`, with ids only** (kind and id, never values, Bus rule). Whatever is open draws it: the window's side pane, the dashboard (an overlay, like HomeBot), or the terminal, which says where it went. When the window is open, `show` typed in the terminal lands in the window's side pane; with no window, it opens in her browser.
- **The vault still decides.** A held document shows only while the vault is open, and never prints into terminal scroll history (D36(c)).

### 6.4 Commands that are easy to find

- **Type `/` and any word.** The list filters on the command's name, its one-line description and extra search words, so `/password` finds `/vault` and `/unlock`, and `/grocery` finds FreshTable's command. Up and down, Tab to complete, Enter to run. Same list in the terminal and the window (see both views in the mockup).
- **`puffpai help <words>`** runs the same search outside the chat and also searches the developer docs' headings (`04_DEVELOPERS.md`).
- **`puffpai commands --json`**: every command with its description and arguments, for scripts and for other AIs (fits "AI friendly").
- **Tab completion** for PowerShell (`puffpai completion powershell`), and "did you mean /vault?" on a typo.
- **One source.** Commands are defined once as data, like wizard steps (D36(f)), and the terminal, the window's list and `help` all draw from it.
- **Packages add their own** in `puffpai.json` (for example `"commands": [{ "name": "add", "tool": "add_shopping", "words": "grocery shopping" }]`), shown as `/freshtable add <item>` with the package's name beside it, and run through the package's own MCP tool, so Drawbridge reviews it like any tool call (D57). The Core never special-cases them. This is a contract change to 02 and needs a D row.

### 6.5 Plan, updated

P2 becomes "the window": chat, the left rail, the side pane with `show`, the "Open full dashboard" button, and the `/` command list, built as a `ui` package over today's API, then wrapped in pywebview. P0 (terminal chat) and P1 (bot folder) are unchanged. New questions for the owner:

4. Outside apps in the side pane: answered 10-29, first allow a preview (D80), then "keep in an outside browser for right now" (D83). D80 is parked.

## 7. The owner's direction (10-29): a desktop app, like Claude

**Update 10-30 (D100):** the window is now built and is the default, and the terminal chat is its fallback and stays available. Where this section says "optional view" or shows `[t] stay here` as the choice, D100 wins. The end of setup says `[Enter] open the window`, `[d] open the dashboard`, `[t] chat here`.

She liked the design and set the shape (written up as **D81, PROPOSED**):

- **The window becomes the PuffPAI desktop app**, an optional view of BuildBot, like the Claude desktop app. The dashboard stays the HTML page in her browser and is always made too. This replaces 6.1's "all three installed": the app is made when she picks it.
- **The end of setup offers both.** Today (main `3a7ffa95`) setup ends on "BuildBot is running now, in this window." with the Desktop address and a pair code (`core/puffpai_core/wizard/terminal.py:365`). PROPOSED wording, updated 10-30 for D94 (the chat is the default, the dashboard an option):

```
  ✓ Setup is done. SpaceBot is running, and you chat with it right here.

  Your dashboard is ready too:  http://puffpai.localhost:8420   (in your browser)
  OR create the PuffPAI desktop app and open it   (the dashboard is made too)

  [d] open the dashboard   [a] create the desktop app and open it   [Enter] chat here
> (Enter)
  Later: /dashboard (the browser page), puffpai app (the window). Start BuildBot opens this chat.
```

- **One look, everywhere.** The looks lane's `look` packages (D76: Clean, Paper, High contrast, Slate, with Puff the default) are CSS variable values only. The app uses the dashboard's own token names (`--bg`, `--card`, `--line`, `--text`, `--accent`, `--round`, `--display`, `--term-bg` and the rest), so every look, including ones people add later, styles the app, the dashboard and the terminal chat's colors with no extra work. The mockup's Look menu and Settings use main's real look tokens. Rule for the app: never invent a color or a corner size that isn't a token.
- **Settings in the app, not only the terminal.** Keys and APIs (Toolsmith's cloud model, its consent sentence and $5 cap; keys an app asks for, like a news API key) and GitHub (link, add code from a GitHub address) sit in the app's Settings, the dashboard's Settings and the terminal (`/keys`, `/github`). All three use the same Core routes (`/v1/toolsmith/keys`, `/v1/toolsmith/cap`, `/v1/github/key`, `/v1/github/code`, `/v1/vault/secrets/<name>`; section 1). A key goes only into a vault field, never into chat.
- **Outside apps (D83): the brain reads them, the browser shows them.** "When does the ISS pass next?" uses `read_app` (built, `core/puffpai_core/zone2/apps.py:199`) and answers from the app's page. "Show me the ISS tracker" uses `open_app` (`apps.py:233`): a new tab in her browser, and the side pane keeps a small card with what the brain read and "Open in browser". Apps built for PuffPAI still show in the side pane.
- **"Open in dashboard" and "Open in browser" everywhere**: on every app, build and setting in the side pane, and in the left rail.

- **Reuse, don't add (10-29, from the looks lane).** The side pane asks the same route the dashboard's app tiles use, `GET /v1/packages/<id>/frame` (lane/dash, D82, not merged yet): it returns the frame address, kind, sandbox and whether the app is running. For now (D83) that route frames only pages built for PuffPAI; an outside app gets "Open in browser". If D80 comes back, its live checks (Steward's port and X17 check, only checked ports in `frame-src`, the sandbox without popups) belong inside that one route, so the tiles and the side pane get them together. Until D79 lands, framing an adopted app from the Desktop sends her device cookie with every load (same host, ports ignored); the orchestrator has the merge order.

Plan change: P2 (the window) is now "the PuffPAI desktop app": a `ui` package drawn from look tokens, the side pane with `show`, Settings with keys and GitHub, the setup line above, `puffpai app`, then the pywebview shell. D79 lands first.
5. Is the wizard question in 6.1 right, with the window recommended?
