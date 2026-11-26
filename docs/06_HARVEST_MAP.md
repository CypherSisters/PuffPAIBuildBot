# Harvest map: which existing pieces become the v2 Core

Status: written as the design on 2026-10-14; v2 is now built from it. Where this page and the code differ, the code is right. Architecture: `01_ARCHITECTURE.md`. Decisions: `00_INTENT_AND_DECISIONS.md` (D1: pieces are copied in and note where they came from; D9: old trees are read-only).

"We've got all the pieces. We just need to make them into a BuildBot." This page says, for every Core part, which piece to take, how much to change it, and what to leave behind.

## Commits read

| Repo | Folder | Branch | Commit |
|---|---|---|---|
| CypherSisters/PuffPAIBuildBot | `bb-next` (a v1 checkout) | improve/buildbot-next | `62253f94` for the files `08_V1_LESSONS.md` section 4 re-read (`build/toolsmith_run.py`, `security/toolsmith_cloud.py`, `installed.py`, `build/apps.py`, `build/make.py`, `drawbridge.py`, `build/yes.py`, `brain_tools_builtin.py`, `knowledge/my_data.py`, `integrate/page_reader.py`, `integrate/host_tools.py`, `build/toolsmith_cloud_loop.py`, `security/vault_inbox.py`, `integrate/run_here.py`) and for the files added from 08. Every other path was last checked at `f2495cfd` (reading started at `e7926bdc`). |
| the old staging repo (HomeBot) | `orin-build-merge` (a v1 HomeBot checkout) | orin-build | `279885d` |
| CypherSisters/PuffPAIBuildBot (zone provider rows only) | `bb-next` (a v1 checkout) | improve/buildbot-next | `58ca9129` (section 1, "Zone providers") |
| the old staging repo (zone provider rows only) | `orin-build-merge` (a v1 HomeBot checkout) | orin-build | `304fb4b4` (`zone3/`, `security/app_data_tags.py`, `security/scrub_and_vault.py`, `agents/pii_quality_gate.py`) |

Paths without a prefix are in `bb-next/src/puffpai/`. `orin:` means `orin-build-merge/src/puffpai/`. `dash:` means `bb-next/dashboard/`. Every path below was checked with `ls`/`wc`/`grep` at those commits; line numbers point at the `def` or constant.

Modes:
- **as-is**: copy, rename imports, add the provenance line. Behaviour unchanged.
- **adapt**: copy, then cut BuildBot- or HomeBot-specific parts and change interfaces to the v2 shape.
- **rewrite**: new code; the old file is read for ideas and tests, not copied.

---

## 1. The map

### Zone 1: Vault, data folder, linked folders, PII hold

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Vault store | `security/vault.py` (2,415 lines): `Vault` `:867`, `create` `:1134`, `unlock` `:1203`, `lock` `:1415`, `store` `:1441`, `retrieve` `:1450`, `delete` `:1462`; `_derive_key` `:793` (PBKDF2-HMAC-SHA256, `_PBKDF2_ITERATIONS = 600_000` `:99`), Fernet `:91`; machine key `create_machine_key` `:682` (scrypt + AES-GCM wrap, `:715-727`); `weak_pattern` `:428` | adapt | Keep the crypto, recovery code and throttling. Cut the key-broker call-stack check (`_require_key_broker` `:534`) once scopes become per-package injection. Note: 01 says "Fernet + PBKDF2"; the file also has a scrypt/AES-GCM machine-key wrap. |
| Who may read which key | `security/secrets_provider.py` (295): `AgentScope` enum `:53`, `SecretsProvider` `:130`, `get_secret` `:269` | rewrite | `AgentScope` is a closed enum naming HomeBot keys (HA_TOKEN, JELLYFIN_API_KEY, N8N_API_KEY, recon R1). v2: a package's `needs.keys` list, injected as env vars at start by Steward. Keep only "Archivist and Toolsmith-cloud are the only agent scopes". |
| PIN + recovery wizard step | `zone_vault.py` (1,023): `seal_vault` `:912`, `seal_vault_with_recovery` `:935` | adapt | Goes into the wizard package, not the Core. |
| Vault location | `security/vault_place.py` (1,025): `check_folder` `:395`, `save_folder` `:576`, `is_network` `:230`, `git_root_of` `:255` | adapt | Keep the "not on a network drive, not inside a git repo" checks. |
| PII hold | `security/vault_inbox.py` (658): `deposit` `:278`, `append_pii_record` `:341`, `drain` `:354`, `on_vault_opened` `:431`; `seal_file` `:573` (a locked-vault upload is sealed whole, never left plain); `knowledge/my_data.py` (977) `hold_upload` `:481`, `_restore_sealed` `:585` (put back on unlock) | adapt | The "seal now, file when the vault opens" idea is exactly v2's PII hold. |
| Find secrets and PII in text | `security/secret_detector.py` (156): `find` `:97`, `redact` `:128`; `security/data_classifier.py` (901): `DataClassifier` `:691`, `health_terms` `:377`, `password_spans` `:343` | as-is / adapt | `secret_detector` as-is. `data_classifier` adapt (check it for HomeBot word lists; not verified). |
| Per-turn PII scoping | `orin:security/turn_scope.py` (114): `install(app)` `:103`, `_before_request` `:84`; `orin:security/turn_writes.py` (129): `begin_turn` `:61`, `note_write` `:93`, `end_turn` `:74` | adapt | Both are Flask request hooks. In v2 they wrap a Concierge turn instead of an HTTP request. Not present in bb-next. |
| Data folder | `knowledge/my_data.py` (977; cited lines unchanged at `62253f94`): `data_dir` `:109`, `set_data_dir` `:219`, `my_files_dir` `:123`, `scan_once` `:654`, `start_watcher` `:795`, `ingest_one` `:509`, `status` `:821` | adapt | Cut the BuildBot state-file paths; point at `%LOCALAPPDATA%\PuffPAI\<bot>\`. |
| Linked folders | `knowledge/my_data.py`: `link_folder` `:275`, `unlink_folder` `:299`, `linked_folders` `:135`, `_walk` `:390` (never copies, `keep_original` in `ingest_one`) | as-is | Already "indexed in place, never copied". |
| Folder safety | `security/owner_folders.py` (561): `deny_roots` `:245`, `check` `:378`, `links_to_private` `:368`, `is_link` `:106` | as-is | |
| Atomic owner-only JSON write | `security/app_data_store.py` (246): `write_json_secure` `:172`, `ensure_secure_dir` `:121` | as-is | Also goes into the package template (every app needs it). |

### Zone 2: Brain

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Model slot: adapter interface | `inference/base.py` (73): `LLMBackend` `:18` (`chat` `:26`, `chat_stream` `:40`, `is_available` `:65`) | as-is | |
| Model slot: Ollama | `inference/ollama_backend.py` (296): `OllamaBackend` `:17`, `chat_turn` `:142` (tools + streaming) | adapt | Take URL, model and context from the one model file; no defaults in the class (recon: defaults also in `config.py:162`). Add `think: false` from the model profile (01 Zone 2): this file has no `think` field; v1's fix is only in `api_server._ollama_chat` `:1094`. |
| Model slot: llama.cpp / OpenAI-compatible | `inference/llamacpp_backend.py` (116): `LlamaCppBackend` `:27` | rewrite | It has no `chat_turn`, so the tool loop falls back to `chat(..., tools=)` (`brain_loop.py:340-345`). v2 needs one OpenAI-compatible adapter with tool calls (covers llama-server, LM Studio-style servers, vLLM). |
| Model settings | `config.py` (590): `get_llm_backend` `:525` | rewrite | Settings are in three files and two ports (recon R1). v2: one `model.json`. Leave Jellyfin/Calibre ports (recon `config.py:306-309`, not re-verified). |
| Model profile + tool budget | `model_profile.py` (468): `get_profile` `:161`; `model_catalog.py` (613): `fit_menu` `:367`, `TOOL_MODEL_MIN_B = 9.0` `:302`; `config/model_catalog.json` | adapt | Add `tool_budget` and `vision` per model. The catalog stays data. |
| Hardware census | `hardware_census.py` (585): `run_census` `:405`, `classify_hardware` `:379`, `usable_model_budget_gb` `:366`, `_windows_mem_bytes` `:130` | as-is | Jetson detection (`_detect_soc` `:238`) can stay; it is harmless data. |
| Brain health probe | `brain_health.py` (560), called from `setup_ops.py:165-167` | adapt | Remove the hard-coded 11434/11435 (recon `brain_health.py:38,43`). |
| Tool loop | `brain_loop.py` (867): `run` `:565`, `run_streaming` `:789`, `MAX_STEPS = 8` `:39` | adapt | One loop for chat, voice and routines. Steps come from the model profile. |
| Tool table | `brain_tools.py` (328): `make` `:104`, `register` `:121`, `unregister` `:137`, `register_provider` `:142`, `available` `:162`, `find` `:199`, `question_for` `:246` (the Yes card) | adapt | `available()` must pick by tool budget from the Registry instead of returning everything. `question_for` as-is. |
| Built-in tools | `brain_tools_builtin.py` (200; now also registers `office_docs` and `programs`) | adapt | Becomes the "always present" set from 01 (`list_installed`, `open_package`, `search_knowledge`, `checklist_add`, `ask_toolsmith`). Not read line by line. |
| Knowledge index | `knowledge/rag.py` (387), `knowledge/fts_index.py` (1,795), `knowledge/chunking.py` (45) | adapt | Archivist runs it. ZIM reading (`knowledge/zim_reader.py`, 718) becomes a `knowledge` package. |
| File reading for the index | `ingestion.py` (1,867): `ingest_file` `:995`, `classify_document` `:360`, `parse_recipe` `:392`, `parse_event` `:438`, `_llm_chat` `:334` | adapt | Keep extract + classify + index. **Rewrite** the app routing (`:1140-1214` writes straight into `AppData`); v2 offers the file to a package that `accepts` the type (see `05`, 4.2). |

### Zone 3: Bridge

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Open/closed + per-host allow | `security/egress_doors.py` (3,894): `run_posture` `:619`, `door` `:678`, `egress_allowed` `:775`, `require_open` `:814`, `door_states` `:846`, `is_registrable_hostname` `:2556`, `app_door_id` `:2578`, `register_app_doors` `:2670`, `app_door_consent` `:2833` | adapt | Keep the mechanism. Move the 19 built-in doors (`DOORS` `:191`, for example the Wikipedia and Gutenberg book doors named at `:841`) out into the packages that need them. Target well under 1,000 lines. |
| Ledger of what went out | `security/egress_ledger.py` (518): `build_record` `:316`, `append` `:409`, `record` `:443`, `read` `:454`, `last_used` `:507` | as-is | |
| Enforcement at connect time | `security/bridge_guard.py` (770, a `socket.connect` audit hook), `security/lan_guard.py` (483) | adapt | **In-process only.** It guards Core Python code. It cannot see a package running as its own process (Node, Docker, Go). See "Issues" below. |
| 127.0.0.1-only packages | `build/toolsmith_run.py`: `local_compose_text` `:1319`, `local_publish` `:1392`, `local_host_flags` `:1443`, `listen_addresses` `:1491`; the after-start check `Run._stop_exposed` `:3287`, `Run._compose_published` `:3347` | as-is | Steward applies these to every `docker_compose` run block and every `docker run` in a chained line, then checks what was really published (02). Under the Docker wall (D30) the one published port is the gate's (`zones/Z3_BRIDGE_PROVIDERS.md` 6.1). |
| Bridge wizard step | `zone_bridge.py` (637) | adapt | Into the wizard package. |

### Zone providers and the Core parts under them (PROPOSED, from `zones/`, D19 to D23)

Rows the zone docs add that the tables above don't already carry. bb-next cites are checked at HEAD **`58ca9129`** (10-15, `git show`, read only; the Z1C lines were first read at `62253f94` and are unchanged). `orin:` lines checked at orin-build-merge `304fb4b4`. Details and changes per row: `zones/Z1_VAULT_PROVIDERS.md` section 6, `zones/Z1_CLASSIFY_AND_LABEL.md` section 6, `zones/Z3_BRIDGE_PROVIDERS.md` section 6.

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Core keyring (X1) | `security/vault.py` `_wrap` `:1916`, `_unwrap` `:1931` | adapt | Fernet + PBKDF2 become AES-256-GCM + Argon2id; the record shape (salt, params, wrapped key) stays. One blob per item instead of one whole-vault blob (`_flush` `:2144`). |
| Core vault life, PIN, recovery (X2, X3) | `security/vault.py` `create_with_recovery` `:1148`, `_create` `:1158`, `check_pin` `:1239`, `screen_pin` `:1288`, `redeem_recovery_code` `:1319`, `add_recovery_code` `:1386`, `_rekey` `:1975` | adapt | PIN change becomes a rewrap only (no new DEK), so backups stay valid. |
| Throttle and idle lock (X2) | `security/vault.py` `_check_throttle` `:1865`, `_note_failure` `:1895`, `_watch` `:2223`, `watch_once` `:2235` | as-is | |
| v1 vault importer | `security/vault.py` `_unlock_legacy` `:2023`, `_upgrade_legacy` `:2052` | adapt | Becomes "I already have a BuildBot vault"; the v1 folder stays untouched. |
| `vault-store-local` (default `zone1.vault-store`) | `security/vault.py` `_atomic_write` `:2155`, `VaultMissing` `:767`, `_refuse_if_missing` `:1061`, `remember_place` `:2296`; `security/vault_place.py` `move_vault` `:838` (with `check_folder`, `is_network`, `git_root_of` above) | as-is / adapt | `move_vault` becomes the Core's store migration (copy, read back, commit once; X15). |
| Unattended key tier | `security/vault.py` `read_service_key` `:639`, `enroll_service_wrap` `:1753`, `remove_service_wrap` `:1786`, `read_service_secret_unattended` `:1834` (with `create_machine_key` above) | adapt | **Add AAD**: v1 seals service records with AAD `None` (`:1811`), so records can be swapped on disk unnoticed. |
| PII hold inbox | `security/vault_inbox.py` `ensure_inbox` `:226` (with `deposit`, `drain`, `seal_file` above) | adapt | Fernet inside the sealed box becomes AES-256-GCM. |
| Wizard PIN and recovery code | `zone_vault.py` `validate_pin` `:112`, `generate_recovery_code` `:744` (with `seal_vault_with_recovery` above) | adapt | Wizard package; the code must be typed back. |
| Floor pack: keys (X5, X8) | `security/secret_detector.py` `_SHAPES` `:34` (with `find`, `redact` above) | as-is, re-expressed as rules | Shapes become data; `env_line` and `secret_assignment` stay Core code. |
| Floor pack: SSN, card, bank, gov id, password | `security/data_classifier.py` `_valid_ssn` `:120`, `_cued_bare_ssns` `:128`, `_luhn_ok` `:215`, `_GOV_ID_PATTERN` `:513`, `_BANK_ACCOUNT_PATTERN` `:523` (with `password_spans` above) | adapt | Validators become `check` names. |
| Default label pack: health and the rest | `security/data_classifier.py` `_health_disclosures` `:420` (with `health_terms` above), patterns `:52` to `:560` | adapt | The `include_health` flag (`:695`) goes; health always runs. Leave the 500,000-char cut (`:714`, a silent fail-open; X8 no truncation). |
| Tiers P0 to P4 | `security/data_classifier.py` `PIIDetection.severity` `:670`; `orin:security/scrub_and_vault.py` `_TYPE_TIER` `:66`; `orin:security/app_data_tags.py` `P_TIER_SEVERITY` `:52` | adapt | One ladder. |
| Index rule "names stay open" | `ingestion.py` `_INDEX_AS_IS_TYPES` `:604`, `_needs_vault` `:607` | adapt | Becomes `person.name` `index: open` (Q2 answered by D25; names stay open as recommended there, `zones/ZONES_TOGETHER.md` X6). |
| File screen, fail closed (X9) | `ingestion.py` `screen_text_for_pii` `:895` | adapt | Calls the label engine. |
| Chat screen (the gate, X6) | `security/chat_privacy.py` `protect_text` `:326`, `hide_repeats` `:179` | adapt | A Concierge turn hook, not a route. |
| Schema labels (`data.labels`) | `orin:security/app_data_tags.py` `tag_document` `:257`, `_is_minor` `:86` | rewrite | Per-app code becomes a manifest list. |
| Scrub, don't store | `orin:agents/pii_quality_gate.py` `is_vault_worthy` `:145` | as-is | |
| Outbound screens (X19, X20) | `security/outbound_query.py` `screen` `:495`; `security/pasted_key_guard.py` `first_key_field` `:202` (with `toolsmith_cloud.clean` above) | adapt | All call one `classify(path: outbound)`. Leave `security/pii_classifier.py:21` (alias shim) and `knowledge/ingestion.py:642` `_detect_pii` (duplicate). |
| Built-in proxy, `core-proxy` (default `zone3.bridge-enforcer`, X4) | `box/assets/egress_proxy.py` `Proxy` `:168`, `answer_refusal` `:117`, `filter_block` `:89`, `looks_like_ip` `:124`, `sni_of` `:136` | adapt | One 127.0.0.1 listener per package; allow set from the policy snapshot; exact LAN grants allowed (today all private answers are refused, `:217`). Still CONNECT-only. |
| Package proxy environment | `box/jail.py` `:46-48`, `:114-117` (proxy variable names) | adapt | Set by Steward on Windows for native packages, and inside Docker services pointed at the package's gate (D30). |
| Docker wall (`container`-strength `zone3.bridge-enforcer`, first release, D30) | `integrate/run_here.py` `_service_problems` `:2085` (refuses host and foreign network modes, `privileged`, `cap_add`, devices), `compose_problems` `:2171`, `_NETWORK_KEYS` `:2052`; `box/jail.py:10-18` (the same shape on Linux: empty network, one proxy path in); `box/assets/egress_proxy.py` (the per-package proxy the gate forwards to); the 127.0.0.1 compose fix above for the gate's port | adapt | New: the compose override with one `internal: true` network per package, the small gate container (two fixed forwards, no decisions) and the Core probe container. None of these exist in v1. Details: `zones/Z3_BRIDGE_PROVIDERS.md` section 6.1. |
| Core's own check (X16) | `security/bridge_guard.py` `check` `:719`; `security/lan_guard.py` `install` `:454`, `proxy_endpoints` `:218` | adapt | Exits become `decide()` calls. v1's level where the hook allows everything is dropped. |
| `decide()` and switches | `security/egress_doors.py` `_switch` `:713`, `_bind_credential` `:1254` (with `egress_allowed`, `is_registrable_hostname` above); `security/outside_switches.py` `set_switch` `:513` | adapt | A missing switch means closed for every subject. |
| Ledger codes (X14) | `security/egress_ledger.py` `REASON_CODES` `:88` (with `build_record` above) | adapt | New codes `bridge_closed`, `switched_off`, `blocked_by_provider`, `labelled`, `needs_yes`; a validated `source` field. |
| AdGuard Home provider (`zone3.network-device`, after the first release, D23) | `orin:zone3/adguard_controller.py` `_own_addresses` `:146`, `block_rule` `:158`, `_split_rules` `:258`, `replace_rule_block` `:297`, `set_protection` `:411` | adapt | Watch first (D22). Drop HomeBot's container-on-the-box deployment; never a LAN sinkhole. |
| Change plans | `orin:zone3/engine.py` `enforce_preview` `:284` | adapt | A plan with steps and undo, not a count. |
| Never-block list (X18) | `orin:zone3/policy_engine.py` `_NEVER_BLOCK_CATEGORIES` `:64`, `_is_protected` `:71` | adapt | Core rule, not a provider's. |
| Pi-hole provider | `orin:zone3/pihole_controller.py` `_detect_api_version` `:103` (v5/v6) | adapt | Same contract as AdGuard. |
| First `zone3.policy-feed` | `orin:zone3/telemetry_domains.py` `TelemetryDB` `:201` | adapt | HomeBot's telemetry list as a feed package; blocks only. |

### The seven agents and the Bus

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Bus | `agents/bus.py` (176): `AgentBus` `:40`, `register` `:50`, `send` `:74`; `agents/envelope.py` (159): `Budget` `:46`, `Envelope` `:110`, `ReviewVerdict` `:146`; `agents/base.py` (113): `BaseAgent` `:38`, `ask` `:69`, `handle` `:99` | as-is | Rename `state_changing` to `changes`. Build it once (v1 builds it at three call sites: `api_server.py`, `routines.py`, `cli.py`; recon R1). |
| Roster | `agents/registry.py` (205): `ROSTER` `:70`, `build_team` `:142` | adapt | The seven stay fixed; extra agents come from Registry rows (D4). |
| Concierge | `agents/concierge.py` (132): `ConciergeAgent` `:44`; `_CATEGORY_TO_AGENT` `:33-41` | rewrite | The routing map is one of v1's three. v2 Concierge = the front of `brain_loop` + per-turn tool pick from the Registry. Its engine is never injected in v1 (recon R1). |
| Steward (runs packages) | `build/toolsmith_run.py` (4,440): `spawn_server` `:530`, `restart` `:558`, `restart_all` `:626` (start again after a Core restart), `stop` `:687`, `_strays_windows` `:742` and `_strays` `:788` (what serves on the app's port and runs from its folder), `_contain` `:980` and `_end_job` `:997` (Windows job objects), `job_work` `:1539`, `_job_pids` `:1571`, `tree_listen_ports` `:1597`; ports: `COMMON_PORTS` `:416`, `RESERVED_PORTS` `:423`, `reserved_ports` `:427`, `port_in_use` `:446`, `listening_ports` `:474`, `taken_ports` `:497`, `_free_port` `:2214`; `running_apps` `:506`, `remove_try_folder` `:330` (junction guard `_REPARSE_POINT` `:289`); `procflags.py` `hidden` `:53` (no console windows) | adapt | Lift these into a small `steward/runner.py`. `agents/steward.py` (144, HA + media) is **left behind**; HA and media become packages. The duplicate job-object code in `integrate/run_here.py:2740-2770` is left behind. |
| Drawbridge | `drawbridge.py` (712; cited lines unchanged at `62253f94`): `check_addition` `:519`, `decide` `:495`, `register_checker` `:391`, `instruction_shaped` `:161`, `ai_line` `:233`, `hide_ai_lines` `:290`, `hide_ai_lines_in` `:307` (nested tool answers), `readme_block` `:251`; `integrate/hidden_loader.py` (173, new): `found` `:140`, `in_file` `:166` (security-executor review before it lands); `agents/sentinel_agent.py` (220): `review` `:63`, `_check_addition` `:145`; `security/audit_log.py` (143) | as-is / adapt | `drawbridge.py` as-is (it is already generic). `sentinel_agent.py` adapt: drop `_quarantined_entities` `:198` and device monitor (HomeBot). Rename the agent id `sentinel` to `drawbridge`. |
| Archivist | `agents/archivist.py` (189): `_retrieve` `:120`, `_vault_engine` `:76` | adapt | Plus the Zone 1 data-folder pieces above. |
| Majordomo | `agents/majordomo.py` (150): queue `_append_queue` `:78`, `list_queue` `:84` | adapt | Drop `_n8n_client` `:64` (n8n becomes a package). Adds the Checklist. `routines.py` (1,468) not read; review before harvest. |
| Caretaker | `agents/caretaker.py` (206): `run_health_checks` `:83`, `restart_service` `:154` | adapt | Checks become "every Registry row's `health`". Drop `_check_jellyfin` `:141`, `_check_n8n` `:133`, `_check_chromadb` `:110`. |
| Toolsmith: fetch | `agents/toolsmith.py` (1,261): `ToolsmithAgent` `:445`, `_web_fetch` `:555`, `_require_door` `:645` | as-is | Already Bridge-checked and generic. |
| Toolsmith: adopt loop | `build/toolsmith_run.py`: `run_job` `:4325` (`STEPS_PER_APP` `:55`, `APP_MINUTES` `:57`), `read_files` `:1670`, `doc_links` `:1195`, `readme_images` `:1689`, `install_command` `:1757`, `winget_search` `:1809` (package map near `:1781`), `needs_admin` `:1854`, `run_elevated` `:2072`, `undo_item` `:2036`, `command_problem` `:1070`, `open_in_browser` `:1027`, `own_files` `:186`, `repo_key` `:4394`, `main_page_ok` `:4426`; command timing `COMMAND_WAIT_S` `:65`, `LONG_COMMAND_S` `:76`, `BUILD_COMMAND_S` `:95`, `BUILD_QUIET_S` `:96`, `_PIPE_CUT` `:106`, `_BACKGROUND` `:108`; `REPEATS_TO_END` `:59`, `READS_PER_TRY` `:74`; `Run._main_first` `:3378`, `Run._desktop_done` `:3621`, `Run.give_up` `:3760`, `Run._read_check` `:3872` | adapt | Its output changes from "a row in Toolsmith's own registry" (`registry` `:237`) to "a package folder with a `puffpai.json`", installed through the Package Manager. Split the 4,440 lines into adopt + runner. `Run.install_program` `:3137` changes: a missing runtime raises a Checklist step and the try pauses, never "carry on, or give_up" (03). |
| Toolsmith: run notes table | `build/runbook.py` (841; existed at `f2495cfd` but was missing here): `RUN_TABLE` `:33`, `package_runner` `:99`, `built_dir` `:115`, `server_script` `:158`, `_client_only` `:169`, `detect` `:243`, `api_settings` `:322`, `served_configs` `:392`, `real_port` `:414`, `fix_env_text` `:426`, `api_override` `:439`, `prepare_compose` `:489`, `example_copies` `:545`, `MAIN_SERVICES` `:593`, `readme_open_ports` `:603`, `main_page_order` `:625`, `not_main_page` `:655`, `_cred_text` `:695`, `readme_credentials` `:704`, `sign_in_line` `:730`, `banners` `:738`, `request_counts` `:773`, `outside_named` `:805`, `judge` `:816` | as-is / adapt | The data table 03 3.3 asks for. `RUN_TABLE` becomes `settings\runbook.json` or a data file of the Toolsmith code. |
| Toolsmith's zone | `security/toolsmith_zone.py` (765, new): `zone_for` `:271`, `folder_problem` `:307`, `command_check` `:496`, `compose_refusal` `:594`, `scrub` `:671`, `unscrub` `:688`, `shell_env` `:709`; used by `Run._zone` `:3212` | adapt | Paths change to the v2 layout (01 "Toolsmith's zone"). Brings `tests/test_toolsmith_zone.py`. |
| Toolsmith: make | `build/make.py` (1,986; cited lines unchanged at `62253f94`; `_make_with_toolsmith` `:1055` holds the reuse-needs-fit rule, `model_now` `:1374` feeds `built_with`): `candidates_of` `:240`, `yes_covers` `:122`, `class_of` `:266` | adapt | Output = an ordinary package folder checked with `puffpai check`. Leave the old view/scaffold coupling (`view_for` `:86`, `page_of` `:108`). |
| Toolsmith: cloud option | `build/toolsmith_cloud_loop.py` (147): `run` `:79`, `anthropic_tools` `:55`; `security/toolsmith_cloud.py` (1,155): `FIND_CALLERS` `:78`, `MODELS` `:97`, `DEFAULT_MODEL` `:102`, `CONSENT_TEXT` `:113`, `toolsmith_scope` `:167`, `_check_scope` `:181`; session lease `_Lease` `:238`, `keep_choice` `:316`, `set_keep` `:333`, `take_lease` `:438`, `take_for_yes` `:446`, `drop_lease` `:456`, `lease_line` `:499`, `on_vault_opened` `:567`, `wait_for_vault` `:587`; saved-key wish `record_wish` `:693`, `wished_cloud` `:714`, `held` `:724`, `choose_cloud` `:769`; `clean` `:878`, `send` `:966`, `ask_json` `:1042`, `record_usage` `:1106`, `job_cost` `:1132`; `security/keys.py` `store_before_setup` `:195`; `build/yes.py` `give` `:135` takes the lease | as-is | Already scoped, key from the vault, session lease (03 step 5). `ask_json` also serves finding: screened goal for search phrases (D14) and the cloud rank (D15). |
| Toolsmith: added sources (D99) | `catalogs/searchers/codeberg.py`, `npm.py`, `pypi.py`, `huggingface.py`, `mcp.py`, `hacs.py`, `commons.py`, `web.py`, `knowledge.py`; `knowledge/zim_reader.py` (copied whole to `zone1/zim_reader.py`); `buildbot-round3-notes/copy-what-works/` for ClawHub, skills.sh and the Hermes index | adapt | Readers only, row-driven (`toolsmith/shelves.py`, `toolsmith_host/knowledge_readers.py`). Left behind: snapshots and vectors, the budget pools, goal words, `openverse.py` (service down). |
| Toolsmith: search sources | `catalogs/searchers/github.py` (2,061; URL templates `:210-218`, `search` `:661`), `awesome_selfhosted.py` (159), `mcp.py`, `pypi.py`, `npm.py`, `huggingface.py` | adapt | Keep as data-driven sources. Drop goal-specific tuning (`catalogs/goal_words.py:5` SpaceBot). Most of `catalogs/` (39 files, 24,947 lines) is not harvested; not reviewed file by file. |

### Plumbing

| v2 part | Harvest from | Mode | Leave behind, and why |
|---|---|---|---|
| Registry | Pattern: `orin:capability_registry.py` (1,721): `Capability` `:77` (`id, domain, label, authority_tool, data_source, access, also_tools, keywords, ...`), `set_skill_overlay` `:1012` (add rows without shadowing core ids), `runtime_availability` `:1105` (probed, not declared), `tools_for_query` `:1219`, `describe` `:1626` ("what can you do" from the same source), `validate(live_tool_names)` `:1691`. Inputs to merge: `installed.py` (388, `listing` `:299` stitches 9 sources, `_toolsmith_apps` `:96` to `_my_data_rows` `:283`, new `_program_rows` `:247`), `app_registry.py` (1,437), `skills.installed` `:147`, `mcp_client._read` `:212` | rewrite | Take the **shape and the three rules** (one row per thing, health probed, `validate` fails on a missing tool). Leave the ~50 hand-written HomeBot rows and keywords; in v2 rows come from `puffpai.json`. Leave v1's five lists. Leave `app_registry._FORBIDDEN_KEYS` `:188` (v2 packages do bring code, as their own process). |
| Package Manager | `drawbridge.check_addition` `:519`; `build/yes.py` (789; cited lines unchanged): `give` `:135`, `sha` `:65`, `covers` `:113`; manifest checks in `app_registry.py` (size cap `:92`, id rule `:139`) | rewrite | New `add/remove/update` around those parts. v1 has no single install path. |
| Checklist | Ideas from `build/toolsmith_run.py`: `beyond_commands` `:1873` (finds README steps the bot can't run), `beyond_list` `:1930`, `beyond_words` `:1969`, the admin message (`:2011` at `f2495cfd`; moved, not re-located), `undo_item` `:2036`; `Run.install_program` `:3137` (becomes a Checklist pause, 03) | rewrite | New primitive (01). v1 has only one-off strings. |
| Core API | Auth: `api_server.py` `_PUBLIC_ENDPOINTS` `:717`, `_check_api_key` `:759`, `_app_caller_class` `:5502`; `security/paired_devices.py` (205): `is_paired` `:181`, `lookup` `:165`; `security/api_key_store.py` (207). Route ideas: `developer_api.py` (414, read-only route pattern), `/apps/generate` `:6657`, `/apps/ocr` `:6687` (become one route, `POST /v1/brain/chat`, for text and image reading) | rewrite | Leave `api_server.py` (14,154 lines, 183 routes). Lift only named helpers. |
| Core MCP server | Nothing to harvest: grep for `FastMCP`, `mcp.server`, `stdio_server` found no MCP server in bb-next. `mcp_client.sdk_available` `:316` shows the MCP SDK is already an optional dependency. | rewrite (new) | |
| MCP client | `mcp_client.py` (1,181): `parse_target` `:229`, `_register` `:130`, `tool_name` `:161`, `_read` `:212`, `_write` `:224`, `_log` `:308` | adapt | Servers come from Registry rows, not `<state>/mcp_servers.json`. Tool names from the package id. |
| `read_app` / page reader | `integrate/page_reader.py` (415): `read` `:355`, `_default_hint` `:169`, `browser_path` `:251`, `_devtools_port` `:270`, `stop_profile_browsers` `:334`; `integrate/host_tools.py` (449): `plain_read` `:158` (the fallback when no browser can be driven), `_start_question` `:391`, `_read_question` `:396`, `provide` `:408` (`read_app`, `start_local_app`, `use_local_app`) | as-is / adapt | `page_reader` as-is. `host_tools` adapt into the Core's `read_app` and `open_app`. 08 row 20 records a live 10-14 proof on the 9B model (a screenshot; not re-run here). |
| `use_app_api` (later option, 03) | `integrate/run_here.py` `ops_from_doc` `:3790` | adapt | Only this function; the rest of `run_here.py` stays behind. |
| The owner's own programs (PROPOSED, 01) | `programs.py` (1,032, new): `is_shell` `:127`, `read_help` `:295`, `specs_from_help` `:338`, `register` `:392`, `always_allowed` `:530`, `run_cli` `:536`, `desktop_exec` `:630`, `_start_window` `:665`, `launch` `:699`; `programs_api.py` (129, new), routes `:65-121`; `box/cli_tools.py` `parse_help` `:274`, `list_subcommands` `:345` | rewrite | Into Registry rows `kind: program` / `kind: desktop` and the Core tools `run_program` and `open_in_program`. "Always allow" per program is allowed (D16). |
| Office tool package (built, D136; `packages/office`, `core/puffpai_core/owner_files.py`) | `office_docs.py` (426, new): `allowed_file` `:69`, `keep_original` `:113`, `make_document` `:218`, `edit_document` `:256`, `edit_question` `:379` | adapt | Becomes a `tool` package with an MCP server, not Core code. Ships in the default bundle, removable (D17). |
| The owner's own code folder (PROPOSED, 01) | `build/apps.py` (948): `OWN_SUBFOLDER` `:740`, `local_folder_problem` `:743`, `_data_folder_refusal` `:778`, `_own_code_refusal` `:836`, `from_local_folder` `:871` | adapt | The refusals; the folder itself goes through `add(<folder>, link=true)`. |
| Skills | `skills.py` (749): `skills_dir` `:51`, `parse_frontmatter` `:99`, `read_skill_file` `:131`, `installed` `:147`, `find` `:167`, `requirements` `:241`, `missing_programs` `:309` | as-is | agentskills `SKILL.md` format. `security/skill_programs.py` and `skill_key_use.py` not read. |
| Wizard steps | `hardware_census.run_census` `:405`; `model_catalog.fit_menu` `:367`; `setup_ops.py` (1,160, Ollama probe `:165-167`); `zone_vault.seal_vault` `:912`; `zone_bridge.py`; `build_interview.propose` `:474`; `first_run.py` (680); `dash:app/onboarding/` (18 .ts/.tsx files) | adapt | Becomes the `wizard` package with data-defined steps. Leave `wizard/` (38 files, 20,840 lines, incl. `wizard/runner.py` 1,255), the second engine. |
| Desktop layout | `dashboard_widgets.py` `get_layout` `:754`, `save_layout` `:776`, `arrange` `:842` | adapt | Only these three, into the default Desktop package (01 "How the UI works"). The built-in widget catalog stays behind (section 2). |
| Default Desktop UI | `dash:` (Next.js; `dash:app` is about 75,000 lines of .ts/.tsx): chat, `_components/Avatar/*`, `_components/Widgets/WidgetBoard.tsx`, `dashboard/apps/_components/ui.tsx`, `dashboard/apps/[id]/WebAppFrame.tsx`, `_lib/hooks/*` | adapt | Becomes the `ui` package. Delete every per-app list: `dashboard/_lib/menuAside.ts:205-225`, `_lib/surfaceMap.ts:86-90`, `_lib/services/appService.ts:3`, `dashboard/_components/QuickSearch.tsx:30`, `NavBar/SearchPill.tsx:28`, and the per-app reads in `dashboard/page.tsx:215-216,1006`, `WidgetBoard.tsx:130,234`, `FloatingPuff.tsx:131`. Tray, pages and widgets come from the Registry. Trim hard: most of the 75k lines are v1 feature pages. |
| Avatar | `custom_avatar.py` (285): `.glb` checks `_GLB_MAGIC` `:61`, `MAX_UPLOAD_BYTES` `:48`, `resolve_within` `:82`; `dash:app/_components/Avatar/PuffCloudAvatar.tsx`, `TalkingHeadAvatar.tsx`, `AvaturnAvatar.tsx`, `useAvatarCharacter.ts` | adapt | One stored `custom.glb` (`STORED_NAME` `:58`) becomes one `avatar` package per face. Only the cloud logo avatar ships by default (standing rule). `avatar_generator.py` (225) not read. |

---

## 2. Leave behind

| v1 layer | Size | Why not | Evidence |
|---|---|---|---|
| `finding/` | 13 files, 5,509 lines | An older find path beside `build/`. Still registered as chat tools every turn, so removing it changes behaviour today; v2 just never copies it. | `api_server.py:2389-2393` (`finding.tools.register_all`); recon R3 |
| `assemble/` | 20 files, 7,377 lines | The ASSEMBLE step; replaced by Toolsmith **make** producing a normal package. Hard-codes its model and port. | `assemble/toolsmith_loop.py:50-51` (`qwen3.5:9b`, `127.0.0.1:11435`); still registered `api_server.py:2401-2403` |
| `webapps/` | 20 files, 9,951 lines | A second app host and list (port 4271, recon R2). v2: adopted packages. | recon R2 |
| `looks/` | 11 files, 2,930 lines | Legacy per recon R3; contents not reviewed here. | recon R3 |
| `integrate/run_here.py` (except `ops_from_doc`) | 3,841 lines | A second runner with its own copy of the Windows job-object code. | `integrate/run_here.py:2740-2770` vs `build/toolsmith_run.py` about `:955-1010` at `62253f94` (`_SUSPENDED` `:955`, `_JOBS` `:960`) |
| `build/classify.py`, `build/decide.py`, `build/find.py`, `build/apps.py` (except `_search`, `rank` and the folder refusals harvested above and in 03) | 328 + 490 + 377 + 620 lines (`build/apps.py` is 948 at `62253f94`) | Scoring, similarity floors and goal special cases. v2 Toolsmith reads READMEs and asks the owner; search sources are data. | `build/apps.py:109` (WorldNews), `catalogs/goal_words.py:5` (SpaceBot) |
| `wizard/` incl. `wizard/runner.py` | 38 files, 20,840 lines | The second wizard engine (12-skill card runner) beside `first_run.py`. | recon R3; `wizard/runner.py` 1,255 lines. The recon's "imported by 139 modules" was not reproduced (a grep for runner imports found about 17 files in `src/` + `tests/`). |
| Routing maps: `rulepacks.py` + `config/rulepacks/*.json` (8 packs), `router.py`, `concierge._CATEGORY_TO_AGENT` | 664 + 369 lines + JSON | Three routing maps. v2 matches requests against Registry descriptions. | `agents/concierge.py:33-41`; `router.py:66` (`_APP_KEYWORDS`) |
| `api_server.py` | 14,154 lines, 183 routes | The monolith mixing base and feature routes. Lift named helpers only (table above). | `grep -c "@app.route"` = 183 |
| Per-app code in the Core: `app_data.py` per-app methods, `app_fastpath.HANDWRITTEN`, `api_server.py` `_fix_add_*` / `_verify_and_fix`, `_ALLOWED_APP_ACTIONS` | ~1,000 + ~600 lines | App logic moves into the app packages (`05`). The fix handlers have no callers. | `app_fastpath.py:71`; `api_server.py:3790-4400`, `:7051`; `05` section 2.3 |
| `dashboard_widgets.py` built-in widget catalog (the three layout functions are harvested, above) | 912 lines | Hard-coded calendar and alarm widgets; v2 widgets come from manifests. | `dashboard_widgets.py:105-117` |
| `installed.py` stitching, `app_registry.py` | 388 + 1,437 lines | Two of the five lists of installed things. | recon R1 tangle 7 |
| `agents/steward.py` (HA + media), HomeBot ports in `config.py` | 144 lines | HomeBot jobs in a generic base; they become packages in a HomeBot bundle (D8). | `agents/steward.py:1-12` docstring |
| `ui/` (old Tk desktop) | 17 files, 5,753 lines | Replaced by the Desktop. Its app launcher already fails: it imports `router.detect_app_launch`, which does not exist. | `ui/main_window.py:919-920`; grep for `def detect_app_launch` finds nothing |
| `../Applications/` HTML originals | 6 files | Older copies of the app pages, with Google Fonts, cdnjs and a direct `localhost:11435` call. The cleaned copies live in `dash:public/`. | `05` section 2.2 |
| `catalogs/` except the searchers listed above | most of 39 files, 24,947 lines | Goal-tuned catalogs and seed lists. Not reviewed file by file; harvest more only with a reason. | |

---

## 3. Rough sizing

| Set | Lines (Python) |
|---|---|
| v1 `src/puffpai` today | **240,527** in 399 files (recon said 240,461 at `fde943d0`) |
| bb-next files named in the harvest tables (Zone 1-3, agents, Toolsmith, plumbing; excludes the dashboard) | about **39,000** (`wc -l` over the bb-next files named in section 1: 39,074) |
| orin-build-merge files (`capability_registry.py`, `turn_scope.py`, `turn_writes.py`) | 1,964 |
| Raw harvest total | about **41,000**, so about 17% of v1 |

Since `f2495cfd` (08 section 4): adding `build/runbook.py` (841), `security/toolsmith_zone.py` (765) and `integrate/hidden_loader.py` (173) grows the raw harvest by about 1,800 lines, and cited files grew (`toolsmith_run.py` 4,440, `toolsmith_cloud.py` 1,155). The totals above and below were not re-counted.

Six files are about 39% of that raw total (16,065 lines) and carry most of the cutting: `build/toolsmith_run.py` 4,179, `security/egress_doors.py` 3,894, `security/vault.py` 2,415, `build/make.py` 1,915, `ingestion.py` 1,867, `knowledge/fts_index.py` 1,795.

Estimate after adapt and rewrite: Core **15,000 to 20,000 lines** of Python (my estimate, not measured), plus the wizard and Desktop as packages outside the Core. That is 6 to 8% of v1. 01's goal is "small enough for a frontier model to read whole in one sitting". 15,000 lines is roughly 150,000 to 200,000 tokens, which fits a large context but not a 200k one with room to work. **Suggest a hard budget: Core at most 15,000 lines of Python, tests excluded**, and every file over 1,000 lines must justify itself.

---

## 4. Provenance rule

Every file copied into v2 carries one line at the very top (after a shebang or encoding line if the file needs one):

```
# Harvested from <repo>@<commit>:<path> (<mode>)
```

- `<repo>`: the GitHub repo name, not the folder: `PuffPAIBuildBot` for bb-next, `PuffPAI` for orin-build-merge (HomeBot).
- `<commit>`: 8-character short hash of the commit read.
- `<path>`: path inside that repo, forward slashes.
- `<mode>`: `as-is`, `adapted` or `rewritten-from`.
- More than one source: one line each.

Examples:
```
# Harvested from PuffPAIBuildBot@f2495cfd:src/puffpai/security/egress_ledger.py (as-is)
# Harvested from PuffPAIBuildBot@62253f94:src/puffpai/build/toolsmith_run.py (adapted)
# Harvested from PuffPAI@279885dd:src/puffpai/capability_registry.py (rewritten-from)
```
- TypeScript, JavaScript: `// Harvested from ...`. HTML: `<!-- Harvested from ... -->`. CSS: `/* Harvested from ... */`.
- JSON and other files without comments: no header; one row in `HARVEST.tsv` at the repo root instead.
- `HARVEST.tsv` lists **every** harvested file anyway (v2 path, repo, commit, source path, mode, date), so `puffpai check` or a test can confirm each header matches a row.
- Rewritten files that only took ideas use `rewritten-from`, so a reader knows where to look for old tests and bug history.
- The puff puff pass signature is never removed from a harvested file.
- Copyright lines in harvested files stay as they are.
- **A harvested file brings its tests, and they pass before the file lands.** (9 v1 test failures already existed at `0b5af56`, per the orchestrator's 10-13 note; not re-run, since tests may not run in bb-next.)

---

## 5. Issues found while mapping (for the report)

1. **The Bridge cannot block a native package process on Windows with today's parts.** (Settled by D10, amended by D26 and D30: proxy for native packages, stopped at once if caught going around it (D26); the Docker wall is in the first release for Docker packages (D30), no longer "later"; 02 carries the honest note.) Today's enforcement (`security/bridge_guard.py`, `security/lan_guard.py`) is a Python `socket.connect` audit hook inside the Core process. Package processes (Node, Docker, Go, another Python) are outside it. `box/jail.py` (proxy env, port 3128) is the Linux box path. Options: a local proxy every package is started with (only honoured by well-behaved software), Windows Firewall rules per program (needs admin, a Checklist step), or say plainly in 02 that `needs.hosts` is checked at review and logged, not enforced. The owner's call was made (Q-BRIDGE -> D10, then D26 and D30). Parts for the wall: the Docker wall row in the zone table above.
2. **No Core MCP server exists** to harvest; it is new work, not assembly.
3. **The llama.cpp adapter has no tool calls** (`inference/llamacpp_backend.py`), so "any local LLM" (01) needs one new OpenAI-compatible adapter.
4. 01 describes the vault as "Fernet + PBKDF2 600k"; the file also uses scrypt + AES-GCM for the machine key (`security/vault.py:715-727`). Settled: 01 now has the vault wording fix.
