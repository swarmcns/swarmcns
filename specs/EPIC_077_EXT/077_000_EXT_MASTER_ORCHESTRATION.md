# `077_000_EXT` — SwarmCNS `v2.19.0` Master Orchestration & Architecture Specification

**Epic ID:** `EPIC_077_EXT`  
**Target Release:** `SwarmCNS™ v2.19.0` (Minor release, Fair Source `FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)  
**Privacy Posture:** 100% public, vendor-neutral Core — zero references to private commercial extensions, private repos, or local filesystem paths.  
**Live Execution State:** Tracked exclusively in `specs/EPIC_077_EXT/_cns/STATE.md` and `specs/EPIC_077_EXT/_cns/work/*.md` (never duplicated here).

---

## 1. Mission & Four Capability Pillars

SwarmCNS `v2.19.0` ships four cohesive, domain-neutral Core capabilities with zero-overhead solo defaults:

### Pillar A (`S1-01`) — Neutral Multi-Repo Self-Organization & Pre-Action Collision/Scope-Extension Routing
- **Module:** `framework/cns_selforg.py` (pure Python stdlib + sibling `framework/` modules; zero network imports, zero deletions).
- **4-Mode Neutral Self-Org Protocol:**
  - **Mode 0 (Solo):** Single repo (`<=1` registered repos in `~/.cns/portfolio.yaml`, no registered fleet coordinator) -> `0` overhead.
  - **Mode 1 (Cooperative Peer Mode):** Multiple repos in `0o600` `~/.cns/portfolio.yaml` with no registered coordinator:
    - **Auto-Discovery:** `cns init`, `cns checkpoint`, and `cns site serve` automatically upsert `{slug, abs_path, posture, runtime_kind, detected_deps, last_seen}` into `0o600` `~/.cns/portfolio.yaml` (opt-out via `CNS_NO_PORTFOLIO_REGISTER=1` or `cns portfolio forget <slug>`). Symlink-safe canonical path handling; never leaks private paths across repos.
    - **Read-Only Cooperative Peer Presence (`cns portfolio presence`):** Scans registered repos' `.cns-board/ambient.json` + `.cns-board/presence.json` read-only under `PRIV-06` metadata-only posture safety (status, active agent count, epic state — never leaking private file paths or contents across posture boundaries).
    - **Shared Runtime Lock (`~/.cns/shared_runtime.lock`):** OS `fcntl.flock` lock helper (`SharedRuntimeLock` + `check_sibling_runtime_busy()`) integrated with `scripts/install_global.py` so no repo upgrades shared global runtime binaries while a sibling repo has live `running`/`editing` sessions (fail-closed with clear remediation; opt-in `--force` override for explicit operator recovery).
    - **Posture-Safe Peer Board Handoffs:** Structured cross-repo handoff helper posting metadata-only board handoffs without directly editing sibling repository files.
  - **Mode 2 (Pluggable Fleet Coordinator Mode):** Neutral `0o600` `~/.cns/fleet_owners.json` registry (`cns portfolio coordinator register|unregister|status`) where any installed coordinator plugin can claim disjoint repo scopes `{coordinator_id, board_dir, scopes, pid, started_at, ttl_seconds}`.
  - **Mode 3 (Fail-Closed Duplicate-Coordinator Conflict):** Raises/returns `ERR_DUPLICATE_COORDINATOR_CONFLICT` when two live (non-expired, live-PID) coordinators claim overlapping repo scopes, while allowing multiple coordinators with strictly disjoint scopes (e.g., personal vs work).
- **Deterministic Pre-Action Collision & Scope-Extension Routing Protocol (`cns ambient route-check` + shipped rules):**
  - Pure finite decision gate `evaluate_pre_action_route_verdict()` inspecting `(target_is_current_repo, sibling_swarm_active, active_stage_is_late_or_verifying, has_fleet_coordinator)` -> 4 typed verdicts:
    1. `EXECUTE_HERE` — repo is idle and target matches current repo: proceed locally, emit `scope_extended` board note, notify neutral coordinator if configured, and refresh session title.
    2. `PROPOSE_BUNDLE_TO_ACTIVE` — sibling swarm active and early/pre-verifier: touch 0 files, file intake card, post proposal/directive to active swarm.
    3. `CHAIN_SENTINEL_BEHIND` — sibling swarm active and late/verifying: touch 0 files, file intake card, arm `$0` `cns board watch` behind active swarm, notify neutral coordinator if configured.
    4. `ROUTE_CROSS_REPO` — target repo != current repo: touch 0 files, route to neutral coordinator or read-only check target repo `ambient.json` to advise.
- **Lean 4 Exports (pure finite gates in `framework/cns_selforg.py`):**
  - `evaluate_selforg_coordinator_gate(...)` -> `SelfOrgCoordinatorGateMatrix.lean` (`#124`).
  - `evaluate_pre_action_route_verdict(...)` -> `PreActionRouteVerdictMatrix.lean` (`#125`).
- **TLA+ Model:** `formal/tla/CnsSharedRuntimeLock.tla` (`#27`, paired `_Fixed.cfg` / `_Buggy.cfg`).

### Pillar B (`S1-02`) — Universal `cns session title` IDE Adapter
- **Modules:** Pure zero-network client title capability registry in `framework/cns_clients.py` + adapter runtime in `framework/cns_session.py` + CLI `cns session title "<title>" [--client auto|...] [--scope-expand] [--no-prefix] [--json]`.
- **Supported Clients (100% neutral, zero hardcoded machine paths):**
  - **Antigravity:** Loopback-only (`127.0.0.1` strictly validated) ConversationService / UpdateConversation RPC when active session environment variables/socket descriptors are present.
  - **Herdr:** `hc label` (`shell=False`) and/or sanitized `OSC 7501` status sequence.
  - **OpenCode:** Loopback-only (`127.0.0.1` strictly validated) `PATCH /session/:id` when OpenCode session env is present.
  - **Claude Code / Codex / Gemini CLI / Hermes:** Local session metadata update and/or strictly sanitized `OSC 0` / `OSC 2` terminal title (stripping all C0/C1 controls, `\x1b`, `\x07`, `\r`, `\n`).
  - **Cursor / Windsurf / Zed / Cline / Roo Code / VS Code:** Graceful no-op for unsupported external chat-rename RPC + updates local `.cns-board/presence.json` (`session_title` field) so Dashboard & peers reflect the live title.
- **Scope-Expansion Refresh:** `refresh_session_title_on_scope_expand()` helper for automatic title updates on scope expansion (`EXECUTE_HERE`).
- **Security:** Strictly loopback-pinned (`127.0.0.1`/`::1` only, refusing remote hosts/SSRF), short timeouts (`<= 2s`), control-character sanitization, zero secrets logged.

### Pillar C (`S1-03`) — Modular Upgrade-Safe Repo-Local Rules (`.cns/rules/*.md`) & Unified Declarative Event Hooks (`cns_hooks.yaml`)
- **Modular Repo-Local Rules (`.cns/rules/*.md`):**
  - Discovered cleanly alongside `AGENTS.md` (lexical order, symlink/containment guard refusing escapes outside repo root, optional front-matter `scope`, `applies_to`, `visibility`, `PRIV-06` & trust checks).
  - Never overwritten or deleted by `scripts/install.py --upgrade` or `cns doctor --fix` (verified by regression tests).
  - Lint-checked by `framework/cns_rules_lint.py` (`cns check-rules`) and audited by `framework/cns_doctor.py` (`cns doctor`).
- **Unified Declarative Event Hooks (`cns/cns_hooks.yaml` or `.cns/hooks.yaml`):**
  - Module: `framework/cns_hooks.py` binding 6 typed repo lifecycle events:
    `on_card_done`, `on_epic_complete`, `on_tag_created`, `on_board_handoff`, `on_intake_drop`, `on_verify_fail`.
  - 3 target kinds: `local_script` (`shell=False`, strictly repo-root contained, no `..` or symlink escape, bounded timeout), `reflex` (delegates to `cns_reflex`), `webhook` (delegates to `cns_webhooks` with `PRIV-06` redaction).
  - Fail-closed gate `evaluate_declarative_hook_gate(...)` enforcing `ActionPolicy`, `PRIV-06` posture clamping, kill-switch preemption, `forced_readonly`, trust-boundary (`multi_user`/untrusted repo refusal unless explicitly trusted/approved), and bounded re-entry depth (`max_depth = 1`, zero cascade loops).
  - CLI: `cns hooks list|validate|test|run` (`test` is dry-run by default).
  - Lean 4 Export: `DeclarativeHookGateMatrix.lean` (`#126`).
  - TLA+ Model: `formal/tla/CnsDeclarativeHookGate.tla` (`#28`, paired `_Fixed.cfg` / `_Buggy.cfg`).

### Pillar D (`S1-04` Backend + `S1-05` Frontend) — Unified Owner Attention Hub, Nav Registry, Chat Deep-Links/Config, Instant Searchable Settings & Dashboard UX Overhaul
1. **Stale Presence & Live Swarm Root-Cause Fix:**
   - `framework/cns_board.py`: When posting a board message without `--epic` and `card` is null, clear any stale/completed epic binding on that presence record instead of keeping an old completed epic sticky forever.
   - `framework/site_assets/app.js` `collectLiveSwarmContext`: Never mark a `status=complete` (100% done) epic as Live Swarm / Active solely from a `card=null` board-poster presence entry.
2. **Stale Sentinels, Deferred Epics, Shipped Follow-Ons & `OWNER_INBOX` Auto-Flush:**
   - `framework/cns_sentinel.py`: `cns checkpoint` / epic completion auto-updates matching auto-sentinels and NEVER emits or keeps a `PENDING` auto-sentinel for epics whose cards are all `deferred` or `done`.
   - `framework/cns_gc.py`: `cns gc --shipped --apply` automatically archives/clears `READY` sentinels for completed epics/shipped tags, reconciles stale `PENDING` auto-sentinels whose epic is complete or all-deferred, archives/flushes acked `OWNER_INBOX` entries and items belonging to completed/shipped epics, clears stale completed-epic presence bindings, and reports/closes superseded shipped-release follow-ons (zero file deletions — archive/transition only).
   - Dashboard `Overnight Chaining Sentinels`: Show ONLY live/active sentinels by default (`PENDING`/`BLOCKED` on non-deferred/non-complete epics, or `READY <24h`); move older completed & deferred-epic sentinels behind a collapsed `Completed (N)` toggle, auto-collapsing the panel when 0 active sentinels exist.
3. **Unified Owner Attention Hub + Chat-First Parity:**
   - `framework/cns_attention.py`: Consolidates ALL 5 live owner-needed items: (1) unacked active `OWNER_INBOX` entries, (2) unread `Direct to You` board mentions, (3) open `Decisions`, (4) `Pending Action Approvals`, (5) `Awaiting Owner` cards.
   - CLI `cns attention [--json] [--resolve <id>] [--ack <id>]`, read-only MCP `cns_attention_summary` (keeping `core=20` frozen!), HTTP `GET /api/attention` & `POST /api/attention/resolve` (CSRF + writable), and `PreInvocation` hook output so IDE chats surface live Owner Attention items automatically and resolving in chat clears them on Dashboard too.
   - Dashboard: ONE Unified Attention Drawer opened from top-bar Attention badge (targeting exact non-empty category, persistent focus banner until interaction/dismiss instead of 1.4s blink, surfacing unread `Direct to You` prominently) + compact Overview Attention card when `count > 0`.
4. **Live Progress Map, Board & Swarms Rail, Compact Stream Filter, Promoted Module Tabs & Orchestration Tab Clarity:**
   - Live Progress Map: Open on genuine Recent Activity (latest active/recent engineering epic); exclude non-engineering/standing streams (`stream_kind=standing_stream`, non-`EPIC_` streams) from `pickDefaultProgressMapEpic` & `pickJumpToNowTarget`; unify Recent Activity and Jump to Now so Jump to Now scrolls/highlights the active or latest card in the live/recent engineering epic.
   - Board & Swarms Right Rail: Move `Direct to You` to the TOP of the right rail (compact single-line when 0 unread, auto-expanded when `unread > 0`); cap/scroll Decisions list height so it never pushes other panels off-screen.
   - Compact Main Agent Stream Epic Filter: Replace the multi-row pill wall with ONE compact row: `#all`, `Active Epics`, individual pills ONLY for genuinely live/currently active epics (plus currently selected epic, capped), and an `Other Epics` `<select>` dropdown sorted newest-first.
   - Promote Single Modules to Top-Level Tabs: Promote built-in module views (e.g., `Orchestration`) directly to normal top-level tabs whenever `<= 2` active module views exist (hiding the `Modules` dropdown completely); show `Modules`/`More` overflow dropdown ONLY when `>= 3` extra module views are enabled or on narrow viewport overflow.
   - Orchestration Tab Clarity: Merge the redundant double header into ONE concise header; separate live/active runs at top from collapsed `Completed History (N)`; label `Specialist Personas` and `Named Agent Teams` as `Configured Templates (Repo Config)` with source/purpose hint.
5. **Instant `<30ms` Settings Modal, Cross-Tab Typeahead Search, Section Jump & Progressive Accordion Collapse:**
   - `openSettingsModal()` opens immediately (`<30ms`) with cached/skeleton cards BEFORE any network fetch.
   - Fetches ONLY the active Settings sub-tab's endpoints in parallel via `Promise.allSettled` with per-request `AbortController` `5s` timeout + stale-epoch guard; lazy-loads Privacy / Streams / Models & AI sub-tabs on tab click; server-side short stat-keyed caching for heavy scans (`gc_shipped`, `xray`, `scaling_pods`).
   - Sticky `'Search settings...'` input with live cross-tab typeahead indexing all 4 tabs; compact `'Jump to section'` dropdown inside each sub-tab; collapsible accordion cards with 1-line status pills for advanced/heavy panels (collapsed by default so only 1–2 everyday cards are open per tab, auto-expanding on Search/Jump).
6. **Canonical Nav Registry, 4-Segment Deep-Link Codec & Safe Chat Settings Configuration:**
   - `framework/cns_nav_registry.py`: Single authoritative zero-I/O Nav Registry covering every top tab, sub-tab, Settings `data-cns-section` anchor, and dynamic SPI extension tabs, plus allowlisted Settings Action Registry (`SAFE_UI_PREFS` vs `CONFIRM_REPO_CONFIG`) and pure `evaluate_chat_nav_action_gate(...)` -> `ChatNavActionGateMatrix.lean` (`#127`).
   - 4-segment canonical deep-link codec `[[CNS_NAV:tab:subtab:section:query]]` emitted by BOTH `$0` offline assistant (`framework/cns_control.py`) and LLM chat with streaming tail holdback (zero raw bracket flicker) and clean 1-click Action Pills + auto-nav on explicit `'take me to / open'` intents.
   - Unified `navigateCnsTarget()` router shared by Settings Typeahead Search, Jump Dropdown, and Chat Deep-Links.
   - Inline Chat Action/Config Proposal Cards: safe UI prefs apply with Undo toast; repo-config/privacy/model/routing changes render Before/After diff + 1-click `Apply` confirm button (`POST /api/chat/apply-setting`, strictly honoring read-only mode, CSRF, `PRIV-06`, and `ActionPolicy`).
   - Screen-aware active Dashboard view context (`activeTab`, `activeSubtab`, `activeSection`) passed into Chat.
   - Static CI parity check in `scripts/check_cns_invariants.py` verifying Backend Nav Registry ↔ JS catalog ↔ DOM `data-cns-section` anchors.
7. **User-Facing `EOS` / `_eos/` / `.eos-local` / `eos ` Brand Sweep:**
   - Replace ALL user-facing legacy `'EOS'`, `'_eos/'`, `'.eos-local'`, and `'eos '` strings across UI, API messages, CLI output, and board notices with `SwarmCNS` / `_cns/` / `.cns-local` / `cns`, keeping internal legacy dual-read strictly under the hood and always preferring `.cns-local` when both `.cns-local` and `.eos-local` exist.

---

## 2. Work Partition & Ownership Map (Zero File Collisions)

| Card | Wave | Worker | Owned Files (Exclusive) |
|---|---|---|---|
| `S1-01` | Wave 1 | `w-selforg` | `framework/cns_selforg.py`, `framework/cns_ambient.py`, `framework/cns_top.py`, `scripts/install_global.py`, `tests/test_v219_selforg_and_routing.py` |
| `S1-02` | Wave 1 | `w-session` | `framework/cns_session.py`, `framework/cns_clients.py`, `tests/test_v219_session_title.py` |
| `S1-03` | Wave 1 | `w-hooks` | `framework/cns_hooks.py`, `framework/cns_rules_lint.py`, `scripts/install.py`, `framework/cns_doctor.py`, `tests/test_v219_rules_and_hooks.py` |
| `S1-04` | Wave 1 | `w-backend-ux` | `framework/cns_attention.py`, `framework/cns_nav_registry.py`, `framework/cns_board.py`, `framework/cns_sentinel.py`, `framework/cns_gc.py`, `framework/cns_intake.py`, `framework/cns_control.py`, `framework/cns_site.py`, `framework/cns_mcp.py`, `tests/test_v219_attention_nav_and_hygiene.py` |
| Glue | Post-W1 | Coordinator | Thin CLI/hook wiring in `framework/epic.py`, `framework/cns_board.py`, `framework/cns_intake.py`, `scripts/cns_pre_invocation.py` / `plugins/` hooks |
| `S1-05` | Wave 2 | `w-frontend` | `framework/site_assets/index.html`, `framework/site_assets/app.js`, `framework/site_assets/styles.css`, `framework/site_assets/i18n/*.json` (all 14 locales), `tests/test_v219_dashboard_ux.py` |
| `S2-01` | Wave 2 | `w-formal` | `formal/lean/CnsFormal/{SelfOrgCoordinatorGateMatrix,PreActionRouteVerdictMatrix,DeclarativeHookGateMatrix,ChatNavActionGateMatrix}.lean`, `formal/lean/CnsFormal.lean`, `scripts/export_cns_tables_to_lean.py`, `formal/tla/CnsSharedRuntimeLock.*`, `formal/tla/CnsDeclarativeHookGate.*`, `framework/cns_sim.py`, `tests/test_v219_formal_and_sim.py` |
| `S2-02` | Wave 3 | `w-docs` | `framework/cns_version.py`, manifests, `README.md`, `QUICKSTART.md`, `CHANGELOG.md`, `docs/*`, `docs/i18n/*`, `instructions/*`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `specs/CNS_HOME.md` |
| `S3-01` | Wave 4 | Coordinator + `@verifier` | `scripts/check_cns_invariants.py`, Gate 2 Cross-Seam + Cold Cross-Model `@verifier`, Gate 3/5B live upgrade + real-browser QA (80+ epic repo), Gate 5 full pytest, `docs/VERIFICATION.md`, Gate 6 release & ATC handoff |

---

## 3. Verification & Exit Criteria

- **Lean 4:** `127` modules (adding `#124`–`#127`), `0 sorry`, `0 axiom`, `python3 -O scripts/export_cns_tables_to_lean.py --check` PASS, `lake --dir formal/lean build` PASS.
- **TLA+ / TLC:** `28` models / `61` configs (adding `#27` `CnsSharedRuntimeLock` and `#28` `CnsDeclarativeHookGate`), `python3 scripts/run_tlc.py --require-tlc` PASS.
- **Sim-Lab:** `30` `$0` scenarios (adding `selforg_and_preaction_routing`, `repo_local_rules_and_hooks`, `attention_and_session_title`), `python3 framework/epic.py sim-lab --suite all --json` PASS.
- **AST / Privacy / i18n Ratchets:** `scripts/check_cns_invariants.py`, `check-privacy --strict`, `audit-public --strict`, `check-rules --strict`, `doctor --no-global --strict`, 14-locale UI & `docs/i18n/` SHA-256 parity PASS.
- **Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`):** `VERDICT: PASS (0 P0, 0 P1, 0 P2)` on final `origin/main..HEAD`.
- **Gate 5B Real-Browser QA:** Tested on an 80+ epic repo on pre-approved loopback port (`18765`–`18769`, `18772`, `18779`) verifying `<150ms` Settings modal open, zero `Modules 1` dropdown when `<=2` module views, compact Main Agent Stream epic filter, Unified Attention Drawer, Live Progress Map Recent Activity & Jump to Now, Orchestration clarity, `0` console errors, `0` 4xx/5xx requests, Desktop + RTL + Mobile clean.
- **Gate 6:** Standalone push -> green CI -> annotated `v2.19.0` tag -> Release/PyPI/MCP/Discussion `#8`/`herdr-swarmcns`/Atom broadcast -> `cns gc --shipped --apply` closeout -> `--kind handoff` to fleet coordinator (zero direct mutation of `~/.cns` or LaunchAgents).
