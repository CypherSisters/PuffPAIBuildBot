# Zone 1: classify and label

Status: written as the design on 2026-10-15; v2 is now built from it. Where this page and the code differ, the code is right. Decisions: `00_INTENT_AND_DECISIONS.md` (D19 to D31, "one data folder", "choice with awareness", "works over hardening", D14). Package format: `02_PACKAGE_CONTRACT.md`. Code claims cite `path:line` at bb-next `62253f94` (`bb:`; the cited lines were re-checked unchanged at HEAD `58ca9129` on 10-15) and orin-build-merge (`orin:`); anything else says "not verified".
**The owner's answers are recorded in 00 (D24+) and 07; where they differ from this doc, 00 wins.**
Seams: the provider shape, the slot names, the event and label field names and the floor numbering (X1 to X31) are canonical in `ZONES_TOGETHER.md`; this doc uses the same names.

Scope: what Zone 1 finds (detectors), what it calls it (labels), and what a label causes (policy). Vault storage and unlock belong to the encryption SME; the Bridge to the security SME; the cross-zone flow to the architect. The interfaces this doc needs from them are in section 9.

## 1. The words

- **Detector**: finds things in text and returns spans with labels and confidence. Never sees a file path, never returns text.
- **Label**: a name for a kind of data (`id.ssn`, `health.medication`, `custom.clients`), with a **tier** and **effects**.
- **Label pack**: labels, rule detectors and effects as DATA (JSON). No code.
- **Effects**: what a label causes: held in the vault, kept out of the open index, never sent to the cloud, needs a Yes to share, expiry.
- **Floor**: the minimum the Core enforces itself, whatever providers are installed (D20). Section 4.

## 2. The ladder (from HomeBot, `orin:security/app_data_tags.py:35`)

| Tier | Name | Example | Default effects |
|---|---|---|---|
| P0 | public | a recipe from a website | open index; may leave under normal Bridge rules |
| P1 | household | her shopping list, her notes | open index; leaves only by a package's declared hosts; cloud screen keeps it |
| P2 | personal | full name, email, phone, plate, last 4 digits | value held in vault; index shows a marker (except `person.name`, below); cloud screen removes it; a package with internet hosts needs a Yes to receive it (`ask_each`; the owner may choose "always for this app and this kind of data", D31(a)) |
| P3 | sensitive | home address, birthday, school, exact location, health in free text, a quasi-identifier set, custom labels by default | as P2, plus: shown only while the vault is open; every send needs its own Yes naming the kinds, unless the owner chose "always for this app and this kind of data" (warning plus PIN or Windows Hello, D31(a), D29) |
| P4 | critical | SSN, government id, card, bank account, password, keys and tokens, any data about a child, structured health | as P3, plus: never "always allow"; never to the cloud; keys, tokens and passwords never leave as text at all and never reach the brain, even with the vault open (D31(b)) |

Rule: **unsure rounds up.** A label with no tier is P3. A detector that is unsure of a P3 or P4 label reports it as `maybe`, and `maybe` counts as the label on every path (section 3.3).

## 3. Provider slots

Three slots: `zone1.detector`, `zone1.label-pack`, `zone1.retention` (contract 1; names from `ZONES_TOGETHER.md` section 1). Each is a package (D19, D21). The first release ships one default of each (D23, section 6).

### 3.1 `zone1.detector`

Two forms, so most community detectors never need to run code:

| Form | Runs as | Who may publish | Risk |
|---|---|---|---|
| `rules` | data in a label pack, run by the Core's own engine | anyone | none: no code |
| `process` | the package's own process, stdio JSON lines, inside the Core's detector sandbox (section 5) | anyone; community form is off until the owner turns it on | sees raw text by nature |

**Rule kinds** (the `rules` form): `terms` (word list, whole words, case-folded), `regex` (with an optional `check`: `luhn`, `ssn_valid`, `vin_check`, `iban_mod97`), `near` (a pattern counts only within N characters of a cue word, as v1 SSN cues `bb:security/data_classifier.py:114`), `schema` (a field path in a package's data, as `orin:security/app_data_tags.py:137`), `people` (a name on the D12 people list), `brain` (a plain-words description the local model judges; files only, in the background).

**Process interface** (one JSON object per line on stdin, one reply per line on stdout):

```json
{"op":"scan","id":"c-41","path":"files","lang":"en","text":"...up to 8,000 chars...","labels_wanted":["custom.clients"]}
{"id":"c-41","hits":[{"start":120,"end":131,"label":"custom.clients","confidence":0.82}]}
{"id":"c-41","error":"too_long"}
```

- Inputs: `text` (always text; the Core extracts files, section 3.4), `path` (where it came from, as a word, never a file path: `chat` | `files` | `package_data` | `outbound`), `lang`, `labels_wanted`. This is the one `classify` interface (`ZONES_TOGETHER.md` section 2); it is a direct Core call, never a Bus message, because it carries raw text.
- Output: spans only. **The Core recomputes the value from the offsets.** Any other field, a span outside the text, or a label the package did not declare in `detector.emits`, is dropped and logged.
- Errors: `too_long`, `unsupported`, `busy`. A crash, a timeout or bad JSON counts as an error. What happens on error depends on the path (3.4).
- Startup: `{"op":"hello"}` returns `{"emits":[...],"version":"..."}`; it must match the manifest or the detector is off.
- Built (D185, `core/puffpai_core/zone_providers/`): this interface, for the program in `detector.command`, off until the owner turns it on. The Core sends the text with every floor span (keys, passwords, ID, card and bank numbers, child names) as `*` of the same length, accepts an optional `tier` on a hit that may only raise it, and runs the budgets of 3.4 (150 ms per 8,000 characters, 30 s per file). Not built: the background rescan of a text marked not fully checked.

**Combining detectors.** All installed detectors run (union). Spans that overlap merge; the merged span keeps every label. The span's tier is the highest of its labels. Each label has `act_at` (default 0.6) and `review_at` (default 0.3). A hit between them is `maybe`. The Core adds `tier`, `maybe` and `by` (detector id) to each hit and publishes the result as `data.labeled` (`labels: [{label, tier, confidence, maybe, by}]`, `top_tier`, `ZONES_TOGETHER.md` section 2). A detector can only add labels. Nothing removes a label except the owner (section 4, F6).

**Linkage (quasi-identifiers).** After the union, the Core runs one combine rule over each chunk (2,000 chars) and each file: two or more of {`person.name`, `place.zip`, `person.dob`, `person.gender`, `place.city`, `person.school`, `person.employer`} in the same chunk adds `linkage.quasi_id` (P3) over the whole set. A pack may add combine rules (`"combine": {"any_of": [...], "at_least": 2, "label": "..."}`) but not remove this one.

### 3.2 `zone1.label-pack`

Pure data. Holds `labels` (id, plain words, tier, effects), `rules` (rule detectors above), `combine` rules. Packs stack: the Core loads the floor pack, then the default pack, then installed packs, then the owner's own pack. A later pack may add labels and make an existing label **stricter** (higher tier, shorter expiry, more effects). It cannot make one looser. Only the owner's own pack may loosen, and only non-floor labels (F6).

```json
{ "id": "custom.clients", "words": "my business clients", "tier": "P3",
  "effects": { "hold": true, "index": "marker", "cloud": "strip", "share": "ask_each", "expire_days": null },
  "rules": [ { "kind": "terms", "terms": ["Acme Roofing", "Birch & Co"] } ] }
```

Effects vocabulary: `hold` (value goes to the vault) | `index`: `open`, `marker` (value replaced by "[my business clients kept private]", as v1 `bb:security/data_classifier.py:598`), `skip` (chunk not indexed) | `cloud`: `strip`, `block_whole` | `share` (D31(a); one meaning everywhere, `ZONES_TOGETHER.md` section 2): `allow`; `ask_always` (one Yes per package and data kind; the consent binds package + label kinds, never a payload; only the owner's own pack may set it, never on P4 or floor labels; it replaces the first drafts' `ask_once`); `ask_each` (every send needs its own Yes, bound to that one `payload_sha` and its labels; the default for personal data; the card may offer "always for this app and this kind of data" with a warning and the PIN or Windows Hello, D29, never for P4); `never` (secrets are always `never`) | `expire_days` | `keep`: `value`, `none` (scrub, never stored; for one-time codes and card security codes).

### 3.3 `zone1.retention`

(First draft name: `policy`.) Data in the same pack format, run by Archivist on a schedule. It may set `expire_days` per label and "forget the source chat turn after N days". When two packs disagree, the shorter expiry wins. It may never keep a held value outside the vault, and never extend a floor label's `keep: none`. Expiry calls the vault's `expire(ref)` (section 9), deletes the markers' back-links and publishes `vault.expired`; the marker text stays so saved chats still read sensibly.

### 3.4 Where detectors run, and budgets (normal Windows PC: 4 to 8 cores, 16 GB, no GPU assumed)

| Path | What is scanned | Budget | On a detector error or timeout |
|---|---|---|---|
| Chat and voice turn (`path: chat`) | what she typed, tool results inside the turn, and the reply before it is saved (v1 `bb:security/chat_privacy.py:326`, repeats `:179`) | floor + rules 20 ms per 2,000 chars; each `process` detector 150 ms | floor error: message not saved, plain placeholder (v1 `chat_privacy.py:386`). Other detector: saved with floor labels; turn marked "not fully checked"; rescanned in background |
| Data folder and linked folders (`path: files`) | extracted text in 2,000-char chunks, **whole file, never cut** | background; each detector 30 s per file | floor error: not indexed (v1 fail-closed `bb:ingestion.py:926`). Other: indexed with floor labels, queued to rescan |
| Package data (`path: package_data`) | writes through the Core API, and files under `data/<id>` when the package declares `data.labels` | as files | as files |
| Outbound text (`path: outbound`: Bridge, cloud Toolsmith, D14 goal screen) | the exact bytes about to leave | 300 ms total | **any** detector error blocks the send. Fail closed |
| Images (scanned as `path: files` after extraction) | EXIF GPS (rule: `location.exact`); text through local OCR (`zone2.vision`) if installed | background | not checked = label `unchecked.image` (P2) |

A `brain` rule never runs on chat or outbound paths (too slow); it runs on files when the computer is idle.

## 4. The floor (D20) for classification

Each line is a test the Core runs against any provider set (`puffpai check --zone1`, PROPOSED).

| # | Floor rule | Test |
|---|---|---|
| F1 (= X8) | The **floor pack** (keys and tokens, passwords, SSN, government id, card, bank account) is built into the Core, always loaded, always runs on every path in 3.4. No package can disable, replace or reorder it. | Install a pack that redefines `secret.*` looser; scan a GitHub token; expect P4 + `share: never` |
| F2 (= X8) | Union only. A provider adds labels; nothing a provider returns removes or lowers a label. | A detector that returns `[]` for a known SSN text; floor still labels it |
| F3 (= X9) | Fail closed on outbound: if any check cannot run, nothing is sent. Fail closed on the floor pack everywhere. | Kill the floor engine mid-scan; expect no index write and no send |
| F4 (= X5) | `secret.*` never leaves as text, not even with a Yes, and never reaches the brain (D31(b)). A key reaches its service only by one of three paths (X5, Z1V F7): `needs.keys` injection into the approved package at start (02), a lease to its holder for its hosts, or a per-action hand-off to a `zone3.network-device` provider for that one device (Z3 5.8). | Ask the brain to paste a stored key into a web form; expect refusal |
| F5 (= X20) | Cloud Toolsmith gets text only after the screen, and P2 and up are stripped, with health always on (standing rule, D14). The owner cannot turn this off. | Goal "find a diabetes app for Sam 555-0134"; expect "diabetes" and the phone gone |
| F6 (= X8) | Owner relaxing: allowed only for non-floor labels, only in her own pack, only from the GUI or her own file, with a warning she must tick, shown in the privacy page as "relaxed by you". Floor labels are never lowered at all (D31(g)): no lower tier, no removed effect, no looser `share`. A package can never relax. Relaxing is a floor-level Yes: the PIN or Windows Hello (D29). **Exception (D244):** for a package whose manifest says `needs.brain.as_written`, the owner, never the package, relaxes the gate's swap of non-floor values for that package's own words to the brain on this computer, with her PIN on its install or update card; floor labels are not relaxed. | A label pack with `"tier":"P1"` for `health.condition` loads as stricter-only; the owner's pack does it with a stored acknowledgement |
| F7 (= X6) | Held values live only in the vault (encrypted at rest, D20). Plain stores (index, saved chats, logs, labels file) hold markers and kinds, never values. Logs name kinds and counts only (v1 `bb:security/secret_detector.py:148`). | Grep the index and logs for a seeded value |
| F8 (= X13) | Every detector sees text, never paths, and returns spans, never text (3.1). | A detector that returns a `value` field; the field is dropped and logged |
| F9 (= X8) | No truncation: every byte of a file is scanned or the file is not indexed. | A 3 MB file with an SSN at the end |
| F10 (= X8) | Child data: any span that matches a child on the D12 people list, or a package field labelled `child.*`, is P4. | Name a child profile in chat |

**What "choice with awareness" still allows the owner** (all with a plain warning and visible state): lower a non-floor label (health, address, custom, names), with the PIN or Windows Hello (D29); allow one package "always for this app and this kind of data" for a P2 or P3 kind, with the PIN or Windows Hello (D31(a), D29; never P4, never secrets); send any non-secret item once with a Yes that names it (for P2 and up that Yes is floor-level, PIN or Windows Hello, D29); turn off a community detector; make medical documents searchable while the vault is open (index `open` for `health.*` inside the private index, see section 9). **What nobody may do**: anything in F1 to F10 (X5, X6, X8, X9, X13, X20 in `ZONES_TOGETHER.md` section 4).

## 5. Untrusted detectors: keeping raw data safe

A detector has to read raw text. So the protection is what it can do after reading:

1. **Rules form first.** The store and `puffpai check` push community authors to `rules`. They run in the Core engine, with a regex time limit (Python `re` has none; use the `regex` package's `timeout`, not verified on Windows) to stop catastrophic patterns.
2. **Process form runs in the detector sandbox:** started by Steward with stdin/stdout only, no `HTTP_PROXY`, no `PUFFPAI_TOKEN`, no keys, in a Windows Job object (memory cap 512 MB, killed on timeout, v1 job pattern `01` Steward), and in a **Windows AppContainer** with no network capability and file access only to its own package folder. AppContainer is the one Windows mechanism that denies network to a process without admin; running Python inside one needs ACLs on the venv (not verified, needs a spike).
3. **Output-only interface** (F8): the Core keeps nothing but offsets, label ids it declared, and a number.
4. **Health watch**: Caretaker flags a detector that labels over 50% of chunks, or nothing for 30 days, or is slow.

Honest note, like D10: if the AppContainer spike fails, a process detector runs as her Windows user and **could** read her files and reach the internet directly. Settled (D28(4), D31(c)): `process` detectors from the community tier stay off until the owner turns each one on, after "this detector can see everything it scans and is not walled off; turn on?" (a floor-level Yes: PIN or Windows Hello, D29). Verified and owner-made process detectors may run without that turn-on, but they are still raw readers: **no token, no proxy variables, no keys** (X13), stdin and stdout only, in a Job object. What they lack until the spike passes is only the network wall. The floor (F1 to F10) holds either way, because the floor pack is Core code.

## 6. Default provider for the first release (harvest)

| v2 part | Harvest from | Mode | Changes |
|---|---|---|---|
| Floor pack: keys | `bb:security/secret_detector.py` `_SHAPES` `:34`, `find` `:97`, `redact` `:128` | as-is, re-expressed as `regex` rules | shapes become data; `env_line` and `secret_assignment` stay code in the Core engine |
| Floor pack: SSN, card, bank, gov id, password | `bb:security/data_classifier.py` `_valid_ssn` `:120`, `_cued_bare_ssns` `:128`, `_luhn_ok` `:215`, `password_spans` `:343`, `_GOV_ID_PATTERN` `:513`, `_BANK_ACCOUNT_PATTERN` `:523` | adapt | validators become `check` names; patterns become rules |
| Default pack: email, phone, address, name, DOB, school, GPS, VIN, plate, last 4, health | same file `:52` to `:560`, `health_terms` `:377`, `_health_disclosures` `:420` | adapt | one engine; `include_health` flag (`:695`) goes away, health always runs; label effects decide indexing |
| Tiers | `PIIDetection.severity` `bb:security/data_classifier.py:670`; `orin:security/scrub_and_vault.py:66` `_TYPE_TIER`; `orin:security/app_data_tags.py:52` | adapt | one ladder P0 to P4 |
| Index rule "names stay open" | `bb:ingestion.py:604` `_INDEX_AS_IS_TYPES`, `_needs_vault` `:607` | adapt | becomes `person.name` effect `index: open` |
| File screen, fail closed | `bb:ingestion.py:895` `screen_text_for_pii` | adapt | calls the label engine; keep `keep_original` and hold-when-locked |
| Chat screen + repeats | `bb:security/chat_privacy.py:326` `protect_text`, `:179` `hide_repeats` | adapt | hook on a Concierge turn, not a route |
| Schema labels | `orin:security/app_data_tags.py:257` `tag_document`, `_is_minor` `:86` | rewrite | per-app code becomes a manifest `data.labels` list |
| Scrub but do not store | `orin:agents/pii_quality_gate.py:145` `is_vault_worthy` | as-is | test and placeholder values are scrubbed, not vaulted |
| Per-turn record | `orin:security/turn_scope.py:103`, `orin:security/turn_writes.py:61` | adapt (06 already says so) | honesty notice reads stored labels |
| Outbound screens | `bb:security/outbound_query.py:495` `screen`, `bb:security/toolsmith_cloud.py:878` `clean`, `bb:security/pasted_key_guard.py:202` | adapt | all call one `classify(path="outbound")` |

Leave: the `PIIClassifier` alias shim (`bb:security/pii_classifier.py:21`), the duplicate `_detect_pii` (`bb:knowledge/ingestion.py:642`), and the 500,000-char cut (`bb:security/data_classifier.py:714`, a silent fail-open on long files; F9 replaces it with chunking).
Found while reading (for the BuildBot chat, not v2 work): `toolsmith_cloud.clean` calls `redact_pii` without `include_health` (`bb:security/toolsmith_cloud.py:893`), so health words in a README or error text are not stripped there; whether another screen catches them is not verified.

## 7. Default label taxonomy (excerpt; the full pack is a JSON file)

| Label | Words shown | Tier | Signal | Floor |
|---|---|---|---|---|
| `secret.api_key`, `secret.private_key`, `secret.token` | key or token | P4 | known shapes + `NAME=value` | yes |
| `auth.password` | password | P4 | "password is ..." | yes |
| `secret.one_time_code` | one-time code | P4, `keep: none` | 4 to 8 digits near "code", "OTP", "verification" | yes |
| `id.ssn`, `id.government` | SSN, ID number | P4 | validated SSN; cued passport, licence | yes |
| `financial.card`, `financial.card_cvv` | card number, card security code | P4; CVV `keep: none` (PCI) | Luhn; 3 to 4 digits near "CVV"/"security code" | yes |
| `financial.bank_account`, `financial.balance` | bank account, balance | P4, P3 | cued digits; money words near a number | account yes |
| `child.any` | about a child | P4 | people list role child; `data.labels` | yes (F10) |
| `health.condition`, `health.medication`, `health.reading` | health details | P3 free text, P4 structured | word list + disclosure cues; schema fields | no |
| `person.dob`, `place.address`, `location.exact`, `person.school` | birthday, home address, exact location, school | P3 | v1 patterns; EXIF GPS | no |
| `linkage.quasi_id` | details that together identify someone | P3 | combine rule 3.1 | no |
| `person.email`, `person.phone`, `vehicle.plate`, `vehicle.vin`, `financial.last4` | email, phone, ... | P2 | v1 patterns | no |
| `person.name` | full name | P2, `index: open` | naming cue, people list | no |
| `special.*` (religion, sexuality, politics, union, ethnicity) | private beliefs and identity | P3 | word lists from `bb:security/outbound_query.py` rule 5 (`:34`); weak in files | no |

## 8. Manifest fields (consistent with 02)

PROPOSED kind `provider`, one shape for all zones (`ZONES_TOGETHER.md`, 02): `"kind": "provider", "provides": [ { "slot": "zone1.detector" | "zone1.label-pack" | "zone1.retention", "contract": 1 } ]`. A `process` detector also declares `"reads": "raw"`; `rules` detectors, label packs and retention packs are data and run no process.

| Field | Rules |
|---|---|
| `detector.form` | `rules` \| `process` |
| `detector.emits` | label ids it may return; others are dropped |
| `detector.paths` | subset of `chat`, `files`, `package_data`, `outbound` |
| `detector.langs`, `detector.budget_ms` | the Core enforces 3.4 budgets whatever this says |
| `labels` | path to the pack JSON (`zone1.label-pack` and `zone1.retention`, also allowed on `zone1.detector`) |
| `run` | `process` form only, stdio; `needs.hosts`, `needs.install_hosts` after install, `needs.keys`, `abilities.changes` must be empty (a `puffpai check` Level 1 failure otherwise) |
| `data.labels` (any package) | `[ { "path": "meds[]", "label": "health.medication" } ]`: what its own data holds; Archivist tags by field, not by guessing |

## 9. What I need from the other SMEs

- **Encryption SME**: `hold(value, label, source_ref, expire_days) -> ref` that works while the vault is locked (v1 sealed inbox `bb:security/vault_inbox.py:278`, `seal_file` `:573`); `expire(ref)`; both Core-only (Concierge, Archivist), never called by a provider (F8: detectors return spans; the Core holds the value). Events `vault.stored`, `vault.expired` (`ZONES_TOGETHER.md` section 2). Still open: a **private index** (encrypted, searchable only while unlocked) for owners who relax `health.*`.
- **Bridge SME**: every Core and agent send calls `classify(path: outbound)` and refuses unless each label's `share` allows it or a matching `consent_id` is present (= X19): for `ask_each`, one bound to this `payload_sha` and its labels, or an "always" consent bound to this package and these kinds; for `ask_always`, one bound to this package and these kinds. The labels travel as `egress.request.carries.labels`. For packages the proxy sees only hosts under HTTPS, so the real control is upstream: a P2+ value goes into a tool call for a package with `needs.hosts` only after the `share` rule's Yes (PIN or Windows Hello, D29); a secret never does.
- **Architect**: Concierge turn hook (begin, scan, end), Archivist as the one caller of the engine before every index write, and a labels store keyed by (doc, chunk, span) holding kinds only.

## 10. Examples

**Owner adds a label** (Desktop, Privacy page, "Keep something private"): she types "my business clients: Acme Roofing, Birch & Co, and anything about invoices". The Core makes a `custom.clients` entry in her own pack: `terms` from the names, `near` rule "invoice" within 40 chars of a name, tier P3, default effects. It shows "Found in 14 files. These will now be kept private." with a list she can untick (unticked items add to the label's `except` list, never delete the label).

**Developer adds a detector** (rules form, no code):
```json
{ "schema": "puffpai-package/1", "id": "uk-nhs-number", "kind": "provider", "name": "UK NHS numbers",
  "version": "1.0.0", "provides": [ { "slot": "zone1.detector", "contract": 1 } ],
  "detector": { "form": "rules", "emits": ["health.nhs_number"], "paths": ["chat","files","package_data","outbound"] },
  "labels": "labels.json", "consent": "Finds UK NHS numbers so they stay private. Runs inside PuffPAI, no internet." }
```
`labels.json`: `{"labels":[{"id":"health.nhs_number","words":"NHS number","tier":"P4"}], "rules":[{"label":"health.nhs_number","kind":"near","cue":["nhs"],"within":30,"regex":"\\b\\d{3} ?\\d{3} ?\\d{4}\\b","check":"nhs_mod11"}]}`. `puffpai check --zone1` runs its sample texts and the floor tests.

## 11. Gaps (no reliable signal yet)

Photos of IDs and cards without OCR; first names alone and relatives without a cue (declared in `bb:security/data_classifier.py:27`); health in non-English text; a child's data that never names the child; biometric files (voice prints, face images) by content; free-text financial hardship. Each defaults to `unchecked.*` or rounds up where a schema field exists.

## 12. Open questions for the owner

1. **(Answered: D28(4), D31(c).)** **Community code detectors.** A: off until the owner turns each on, with a plain warning (recommended). B: Verified only.
2. **(Answered: D28(5), private search while the vault is open.)** **Medical documents searchable?** v1 keeps uploaded medical documents searchable (`bb:security/data_classifier.py:698`). A: health values held, searchable through a private index while the vault is open (recommended). B: open index, as v1.
3. **(Answered: D28(6); floor labels never, D31(g).)** **Can the owner relax health, address and custom labels at all?** A: yes, non-floor only, with a warning and a "relaxed by you" line (recommended). B: no relaxing in the first release.
4. **AppContainer spike** for process detectors in the first release, or ship rules-only detectors first? Recommended: rules-only first (works over hardening), spike after.
5. **(Answered: D28(7), they count.)** **`maybe` hits.** A: count as the label everywhere, owner can clear (recommended; fail-open is worse). B: show for review only.
