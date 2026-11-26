# Zone 1 providers: vault storage, keys and unlock

Status: written as the design on 2026-10-15; v2 is now built from it. Where this page and the code differ, the code is right. Decisions: `00_INTENT_AND_DECISIONS.md` D19 to D23, D10, standing rules "works over hardening" and "choice with awareness". Package format: `02_PACKAGE_CONTRACT.md`. v1 citations are `bb-next` at HEAD `58ca9129` (the brief said ~`62253f94`; every line below was re-read at `58ca9129`).
**The owner's answers are recorded in 00 (D24+) and 07; where they differ from this doc, 00 wins.**
Seams: the provider shape, the slot names, the event field names and the floor numbering (X1 to X31) are canonical in `ZONES_TOGETHER.md`; this doc uses the same names.

Scope: Zone 1 encryption, storage, key lifecycle, unlock and backup. Not here: classifiers, labels, sensitivity tiers and retention (privacy SME); the Bridge (security SME); the whole cross-zone flow (architect). Interfaces this doc needs from them are in section 9.

Rule of this doc: availability is weighed like confidentiality. A vault she is locked out of is a failure. Every mechanism below says what it protects and what it costs her.

## 1. The answer in one paragraph

**Crypto stays in the Core. Providers only ever hold ciphertext, or a factor that cannot open the vault alone.** The Core (Archivist) makes every key, does every encryption, and keeps the list of ways in. A `zone1.vault-store` provider is a place to put sealed blobs: it never sees a key or a plaintext byte, so a community store cannot break the floor even if it is hostile. It can only lose, delay or roll back blobs, and the Core detects all three. A `zone1.vault-unlock` provider from the community may only add a second factor (AND), never be the only way in (OR), because a factor that opens the vault alone is a key, and on Windows we cannot stop a community process from sending a key out (D10). New ciphers and KDFs come only with a Core update, from vetted libraries. This keeps D20 and D21 both true for storage and backup. For sole unlock factors it needs the owner's call (Q1).

## 2. Options for "a floor on an untrusted provider" (D20 + D21)

| Option | Keeps the floor? | Cost to her | Cost to developers | Verdict |
|---|---|---|---|---|
| A. Provider does crypto and storage; Core trusts it | No. A hostile store reads every secret | None | Full freedom | Rejected |
| B. Provider does crypto, runs with no network | Not on Windows today. D10: the proxy is cooperative; a native process can skip it. AppContainer (no admin) or a firewall rule (admin) could wall it later, not verified | An admin card for a firewall rule | Must run sandboxed | Not enough now; a later wall |
| C. Known-answer and conformance tests in `puffpai check` | Partly. Tests prove the happy path; they cannot prove the code never leaks | None | Easy to pass, easy to cheat | Kept as Level 1 checks, not as the guard |
| D. Verified only for anything that sees plaintext or keys | Yes, by review | Fewer community choices | Community can't ship stores | Contradicts D21's note "safety comes from the floor, not who published" |
| **E. Envelope: Core holds all keys and does all AEAD; providers see ciphertext only** | **Yes, by construction**, for stores and backups | Small: some metadata (count, sizes, timing) is visible to the store | Can build any backend; cannot change crypto without a Core release | **Recommended** |
| E + AND-only community factors | Yes for unlock too: a community factor's output alone opens nothing | A community factor can't replace the PIN | Can build any second factor | **Recommended** |

What this means for a community developer:
- **Can**: a new storage backend (another folder layout, SQLite file, her NAS, an S3-compatible bucket on her own server), a new backup target, a new second factor (YubiKey, phone, smart card), as AND.
- **Can with Verified (D28(1): a community unlock method is only ever a second step)**: a factor that opens the vault alone (Windows Hello or a hardware key instead of the PIN).
- **Cannot as a package**: a new cipher, KDF or key layout. That is a pull request to the Core's algorithm list, from a vetted library (`cryptography`, later libsodium), shipped in a Core update. The Core never imports package code (01), so a package cannot ship crypto the Core runs.

## 3. The key scheme (Core-owned)

| Piece | What it is | Protects against | Cost to her |
|---|---|---|---|
| **DEK** (vault key) | 256-bit random, one per vault, only in Core memory while open | Disk theft, copied folders, any store provider | None |
| **Per-write subkey** | `HKDF-SHA256(DEK, salt=32 random bytes, info="pz1/blob"+vault_id)` for every blob write | GCM nonce reuse: each subkey encrypts one blob, so a repeated random nonce can never repeat under one key | None (microseconds) |
| **Cipher** | AES-256-GCM, 96-bit random nonce, 128-bit tag | Reading or changing a blob | None |
| **AAD** | `schema, vault_id, blob_id, blob_version, alg_id` | A store swapping two blobs, or serving an old version of one blob as current | None |
| **Root record** | List of `(blob_id, version, sha256)` plus an `epoch` counter, MAC'd with an HKDF subkey of the DEK; the Core keeps the highest epoch it has seen in `vault\epoch` | A store dropping, adding or rolling back blobs | One plain question if it ever fires (F12) |
| **Blob ids** | `HMAC(index_key, name)`, index_key from the DEK | The store learning secret names ("NASA_API_KEY") | None |
| **Size padding** | Blobs padded to 256 B, 4 KB, 64 KB, then 1 MB steps | The store guessing what a blob is by size | A little disk |
| **Keyring** (ways in) | Wraps of the DEK, one per way in; kept by the Core in `vault\keyring.json`, never given to a store provider | A store or its host trying PINs offline | None |
| **PIN / passphrase wrap** | KEK = Argon2id(m=64 MiB, t=3, p=1) of the PIN; wraps the DEK with AES-256-GCM | Offline guessing of a copied keyring | About 0.3 to 1 s per unlock; 64 MiB for a moment. Params kept in the wrap, raised on a later unlock |
| **Recovery code wrap** | Same, from the recovery code (about 116 bits, v1 `vault.py:101`) | Forgotten PIN | Write it down once |
| **SDK** (unattended tier) | Separate 256-bit key for keys she ticked "keep working when locked"; wrapped by the DEK and by the machine key (Windows Credential Manager / DPAPI). **The DEK is never wrapped by anything the machine alone supplies** (v1 rule, `vault.py:564`) | Reboot without her, without opening the whole vault | Those few keys are only as safe as her Windows login: DPAPI unwraps for any program running as her Windows user, so any such program can read them (X1, D27) |
| **Second factor (later)** | KEK = HKDF(Argon2id(PIN) concatenated with factor_output); factor_output is 32 bytes from the unlock provider for a Core challenge | A stolen PIN alone | Must have the key or phone at unlock; recovery code still opens alone |

Session and cache: unlocking opens a session in the Core. Idle lock 5 minutes by default, her choice up to 60 (v1 `vault.py:139-141`). Keys leave the Core only as (a) a one-time injection of a package's approved `needs.keys` into that process's environment at start (01 Zone 1), or (b) a **lease**: one item, one holder, ended at the first of a hand lock, the job or build finishing, or 3 hours (D41; v1's Toolsmith session lease offers 1 h, 4 h or until lock, `toolsmith_cloud.py:208`, with `LEASE_MAX_S` 24 h `:204`; `_Lease` `:238` holds a zeroable bytearray). A hand lock ends every lease; an idle lock does not (`_on_vault_locked` `:309`). A key is decrypted only while its lease is live (`../09_AGENT_SECURITY.md` X22). An injected package key is a lease that ends when the package stops. A key is injected only into an app her Yes on its own install card allowed it for (the pair the Archivist keeps, D174); before her PIN, only if she also ticked that key (D27, D41). Memory hygiene is best effort in Python: keys in `bytearray`, zeroed on lock; plaintext dict cleared (`_lock` `:1419`). Never logged: v1 logs names only (`_log` `:2164`).

Boot reality, named: this is a desktop that restarts. After a restart the vault is locked until she types her PIN. So:
- Packages whose keys are all in the unattended tier start at boot (Steward). Others go `needs_you` with "Unlock your vault to start FreshTable" and start the moment she unlocks. Never a crash loop, never a blank error.
- Card-backed keys never go in the unattended tier (v1 `keys.py:34`). Free keys go there only when she ticks it per key (Q4).
- The trade-off is plain on the card: "This key works after a restart without your PIN. Anyone who can sign in to your Windows account could use it."

## 4. Provider slots

Kind, one shape for all zones (`ZONES_TOGETHER.md` section 1, 02): `"kind": "provider"`, `"provides": [ { "slot": "zone1.vault-store", "contract": 1 } ]`. Slots here: `zone1.vault-store`, `zone1.vault-unlock`, `zone1.vault-backup`. Every Zone 1 vault provider declares `"reads": "ciphertext"` (unlock factors: `"reads": "none"`). A provider runs as its own process, like any package (02). The Core calls its MCP endpoint with the package's `PUFFPAI_TOKEN`; its tools are marked `audience: "core"` and are never shown to the brain. Blobs travel base64 in MCP JSON, at most 4 MiB each; the Core chunks larger documents.

### 4.1 `zone1.vault-store/1`: where sealed blobs live
Exactly **one active store** per vault. Purpose: durable storage of opaque blobs. Never sees keys or plaintext.

| Operation | Input | Output | Errors |
|---|---|---|---|
| `info` | none | `{contract, location_text, remote: bool, max_blob_bytes}` | none |
| `health` | none | `{ok, reason}` (plain words: "Your vault drive is not plugged in.") | none |
| `put` | `id, version, blob, expect_version` | `{ok}` | `conflict{current}`, `full`, `unavailable{reason}`, `refused{reason}` |
| `get` | `id` | `{version, blob}` | `not_found`, `unavailable` |
| `list` | `after?` | `[{id, version, size}]`, `next` | `unavailable` |
| `delete` | `id, expect_version` | `{ok}` | `not_found`, `conflict`, `unavailable` |

Rules: `put` is atomic (old or new, never torn); `not_found` and `unavailable` are never mixed up, because the Core treats `unavailable` as "wait", and must never treat a missing drive as an empty vault (v1 `VaultMissing` `vault.py:767`). The root record is an ordinary blob id `root`.

Lifecycle:
- **Install**: one Yes, like any package. A store with `remote: true` adds the Bridge consent line: "Your locked vault files will be copied to `nas.local`. They can't be read without your PIN or recovery code." Its hosts go through the Bridge (D10).
- **Move between stores** (the migration): the Core copies each blob as-is (ciphertext, no re-encryption), reads each back from the new store and checks its tag with the DEK (vault must be open), writes the new root, then flips the active store in `settings\vault.json` (the single commit point, like v1 `_rekey` `vault.py:2015`). The old store stays read-only until she removes it.
- **Remove**: refused while it is the active store or holds the only copy: "Move your vault first." Never a data loss path.

### 4.2 `zone1.vault-unlock/1`: extra ways in
**Many at once.** PIN/passphrase and the recovery code are built into the Core, not providers. A provider turns a device ceremony into 32 bytes for a Core challenge. PIN entry never goes through a provider: it is a Core screen.

| Operation | Input | Output | Errors |
|---|---|---|---|
| `info` | none | `{factor: "hardware_key" \| "platform" \| "phone", label, needs_touch}` | none |
| `enroll` | `vault_id, challenge` | `{handle (public, opaque), output (32 bytes)}` | `not_present`, `cancelled`, `unavailable` |
| `derive` | `handle, challenge` | `{output}` | `not_present` ("Plug in your security key"), `cancelled`, `unavailable` |
| `forget` | `handle` | `{ok}` | none |

Rules: `derive` is deterministic per (handle, challenge) and different per challenge; the Core makes a fresh challenge at every rewrap. A community factor is enrolled only as AND with the PIN. A sole factor needs Verified (Q1). The recovery code always opens alone, so a lost YubiKey is never a lost vault. Remove: refused if it would leave fewer than two ways in (F10).

### 4.3 `zone1.vault-backup/1`: copies elsewhere
**Zero or more.** The Core builds a sealed bundle (all blobs, the root, and a **backup keyring holding only the recovery-code wrap**, plus a backup-passphrase wrap if she sets one; never the PIN wrap, never the machine wrap). Operations: `info`, `health`, `write(bundle_id, bytes)`, `list`, `read(bundle_id)`, `delete(bundle_id)`. Same error words as the store. The Core reads back each new bundle and checks it opens with the DEK. Why no PIN wrap: a bundle that leaves the computer can be guessed against with no throttle (v1's own warning, `vault_place.py:30-34`); the recovery code's 116 bits can't be. Cost: restoring needs the recovery code. After a recovery re-keys the vault (v1 `redeem_recovery_code` `vault.py:1319`), the Core makes a fresh backup at once and says old backups need the old code.

## 5. The Zone 1 floor (each line is a check)

| # | Floor item | Checked by |
|---|---|---|
| F1 (= X1) | No plaintext and no key reaches a provider | By construction; `puffpai check` runs the provider against a canary vault and scans every byte it received and wrote for the canary strings: must be zero |
| F2 (= X1) | Only AEAD from the Core's list (`aes-256-gcm-hkdf/1` now); unknown `alg_id` is refused on read and write | Core known-answer self-test at start; a failed self-test keeps the vault locked with a plain message |
| F3 (= X1) | No GCM nonce reuse under one key: fresh subkey per write | Core unit test; design review |
| F4 (= X1) | AAD binds vault, blob id, version, algorithm | Conformance: the harness swaps two blobs and replays an old one; the Core must answer `tampered` |
| F5 (= X1) | PIN wraps at or above Argon2id m=64 MiB t=3 p=1 (or scrypt N=2^17 r=8 p=1); PBKDF2 600k read only, rewrapped on unlock | Core refuses to write a wrap below it |
| F6 (= X2) | PIN/passphrase at least 8 characters, no runs, keypad shapes or common words | v1 `validate_vault_secret` `vault.py:818`, `weak_pattern` `:428` |
| F7 (= X5) | A key leaves the Core only to an approved package's env at start, as a lease to its holder for its hosts, or per action to a `zone3.network-device` provider for that one device (Z3 5.8) | `puffpai check` greps logs, `registry.db`, the Bus log, package folders and `data\` for a canary key |
| F8 (= X9) | Locked means refuse (423), never empty or plain; missing store means "wait" (503), never a new empty vault | Conformance: stop the provider mid-session |
| F9 (= X1) | The DEK is never wrapped by a machine-only secret | Core checks the keyring on every write |
| F10 (= X3) | At least two independent ways in, one is the recovery code; the Core refuses any change that leaves fewer | Core rule |
| F11 (= X1) | Nothing off-box carries a PIN-only wrap; anything leaving goes through the Bridge with her Yes | Core builds backups; Bridge ledger |
| F12 (= X15) | Rollback and deletion are detected: a root epoch below `vault\epoch` stops with "Your vault went back in time. Use this older copy?" (a Yes, for a real restore) | Conformance: serve an old root |
| F13 (= X2) | Unlock throttle runs before the KDF, in memory, at most 5 minutes, PIN and recovery counted apart | v1 `_check_throttle` `vault.py:1865` |
| F14 (= X2) | Idle lock always on, at most 60 minutes | v1 `vault.py:141` |
| F15 (= X2) | Community unlock factors are AND only | Core refuses a sole wrap from a non-Verified provider (D28(1)) |
| F16 (= X14) | Every unlock, failure, lease, injection, export and provider change is logged by name, never value | Core audit log |

Honest limit: every package runs as her Windows user (02, last note in "How the Core runs a package"). A hostile package can copy the encrypted vault files. The floor makes that copy useless without the PIN or recovery code. It cannot stop a hostile package from reading a key it was given by her Yes.

## 6. The default provider (first release, D23)

**`vault-store-local`** (Verified, `origin: core`): blobs as files in the vault folder she picked (this computer, a drive, a NAS folder: v1's three answers, `vault_place.py:108`). PIN, recovery code, throttle, idle lock and the unattended tier stay in the Core.

| Harvest (bb-next) | Goes to | Change |
|---|---|---|
| `vault.py` `_wrap` `:1916`, `_unwrap` `:1931` | Core keyring | Fernet and PBKDF2 become AES-256-GCM and Argon2id (`cryptography` ships Argon2id: imports on this PC; `requirements.txt:52` pins `>=48.0.1`). Record shape kept: salt, params, wrapped key |
| `_create` `:1158`, `create_with_recovery` `:1148`, `unlock` `:1203`, `check_pin` `:1239`, `screen_pin` `:1288` | Core | Same behaviour. `screen_pin` (chat never echoes the PIN) kept as is |
| `redeem_recovery_code` `:1319`, `_rekey` `:1975`, `add_recovery_code` `:1386` | Core | Kept: recovery re-keys and issues a new code. PIN change becomes a rewrap only (no new DEK), so backups stay valid |
| `_check_throttle` `:1865`, `_note_failure` `:1895`, `_watch` `:2223`, `watch_once` `:2235` | Core | As is |
| `_unlock_legacy` `:2023`, `_upgrade_legacy` `:2052` | Core importer | Becomes "I already have a BuildBot vault": open a v1 vault with its PIN once, write v2 blobs, leave the v1 folder untouched until she removes it |
| `_atomic_write` `:2155`, `VaultMissing` `:767`, `_refuse_if_missing` `:1061`, `remember_place` `:2296` | `vault-store-local` `put` and `health` | As is |
| `vault_place.py` `check_folder` `:395`, `is_network` `:230`, `git_root_of` `:255`, `move_vault` `:838` | `vault-store-local` setup; move becomes the Core migration (4.1) | Keep "not in a git repo, warn on network" |
| `read_service_key` `:639`, `create_machine_key` `:682`, `enroll_service_wrap` `:1753`, `remove_service_wrap` `:1786`, `read_service_secret_unattended` `:1834` | Core unattended tier | **Add AAD**: v1 service records are sealed with AAD `None` (`vault.py:1811`), so two records can be swapped on disk unnoticed. v2 binds the record name |
| `vault_inbox.py` `ensure_inbox` `:226`, `deposit` `:278`, `drain` `:354`, `seal_file` `:573` | Core PII hold (sealed box, X25519) | Fernet inside the box becomes AES-256-GCM; the privacy SME owns what goes in |
| `toolsmith_cloud.py` `_Lease` `:238`, `take_lease` `:438`, `take_for_yes` `:446`, `drop_lease` `:456`, `on_vault_opened` `:567`, `wait_for_vault` `:587` | Core lease (generalised: any holder the Core names) | Toolsmith is the only holder in the first release |
| `zone_vault.py` `validate_pin` `:112`, `generate_recovery_code` `:744`, `seal_vault_with_recovery` `:935` | Wizard package (through the Core API) | Wizard requires the code to be typed back |
| `_require_key_broker` `vault.py:534`; `secrets_provider.py` `AgentScope` `:53`, `_env_lookup` `:223` | Cut | Scopes become Core API rules (section 8); plaintext env is never a secret store |

What changes, and why: v1 keeps the whole vault as one Fernet blob and re-encrypts all of it on every write, documents included (`_flush` `vault.py:2144`). One torn write or one bad sector costs everything. v2 stores one blob per item, so damage stays local and documents scale. v1 data uses AES-128-CBC+HMAC (`zone_vault.py:864`); v2 uses AES-256-GCM, matching HomeBot's direction. v1 has no second factor (no WebAuthn, FIDO2 or TPM code found in `src/puffpai`); v2 adds the slot, with providers after the first release (D23).

## 7. Manifest fields

```json
{
  "schema": "puffpai-package/1",
  "id": "vault-store-nas",
  "kind": "provider",
  "name": "Vault on my NAS",
  "version": "1.0.0",
  "description": "Keeps your locked vault files in a folder on your own NAS.",
  "author": "Example Dev", "license": "MIT",
  "provides": [ { "slot": "zone1.vault-store", "contract": 1 } ],
  "reads": "ciphertext",
  "run": { "windows": { "type": "command", "python": true,
           "setup": ["{python} -m pip install -r requirements.txt"],
           "start": ["{python}", "-m", "nasstore", "--port", "{port}"] } },
  "health": { "url": "http://127.0.0.1:{port}/health", "expect": 200, "every_s": 60 },
  "abilities": { "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp", "audience": "core" } },
  "store": { "remote": true, "location_text": "a folder on your NAS" },
  "floor": { "attests": ["X1", "X9"] },
  "needs": { "hosts": ["nas.local"] },
  "consent": "Your locked vault files are copied to your NAS. They can't be read there without your PIN or recovery code."
}
```
New fields (all in 02's field reference): `provides` (a list of slot + contract major), `reads` (`raw` \| `gated` \| `ciphertext` \| `none`), `abilities.mcp.audience: "core"` (hidden from the brain), `store` / `unlock` / `backup` blocks (slot facts the Core shows on the Yes card), `floor.attests` (the X items the author claims, `ZONES_TOGETHER.md` section 4; `puffpai check` runs them, a mismatch fails Level 1F). `reads` must be `ciphertext` or `none` for every Zone 1 vault provider; the Core refuses anything else. (First draft: `floor.sees_plaintext: false`; replaced by `reads`.)

## 8. Core API and who may call it

| Route | Who | Notes |
|---|---|---|
| `GET /v1/vault/status` | Any UI | `state: open \| locked \| missing \| throttled`, `retry_after`, ways in (labels only), store and backup health, idle time left, unattended keys |
| `POST /v1/vault/unlock` `{method, secret}` | Owner UI (paired device) | 401 wrong, 429 + `retry_after`, 503 store missing. Method `factor:<id>` asks the provider |
| `POST /v1/vault/lock` | Owner UI, Concierge ("lock my vault") | Ends every lease |
| `POST /v1/vault/recover` `{code, new_pin}` | Owner UI | Returns the new code once |
| `POST /v1/vault/pin`, `/recovery-code/rotate`, `/recovery-code/test` | Owner UI, vault open | `test` checks the code without opening (own throttle). Setup's "new" uses the same rotate, PIN typed again; that PIN also opens the vault setup is finishing if it has locked (D106) |
| `GET/POST/DELETE /v1/vault/ways-in` | Owner UI, vault open | F10 enforced |
| `PUT /v1/vault/secrets/{name}` | Owner UI, Checklist `enter_secret` | 423 when locked; the UI asks the PIN inline, then saves (v1 lesson, `03` step 5) |
| `DELETE /v1/vault/secrets/{name}` | Owner UI | Works while locked: off is one step (v1 `keys.py:45`, rule 7) |
| `GET /v1/vault/app-keys`, `PUT /v1/vault/app-keys/{id}/{name}` | Owner UI (Settings, Keys and APIs) | Which app may use which key, names only; her switch takes a key away from one app and never adds one (D174) |
| `POST /v1/vault/store/move`, `/backup/{now,list,restore,test}` | Owner UI, vault open | Restore asks the recovery code |
| `POST /v1/vault/hold` | Core only (Concierge, Archivist) | Write-only sealed box; works while locked. `hold(value, label, source_ref, expire_days) -> ref`. Detector providers never call it: they return spans and the Core holds the value (Z1C F8, X13) |
| Internal `inject(package_id)` | Steward only | Returns only that package's approved `needs.keys` that are paired with it (D174) |
| Internal `lease(item, holder)` | Toolsmith only, through its scope token (v1 `toolsmith_scope` `toolsmith_cloud.py:167`) | Only the cloud key, only for its hosts |

**Events** (Core only; fields in `ZONES_TOGETHER.md` section 2): `vault.stored`, `vault.accessed` (sinks `form_field`, `owner_reveal`, `package_env`, `lease`, `device_action`), `vault.expired`, `vault.locked`, `vault.unlocked`, `vault.unlock_failed`, and `provider.installed` / `provider.changed` for store, unlock and backup swaps. These are the F16 audit lines.

No route ever returns a secret value over HTTP. Packages (`PUFFPAI_TOKEN`), extra agents and zone providers call none of these; providers are called by the Core, never the other way. Archivist runs the vault inside the Core process; it is the only holder of the DEK.

## 9. Interfaces I need from the other lanes

- **Privacy SME**: the tier label on each item, as a short string the Core stores encrypted and binds in AAD; which tiers need a fresh unlock to view (HomeBot's PIN-to-view pattern); what goes into `hold`.
- **Security SME (Bridge)**: the consent line and host gate for `remote: true` stores and backups; whether a later AppContainer or firewall wall applies to Zone 1 providers.
- **Architect**: the shared `kind: "provider"` and `provides` shape (settled in `ZONES_TOGETHER.md` section 1); still open: where `zone1.vault-unlock` prompts appear in a swapped Desktop.

## 10. Build your own store provider

A developer writes a small MCP server with six tools (`info`, `health`, `put`, `get`, `list`, `delete`) that save bytes somewhere, plus the manifest above. No crypto. Start with `puffpai new provider zone1.vault-store <id>`. `puffpai check` runs a **Zone 1 suite** as Level 1F Floor (02, `ZONES_TOGETHER.md` section 5):
1. Round trip: 1,000 blobs from 0 B to 4 MiB come back byte exact.
2. `expect_version` conflicts are reported; `not_found` and `unavailable` are distinct.
3. Kill the process mid-`put`: each blob is old or new, never torn (the Core's tag check proves it).
4. Restart: everything is still there.
5. Canary scan (F1): nothing it wrote or logged contains the canary text.
6. Tamper and rollback (F4, F12): the harness serves swapped and old blobs; the Core must refuse.
7. Hosts: every request in the proxy log is in `needs.hosts` (cooperative, D10).
An unlock provider's suite: same output for the same challenge, different for a new one, 32 bytes, `not_present` when unplugged, no proxy traffic during `derive`.

## 11. Residual risks

Confidentiality: a hostile package as her Windows user can copy the sealed files and try PINs offline against the local keyring, slowed only by Argon2id (so the PIN floor matters); it can read keys she gave it; it can wait in memory for the unattended tier (anyone signed in as her can). A hostile store sees counts, padded sizes and timing. The Core's epoch file can be rolled back by a same-user attacker together with the store.
Availability: she loses both the PIN and the recovery code (data gone; this is the design, said plainly in the wizard); the store drive is missing at boot (vault waits, packages show `needs_you`); a PIN path held in cooldown by a local attacker (recovery path stays open, F13); Argon2id's 64 MiB on a very small machine (params kept per wrap; the Core may lower to the floor once, with a note); old backups after a recovery need the old code.

## 12. Questions for the owner

- **Q1. Can a community provider be the only way in** (for example, "unlock with my YubiKey alone")? Recommend: **no, Verified only**. A sole factor is a key, and on Windows we can't stop a community process from sending it out (D10). Community factors stay AND with the PIN.
- **Q2. What does "data encrypted at rest" (D20) cover?** Recommend: **the vault, the PII hold and anything the classifier sends to the vault**. Package `data\<id>` folders and her data folder stay as her normal files (they are indexed in place, never changed), and Caretaker suggests Windows device encryption or BitLocker as advice, not a floor. The other choice, encrypting every package's data, means every package must read through the Core and stops working while the vault is locked.
- **Q3. Is the recovery code required?** Recommend: **yes**. The wizard can't finish until she types it back. Without it, a forgotten PIN means everything is gone.
- **Q4. Keys after a restart.** Recommend: **per key, her tick, as in v1**; card-backed keys never. The other choice ("all free keys work after restart") is easier but puts every free key behind only her Windows login.
- **Q5. A backup provider in the first release?** Recommend: **yes, a small `vault-backup-folder`** (USB drive or another folder), offered in the wizard, off by default. It costs one more provider beyond D23, but a dead disk otherwise loses the vault.
