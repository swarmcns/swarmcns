# 076_001_MSA — Architecture & Adversarial Crucible Specification

**Epic:** `EPIC_076_MSA`
**Scope:** Neutral Fair-Source Core (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge). Zero private, commercial, or proprietary references anywhere in code, docs, tests, or schemas.

---

## 1. Zero-Cost Scale & Workload Advisor (`S1-01`)
<!-- eos:work:S1-01 -->

### Design & Security Invariants
- **New pure-stdlib offline module:** `framework/cns_scale_advisor.py` (zero network imports, zero raw mutations, strictly read-only).
- **Thresholds (tunable via `cns/cns_repo_config.yaml` under `scale_advisor:`, safe defaults below):**
  1. `concurrent_agents_threshold: 8` — Counts distinct active/non-expired sessions across `.cns-board/presence.json` and `.cns-local/ambient.json` (plus active card claims). When `active_agents >= 8` and `cns/topology.yaml` (or inline `topology:`) is absent:
     - Recommend `peer_to_peer_groups` when `active_agents >= 12` (or multi-group), else `hierarchical`, with a 1-command preview:
       `cns topology plan --preset <preset> --json`
     - Hint ID: `scale_advisor_topology`
  2. `backlog_queue_threshold: 20` — Counts untriaged inbox cards + open `todo` classification/rubric-scoring backlog cards across visible scopes (respecting `ViewerContext` / `exclude_private` so public views never leak private counts!). When `queue_items >= 20`:
     - Recommend a `$0` dry-run estimate:
       `cns micro-swarm run --primitive triage --items-file <file> --json` (or `rubric_judge` when rubric items dominate)
     - Hint ID: `scale_advisor_micro_swarm`
  3. `local_endpoints_threshold: 2` — Inspects local `0o600` `.cns-local/models.json` for local/LAN inference profiles (`vllm`, `sglang`, `llamacpp`, `ollama`, `lmstudio`, or loopback/LAN `base_url`) without an active replica pool (`replica_pools` / `replicas` configured). When `unpooled_endpoints >= 2` and `pool_configured == False`:
     - Recommend `cns models pool status --json` / `cns models pool check --json` for KV prefix-cache affinity.
     - Hint ID: `scale_advisor_replica_pool`
- **Lean 4 Pure Gate (`evaluate_scale_advisor_gate`):**
  - Inputs: `above_threshold: bool`, `feature_already_configured: bool`, `hint_dismissed: bool`, `privacy_scope_allowed: bool`, `read_only_mode: bool`.
  - Outputs: `"recommend"` | `"skip_below_threshold"` | `"skip_configured"` | `"skip_dismissed"` | `"deny_privacy_scope"` | `"deny_write_mode"`.
  - Precedence: `not read_only_mode -> deny_write_mode`, `not privacy_scope_allowed -> deny_privacy_scope`, `not above_threshold -> skip_below_threshold`, `feature_already_configured -> skip_configured`, `hint_dismissed -> skip_dismissed`, else `"recommend"`.
- **Surfaces:**
  - `cns hints [--json]` (lists active scale advisories alongside JIT hints; dismissible via `cns hints dismiss <hint_id>` stored in `0o600` `.cns-local/hints_state.json`).
  - `cns next [--json]` (appends compact `advisories` array when non-empty; completely omitted/empty below thresholds).
  - `cns doctor [--json]` (`DOC-25` info-level advisory only — NEVER fails `cns doctor --strict`).
  - Read-only Dashboard API (`GET /api/overview` / `GET /api/hints` returning viewer-filtered advisories; completely hidden on Tier-0 / below thresholds).

---

## 2. Opt-In Autopilot Micro-Swarm Step Routing (`S1-02`)
<!-- eos:work:S1-02 -->

### Design & Security Invariants
- **Pure Formalizable Gate (`evaluate_autopilot_micro_swarm_gate` in `framework/cns_autopilot_kernel.py`):**
  - Inputs: `opt_in_enabled: bool`, `kill_switch_clear: bool`, `execute_requested: bool`, `action_policy_approved: bool`, `budget_reserved: bool`, `quarantine_enforced: bool`, `mutation_requested: bool`, `remote_private_clamped: bool`.
  - Decisions:
    - `not kill_switch_clear -> "deny_kill_switch"`
    - `mutation_requested -> "deny_mutation_authority"` (micro-swarm outputs NEVER receive direct write/claim/mutation authority)
    - `not opt_in_enabled -> "deny_not_opted_in"`
    - `not quarantine_enforced -> "deny_missing_quarantine"`
    - `not remote_private_clamped -> "deny_privacy_unclamped"`
    - `not execute_requested -> "allow_dry_run"` (`$0` estimate only)
    - `not action_policy_approved -> "deny_action_policy"`
    - `not budget_reserved -> "deny_budget_unreserved"`
    - Else `"allow_execute_quarantined"`
- **Autopilot Step Routing (`modules/autopilot/autopilot.py`):**
  - Extend `resolve_autopilot_step_class_route(...)` to recognize `step_class == "micro_swarm"` (supporting primitives `triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`).
  - Add `run_autopilot_micro_swarm_step(...)`:
    1. Checks kill switch (`is_kill_switch_active`) before and after dispatch.
    2. Requires explicit opt-in (`autopilot.allow_micro_swarm_steps: true` in config or explicit step opt-in flag); defaults to `execute=False` (`$0` dry-run).
    3. Refuses fail-closed if `allow_writes` / `allow_claims` / `mutation_authority` is requested.
    4. For `execute=True`, enforces `ActionPolicy` (`spend` / `micro_swarm_execute` single-use approval) + atomic pre-flight worst-case spend reservation via `cns_llm_router` / `cns_micro_swarm`.
    5. Invokes `cns_micro_swarm.run_micro_swarm(...)` with `owner_authorized_remote_private=False` (`PRIV-06` remote clamping) and returns strictly `<untrusted_micro_swarm>` fenced advisory payloads (`trust_tier="unverified_micro_swarm"`, `can_mutate=False`, `can_claim=False`).

---

## 3. Neutral Core SPI `v1.4-min` (`S1-03`)
<!-- eos:work:S1-03 -->

### Design & Security Invariants
- **Pinned Python `>= 3.10` Runtime (`scripts/install_global.py`):**
  - `_select_global_python()` resolves non-symlink real paths outside the target repo, strictly preferring Python `>= 3.10` with `yaml` installed (then any Python `>= 3.10`), avoiding Apple CLT `/usr/bin/python3` (`3.9.6`) whenever a `>= 3.10` interpreter (e.g. Homebrew `/opt/homebrew/bin/python3`, `sys.executable`, `pyenv`, `conda`) is available.
  - Persists `~/.cns/runtime.json` (`0o600`, atomic write) recording `schema_version`, `runtime_python`, `python_version`, `selected_at`, `entry_point_group: "swarmcns.plugins"`.
  - `cns_service.py` / `cns_doctor.py` / `cns_site.py` read `~/.cns/runtime.json` (fallback to `sys.executable`) and surface `runtime_python`, `python_version`, and sanitized `extension_diagnostics` (loaded, skipped, errored plugins with redacted error strings) in `cns doctor --json` and `GET /api/portfolio`.
  - Remove silent `except Exception: return []` in `cns_site.py:_collect_extension_tabs_for_repo()` — record sanitized diagnostic entries instead of masking load/hook errors!
- **4 SPI `v1.3` Context / `read_post` / CSRF-Lock Fixes (`framework/cns_extensions.py` & `framework/cns_site.py`):**
  1. `collect_dashboard_tabs(...)`: inspect `register_dashboard_tabs` signature; if it accepts a parameter (`context` / 1 positional arg / `**kwargs`), pass a read-only `tab_context` dict (`repo_root`, `scope`, `viewer_scopes`, `portfolio_repos`); if zero-arg, call `hook()` for full v1.3 backwards compatibility.
  2. `collect_dashboard_routes(...)`: preserve `endpoint_class` (`"read_query"` | `"read_post"` | `"mutating"`, default `"read_query"` for `GET`, `"mutating"` for `POST`) and `writable_required` (`bool`, default `endpoint_class == "mutating"`), plus `scope` (`"repo"` default | `"portfolio"`).
  3. **Hard-lock `csrf_required = True` on all `POST` extension routes:** In `collect_dashboard_routes(...)`, for `method == "POST"`, unconditionally force `"csrf_required": True` regardless of what the plugin passed.
  4. **Enriched `_invoke_extension_handler` `context_obj`:** Populate `viewer`, `writable_repos`, `cns_repo_csrf_tokens` (repo-scoped tokens only when trusted/authorized), `portfolio_csrf_token`, and `portfolio_repos` cleanly; route `/api/ext/*` POSTs through `evaluate_portfolio_http_gate(...)` so `read_post` endpoints work on read-only repos with valid CSRF while `mutating` endpoints require `repo_trust == "trusted"`, `repo_writable == True`, and matching CSRF.
- **Portfolio-Scoped Extension Tabs & Dispatch (`scope="portfolio"`):**
  - Tabs declared with `scope: "portfolio"` (declarative only, non-in-repo, allowlisted/trusted) are collected by `collect_dashboard_tabs(..., scope="portfolio")` and returned in `GET /api/portfolio` under `portfolio_tabs` alongside `runtime_python` and `extension_diagnostics`.
  - Portfolio extension routes under `/api/portfolio/ext/<plugin>/*` are dispatched with a **domain-separated `portfolio_csrf_token`** (minted independently per server instance, NEVER interchangeable with any per-repo CSRF token!) and independent per-repo `verify_local_trust_anchor()` tile quarantine so one untrusted repo in a portfolio never taints or breaks trusted repo tiles.
  - Extend `evaluate_portfolio_http_gate` (adding `csrf_domain_match` or portfolio-scope gate) and `evaluate_spi_plugin_gate` (adding `portfolio_scope_ok` / hard-locked POST CSRF check) and re-export both to Lean 4 (`PortfolioHttpGateMatrix.lean`, `SpiPluginMonotonicGateMatrix.lean`)!

---

## 4. Hub `v1.3` Manifest Schema Mirror & `cns join --hub` (`S1-04`)
<!-- eos:work:S1-04 -->

- Mirror optional `topology_preset` (`enum: ["peer_to_peer_groups", "hierarchical", "debate", "relay", "custom"]`) and `micro_swarm_rubric` (`primitive: "duel_par"|"rubric_judge"`, `criteria` <= 16 unique strings 1..120 chars, `max_usd_per_burst` 0..5 default 0.25, `advisory_only: true` const) from `swarmcns-hub/schemas/hub-protocol-v1.schema.json` into `docs/schemas/hub-protocol-v1.schema.json` (preserving `lens`).
- Validate and expose both optional fields in `framework/cns_hub.py` (`validate_hub_manifest`, manifest summary/export, zero Cred effect for `micro_swarm_rubric`) and surface guidance in `framework/cns_join.py` (`cns join --hub` scaffolding & topology preview hint).

---

## 5. Native Reactive Repo Subloop & Ship-Check Unread-HOLD Barrier (`S1-05`)
<!-- eos:work:S1-05 -->

- **OS File-Event Board Watcher (`framework/cns_board.py`):**
  - Upgrade `_watch_board_wake_on_message()` to wait on OS file-system events when available (`select.kqueue` `EVFILT_VNODE` on macOS/BSD watching `.cns-board/` + `messages.jsonl`; Linux `inotify` via `ctypes` libc fallback when available; clean stat-gated sleep fallback on all other platforms) for sub-second wake latency at `$0` CPU/tokens.
  - Register live watcher heartbeat in `.cns-board/presence.json` (`board_watcher_active: true`, `watcher_pid`, `watcher_agent`, `last_heartbeat`, refreshed periodically and cleared cleanly in `finally` on exit; readers prune dead PIDs / expired heartbeats).
  - Optional `--on-message <cmd>` CLI flag on `cns board watch`: local-only opt-in hook executed with `shell=False` (`shlex.split`), passing sanitized event JSON on `stdin` and `CNS_BOARD_EVENT_ID` / `CNS_BOARD_EVENT_KIND` env vars (never interpolating message text into shell arguments; refuses untrusted/quarantined `untrusted_external` messages unless explicitly allowed with `--allow-untrusted-hook`).
- **Deterministic Pre-Push & `cns ship-check` Unread-HOLD Barrier:**
  - Pure formalizable gate `evaluate_ship_check_unread_hold_gate(unread_high_directive: bool, unread_hold_signal: bool, board_paused: bool, human_override_flag: bool, interactive_cli: bool)` -> `"allow"` | `"block_paused"` | `"block_unread_hold"` | `"block_unread_directive"` | `"allow_human_override"` (never allowing non-CLI/MCP override!).
  - Wire into `cns ship-check` (`framework/epic.py`) and pre-push hook checks: fail closed with **exit code `12`** printing the unread high/critical `directive` or `hold` message ID, sender, priority, and body so an in-flight push/tag never races past a live hold!
- **Neutral Shipped Agent Rules & Skills:**
  - Update tracked shipped files (`plugins/antigravity-swarmcns/rules/AGENTS.md`, `instructions/AGENTS.example.md`, `instructions/CNS_AGENT_RULES.md`, `.agents/skills/cns-workflow/SKILL.md`, and mirrored plugin copies) with 100% neutral, orchestrator-agnostic guidance covering:
    1. Background `cns board watch --wake-on-message` on waiting, Sentinel-chained, or long-running chats,
    2. Finish-What-You-Started discipline (zero trailing optional polish deferrals before ship),
    3. Pre-Push / `cns ship-check` Unread-HOLD Barrier (`exit 12`).

---

## 6. Formal Proofs, `$0` Sim-Lab, UI, Docs & Release Gates (`S2-01`..`S3-01`)
<!-- eos:work:S2-01 -->
<!-- eos:work:S2-02 -->
<!-- eos:work:S2-03 -->
<!-- eos:work:S3-01 -->

- **Lean 4 (`python3 -O scripts/export_cns_tables_to_lean.py --write` / `--check`, `lake --dir formal/lean build`, `0 sorry` / `0 axiom`):**
  - `#120` `ScaleAdvisorGateMatrix.lean`
  - `#121` `AutopilotMicroSwarmGateMatrix.lean`
  - `#122` `ShipCheckUnreadHoldGateMatrix.lean`
  - Extended `PortfolioHttpGateMatrix.lean` & `SpiPluginMonotonicGateMatrix.lean`
- **TLA+ / TLC (`python3 scripts/run_tlc.py --require-tlc`):**
  - `#26` `formal/tla/CnsAutopilotMicroSwarmDispatch.tla` (`_Fixed.cfg` PASS + `_Buggy.cfg` expected violation) verifying kill-switch preemption, atomic spend reservation, `S5` quarantine, and zero direct write/claim authority.
- **Permanent `$0.00` Sim-Lab (`framework/cns_sim.py`):**
  - `scale_advisor_thresholds_and_dismissal`
  - `autopilot_micro_swarm_quarantine_and_kill_switch`
  - `reactive_board_watch_and_unread_hold_barrier`
  - `spi_v14_portfolio_csrf_and_trust_isolation`
- **Dashboard UI (14 locales + RTL + Tier-0 hidden):**
  - Pure-DOM Scale Advisor banner in Overview (dismissible via `POST /api/hints/dismiss` or client/server state; hidden when empty/Tier-0) + Portfolio `scope='portfolio'` tabs and sanitized `extension_diagnostics` display.
- **Gate 2–5B:** Deep multi-plane Cross-Seam Bug Hunt + full parallel pytest (`0` failed) + Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`) `VERDICT: PASS (0 P0, 0 P1, 0 P2)` + Gate 5B live `install.py --upgrade` + real-browser QA on port pool `18765`–`18779` + coordinator handoff, pausing at Gate 5B for explicit Go before Gate 6.
