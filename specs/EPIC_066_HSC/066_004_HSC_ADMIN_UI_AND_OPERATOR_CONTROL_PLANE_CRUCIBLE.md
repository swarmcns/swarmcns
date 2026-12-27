# 066_004_HSC — EPIC 066 Waves 1–3 Admin UI & Operator Control Plane Crucible (Core + Hub)

- **Epic:** `EPIC_066_HSC` (Card `S5-06`)
- **Date (ET):** 2026-12-26 23:23 ET
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Crucible Method:** 2-Lens Parallel Read-Only Specialist Audit (`crucible-core` + `crucible-hub`) followed by Round-2 Cross-Examination (`#5`, `#6`, `#8`, `#9`).

---

## 1. Executive Synthesis & Sequencing

A two-lens adversarial audit evaluated Admin UI and Operator Control Plane coverage across **SwarmCNS Core** (`swarmcns/swarmcns`, currently `v2.10.1` with Wave 1 shipped and Core Waves 2–3 `S1-01..S5-04` pending) and **SwarmCNS Hub** (`swarmcns/swarmcns-hub`, Wave 1–3 `v1.2.0` built locally at `94057ab`).

### Core Findings Summary
- **SwarmCNS Hub (`v1.2.0`) — Ready for Immediate Full Implementation:** All 13 Wave 1–3 admin mutation/read routes exist in `src/routes/admin.ts`, but the existing `/admin` SPA view (`public/app.js:4555-4876`) only exposes pulse, 7 boolean flags, and broadcast decisions. Crucible uncovered **1 P0** (orphaned `abuse_steward_holds` invisible to escalations/pulse), **6 P1s** (authz split-brain locking stewards out of `/admin`, side-effecting `GET /escalations`, non-atomic `clawbackCred` audit, `/og/rerender` missing audit, `/admin` missing `no-store`/`noindex`, `read_only_mode` propagation lag), and **5 P2s** (`abuse_*` tuning keys rejected, `broadcast_mode` missing from UI, `set_eligibility_tier` one-way trap, Bearer auth fallthrough, missing `forked_formalization_swarm_id` FK check).
- **SwarmCNS Core (`v2.10.1` + Waves 2–3 Contract) — Two-Stage Execution:**
  1. **Immediate Wave 1 Core Hardening & Settings Controls (Ship Now):** Fix **3 P0s** (`POST /api/ambient/resolve` spoofable actor & missing `PRIV-06` viewer check; `archive_board`/`POST /api/board/archive` missing `multi_user` leader RBAC & `force` bypass; `POST /api/autopilot/kill-switch` clear missing leader RBAC), **4 P1s** (request-narrowed `ViewerContext` leaks in `/api/board/*` POST responses, `_collect_worktrees_payload`, and `POST /api/worktrees/gc`; `POST /api/settings` missing leader gate/lock/cache-clear + `GET /api/settings` ignoring `?repo=`), and expose live Wave 1 controls (`worktrees.allocate_ports` / `port_start` / `port_span` / `max_race_slots`, `ambient.resolved_conflict_ttl_hours`, and board priority-pinned lane visibility + archive guardrails).
  2. **Wave 2–3 Core Admin UI Blueprint (Wire into `S2-04` & `S5-03`):** Zero stub/fake UI controls are added before backends land. All Wave 2–3 controls (`storage.mode`/`board.mode`, `priority_overflow.jsonl` quarantine triage, coalesced Root Human Escapes, Shared Cortex inspection/reclaim, Merge Train controls, Multi-Pod fleet throttle/kill-switch) are frozen into the exact security & CAS contract in Section 3 below.

---

## 2. Shared Cross-Plane Operator UX & Security Contract (Core + Hub)

1. **Strict Auth & Privacy Boundary (`PRIV-06`):** Core Dashboard (`cns_site.py`) NEVER proxies or stores Hub admin cookies/HMAC tokens, and Hub NEVER receives private Core quarantine/decision text. Core may read Hub's public `GET /api/v1/runtime-status` for a read-only banner (`read_only_mode` / `auto_merge_paused`) and deep-link to `https://hub.swarmcns.ai/admin`.
2. **Accessible `<dialog>` Confirmation Modal:** High-impact destructive, revocation, or kill-switch actions (`kill_switch_clear`, `force` archive, `remove`, `suspend`, `cred/clawback`, `federated-operators/:id/revoke`, `read_only_mode=true`, `auto_merge_paused=true`, `revoke_steward_role`) require `reason_code` enum + `reason` (`3–500` chars) + typed target confirmation.
3. **Uniform Scope Badges & Fail-Closed Handling:** Surface explicit scope badges (`admin:full` / `leader`, `steward:moderate`, `ops:read`, narrowed `ViewerContext`). On `401`/`403`/`409`/`5xx`, render explicit fail-closed error banners (never silent empty arrays or blind retries); on `401`/`403`, clear in-memory admin state immediately and re-verify `/auth/me` on window focus.
4. **Explicit Propagation Hints:** Kill-switch toggles (`read_only_mode`, `auto_merge_paused`, local `cns_repo_config.yaml` writes) display a clear note explaining worker/edge cache propagation lag.

---

## 3. SwarmCNS Hub Admin Control Plane Specification (`swarmcns/swarmcns-hub`)

### 3.1 Hardening Fixes (P0–P2)
- **P0 (`abuse_steward_holds` visibility):** Include active `abuse_steward_holds` in escalation counts and pulse status (`ops:read` sees redacted counts only; full hold details require `steward:moderate` [`moderation`] or `admin:full`).
- **P1 (Live `authz` on `/auth/me`):** Compute `authz: { is_owner_admin, admin_scopes, steward_scopes }` live from `OWNER_ADMIN_GITHUB_IDS` + `steward_roles` D1 rows (aligning `src/routes/swarms.ts` admin checks with `OWNER_ADMIN_GITHUB_IDS`).
- **P1 (Pure read-only `GET /api/v1/admin/escalations`):** Remove `checkAndTripBacklogCircuitBreaker()` mutation side effect from `GET`/`HEAD` reads; keep circuit-breaker tripping strictly in cron/mutation paths.
- **P1 (Atomic audit writes):** Batch `clawbackCred` revocation + `admin_audit_log` insert in one `DB.batch`; add `validateAuditReason` + `admin_audit_log` + chunked `sendBatch` to `POST /api/v1/admin/og/rerender`.
- **P1 (`/admin` response headers):** Serve `/admin` and `/admin/*` with `Cache-Control: no-store`, `Pragma: no-cache`, and `X-Robots-Tag: noindex, nofollow` in both `public/_headers` and `src/index.ts`.
- **P2 (Fail-closed auth & data integrity):** Reject unrecognized `Authorization: Bearer` headers on non-broadcast admin routes (no silent cookie fallback); restore `account_state = 'active'` when `set_eligibility_tier` moves off `'suspended'`; validate `forked_formalization_swarm_id` FK in `swarms`; mask operator internal notes below `admin:full`.

### 3.2 Complete Wave 1–3 Hub Admin API Endpoints
| Endpoint | Scope | Purpose & Guardrails |
|---|---|---|
| `GET /api/v1/admin/flags` | `ops:read` | List all `system_flags` incl. Wave 2 `abuse_quarantine_k`, `abuse_hard_pause_multiplier`, `abuse_steward_hold_min_watchers` (extend `POST/PUT /flags/:key` with strict finite numeric bounds). |
| `GET /api/v1/admin/abuse-steward-holds` | `moderation` steward / `admin:full` | List open provisional holds on watched swarms. |
| `POST /api/v1/admin/abuse-steward-holds/:swarm_id/resolve` | `moderation` steward / `admin:full` | `dismiss_hold` or `quarantine` with `validateAuditReason`, atomic `admin_audit_log`, and edge cache purge. |
| `GET /api/v1/admin/maintenance/state` | `ops:read` | Inspect `rollup_watermarks` and nonzero `counter_shards` backlog. |
| `POST /api/v1/admin/maintenance/coalesce-and-refresh` | `admin:full` | Trigger `coalesceCounterShards()` + `refreshAllRollups()` behind `validateAuditReason`, atomic audit log, and a `30s` D1 cooldown guard (protecting `$5–$12/mo` write budget). |
| `GET /api/v1/admin/batch-heats` & `/:heat_id` | `ops:read` | Inspect Wave 3 Merkle batch heats, R2 manifest metadata, and linked submissions. |
| `GET /api/v1/admin/federated-quorum` | `ops:read` | Inspect 2-of-3 quorum tallies (including votes from `revoked`/`suspended` operators for post-revocation forensics; filterable by `?state=`). |
| `POST /api/v1/admin/federated-quorum/:digest/resolve` | `admin:full` | Require `expected_state` + `expected_vote_count` CAS; strictly limited to `ack_conflict` / `reject` (NEVER allows 1-click admin bypass to `quorum_promoted`). |
| `GET /api/v1/admin/audit-log` | `admin:full` | Cursor-paginated append-only `admin_audit_log` (`PRIV-06` restricted). |
| `GET /api/v1/admin/stewards` | `admin:full` | List users with active `steward_roles` grants. |

### 3.3 Browser `/admin` Tabs (Zero DOM HTML Sinks, Zero `localStorage` Tokens)
1. **Pulse** (4-quadrant GREEN/AMBER/RED + redacted hold/conflict indicators + 24h volume & spend breaker gauges)
2. **Escalations & Holds** (6 escalation kinds + `abuse_steward_holds` dismiss/quarantine)
3. **Flags & Kill-Switches** (booleans, `broadcast_mode`, Wave 2 `abuse_*` thresholds, Wave 4 daily volume & spend circuit-breaker flags, cache-lag notice)
4. **Batch Heats** (heat ledger + linked PR drill-down)
5. **Federated Quorum & Operators** (operator JWK registry, register/revoke, quorum conflict diagnostics & CAS resolve)
6. **Maintenance** (sharded counters, rollup watermarks, coalesce/refresh with cooldown, OG rerender)
7. **Audit Log & Stewards** (`admin:full` only)

### 3.4 Per-Swarm & Global Volume / Cloudflare Spend Circuit-Breaker Guardrails (Project Owner Mandate 2026-12-26 23:28 ET)
To guarantee that a 10,000-agent swarm can never blow up the public Cloudflare Workers/D1/R2/Queues bill (`$5–$12/mo` envelope):
- **Tunable `system_flags` (zero hardcoded-only caps; editable via `POST/PUT /api/v1/admin/flags/:key` with strict finite numeric bounds):**
  - `max_daily_attestations_global` (default `10000`)
  - `max_daily_attestations_per_swarm` (default `2000`)
  - `max_daily_og_renders_global` (default `1000`)
  - `auto_trip_read_only_on_volume_spike` (boolean, default `true`)
- **Fail-Closed Enforcement:**
  - Single noisy swarm breaches `max_daily_attestations_per_swarm` -> `429 swarm_daily_volume_cap_exceeded` (isolates only that swarm without taking down other swarms).
  - Global 24h attestation volume breaches `max_daily_attestations_global` -> `429 global_daily_volume_cap_exceeded`, and when `auto_trip_read_only_on_volume_spike` is enabled, atomically flips `read_only_mode = 'true'` + appends an `admin_audit_log` entry (`actor_user_id = 'system:spend-breaker'`).
  - Global 24h OG renders breach `max_daily_og_renders_global` -> gracefully skips/caps further OG queue enqueues with structured warning.
- **Operator Visibility:** Live 24h usage vs. caps surfaced in `GET /api/v1/admin/pulse`, `GET /api/v1/admin/maintenance/state`, and the `/admin` Pulse & Flags tabs.
- **Wave 3 / `S5-08` Progressive Monthly Budget Extension:** Extends the Wave 4a `src/lib/spendGuard.ts` daily volume caps with a configurable monthly Cloudflare budget ceiling (`$200/mo` default in `system_flags`, zero hardcoded thresholds), rolling monthly D1/R2/Queue/Worker cost estimator, `$50 / $100 / $150 / $200` progressive alert ladder (non-disruptive urgent `hub-ops` Inbox + email alert at `$50`/`$100`; polite per-swarm soft throttling on outliers at `$150`; graceful `429 Retry-After` write shedding with self-host/dedicated-tier guidance at `$200` while preserving 100% read availability), and an open-SPI cost-estimator seam.

---

## 4. SwarmCNS Core Admin UI & Security Blueprint (`swarmcns/swarmcns`)

### 4.1 Wave 1 Core Fixes & Controls (Implement Now on `v2.10.1`)
- **P0 Security/RBAC:**
  1. `POST /api/ambient/resolve` (`framework/cns_site.py`): derive actor strictly via `ctx.resolve_local_actor()` (never raw `body["answered_by"]`), enforce `_resolve_request_viewer_or_400`, and verify conflict scope visibility before resolving or creating a decision.
  2. `archive_board` / `POST /api/board/archive` (`framework/cns_board.py`, `framework/cns_site.py`): enforce `multi_user` leader RBAC via `_resolve_control_actor`, require `expected_last_msg_id` (optional backward-compatible CAS guard when supplied by UI to block TOCTOU sweeps of fresh escalations), and restrict `force: true` strictly to leaders with explicit confirmation.
  3. `POST /api/autopilot/kill-switch` (`action="clear"`): enforce `multi_user` leader RBAC regardless of `unpause_board`.
- **P1 Privacy & Settings Hygiene:**
  4. Thread request-narrowed `req_viewer` through mutating `/api/board/*` POST responses, `_collect_worktrees_payload`, and `POST /api/worktrees/gc`.
  5. Fix `GET /api/settings` to honor `?repo=`; harden `POST /api/settings` repo-config writes with file lock, `multi_user` leader check, `cns_config._CONFIG` cache invalidation, and clean repo-vs-global separation.
- **Wave 1 Runtime & Scale UI (14 locales + RTL):**
  6. Expose `worktrees` (`allocate_ports`, `port_start`, `port_span`, `max_race_slots`) and `ambient.resolved_conflict_ttl_hours` in `GET/POST /api/settings` (validated via `validate_worktrees_config` / `validate_ambient_config`) and Settings → General **Runtime & Scale** panel.
  7. Expose `pinned_critical_count`, `pinned_message_ids`, and `max_board_messages` in `collect_board_snapshot` and display pinned-lane count + archive guardrail explanations in `openBoardArchiveModal`.

### 4.2 Wave 2–3 Core Admin UI Contract (Wire into `S2-04` & `S5-03`)
All mutating routes enforce `ctx.writable`, `_check_csrf(ctx)`, `_resolve_request_viewer_or_400`, `multi_user` leader RBAC via `ctx.resolve_local_actor()`, `Cache-Control: no-store`, and `Vary: _SCOPE_VARY_HEADERS`:
1. **Storage & Board Tier Controls (`S2-04`):** `GET/POST /api/admin/scale-config` (`storage.mode`, `storage.fsync_mode`, `board.mode`, `board.max_channel_messages`, `board.max_unacked_critical_per_agent`, `leases.default_ttl_seconds`, `leases.auto_reclaim_enabled`, `hub.cache_max_bytes`) + `POST /api/admin/scale/action` (`enable_indexed | export_plain | rebuild_index`, `confirm: true`).
2. **Per-Sender Critical Quota & Quarantine Triage (`S1-01`/`S2-04`):** `GET /api/board/quarantine` (`PRIV-06` filtered) + `POST /api/board/quarantine/triage` (`promote | ack_dismiss | snooze_sender`, leader-only, non-destructive disposition log).
3. **Coalesced Root Human Escape Approve/Deny (`S1-01`/`S2-04`):** `GET /api/orchestrator/escapes` + `POST /api/orchestrator/escapes/decide` bound to **anti-ABA CAS tuple `(scope_epoch, visible_count, sorted_ids_sha256)`** (`409 Conflict` on mismatch; opaque `RedactedEscalation` pointers without leaking private counts/timing).
4. **Shared Cortex Inspection & Reclaim (`S1-05`/`S2-04`):** `GET /api/cortex/facts` (`PROVED | DEAD_END | NEEDED_LEMMA | STRATEGY_PIVOT`), `GET /api/cortex/leases` (`path | symbol | subgoal | approach`), `POST /api/cortex/dead-end/invalidate`, and `POST /api/cortex/lease/reclaim` (`claim_epoch + 1` CAS + dirty backup check).
5. **Merge Train Controls (`S2-02`/`S2-04`):** `GET /api/merge-train/status?tier=squad|area|main` + `POST /api/merge-train/control` (`pause | resume | retry_branch | skip_branch | set_batch_cap`, `expected_epoch` CAS).
6. **Multi-Pod Health, Throttle & Kill-Switch (`S5-02`/`S5-03`):** `GET /api/fleet/pods` (hidden on Tier 0/1 single-host repos) + `POST /api/fleet/control` (`scope: global|domain|pod`, `pause | resume | throttle | kill_switch_trigger | kill_switch_clear`, leader-only resume/clear with typed confirmation modal).
