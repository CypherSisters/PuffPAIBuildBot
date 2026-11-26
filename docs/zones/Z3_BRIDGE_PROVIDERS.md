# Zone 3 (the Bridge): contract, floor and providers

Status: written as the design on 2026-10-15; v2 is now built from it. Where this page and the code differ, the code is right. Follows D10 (as amended by D26 and D30) and D19 to D31 (`../00_INTENT_AND_DECISIONS.md`), 01 "Zone 3: Bridge", 02 (`needs.hosts`, `needs.install_hosts`, "How the Core runs a package").
Code citations: `bb-next` (v1 BuildBot) read at `58ca9129` (the brief said ~`62253f94`; line numbers were checked at `58ca9129`), `orin-build-merge` (HomeBot) read as found (`zone3/` lines re-checked at `304fb4b4` on 10-15). Line numbers are pointers, not promises.
**The owner's answers are recorded in 00 (D24+) and 07; where they differ from this doc, 00 wins.**
Seams: the provider shape, the slot names, the `egress.*`, `device.*` and `consent.*` fields, the label interface and the floor numbering (X1 to X31) are canonical in `ZONES_TOGETHER.md`; this doc uses the same names.

## 1. The idea in five lines

- **One decision point.** The Core owns one Bridge policy: who may reach which host, when, under which consent. Only the Core decides.
- **Providers enforce or report. They never decide.** They make the Core's decision real somewhere (this PC, Docker, a router, a DNS filter), watch, or feed block lists.
- **Stricter wins.** The answer is "allowed" only if the policy allows it AND no provider blocks it. A provider can add a block. It can never open anything.
- **The floor (D20) is Core code** that runs whatever providers are installed, so a community provider (D21) can't lower it.
- **Real devices: watch first, one Yes per change (PIN or Windows Hello, D29), automatic undo** (D22). Main-router DNS and DHCP are never automated (D31(f)).

## 2. The policy model (data the Core owns)

Stored at `settings\bridge\` (01 "Where things live"). The owner's choices are the only inputs that can grant. Everything else can only narrow.

```
bridge:   { state: closed | open, by: owner, at }          # ships closed (03 step 4)
grants:   [ { id, subject, hosts: ["host:port"], phase: run | install | build,
              lan: false, consent: <yes record sha>, at, by: owner, until? } ]
switches: { "<subject>": { on: false, by, at } }           # one-tap OFF; OFF beats any grant
blocks:   [ { pattern, kind: host | suffix, source: owner | <provider id>, reason, at } ]
exempt:   [ { pattern, from: <provider id>, consent, at } ] # owner "Allow anyway" for one feed block
labels:   (read live from Zone 1, see below)
version, sha                                               # every change bumps both, one ledger line
```

- **subject** = `pkg:<id>` | `agent:<name>` (the seven, plus extra agents) | `core:<exit>` (a Core code path, like the store index) | `toolsmith:cloud` | `toolsmith:search` | `provider:<id>`.
- **Where grants come from.** `needs.hosts` and `needs.install_hosts` in a manifest are **requests**. They become grants only through the package's Yes card (01 Package Manager step 4). `install` grants close when install ends (02 field reference), except that a try's programs share one proxy credential with `phase: install` (`toolsmith_host/trials.py`, `Trials.check`), so a plan's install hosts, a cloud plan's wide list too (D121), hold for the whole try, are refused in the `run` phase and are gone at build end. A `build` grant lives only while Toolsmith's try runs.
- **What the owner sees (D64).** The state she reads is worked out from what can go out right now, through one `Bridge.view()`; "open" only while a grant can be used.
- **Toolsmith scopes** are three fixed subjects. `toolsmith:search` gets the hosts of wizard step 4 (03:49). `toolsmith:cloud` gets only the model host, today `api.anthropic.com` (`security/toolsmith_cloud.py:107`), only in `build` phase, only with the cloud consent (`toolsmith_cloud.py:113`, 00 standing rule, D14). `toolsmith:read` is the Core's own read of a public page for a cloud build under her plan Yes, one exact-host grant at a time, only in `build` phase (D121, `../09_AGENT_SECURITY.md` section 3).
- **Hosts are DNS names, exact `host:port`.** No IP literals, no private answers (as v1's proxy: `box/assets/egress_proxy.py:10-23`, `:210`, `:217`). A **LAN grant** (`lan: true`) is the one exception: an exact private `address:port`, or an exact name ending in `.local` or `.lan` and a port, the owner typed or picked, for a home device (a router, Home Assistant), never with sub-hosts (D110). `decide()` treats such a name like an address: only an exact LAN grant with the same host, port and scheme matches. The proxy resolves it once, any public answer refuses it, it keeps only private answers (never loopback or the metadata address; link-local beside a private answer is dropped) and dials only those (`hosts.local_answers`). The owner may also allow one exact public DNS name and port for one package with its own Yes, as an ordinary run grant with no sub-hosts (D110): its private answers are refused at dial as for any name. A **local grant** (`local: true`, D223) is the other exception: exactly `127.0.0.1:<port>` for one package in the run phase, from its own install or update Yes on a port its `needs.local_services` names (never a BuildBot Core's, Ollama's or a package's port); only it matches `127.0.0.1`, no other loopback spelling matches anything, the proxy dials it only while the installed manifest she said Yes to still names that port, and enforcers never receive it. Wildcards: see Q2.
- **Labels from Zone 1** (the label interface, `ZONES_TOGETHER.md` section 2; Z1C 3.2). What would leave arrives as `egress.request.carries`: `labels` (the item's `data.labeled` labels, or the package's delivery taint), `top_tier`, `keys`, `payload_sha`. The Bridge reads each label's `share` effect (and `cloud` for `toolsmith:cloud`) and takes the strictest: `never` (and any `secret.*` value as text) is refused at every egress the Core can see, whatever the grant (F10, X19); `ask_each` needs a `consent_id` bound to that one `payload_sha` and those labels, or the owner's "always for this app and this kind of data" consent (bound to package + labels, never a payload; never for P4); `ask_always` needs a consent bound to that package and those label kinds, never a payload (D31(a); the one definition is `ZONES_TOGETHER.md` section 2); `allow` sets no label limit. v1 classifier precedent: `security/data_classifier.py:569` (`DataZone`).

**The decision** (pure function, no network, no LLM; Drawbridge runs it and publishes the result as `egress.decision`):
```
decide(egress.request) -> egress.decision { verdict: allow | deny | ask, by: floor | policy | owner, rule, reason_code }
  1 bridge.state == closed                            -> deny  bridge_closed         (by floor)
  2 switches[subject].on == false                     -> deny  switched_off          (by floor)
  3 dest.host is an IP literal / not a DNS name       -> deny  not_on_list           (by floor; unless an exact LAN grant)
  4 no live grant for (subject, host:port, phase)     -> deny  not_on_list           (by policy)
  5 any block matches and no exemption                -> deny  blocked_by_provider   (by policy; rule = the block's source)
  6 carries: secret.* text, or a label share == never -> deny  labelled              (by floor)
    ask_each: no consent for this payload_sha + labels,
      and no always-consent for (subject, labels)     -> ask   needs_yes             (the owner's answer: by owner)
    ask_always: no consent for (subject, labels)      -> ask   needs_yes             (the owner's answer: by owner)
  7 otherwise                                         -> allow granted               (by policy; rule = grant id)
Unreadable, damaged or missing policy = closed. Missing switch = no grant = closed.
```
The policy compiles into a **snapshot** (`version, sha, per-subject allow set, block set`) that is the only thing enforcers receive. Enforcers never see owner data, labels or consent records.

## 3. THE FLOOR (D20), testable

Each line is a Core test that runs on every Core build and again whenever a provider is installed or updated (with a fake hostile provider beside the real one).

| # | Floor rule | Test |
|---|---|---|
| F1 (= X4) | **Default closed.** No grant means refused. A missing, junk or unreadable policy, switch or consent reads as closed. | Delete `settings\bridge\`; every subject is refused. |
| F2 (= X4, X10) | **Only the owner opens.** A grant needs a Yes record minted by the Core (harvest `build/yes.py` `sha`/`covers`, 06). No manifest, env var, config line, provider, package or agent can create one. v1 already does this for env and config when the Bridge is up (`security/egress_doors.py:733`, `:749`). | A provider and a package each try `grant`; both refused, ledger line. |
| F3 (= X4) | **Providers only narrow.** `allow = policy AND NOT any_block`. A provider's "allow" or unknown answer is ignored. A provider can't edit grants, switches, exemptions or labels. | Hostile enforcer answers "allow everything"; an ungranted host is still refused by the proxy. |
| F4 (= X16) | **The Core's own check always runs** for the Core, the seven agents and Toolsmith's own tools: the in-process `socket.connect` audit hook (harvest `security/bridge_guard.py:719` `check`, `security/lan_guard.py:454` `install`). It never routes through any provider and never through any proxy (v1 refuses proxies, `bridge_guard.py:31-35`, `:737`). | Core code dials an ungranted host and a loopback proxy port; both refused. |
| F5 (= X4) | **The built-in proxy can't be removed or replaced** by a provider (Q1). Other enforcers stack on top. | Uninstall every provider; packages still get the proxy. |
| F6 (= X11) | **Providers are boxed like packages.** A provider reaches only its declared device addresses (LAN grants made at its Yes) and its declared feed hosts. It gets device credentials only per action, for that device (section 5). | Provider dials a non-declared LAN address through the proxy; refused. |
| F7 (= X14) | **The Core writes the ledger.** Providers report events through the Core API; the Core validates each through closed vocabularies (harvest `security/egress_ledger.py:316` `build_record`, `:88` `REASON_CODES`). A provider can't delete or rewrite lines. | Provider sends a free-text reason; stored as a closed code. |
| F8 (= X11) | **No device change without its own Yes** (D22), and never a change the lockout guard refuses (section 5). | Provider calls `apply_change` with no `consent_id` or one bound to another plan; refused. |
| F9 (= X18) | **One fixed list of things nobody may block**: this PC's own addresses, loopback, the Core's own ports, and devices in network-infra, medical or safety categories (HomeBot `zone3/policy_engine.py:64`, `:71`; `zone3/adguard_controller.py:146`). | A feed lists the PC's address; the entry is dropped with a note. |
| F10 (= X19) | **Labelled data stays.** Data Zone 1 labels `never` is refused at every egress the Core makes (its exits, the cloud Toolsmith call, hand-offs to packages with an internet grant), whatever the grant. | A `never` item in a cloud Toolsmith body; call refused, code `labelled`. |
| F11 (= X4) | **No provider vouches for itself.** (a) An enforcer's "held" is never taken on its word: the Core runs its own test connection from the package's context (inside its container, or a process in its job object) to a host outside its grants; it must fail, or the package shows "asked to use the Bridge", not "held" (D31(e)). (b) `needs.admin` is allowed only for Verified providers; a community provider that declares it does not install (D31(d)). | A hostile enforcer reports "held" and does nothing; the Core probe gets through, so the package stays "asked to use the Bridge" and a card names the enforcer. A community package with `needs.admin: true` is refused at install. |

**Honest Windows limits (say them on the Bridge page, as D10 does).**
- **Held:** the Core, the seven agents, Toolsmith's own tools, the cloud Toolsmith call. All in the Core process, all behind F4.
- **Outside AI apps (D11, D184):** `puffpai mcp` makes no connection but to the Core on 127.0.0.1. What it hands the outside app leaves through that app, outside the Bridge, by the owner's choice on her Yes card, which says what it reads is sent to that app. The Bridge can't see or stop it.
- **Held by the network: Docker packages** (D30, first release). They run on a private network whose only way out is the Bridge proxy (section 6.1). A few apps that expect open internet need extra allow steps.
- **Cooperative: native package processes** and scripts Toolsmith runs. They get `HTTP_PROXY`/`HTTPS_PROXY` (02). Software that ignores them (some Node code, native programs) is not prevented on Windows until an OS-level enforcer (Windows Firewall, later WFP) covers that subject. **A package caught connecting around the proxy is stopped at once** (D26): the Core's connection watch (or a `zone3.net-monitor`) sees the direct connection, Steward stops the package, and the card offers Start again or Remove. Short connections between polls can slip; the Bridge page says so. Every enforcer reports what it covers; the Bridge page shows "held" only after the Core's own test passes (F11), else "asked to use the Bridge".
- **Name lookups** still ask the computer's resolver; the Bridge does not stop that (v1 says so too: `zone_bridge.py:518`).
- **Same Windows user.** Packages and providers run as her Windows user (02 honest note). Keeping the vault's contents from them is Zone 1's job, not the Bridge's. A package could also use another package's proxy port; it gains nothing it could not get by skipping the proxy.
- **Labels (F10) only bind what passes through the Core.** Once data is handed to a package with an internet grant, the Core can't see it in the encrypted tunnel (the proxy is CONNECT-only, `egress_proxy.py:8-9`). So the hand-off is the check point (Q4).

## 4. Provider slots and interfaces

Four slots: `zone3.bridge-enforcer`, `zone3.network-device`, `zone3.net-monitor`, `zone3.policy-feed` (contract 1; names from `ZONES_TOGETHER.md` section 1). All slots: the provider is a package (D21) of kind `provider` (section 7). The Core calls its operations as MCP tools with fixed names (D5; no second protocol), marked `audience: "core"` and hidden from the brain. The brain learns what providers did through the Core (the Bridge page, the ledger, `bridge.posture`); a provider may also offer ordinary read-only brain tools, under the normal package rules. Every call carries the package's `PUFFPAI_TOKEN` (02). Every call has a timeout (default 20 s); a timeout or junk answer = `failed`, never "allowed". Common errors: `unsupported`, `needs_admin` (the Core raises a "Your turn" step with `admin: true`), `unreachable`, `auth_failed`, `busy`, `stale_base`, `failed`.

### 4.1 `zone3.bridge-enforcer` (makes the decision real on this computer)
| Operation | In | Out |
|---|---|---|
| `describe` | | `{ strength: cooperative \| os \| container, covers: ["pkg:*" \| "pkg:<id>" \| "runtime:<exe>"], platforms, needs_admin }` |
| `apply` | snapshot `{version, sha, subjects:{id:{allow:[host:port], lan:[addr:port]}}, blocks:[...]}` | `{ applied_version, covered:[subject], not_covered:[{subject, reason}] }`; idempotent |
| `verify` | | `{ version, ok, drift:[{what, expected, found}] }`; Caretaker calls it every 5 minutes |
| `events` | `since` | `[{t, subject, host, port, via, outcome: allowed \| refused, reason_code, bytes_in, bytes_out}]`; the Core validates them, writes the ledger (F7) and publishes `egress.observed` |
| `remove_all` | | `{ removed, leftovers:[...] }`; removes every rule it tagged as its own |
Lifecycle: install (Yes) -> `describe` -> `apply` current snapshot -> on every policy version, `apply` again -> `verify` on a timer -> `remove_all` on disable or remove. Drift or failure: the row goes `broken` with a plain reason, the subjects it covered drop back to "asked to use the Bridge", and the proxy keeps working.
Combining: every enforcer covering a subject applies; all must agree a connection is allowed (stricter wins). Coverage is a union: a package is "held" if any `os` or `container` enforcer covers it, `verify` is ok, **and the Core's own probe passes** (F11, D31(e)): after each `apply` and with every `verify`, the Core tries a connection from the package's context to a host outside its grants, and it must fail. Providers never self-certify. (Which probe host the Core uses is a detail to settle; it must be outside every grant of that package, and the probe is the Core's own traffic in the ledger.)

### 4.2 `zone3.network-device` (routers, firewalls, DNS filters: watch first, D22)
| Operation | In | Out |
|---|---|---|
| `describe` | | `{ device_kinds: [router \| firewall \| dns_filter], models, can_watch, can_change:[intent names] }` |
| `read_state` | `device` | `{ snapshot, base_hash, taken_at }`; read only |
| `report` | `device`, snapshot `version` | `{ findings:[{kind, summary_code, counts, would_change?}] }`: what it would do, in watch mode. Closed codes, no free text; Drawbridge writes the plain words |
| `plan_change` | `device, intent` (e.g. `block_hosts`, `unblock_hosts`, `sync_block_list`, `add_rule`, `remove_rule`) | **ChangePlan** `{ plan_id, device, base_hash, steps:[{what, before, after}], undo:[...], effects:{devices:[...], touches_dns_dhcp, touches_mgmt_path}, expires_at }`. **No side effects** (HomeBot lesson: `zone3/engine.py:299`). The Core publishes it as `device.proposal` |
| `apply_change` | `plan_id, consent_id, credential_handle` | `{ applied, new_hash }` or `stale_base` (device changed since the plan: plan again) or `partial` (the Core runs `undo`) |
| `undo` | `plan_id, credential_handle` | `{ restored, hash }`; on failure the Core shows the plan's manual undo steps as a "Your turn" card |
| `alive` | `device` | `{ mgmt_ok, dns_ok, internet_ok }` |
Rules: a provider writes only inside its own marked block or its own tagged rules, and keeps everything the owner wrote (HomeBot pattern: `zone3/adguard_controller.py:189` marker, `:258` `_split_rules`, `:297` `replace_rule_block`). One device has at most one provider allowed to change it; others may watch.

### 4.3 `zone3.net-monitor` (device watchers, IDS like Suricata or Zeek: report only)
Built today (D185): one operation only, `check` over stdin and stdout (`{host, port, method, from, phase}` -> `fine` or `block` with a short reason), asked only about a send `decide()` allows; read-and-report until the owner's own Yes lets it block (04 quick start 10). PROPOSED, not built: `describe`, `snapshot -> [{address, name?, vendor?, first_seen}]`, `alerts(since) -> [{t, severity, device, kind, summary_code}]`. A direct outside connection it sees from a package becomes `egress.observed{via: direct}`. **No change tools at all**; `puffpai check` fails a monitor that lists any `abilities.changes`. An alert may carry `suggest: {block: [host]}`; the Core turns it into an owner card ("Block this?"), and a Yes adds an `owner` block. What monitors see (device names, who is home) is personal: it stays local and is labelled by Zone 1.

### 4.4 `zone3.policy-feed` (block lists, threat feeds, telemetry lists: data only)
`describe -> {feed_id, kind: blocklist | threat | telemetry, license, every_h}` and `fetch -> {version, sha256, entries:[{pattern, kind: host | suffix, category}]}`. The Core parses entries itself, in fixed formats only (plain hosts, hosts-file, adblock `||host^`), with a size cap. Feeds produce **blocks only**; F9 entries are dropped. The owner may "Allow anyway" one host from one feed (an `exempt` row, her choice). First feed: HomeBot's telemetry list as a package (`zone3/telemetry_domains.py:201` `TelemetryDB`).

### 4.5 How the Core and Drawbridge decide
- **The Core** runs `decide` (as Drawbridge, rules only), compiles snapshots, writes the ledger, hands credentials, runs the change lane (section 5). No LLM anywhere in that path.
- **Drawbridge** reviews every provider install (code scan, declared devices, admin need, `abilities.changes`), refuses a ChangePlan that breaks the floor or the lockout guard before the owner sees it, and writes the plain words on Yes cards from the plan (rules decide; the local brain only words the cards, after the verdict).
- **Ledger.** One outside log, harvested as-is (`egress_ledger.py`, file `outside.jsonl`), new codes `bridge_closed`, `switched_off`, `blocked_by_provider`, `labelled`, `needs_yes` (the `egress.decision` `reason_code` list), plus a validated `source` field (a Registry id). A second log, `bridge_changes.jsonl`: plan sha, Yes record, before and after hash, alive results, undo result.

## 5. Real devices (D22 mechanics)

1. **Watch mode is the default** for every `zone3.network-device` provider. Only `read_state`, `report` and `alive` are called. HomeBot's AdGuard ran the same way: rules written as comments, protection refused while not enforcing (`adguard_controller.py:15-19`, `:411`).
2. **"May ask to change" is a per-device owner switch.** Even on, every change is its own card. No "auto" mode in the first release.
3. **The change lane** (one change at a time per device): `read_state` (kept as the backup) -> `plan_change` -> Drawbridge + lockout guard -> **Yes card** (PIN or Windows Hello, D29) -> `apply_change` -> the 2-minute alive check -> keep, or automatic `undo` (step 5).
4. **The Yes card**: "What changes" (each before -> after), "Who it affects" (devices by name), "How to undo" (the steps, plus an Undo button kept in the ledger), "If your network stops answering, we put it back on our own". The Yes is a `consent_id` (`consent.granted{scope: {kind: device_change, target: plan_id}, bound: {plan_sha}}`) bound to the plan's sha (harvest `build/yes.py` `sha`, `covers`), so a Yes can't be reused for another plan; a change to a real device is a floor-level card, so the Yes needs the PIN or Windows Hello (D29); plans expire after 10 minutes.
5. **Automatic undo (D28(12), exact):** a change undoes itself **at once if the device stops answering** (the 2-minute alive check: management path, DNS through the device when it is a DNS filter, or the internet check), **and after 10 minutes if the owner hasn't confirmed Keep**. The 10-minute rule applies to risky plans (`touches_dns_dhcp`, `touches_mgmt_path`, firewall defaults), which show "Keep or undo?"; the alive-check undo applies to every change.
6. **Lockout guard** (Core rules; a plan that breaks one never reaches the owner): no rule that blocks or filters this PC's own addresses (`adguard_controller.py:146` precedent); no change to the management address, port, account or rule this PC uses to reach the device; never change, disable or move DNS or DHCP on the owner's main router (D31(f): that is always the owner's own "Your turn" step); F9 devices are never blocked.
7. **The owner's main router's DNS and DHCP** settings are **never automated, permanently** (D28(10), D31(f)). A plan that would change them never reaches a Yes card: the lockout guard refuses it, and the Core shows a "Your turn" step the owner does by hand, with the exact screen and the undo.
8. **Credentials** live in the vault (Zone 1). For each action the Core hands the credential for that one device address, short-lived where the device supports tokens. Honest: AdGuard Home and most home routers use a fixed admin password, so what is handed is that password itself. The provider must not write it to disk or log it; the Core hides it in anything it logs. Once handed, a hostile provider could keep it, so the setup step recommends a limited account on the device (D28(13)), and revoking means changing the password on the device. A native device provider could also reach undeclared LAN addresses directly, around the proxy (X11); run as a Docker package, the D30 wall keeps it to its declared addresses.
9. **No LAN sinkhole, ever, from this product's defaults.** A DNS-filter provider talks to a filter the owner already runs; it never installs one on the network or points the router at one.

## 6. First release default provider (D23): `core-proxy`

Built into the Core, written on the `zone3.bridge-enforcer` contract so the plug is proven. Floor parts (F4, F5) stay Core code, not a provider.

| Part | Harvest (path:function) | What changes |
|---|---|---|
| Proxy | `box/assets/egress_proxy.py:168` `Proxy`, `:117` `answer_refusal`, `:89` `filter_block`, `:124` `looks_like_ip`, `:136` `sni_of` | Unix socket -> ONE 127.0.0.1:8421 listener; each package proves who it is with its own proxy credential (in `HTTP(S)_PROXY`, checked on every request), not by port (changed 10-22 by lane L4: with one port per package, a package could borrow another's free port and its grants without being caught). Allow set from the snapshot, reloaded on each version, not from argv. Exact LAN grants allowed (today all private answers are refused, `:217`). Lines go straight to the Core ledger. Still CONNECT-only, SNI must match, resolve once and dial the vetted address. |
| Package env | `box/jail.py:46-48`, `:114-116` (proxy variable names) | Set by Steward on Windows: `HTTP(S)_PROXY`, `npm_config_proxy`, `npm_config_https_proxy`, `NODE_USE_ENV_PROXY=1`, `NO_PROXY` of only the Core's API port and the package's own port (`127.0.0.1:<port>`, `localhost:<port>`; D223, `steward.no_proxy`). |
| Core hook | `security/bridge_guard.py:719` `check`, `security/lan_guard.py:454` `install`, `:218` `proxy_endpoints` | Exits on the stack become `decide()` calls with `core:<exit>` subjects. v1's level `open` (where the hook allows everything, `bridge_guard.py:16`; `zone_bridge.py:501`, `:595`) is dropped: v2 has closed and open, and open means "only what was granted". |
| Decision | `security/egress_doors.py:775` `egress_allowed`, `:713` `_switch`, `:1254` `_bind_credential`, `:2556` `is_registrable_hostname` | Re-expressed as `decide()` over the policy. The built-in `DOORS` list moves into the packages that need it (06). |
| Switches | `security/outside_switches.py:513` `set_switch` (atomic write, damaged file kept aside) | A missing entry means closed for every subject (v1 reads some as "as built", `outside_switches.py:24`). |
| Ledger | `security/egress_ledger.py` (as-is, 06) | Three new codes and a `source` field. The Core also keeps, in memory, the hosts refused per subject (names and codes only, bounded), so a Toolsmith try's next reply names the hosts the Bridge refused for it and why, and the try stops retrying (D70). It reads the record; it never widens a grant. |
| Bridge step | `zone_bridge.py` (06: into the wizard package) | Two choices only: closed, or open for what the owner grants. |

### 6.1 The Docker wall (first release, D30; PROPOSED, not verified on Docker Desktop for Windows)

D30 brings the wall forward from D10's "later". It is a `container`-strength enforcer built into the Core like `core-proxy`, written on the `zone3.bridge-enforcer` contract. Why it can't wait: Docker Desktop's traffic leaves through its own VM, so on Windows the Core cannot trace a connection to the app that made it, and the connection watch (D26) cannot catch a Docker app. Without the wall, Docker apps would be neither held nor watched.

How Steward runs a Docker package (PROPOSED):
1. **Never edit the app's own compose file.** Steward writes an override, `packages\<id>\.buildbot\compose.puffpai.yml`, and starts with `docker compose -f <theirs> -f <override>`.
2. **One private network per package.** The override puts every service on `pp-<id>-inner` with `internal: true` (Docker gives it no route out) and takes away every other network the app declared (Compose's `!reset` tag; it needs Compose 2.24 or later, the version Docker Desktop ships is not verified).
3. **One gate per package.** A small Core-shipped container, `pp-<id>-gate` (image pinned by digest), joins the inner network and a normal one. It does two things only: (a) it forwards proxy requests from the inner network to **this package's own `core-proxy` port** on the host (`host.docker.internal:<port>`; whether Docker Desktop reaches a 127.0.0.1 host listener this way is not verified), so the decision, the ledger and "the port names the package" all stay in the Core; (b) it carries the app's page in from `127.0.0.1:{port}` to the app service, because Docker does not publish ports from an internal-only network. It forwards to nothing else.
4. **Proxy variables inside.** Every service gets `HTTP_PROXY` / `HTTPS_PROXY` = `http://pp-<id>-gate:3128`, the npm and Node names native packages get, and `NO_PROXY` for the package's own service names.
5. **Refuse what would go around the wall:** `network_mode: host` or another project's container, a network that is not the inner one, `extra_hosts` that point outside. `privileged`, `pid: host` and the Docker engine socket are refused too unless the owner said Yes to exactly that (02 "may NOT"); any of them can get around the wall, so that Yes is floor-level (PIN or Windows Hello, D29) and the package shows "not held". v1 already refuses most of these (`integrate/run_here.py` `_service_problems` `:2085`, `compose_problems` `:2171`).
6. **Held only after the Core's own test** (F11, D31(e)): a throwaway Core probe container on `pp-<id>-inner` tries a host outside the package's grants; it must fail.

Honest notes (say them on the Bridge page):
- **Some apps need extra allow steps** (D30). A host the app needs but never listed shows as a refused line; the owner adds it with one Yes per host. An app that ignores proxy variables can reach nothing outside: it fails closed, it does not leak, and Toolsmith's run notes say which feature broke.
- **Traffic a CONNECT proxy can't carry** (NTP, mail over SMTP, UDP, LAN discovery like mDNS or DLNA) does not work behind the wall. Whether the owner may run such an app outside the wall is **not decided** (needs the owner). Until then the app runs walled and that feature does not work; the card says why.
- **Image pulls and image builds** are done by Docker Desktop itself while the app installs (D183: never at start), not by the app's containers, so the Bridge does not carry them and can't stop or list them. Checked 11-11 on Docker Desktop 29.6.2 with a logging proxy: only the sign-in token request, made by the `docker` program on this computer with the package's proxy variables, passes the Bridge (so `needs.install_hosts` holds only those token places, granted in the install phase); the manifest and layer downloads go out through Docker Desktop's own network, and a cached token skips even the token request. A build's own setup steps (`RUN`) get no proxy and are not on the wall's network. The install card says all of this and names every place Docker downloads from (`needs.docker_downloads`); her Yes is the consent. Whether these downloads should be routed through the Bridge is open for the owner (D183). The wall's own gate and probe images are downloaded the same way.
- Raw readers packaged for Docker use `network_mode: none` instead (no gate at all, X13).
- **D193 (built, run once on Docker Desktop 29.6.2):** every app service also gets `no-new-privileges` (nothing else is taken: no `cap_drop`, no `read_only`, they break apps). A host folder or file a service binds outside the app's own folder is a floor item that names the path, so the app does not start; the card for that Yes is NOT BUILT (no caller passes `allow_floor` today). The same wall pattern (internal network, a gate to the proxy with the try's own credential, D191 labels) now also holds a native try: `zone3/toolsmith_host/try_box.py`.

**Finding BuildBot's Docker items** (D191, built). Everything BuildBot makes in Docker carries the label `com.puffpai.buildbot=1`, plus `com.puffpai.bot` (the bot's folder name), `com.puffpai.package` (the package id), `com.puffpai.role` (`app`, `gate`, `page`, `probe`, or `try` for the app's own parts during a try) and, on what a Toolsmith try made, `com.puffpai.try=1`. That covers the containers, networks and named volumes of each compose project, an installed app's `puffpai-<id>` and a try's own `puffpai-try-<id>-<hex>` (D217) (through the override file only; the app's own compose file is never edited), the images Compose builds for it (at install and in a try), and the probe container. `docker ps -a --filter label=com.puffpai.buildbot=1` (and the same filter on `docker images`, `docker network ls`, `docker volume ls`) finds them and nothing else; `puffpai docker list` prints them grouped by bot and package, and removes nothing. Not labelled, because Docker keeps downloaded images as they are: the app's `image:` lines and the gate and probe images; also anonymous volumes and the build cache. A named volume made before D191 has no BuildBot label. A volume's labels never say try and never change, since Compose offers to recreate (empty) a volume whose labels change (`zone3/docker_labels.py`); `puffpai docker list` tells a try's leftover volume and a removed app's kept data apart by Docker's own project label (D217).

| Part | Harvest (path:function) | What changes |
|---|---|---|
| Compose checks | `integrate/run_here.py` `_service_problems` `:2085` (refuses host and foreign network modes, `privileged`, `cap_add`, devices), `compose_problems` `:2171`, `_NETWORK_KEYS` `:2052` | Adapt: add "only the inner network" and the `extra_hosts` check. |
| 127.0.0.1 publish | `build/toolsmith_run.py` `local_compose_text` `:1319`, `local_publish` `:1392`; `Run._compose_published` `:3347` | As-is, applied to the gate's one published port. |
| Proxy names inside | `box/jail.py` `:114-117` | The same variable names, pointed at the gate. |
| The idea | `box/jail.py:10-18` (Linux box: empty network namespace, one proxy path in) | Same shape: no route out except the proxy. |
| Gate forwarder | none in v1 | New, small: two fixed forwards, no decisions. |

**Roadmap (after the first release, in this order):**
(The Docker wall was item 1 here; D30 moved it into the first release, section 6.1.)
1. **AdGuard Home and Pi-hole** (`zone3.network-device`, `dns_filter`): harvest `zone3/adguard_controller.py` (`block_rule` `:158`, marked block `:258`/`:297`, `set_protection` `:411`), `zone3/engine.py:284` `enforce_preview` (a plan, not a count), `zone3/policy_engine.py:71` `_is_protected`, `zone3/pihole_controller.py:103` (v5/v6 API detection). Drop HomeBot's container-on-the-box deployment.
2. **Windows Firewall** (`os` strength): outbound block rules per program, everything except loopback, so a covered program must use the proxy. Needs admin (a "Your turn" step). Honest: it covers a runtime (`node.exe`, the base Python), not one package; whether a venv's `python.exe` can be matched by path is not verified.
3. **One router family**, watch only first. Recommended: OPNsense (a documented API and config history); consumer routers rarely have a stable API (not verified for any model).
4. WFP (per-process filtering) later; it needs a signed service.

## 7. Manifest fields for Zone 3 providers (consistent with 02)

```json
{ "schema": "puffpai-package/1", "id": "opnsense-bridge", "kind": "provider",
  "name": "OPNsense for the Bridge", "version": "0.1.0", "author": "...", "license": "MIT",
  "description": "Watches your OPNsense firewall and, with your Yes for each change, edits its rules.",
  "provides": [ { "slot": "zone3.network-device", "contract": 1 } ],
  "reads": "none",
  "devices":  [ { "id": "fw", "kind": "firewall", "ask": "Your OPNsense address", "lan_only": true, "ports": [443] } ],
  "run": { "windows": { "type": "command", "python": true, "start": ["{python}", "-m", "opnbridge", "--port", "{port}"] } },
  "health": { "command": ["{python}", "-m", "opnbridge", "--check"], "expect_exit": 0, "every_s": 60 },
  "abilities": { "mcp": { "transport": "http", "url": "http://127.0.0.1:{port}/mcp", "audience": "core" },
                 "watch": ["read_state", "report", "alive"], "changes": ["apply_change", "undo"] },
  "needs": { "hosts": [], "keys": [ { "name": "OPNSENSE_API", "why": "To read and, with your Yes, change rules.",
             "get_it": "OPNsense > System > Access > Users", "hand": "per_action", "device": "fw" } ] },
  "consent": "Reads your firewall's rules. Changes one only when you say Yes to that change." }
```
- `kind: provider` and `provides: [{slot, contract}]`, the one shape for all zones (`ZONES_TOGETHER.md` section 1; the first draft's "`zone_provider`" with `zone` + `slot` is retired). Slots: `zone3.bridge-enforcer` | `zone3.network-device` | `zone3.net-monitor` | `zone3.policy-feed`.
- `devices[]`: `kind` is `router` | `firewall` | `dns_filter` (was `device_kinds` inside `provides`). Addresses are typed by the owner at setup, LAN only, and become the provider's LAN grants at its Yes (F6). Never declared by the author as fixed addresses.
- `abilities.watch` (new) lists read tools; `abilities.changes` lists change tools. `puffpai check`: a `zone3.net-monitor` or `zone3.policy-feed` with any `changes` fails.
- `needs.keys[].hand: "per_action"` (new): the key is not injected at start (02's default), only handed per call for that `device`.
- `needs.admin: true` for enforcers that need one-time admin: **Verified providers only** (D31(d), F11); a community provider that declares it does not install. Shown on the Yes card (a floor-level card: PIN or Windows Hello, D29) and raised as a step.

## 8. "Connect your own firewall" (developer, short)
1. `puffpai new provider zone3.network-device <id>` gives the manifest above and an MCP server stub with the seven operations.
2. Implement `read_state` and `report` first; ship as watch-only (leave `changes` empty). That is already useful and safe.
3. Add `plan_change` as a pure function: read the device, compute before/after and the undo, return the plan. No writes.
4. Add `apply_change` and `undo`: write only inside your own tagged rules; check `base_hash` first and return `stale_base` if it moved.
5. `puffpai check --floor` (Level 1F) runs the floor tests against your package (a hostile neighbour, a fake device that stops answering mid-change, a plan that targets the PC). Pass them to install.

## 9. What the owner sees (plain words)
- **Bridge: Closed.** "Nothing leaves your computer without your consent." One switch: Open or Closed.
- **Who may go out:** each app and agent, the places it may reach, an Off switch, and "held" or "asked to use the Bridge".
- **Bridge helpers** (her word for providers; the owner may rename): "Watching" or "May ask to change", what each covers.
- **What leaves your computer:** the ledger, including what was stopped and by whom.
- **Changes to your network:** each change with its Yes, and an Undo button.

## 10. Open questions for the owner (each with a recommendation)

All eight are now answered in 00 (D28, D30, D31); kept as the record.
- **Q1 (Answered: D28(8), no.)** **Can a community helper replace the built-in proxy?** Recommend **no**: it always runs, helpers add on top. That is what keeps the floor with an untrusted helper.
- **Q2 (Answered: D28(9), one domain and its sub-hosts, never a wildcard like `*.com`.)** **"Any address under github.com" grants?** Exact hosts break many apps (CDN subdomains). Recommend **yes for one registrable domain**, shown plainly on the Yes card; never `*.com`.
- **Q3 (Answered: D28(10), made permanent by D31(f): never automated, always the owner's own "Your turn" step.)** **Main-router DNS and DHCP: automated with a Yes, or always her own step?**
- **Q4 (Answered: D28(11) as amended by D31(a): secrets never; other personal data a Yes each time, or "always for this app and this kind of data" with a warning and the PIN or Windows Hello.)** **Data marked "never leaves" and apps with internet access.** Uses the label interface in `ZONES_TOGETHER.md` section 2 (`share` effects, X19).
- **Q5 (Answered: D28(12), wording in section 5 step 5.)** **"Keep or undo?" auto-undo after 10 minutes** for DNS, DHCP and firewall-default changes only. Recommend **yes**.
- **Q6 (Answered: D28(13).)** **Router passwords.** Recommend per-action hand-off plus a setup step suggesting a limited router account.
- **Q7 (Answered: D28(14), per host, logged.)** **"Allow anyway" for a feed's block?** Recommend **yes**, per host, logged.
- **Q8 (Answered: D28(15) and D30: not in the default bundle; the Docker wall comes first, in the first release.)** **Windows Firewall helper in the default bundle?** Recommend **no** (admin needed, covers runtimes not packages); optional package after the first release, Docker wall first.
