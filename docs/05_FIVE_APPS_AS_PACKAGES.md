# The five apps as packages: what each needs to work, today and in v2

Status: written as the design on 2026-10-14; v2 is now built from it. Where this page and the code differ, the code is right. Contract: `02_PACKAGE_CONTRACT.md`. Architecture: `01_ARCHITECTURE.md`.

The owner asked: "we already have five apps we've built, can we understand what the criteria are for each of those apps to function?"

Code read: BuildBot `bb-next` (branch improve/buildbot-next) at `f2495cfd`. Reading started at `e7926bdc`; the two commits in between touch only `build/`, `toolsmith_run.py` and the dashboard job views, none of the app files. Every `path:line` below was read at that commit. Paths are under `bb-next/` unless they start with `../`. Anything not checked says "not verified".

---

## 1. The short answer

| App | What it really is today | Can the brain use it in chat today? | v2 kind | Level if dropped into v2 as is | Port effort |
|---|---|---|---|---|---|
| AlarmFlow | A list of timers in a JSON file. The ringing happens in a browser tab. | **No** | app | 0 | M |
| Calendar | Events, tasks, meds and bills in one JSON file, with a big native page | **No** | app | 0 | L |
| FreshTable | Pantry, shopping list, meal plan, recipes; the page asks the local model for meal plans and reads photos | **No** (only file upload can write to it) | app | 0 | S |
| FitFam | Workouts per person, streaks | **No** | app | 0 | M |
| Trivia | A quiz game page with a built-in question bank; the page asks the local model for new questions | **No** | app | 0 | S |
| Greenhouse (example) | Declarative lists, no code; uses the generic list path | Yes, through `my_lists` (if installed; examples are skipped) | app, made from a template | 0 | S |
| Space Pictures (example) | Declarative NASA feed card; the Core fetches it | Partly (card text in the prompt; a lookup tool when the feed URL allows) | app, or tool + widget | 0 | S to M |

"Level 0" means it fails Level 1 ("Runs"): none of them has a `puffpai.json`, a `run` block, a process of its own, or a health check. Their behaviour lives in the Core. That is exactly the gap v2 closes.

**The biggest finding:** in today's BuildBot, the brain cannot add a timer, an event, a shopping item or a workout from chat. The five apps are pages plus a data API that only the pages call. Section 2.3 has the evidence.

---

## 2. The plumbing all five share today

### 2.1 Install and data
- **Manifest:** `apps/<id>/app.json`, `schema: "puffpai_app/v1"`, read by `src/puffpai/app_registry.py`. Rules verified: max 64 KB (`app_registry.py:92`), `data.default` max 32 KB (`:104`), id regex `^[a-z][a-z0-9_]*$` (`:139`), code keys such as `run`, `script`, `handler` refused by name (`_FORBIDDEN_KEYS`, `:188-192`), folders starting with `_` or `.` skipped (`:883`). So an app can bring words, never behaviour.
- **Data layer:** `src/puffpai/app_data.py`, class `AppData` (`:198`). One JSON document per app. Where it lives: `data_dir_for()` (`:54`), either `<checkout>/app_data/` (legacy) or `<state>/app_data/`. Read: `_load` (`:290`, raises `AppDataUnreadable` on a corrupt file instead of returning empty). Write: `_save` (`:326`) through `security/app_data_store.write_json_secure` (`:172`, temp file + `os.replace`, mode 0600). One lock per file (`_lock_for`, `:152`).
- **Fail-open copy of the five defaults:** `_FALLBACK_DEFAULTS` (`app_data.py:100-126`), used when `apps/` cannot be read.
- **HTTP routes** (all in `src/puffpai/api_server.py`):
  - `GET /apps/<name>/data` (`:6991`), `PUT /apps/<name>/data` (`:7017`, replaces the whole document), `GET /apps/<name>/updated` (`:7115`, poll).
  - `POST /apps/<name>/action` (`:7072`) calls an `AppData` method by name, only if it is in `_ALLOWED_APP_ACTIONS` (`:7051-7069`).
  - `POST /apps/generate` (`:6657`): one local-model turn for an app page, no history. `POST /apps/ocr` (`:6687`): reads text from an image with the local model.
- **Requirements:** `requires.ollama|home_assistant|network` (`app_registry.declared_requirements`, `:232`), probed by `_requirement_availability` (`api_server.py:6585`).
- **`children.may_be_used_by_minor`:** validated (`app_registry.py:704-711`) and read by nothing else (grep of `src/` and `dashboard/app`).

### 2.2 UI
- **Native pages** (Next.js): `dashboard/app/dashboard/apps/<id>/page.tsx`. They use the hook `dashboard/app/_lib/hooks/useAppData.ts`, which polls `/apps/<name>/updated` every 2 s and calls `/action`. The type `AppName` is a five-name union (`dashboard/app/_lib/services/appService.ts:3`).
- **Iframe pages:** `dashboard/public/alarm-app.html`, `freshtable-app.html`, `trivia-app.html`, `fitfam-app.html` (+ `fitfam-app.js`, 66 KB, and `vendor/react`). They are opened from `.../manage` or `.../play` sub-pages. They keep a copy in `localStorage`, then push and pull the whole document through `/api/pai/apps/<id>/data` (the dashboard proxy, `dashboard/app/api/pai/[...path]`). No outside hosts (grep for `http(s)://` found none).
- **Hard-coded per app in the Desktop:** nav entries `dashboard/app/dashboard/_lib/menuAside.ts:205-225` (the recon's path `dashboard/app/_lib/menuAside.ts` is wrong), route map `dashboard/app/_lib/surfaceMap.ts:86-90`, search words `dashboard/app/dashboard/_components/QuickSearch.tsx:30` and `NavBar/SearchPill.tsx:28`, home page reads (`dashboard/app/dashboard/page.tsx:215-216, 1006`), widgets (`dashboard/app/_components/Widgets/WidgetBoard.tsx:130, 234`), floating Puff (`dashboard/app/dashboard/_components/FloatingPuff.tsx:131`), backend widget catalog (`src/puffpai/dashboard_widgets.py:105-117`, calendar and alarmflow).
- **`../Applications/`** (the March 2026 originals): reached only by the old desktop UI (`src/puffpai/ui/main_window.py:919`), which imports `router.detect_app_launch`. That function does not exist (grep), so the launcher always answers "The bundled apps are not part of this build." The originals also load Google Fonts and cdnjs and one talks to `localhost:11435` directly. **Do not port from `../Applications/`; port from `dashboard/public/`.** Side note: `_APP_FILES` (`app_data.py:1320`) calls AlarmFlow `"alarm"`, not `"alarmflow"`.

### 2.3 How the brain reaches them today: it doesn't
1. **The generic list path skips them by name.** `app_fastpath.py:71` `HANDWRITTEN = {"alarmflow","calendar","freshtable","fitfam","trivia"}`, checked at `:147` and `:172`.
2. **The "post-reply fix handlers" are dead code.** `_verify_and_fix` (`api_server.py:4250`), `_snapshot_counts` (`:3790`) and the `_fix_add_*` parsers (`:3835-4127`) have no callers anywhere in `src/` or `tests/` (grep). The recon listed them as how the LLM uses AlarmFlow; that is no longer true.
3. **No brain tool calls an app method.** `_register_server_tools` (`api_server.py:2370`) registers: built-ins, `my_lists` (only non-HANDWRITTEN apps, `:2412-2443`), feed lookups, `finding` tools, `home_things` (`list_builtin_apps`, `put_on_home`, `arrange_dashboard`, `home_things.py:280-288`), assembled-app tools and MCP servers. Grep finds no `alarm_*`, `cal_*`, `fresh_*`, `fit_*` or `trivia_*` call outside `app_data.py` except the dead fix handlers and `ingestion.py`.
4. **The honesty layer tells the owner so.** `honesty.py:166-169`: "this build can write down a one-off timer or alarm, but nothing here rings it unless the AlarmFlow page is open ... so I have not set one."
5. **Router keywords do almost nothing for them.** `config/rulepacks/apps.json` puts the words in category `app`. In chat, `get_route_category` is used only by `_try_direct_handle` (`api_server.py:4925`), which returns None for anything but media. `agents/concierge.py:36` maps `app` to Steward, but chat does not go through Concierge (recon R1).
6. **Their contents never reach the prompt.** `build_context.collect_apps` (`:470`) reads only `persona_scaffold.owner_apps()` (`persona_scaffold.py:1258`), which keeps owner-made apps only.
7. **The one non-UI writer is file upload.** `ingestion.py:1140-1214`: a document classified by the local model as recipe goes to `fresh_create_recipe`, event or schedule to `cal_add_event`, shopping list to `fresh_add_shopping`, when `auto_apply` is set. `knowledge/my_data.py:600, 927` pass `auto_apply` through; who sets it is not verified.

HomeBot on the Orin wires these apps differently (its own `rebot_tools.py`); not examined here.

### 2.4 Rough edges found in passing (today's BuildBot, not fixed here)
- **FreshTable recipe import is refused.** `ImportRecipes.tsx:84` calls the action `fresh_create_recipe`, which is not in `_ALLOWED_APP_ACTIONS` (`api_server.py:7051-7069`), so the route answers 403. The modal swallows the error and reports a count (`ImportRecipes.tsx:91-93`).
- **The FreshTable iframe drops recipes.** `freshtable-app.html:437-447` pushes `{pantry, shoppingList, mealPlan}` with PUT, and `set_data` saves exactly that (`app_data.py:348-370`). Any edit on that page deletes `recipes` written by upload. Found by reading, not by running.
- **Actions are not tied to their app.** `/apps/<name>/action` checks the name is an app and the action is on the list, not that the action belongs to that app (`api_server.py:7084-7099`).
- **Calendar file import is switched off.** `ImportEvents.tsx:17-23`: `POST /apps/calendar/ingest` does not exist in BuildBot, so the file picker is replaced by a line of text.

---

## 3. App by app

Conventions for the v2 proposals:
- Tool names follow 02: shown as `<id>.<tool>`, sent to models as `<id>__<tool>` (02 field reference, `id`). In manifests, `abilities.changes` lists bare tool names.
- Each Python package gets one small server (`server.py`) that serves its page, `/health`, `/mcp`, and its data under `data/<id>/`. The functions from `app_data.py` move into it almost unchanged; they are already pure functions over one JSON file.
- `run.default` is used because Python runs the same on Windows, Mac and Linux.

### 3.1 AlarmFlow

**a) Needs today**
- Manifest `apps/alarmflow/app.json`: surface `comms.timers`, 7 declared actions (validated only), `requires` all false.
- Logic: `app_data.py:384-618`: `alarm_create_timer` (`:384`), `alarm_create_alarm` (`:418`), `alarm_list` (`:451`), `_alarm_find` (`:479`), `alarm_snooze` (`:497`), `alarm_pause` (`:519`), `alarm_resume` (`:539`), `alarm_dismiss` (`:554`), `alarm_dismiss_all` (`:580`), `alarm_delete` (`:592`). All nine public ones are on the action allowlist.
- Data: `alarmflow.json` = `{items: [{id, mode: "timer"|"alarm", desc, tot, rem, sound, status, source, ts, targetMs}], last_updated}` (`:400-415`, `:429-440`).
- UI: native `dashboard/app/dashboard/apps/alarmflow/page.tsx` (984 lines, calls 8 actions), iframe `public/alarm-app.html` (642 lines, PUTs `{items}` minus stopped ones, `:251-262`), home page and widget reads, `FloatingPuff.tsx:128-145` announces ringing items on any page. Sound: `dashboard/app/_lib/audioUnlock.ts` (`playAlarmSound`).
- **Nothing on the server counts down or rings.** Ringing happens only in an open dashboard tab (alarmflow page, home page, or the floating Puff). `honesty.py:27-33` says so. No repeat mode.
- Brain: none (section 2.3). Network: none. Model: none.
- Recon table: correct on logic lines; wrong on "post-reply fix handlers" (dead).

**b) As a v2 package**
```json
{
  "schema": "puffpai-package/1",
  "id": "alarmflow",
  "kind": "app",
  "name": "AlarmFlow",
  "version": "2.0.0",
  "description": "Timers and alarms. Rings on this computer, even with no page open.",
  "author": "Cypher Sisters",
  "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "setup": ["{python} -m pip install -r requirements.txt"], "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": {
    "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
    "changes": ["create_timer", "create_alarm", "snooze", "pause",
                "resume", "dismiss", "dismiss_all", "delete"]
  },
  "ui": {
    "pages": [ { "id": "main", "title": "AlarmFlow", "path": "/", "show": "in_desktop" } ],
    "tray": [ { "label": "AlarmFlow", "icon": "icons/alarm.svg", "opens": "main" } ],
    "widgets": [ { "id": "running", "type": "list", "title": "Timers and alarms", "path": "/widget/running" } ]
  },
  "needs": { "packages": [], "hosts": [], "keys": [], "hardware": { "ram_gb": 0.2 }, "brain": { "text": false, "images": false } },
  "setup_steps": [
    { "id": "sound", "kind": "confirm", "title": "Let the Desktop play sound",
      "why": "Browsers stay silent until you tap a page once. Open AlarmFlow and tap Test sound." }
  ],
  "data": { "keep_on_remove": "ask" },
  "consent": "AlarmFlow keeps your timers and alarms in its own data folder on this computer. It does not use the internet."
}
```
MCP tools (from today's methods):

| Tool | What it does | Changes |
|---|---|---|
| `create_timer(desc, hours, minutes, seconds, sound)` | Start a countdown | yes |
| `create_alarm(desc, hour, minute, sound)` | Ring at a clock time in the next 24 h | yes |
| `list()` | Running, paused and ringing items with time left | no |
| `snooze(item_id, minutes=9)` | Push a ringing item back | yes |
| `pause(item_id)` / `resume(item_id)` | Freeze or restart a timer | yes |
| `dismiss(item_id)` / `dismiss_all()` | Stop ringing | yes |
| `delete(item_id)` | Remove an item | yes |

Pages: `alarm-app.html` with its sync address changed to the package's own `/data` (one constant, `alarm-app.html:248`). Data folder: `data/alarmflow/alarmflow.json`, same shape as today, so a v1 file can be copied in.

New work the package must do itself: a small scheduler thread that marks items `ringing` when due, and a way to tell the owner. That second part needs the Core (see 4.2, "Notify").

**c) Levels.** L1 missing: manifest, server, health, data folder. L2 missing: MCP server with the 9 tools (logic exists). L3 missing: SVG icon (today an MDI name, `mdiAlarmLight`), consent, README section. **Honest L2 also needs it to ring with no tab open**, which needs the Core notify path.

**d) Effort: M.** The logic is 235 lines and moves as is; the ringing (scheduler + Core notify + sound) is new.

### 3.2 Calendar

**a) Needs today**
- Manifest: surface `comms.calendar`, 3 declared actions, a default `family` list with one person (`role: "parent"`).
- Logic: `app_data.py:621-1035`, 15 public methods: `cal_add_event` (`:621`, args `title, start_iso, end_iso, cat, assigned_to, prio, location, recurrence`), `cal_add_task` (`:672`, also writes a linked event), `cal_add_med` (`:725`), `cal_add_bill` (`:745`), `cal_list_events` (`:798`), `cal_list_tasks` (`:831`), `cal_list_meds` (`:853`), `cal_list_bills` (`:867`), `cal_edit_event` (`:889`), `cal_edit_task` (`:913`), `cal_complete_task` (`:936`), `cal_delete_event` (`:954`), `cal_delete_task` (`:971`), `cal_take_med` (`:987`), `cal_pay_bill` (`:999`). All on the allowlist.
- Data: `calendar.json` = `{family: [{id, name, color, emoji, role}], events: [{id, title, cat, start, end, to, prio, src, rec, loc}], tasks: [{id, title, cat, due, to, prio, status, src}], meds: [{id, name, dose, to, freq, next, status, refill}], bills: [...], last_updated}`. Categories and priorities are fixed lists in code (`:649`, `:653`). **Meds are health data and bills are money data**: `security/app_data_store.py:23-24` notes these files used to be world-readable.
- UI: native only. `calendar/page.tsx` (1,375 lines, 10 actions) and `ImportEvents.tsx` (309 lines; file picker off, see 2.4). No iframe page in `dashboard/public/`. `../Applications/Calendar.html` exists but nothing current loads it. Home page and `WidgetBoard.tsx:130` read it; backend widget `dashboard_widgets.py:105-109`.
- Brain: none, except upload ingestion (`ingestion.py:1160-1195`) adding events. Network: none. Model: only through ingestion.
- Recon table: "parser `api_server.py:3898`" is the dead `_fix_add_event`.

**b) As a v2 package**
```json
{
  "schema": "puffpai-package/1",
  "id": "calendar",
  "kind": "app",
  "name": "Calendar",
  "version": "2.0.0",
  "description": "Events, tasks, medicines and bills for your household on one month view.",
  "author": "Cypher Sisters",
  "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "setup": ["{python} -m pip install -r requirements.txt"], "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": {
    "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
    "changes": ["add_event", "add_task", "add_med", "add_bill",
                "edit_event", "edit_task", "complete_task", "delete_event",
                "delete_task", "take_med", "pay_bill"]
  },
  "ui": {
    "pages": [ { "id": "main", "title": "Calendar", "path": "/", "show": "in_desktop" } ],
    "tray": [ { "label": "Calendar", "icon": "icons/calendar.svg", "opens": "main" } ],
    "widgets": [ { "id": "upcoming", "type": "list", "title": "Coming up", "path": "/widget/upcoming" } ]
  },
  "needs": { "packages": [], "hosts": [], "keys": [], "hardware": { "ram_gb": 0.3 }, "brain": { "text": false, "images": false } },
  "setup_steps": [],
  "data": { "keep_on_remove": "ask" },
  "consent": "Calendar keeps your events, tasks, medicines and bills in its own data folder on this computer. Medicines and bills are personal, so it keeps them out of the brain's memory. It does not use the internet."
}
```
MCP tools: `add_event`, `add_task`, `add_med`, `add_bill`, `edit_event`, `edit_task`, `complete_task`, `delete_event`, `delete_task`, `take_med`, `pay_bill` (all change: yes); `list_events(days_ahead=7)`, `list_tasks(status)`, `list_meds()`, `list_bills(status)` (change: no). One line each, from the method docstrings. Plus, if file import comes back: `import_events(candidates)` (change: yes) fed by Archivist (see 4.2, "Accepts").

Pages: the native page must be rebuilt as a page the package serves (it imports Desktop components: `AppHeader`, `Panel`, `Button`, `Icon`). Data folder: `data/calendar/calendar.json`, same shape.

**c) Levels.** L1 missing: manifest, server, health, data folder, **and a page**: there is no standalone calendar page to reuse. L2 missing: MCP server (15 tools of logic exist). L3 missing: icon, consent, README. Also needs the PII and people questions in 4.2 answered before it can honestly say "Belongs".

**d) Effort: L.** The biggest logic (415 lines) and the biggest page (1,375 lines) with no standalone version, plus health and money data.

### 3.3 FreshTable

**a) Needs today**
- Manifest: surface `daily.kitchen`, 4 declared actions, `requires.ollama: true`, `ui.widget: "meals"` (validated, read by nothing, recon R2).
- Logic: `app_data.py:1036-1170`: `_guess_category` (`:1036`), `fresh_add_pantry` (`:1043`), `fresh_list_pantry` (`:1073`, filter by category or "low"), `fresh_add_shopping` (`:1099`), `fresh_list_shopping` (`:1122`), `fresh_create_recipe` (`:1142`, not on the allowlist). No remove, check-off or meal-plan function in Python: the pages do those by rewriting the whole document.
- Data: `freshtable.json` = `{pantry: [{id, name, emoji, category, quantity, maxQuantity, unit, priceEach, addedDate}], shoppingList: [{id, name, quantity, unit, category, estimatedPrice, checked}], mealPlan: [...], recipes: [{id, name, ingredients, instructions, createdAt}], last_updated}`.
- UI: native `freshtable/page.tsx` (863 lines, 2 actions), `ImportRecipes.tsx` (248 lines), iframe `public/freshtable-app.html` (941 lines) which calls `/api/pai/apps/generate` (`:555`, meal plans, chat) and `/api/pai/apps/ocr` (`:560`, photo of a receipt or recipe). Its "agent team" panel (`runAgentTeam`, `:570`) is a timed animation with one model call, not real agents. Home page reads it (`dashboard/page.tsx:1006`).
- Brain: none in chat; upload ingestion adds recipes and shopping items (`ingestion.py:1150-1158`, `:1200-1214`). Model: local, through `/apps/generate` and `/apps/ocr` (vision). Network: none.
- Recon table: correct, except the parsers it cites are dead.

**b) As a v2 package:** the full example in `02_PACKAGE_CONTRACT.md` already is FreshTable. Changes from that example, so it matches the real code:
```json
{
  "schema": "puffpai-package/1",
  "id": "freshtable",
  "kind": "app",
  "name": "FreshTable",
  "version": "2.0.0",
  "description": "Pantry, shopping list, meal plan and the recipes behind them.",
  "author": "Cypher Sisters",
  "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "setup": ["{python} -m pip install -r requirements.txt"], "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": {
    "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
    "changes": ["add_pantry", "add_shopping", "check_off_shopping",
                "remove_shopping", "add_recipe"]
  },
  "ui": {
    "pages": [ { "id": "main", "title": "FreshTable", "path": "/", "show": "in_desktop" } ],
    "tray": [ { "label": "FreshTable", "icon": "icons/pot.svg", "opens": "main" } ],
    "widgets": [ { "id": "list", "type": "list", "title": "Shopping list", "path": "/widget/list" } ]
  },
  "needs": { "packages": [], "hosts": [], "keys": [], "hardware": { "ram_gb": 0.3 }, "brain": { "text": true, "images": true } },
  "setup_steps": [],
  "data": { "keep_on_remove": "ask" },
  "consent": "FreshTable keeps your pantry, lists and recipes in its own data folder on this computer. Meal ideas and photo reading use the brain on this computer. It does not use the internet."
}
```
MCP tools:

| Tool | What it does | Changes | Source today |
|---|---|---|---|
| `add_pantry(name, quantity, unit, category)` | Add an item to the pantry | yes | `fresh_add_pantry` |
| `list_pantry(filter)` | Pantry items, or one category, or "low" | no | `fresh_list_pantry` |
| `add_shopping(name, quantity, category)` | Add to the shopping list | yes | `fresh_add_shopping` |
| `list_shopping()` | The shopping list | no | `fresh_list_shopping` |
| `add_recipe(name, ingredients, instructions)` | Save a recipe | yes | `fresh_create_recipe` |
| `check_off_shopping(name)` | Tick an item | yes | **new** (page-only today) |
| `remove_shopping(name)` | Remove an item | yes | **new** (page-only today) |

Pages: `freshtable-app.html` with three address changes (sync, generate, ocr), and its push fixed to send the whole document. The native page can wait. Data folder: `data/freshtable/freshtable.json`.

**c) Levels.** L1 missing: manifest, server, health, data folder. L2 missing: MCP server (5 tools exist, 2 new are small). L3 missing: icon, consent, README. Also needs the Core to offer "generate" and "read an image" to packages (4.2, "Brain for packages").

**d) Effort: S.** 135 lines of logic, a standalone page that already works, and no people or PII questions.

### 3.4 FitFam

**a) Needs today**
- Manifest: surface `daily.fitness`, 3 declared actions, a default `users` map with two placeholder adults (`alex`, `jordan`).
- Logic: `app_data.py:1173-1294`: `fit_log_workout(user, workout_type, duration, notes)` (`:1173`, updates streak), `fit_get_status(user)` (`:1211`), `fit_log_set(user, exercise_id, weight, reps, rpe, notes)` (`:1232`, per-set log). The recon range (`1173-1232`) missed `fit_log_set`.
- Data: `fitfam.json` = `{users: {<key>: {name, emoji, prefs: {level, type, duration}, goals, history: [{date, type, duration, notes}], sets: [{id, date, exerciseId, weight, reps, rpe, notes}], streak, totalWorkouts}}, last_updated}`. **Per person**, keyed by a short name. `security/app_data_store.py:23-24` describes one real file as "a named 15-year-old's health history".
- UI: native `fitfam/page.tsx` (1,073 lines, 2 actions), iframe `public/fitfam-app.html` (44 lines) + `fitfam-app.js` (66 KB React bundle, syncs at `:153-181`) + `vendor/react/`.
- Brain: none. Network: none. Model: none.

**b) As a v2 package**
```json
{
  "schema": "puffpai-package/1",
  "id": "fitfam",
  "kind": "app",
  "name": "FitFam",
  "version": "2.0.0",
  "description": "Workouts for each person in the household, with streaks and a history that stays on this computer.",
  "author": "Cypher Sisters",
  "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "setup": ["{python} -m pip install -r requirements.txt"], "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": {
    "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
    "changes": ["log_workout", "log_set", "add_person"]
  },
  "ui": {
    "pages": [ { "id": "main", "title": "FitFam", "path": "/", "show": "in_desktop" } ],
    "tray": [ { "label": "FitFam", "icon": "icons/fire.svg", "opens": "main" } ],
    "widgets": [ { "id": "streaks", "type": "list", "title": "Streaks", "path": "/widget/streaks" } ]
  },
  "needs": { "packages": [], "hosts": [], "keys": [], "hardware": { "ram_gb": 0.2 }, "brain": { "text": false, "images": false } },
  "setup_steps": [
    { "id": "people", "kind": "confirm", "title": "Name the people who will log workouts",
      "why": "FitFam keeps a history per person. Open FitFam and add each person." }
  ],
  "data": { "keep_on_remove": "ask" },
  "consent": "FitFam keeps each person's workouts in its own data folder on this computer. Workout history is health information, so it stays out of the brain's memory. It does not use the internet."
}
```
MCP tools: `log_workout(person, type, minutes, notes)` (yes), `log_set(person, exercise, weight, reps, rpe, notes)` (yes), `status(person?)` (no), `list_people()` (no, **new**), `add_person(name, emoji)` (yes, **new**; today people are edited only in the page).

**c) Levels.** L1 missing: manifest, server, health, data folder. L2 missing: MCP server; and the brain must know who "me" is to log for the right person (4.2, "People"). L3 missing: icon, consent, README.

**d) Effort: M.** Logic is small, but the per-person model and the minor's health data need the Core questions in 4.2 settled first.

### 3.5 Trivia

**a) Needs today**
- Manifest: surface `daily.games`, 1 action, `requires.ollama: true`.
- Logic: `trivia_get_stats` (`app_data.py:1299`), read-only. Results are written only by the page.
- Data: `trivia.json` = `{results: [{date, score, category, difficulty, ...}], last_updated}`. The page also keeps them in `localStorage` key `aerotrivia_results` (`trivia-app.html:1569-1579`) and merges by date (`:1598-1606`).
- UI: native stats page `trivia/page.tsx` (499 lines), game iframe `public/trivia-app.html` (1,686 lines) with a built-in `QUESTION_BANK` (`:921`) and new questions from `/api/pai/apps/generate` (`:1216`) when the model answers.
- Brain: none. Network: none. Model: local, optional (the bank is the fallback).

**b) As a v2 package**
```json
{
  "schema": "puffpai-package/1",
  "id": "trivia",
  "kind": "app",
  "name": "Trivia",
  "version": "2.0.0",
  "description": "Quiz rounds with scores. New questions come from the brain on this computer when it is running.",
  "author": "Cypher Sisters",
  "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "setup": ["{python} -m pip install -r requirements.txt"], "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": {
    "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
    "changes": ["record_result"]
  },
  "ui": {
    "pages": [ { "id": "main", "title": "Trivia", "path": "/", "show": "in_desktop" } ],
    "tray": [ { "label": "Trivia", "icon": "icons/question.svg", "opens": "main" } ],
    "widgets": [ { "id": "best", "type": "number", "title": "Best score", "path": "/widget/best" } ]
  },
  "needs": { "packages": [], "hosts": [], "keys": [], "hardware": { "ram_gb": 0.2 }, "brain": { "text": true, "images": false } },
  "setup_steps": [],
  "data": { "keep_on_remove": "ask" },
  "consent": "Trivia keeps your scores in its own data folder on this computer. New questions are written by the brain on this computer. It does not use the internet."
}
```
MCP tools: `stats()` (no, from `trivia_get_stats`), `record_result(score, category, difficulty)` (yes, **new**), `ask_question(category, difficulty)` (no, **new**, returns one question from the bank so the bot can quiz by voice).

**c) Levels.** L1 missing: manifest, server, health, data folder. L2 missing: MCP server (1 tool today). L3 missing: icon, consent, README.

**d) Effort: S.** One function, one standalone page with its own fallback.

### 3.6 Example: Greenhouse (`apps/_examples/greenhouse`)

**a) Today:** pure manifest: `data.default.readings: []`, vocabulary, two declared actions. Not installed because of the `_` prefix (`app_registry.py:883`). If copied into `apps/`, it gets: the deterministic list grammar (`app_fastpath.py`, "add X to readings", "show readings"), the `my_lists` brain tool (`api_server.py:2412-2443`), and the generic page `dashboard/app/dashboard/apps/[id]/page.tsx` (1,019 lines). This is the same path `puffpai persona new` uses (`persona_scaffold.py`).

**b) v2:** the "declarative list app" becomes a **template** Toolsmith copies when it makes a list app: a small generic server (lists from `puffpai.json` data, tools `<id>.add`, `<id>.list`, `<id>.remove`, `<id>.count`, a generic list page). Proposed manifest:
```json
{
  "schema": "puffpai-package/1", "id": "greenhouse", "kind": "app", "name": "Greenhouse", "version": "1.0.0",
  "description": "Soil moisture and bench temperature readings, written down and read back.",
  "author": "You", "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "start": ["{python}", "lists_server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": { "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" },
                 "changes": ["add", "remove"] },
  "ui": { "pages": [ { "id": "main", "title": "Greenhouse", "path": "/", "show": "in_desktop" } ],
          "tray": [ { "label": "Greenhouse", "icon": "icons/sprout.svg", "opens": "main" } ] },
  "needs": { "packages": [], "hosts": [], "keys": [], "brain": { "text": false, "images": false } },
  "setup_steps": [], "data": { "keep_on_remove": "ask" },
  "consent": "Greenhouse keeps your readings in its own data folder on this computer. It does not use the internet."
}
```
The list names (`readings`) go in a package-owned `lists.json`, not in the Core schema.

**c) Level 0 today; L1-L3 all come from the template once it exists. d) Effort: S** (one template, reused by every list app).

### 3.7 Example: Space Pictures (`apps/_examples/space_pictures`)

**a) Today:** a `feed` block: GET `images-api.nasa.gov/search?q={subject}...`, image host `images-assets.nasa.gov`, a subject choice list, refresh every 360 minutes, a card spec (JSON paths for image, headline, caption), credit and licence. The Core does everything: `feeds.py` (2,192 lines) validates (`validate_feed`, `:253`), opens one Bridge door per app (`sync_doors`, `:720`, through `egress_doors.register_app_doors`), asks consent (`set_allowed`, `:846`), fetches and caches (`refresh`, `:1399`), serves images (`api_server.py:7220`), puts card text in the chat prompt (`chat_context`, `:1912`) and may add a `<id>_lookup(topic)` tool (`lookup_tools`, `:1790`; whether this feed's URL passes `lookup_url_problem` is not verified). Off until the owner allows it.

**b) v2:** this is app logic in the Core, so it moves out. Two options: (1) its own small package; (2) one shared **feed-card package** (kind `tool`) that reads `feed` blocks from other packages and does what `feeds.py` does. Option 2 keeps declarative feeds cheap and keeps the Core clean. Proposed manifest for option 1:
```json
{
  "schema": "puffpai-package/1", "id": "space_pictures", "kind": "app", "name": "Space Pictures", "version": "0.2.0",
  "description": "A NASA picture on a subject you pick, shown as a card.",
  "author": "BuildBot example", "license": "Apache-2.0",
  "run": { "default": { "type": "command", "python": true, "start": ["{python}", "server.py", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 300 },
  "abilities": { "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp" }, "changes": [] },
  "ui": { "pages": [ { "id": "main", "title": "Space Pictures", "path": "/", "show": "in_desktop" } ],
          "widgets": [ { "id": "card", "type": "image", "title": "From NASA", "path": "/widget/card" } ] },
  "needs": { "packages": [], "hosts": ["images-api.nasa.gov", "images-assets.nasa.gov"], "keys": [], "brain": { "text": false, "images": false } },
  "setup_steps": [], "data": { "keep_on_remove": "delete" },
  "consent": "Space Pictures asks NASA's image library for pictures of the subject you pick, about every six hours. Only the subject word is sent."
}
```
MCP tools: `latest()` (no), `look_up(topic)` (no). Credit and licence lines go in the README and the page.

**c) Level 0 today. L1 needs the server and the two hosts; L2 the two tools. d) Effort: S** for this one package; **M** if the shared feed-card package is built instead.

---

## 4. Criteria derived from the five

### 4.1 What all five have in common (the real, de facto contract)
1. **One JSON document per app**, with a `last_updated` stamp, written atomically and owner-only (`app_data_store.write_json_secure`). Moves to `data/<id>/` unchanged.
2. **Pure functions over that document** that return one plain sentence ("Alarm set: ..."). These are already the right shape for MCP tools: plain input, plain answer.
3. **A page that pulls, merges and pushes the whole document**, polling a cheap `updated` stamp every 2 s.
4. **A `localStorage` copy in the browser** (all four iframe pages), so the page works when the server is down.
5. **No outside hosts.** Everything stays on the computer.
6. **Words for the router** (`vocabulary`) and **declared actions** that nothing turns into tools.
7. **A `children` flag** and a **`requires`** block.
8. **Two UIs for the same data** (native Next.js page + iframe HTML) for four of the five.
9. **Hard-coded entries in 8+ Desktop files and up to 4 Core files** (`app_data.py`, the action allowlist, `app_fastpath.HANDWRITTEN`, and for two of them `dashboard_widgets.py`).

In v2, 1, 2, 4 and 5 carry over. 3 becomes the package's own page talking to its own server. 6 becomes MCP tool descriptions. 8 becomes one page (the standalone HTML, where it exists). 9 disappears.

### 4.2 What the five need from the Core (some rows are now settled in 02, as marked)
| Need | Who needs it | Evidence | Proposal |
|---|---|---|---|
| **Brain for packages: generate and read an image** | FreshTable, Trivia | `/apps/generate` `api_server.py:6657`, `/apps/ocr` `:6687` | Core API `POST /v1/brain/chat` (group `brain`, 01), for text and image reading. **Settled in 02:** `needs.brain` is `{ "text": true, "images": true }`, so the wizard can warn on Yes when the picked model can't see. |
| **Notify the owner** (ring, show, speak) | AlarmFlow; later Calendar reminders | ringing lives in browser tabs (`FloatingPuff.tsx:128-145`, `honesty.py:166-169`) | Core API `POST /v1/notify {title, text, sound, speak, urgency}`; the Desktop (and voice, kiosk, phone UIs) shows it. Without this, AlarmFlow can never honestly pass Level 2. |
| **People** (who is "me", who is "Adult 2", who is a child) | FitFam, Calendar | `users` map (`fitfam/app.json`), `family` list with `role` (`calendar/app.json`), `to` field on events, tasks, meds | A small Core `people` list (id, name, emoji, adult or child) readable through the Core API, and the current speaker in each tool call's context. 01 says "household" is HomeBot-only; a people list is not household logic, but this needs the owner's call. |
| **Children** | all five declare it | `children.may_be_used_by_minor`, read by nothing (`app_registry.py:704-711`) | A manifest field `audience: { "minors": true|false }` that the Desktop and Concierge actually honour for a child profile. Or drop it until profiles exist. |
| **Personal data the brain should not remember** | Calendar (meds, bills), FitFam (health) | `app_data_store.py:23-24` | A per-tool flag in the manifest, e.g. `abilities.private: ["list_meds"]`, so Archivist keeps those answers out of memory and the knowledge index (the PII hold idea from 01, applied to tool results). |
| **Accepts files** (import from upload or a linked folder) | FreshTable (recipes, shopping lists), Calendar (events, schedules) | `ingestion.py:1140-1214` routes by type into app methods | Settled in 02: top-level `accepts: [ { "types": [".pdf", "text/*"], "tool": "add_recipe" } ]`. Archivist classifies a file, offers it to the package that accepts that type, with the owner's tick (as `ImportRecipes.tsx` already does). |
| **Pages built from Desktop parts** | Calendar (native only), all native pages | `calendar/page.tsx` imports `AppHeader`, `Panel`, `Button`, `Icon` | Either a small published UI kit (CSS + web components) packages can load from the Core, or the rule "a package page is plain HTML it serves itself". 02 says "web pages it serves itself" but doesn't say how a page gets the Desktop look. |
| **Package data API for its own page** | all | `GET/PUT /apps/<id>/data`, `/updated` | Not a Core thing in v2 (the package serves it), but the **pattern** (whole document + stamp + refuse to overwrite an unreadable file, `app_data.py:348-370`) should be in the package template and `04_DEVELOPERS.md`. |
| **Declarative feeds with no code** | Space Pictures, any card made by the wizard | `feeds.py` | A shared feed-card package (3.7, option 2), so "declarative" apps still need zero Core code. 02's `page` kind has no backend, so it cannot fetch. |
| **Declarative list apps with no code** | Greenhouse, every `puffpai persona new` app | `app_fastpath.py`, `persona_scaffold.py` | A "lists" package template (3.6). |
| **Moving v1 data in** | anyone moving from today's BuildBot | `app_data/<id>.json` or `<state>/app_data/` (`data_dir_for`, `app_data.py:54`) | One-time import step per package: "copy `<id>.json` into `data/<id>/`". Shapes are unchanged, so it is a copy. |
| **Background work inside a package** | AlarmFlow scheduler; Space Pictures refresh | | Allowed already (a package is a process), but Caretaker health checks should say "running" only if the background part is alive. Worth one line in 02's `health` rule. |

### 4.3 Port first: FreshTable
**Recommendation: port FreshTable first, then Trivia right after.**

Why FreshTable:
- It is already the worked example in `02_PACKAGE_CONTRACT.md`, so the first real package proves the page the owner reviews.
- It exercises most of the contract at once: a process, a health check, read and change tools, a page shown in the Desktop, a list widget, a data folder, and `needs.brain`.
- Its logic is small (135 lines) and pure, and a standalone page (`freshtable-app.html`) already works; three addresses change.
- It forces two decisions early that every later app needs: "brain for packages" (generate + vision) and "accepts files" (recipe import).
- It has no people or health-data questions, so it is not blocked on the owner's calls about people and children.
- It fixes two real rough edges on the way (recipe import refused, recipes dropped by the page push).

Trivia is the cheap second proof (one page, one tool today, a fallback bank). AlarmFlow should wait for the Core notify path; Calendar and FitFam need the Core people list (D12) built first.

---

## 5. Issues (settled in 01 and 02 unless noted; kept for the record)
- **Tool names with a dot.** Settled in 02 (field reference, `id`): shown to people as `freshtable.add_recipe`, sent to models as `freshtable__add_recipe`.
- **People and children:** settled by D12 (a shared Core people list; child profiles later). 01 puts "household" outside the Core; three of the five apps need at least a people list.
- **Notify** is settled: 01's Core API groups now include `notify`, and 02 lets a package call it with its `PUFFPAI_TOKEN`.
