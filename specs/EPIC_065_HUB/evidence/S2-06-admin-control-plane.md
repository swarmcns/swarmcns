# S2-06 Evidence — Pull-Based Admin & Steward Control Plane

- **Card:** `S2-06` (`EPIC_065_HUB`)
- **Date:** 2026-12-26
- **Scope:** Authenticated `/api/v1/admin/*` control plane in `swarmcns/swarmcns-hub` (strictly disjoint files; `src/index.ts`, `src/db/client.ts`, and `src/types.ts` untouched for coordinator wiring).

## Delivered Files (`swarmcns/swarmcns-hub`)

- `src/lib/adminAuth.ts`
  - 2-tier RBAC anchored to `OWNER_ADMIN_GITHUB_IDS` (`admin:full`) and D1 `steward_roles` (`domain_lean4 | domain_empirical | editorial | moderation` -> `ops:read`, `steward:moderate`).
  - HMAC-SHA256 request signing via `HUB_OPS_ADMIN_HMAC_KEY` (`X-Hub-Ops-Scope`, `X-Hub-Ops-Timestamp`, `X-Hub-Ops-Nonce`, `X-Hub-Ops-Signature`) over `METHOD\nPATH\nTS\nNONCE\nSHA256(BODY)` enforcing `|now - ts| <= 60s`, constant-time signature match, and atomic D1 `webhook_deliveries` (`adm:<nonce>`) replay protection (verified before touching D1).
  - `GROKBOT_BROADCAST_TOKEN` scoped strictly to `broadcast:consume` (denied `403` on admin routes).
  - Session-authenticated mutations enforce exact `Origin`, `Sec-Fetch-Site: same-origin`, and constant-time `X-Hub-CSRF`.
- `src/lib/adminControl.ts`
  - `getAdminEscalations(env, sinceCursor, limit)`: pull-based composite keyset cursor-paginated feed across quarantined swarms, `ESCALATED_TO_STEWARD` moderation flags, open Class B `provisional_challenges`, `held_review` Cred entries, pending `external_solution_claims`, and `awaiting_approval` broadcasts.
  - `getAdminPulse(env)`: 4-quadrant `GREEN | AMBER | RED` health snapshot (`edge_db_crons`, `moderation_escalations`, `cred_integrity`, `broadcasts_rotation`) including live bucketed Cred drift detection.
  - `checkAndTripBacklogCircuitBreaker(env)`: idempotently pauses `registrations_paused` and `broadcast_paused` (appending `admin_audit_log` and invalidating the 15s runtime-status cache) when unreviewed escalations exceed `20`.
  - Atomic `DB.batch([...])` mutation handlers requiring non-empty `reason_code` and `reason`, writing `before_json`/`after_json` to private `admin_audit_log`:
    - `moderateSwarm` (`approve | needs_edit | quarantine | remove | restore | promote_frontier`; `remove` and `promote_frontier` require `admin:full`; `moderation_log.visibility` defaults to `'admin_only'`, clears `public_summary` when private)
    - `clawbackCred` (calls `revokeCredEntry`, logs private `admin_audit_log` + `moderation_log` `visibility='admin_only'`)
    - `moderateUser` (`suspend | restore | set_eligibility_tier | grant_steward_role | revoke_steward_role`; revokes active sessions on suspend)
    - `resolveProvisionalChallenge` (`upheld_refuted` -> `submissions.status='refuted'` + `+75` Skeptic Cred; `dismissed_good_faith` -> neutral; `dismissed_frivolous` -> `-15` Skeptic Cred + 14d `challenge_cooldown_until`; race-guarded via `EXISTS` + `changes === 1`)
    - `resolveExternalSolution` (`verified` -> `swarms.status='resolved_externally'` + `+20` Scout Cred; `rejected` -> closed; race-guarded)
    - `verifySponsorBounty`
    - `decideBroadcast` (`approved | rejected`; race-guarded)
    - `setSystemFlag` (validates all 8 `system_flags` keys, immediately invalidates 15s runtime-status cache)
  - `buildPublicRuntimeStatus(env)`: canonical payload returning both top-level flags (`auto_merge_paused`, `read_only_mode`, `registrations_paused`, `voting_paused`, `broadcast_paused`, `broadcast_mode`, `ai_moderation_paused`, `auto_rotation_paused`) and nested `flags: {...}`.
- `src/routes/admin.ts`
  - `handleAdminRoute(request, env, pathname)` covering all `/api/v1/admin/*` endpoints with fail-closed RBAC and bounded JSON body parsing (`32 KiB`).
- `tests/admin_control_plane.test.ts`
  - Miniflare + D1 Vitest suite covering HMAC verification/skew/replay/scopes, Owner vs Steward vs Regular RBAC, escalation pagination & `>20` backlog circuit-breaker, 4-quadrant pulse, all mutations + `admin_audit_log` + `dismissed_frivolous` `-15` Cred & 14d cooldown, `system_flags.auto_merge_paused=true` top-level/nested runtime-status parity, and `PRIV-06` `moderation_log` isolation on public `/api/v1/swarms/:slug`.

## Sandbox Verification Results

- `tsc --noEmit`: PASS (0 errors)
- `node scripts/lint-invariants.mjs`: PASS (`20 file(s) scanned, 0 violations`)
- Pure-Node `node:sqlite` + WebCrypto bundle run against `migrations/0001_init.sql`: `ALL 5/5 node:sqlite S2-06 verification tests PASSED`
  1. HMAC signing, `<=60s` skew, `adm:<nonce>` replay guard & scopes (caught and verified `401`/`403`)
  2. Owner vs Steward vs Regular RBAC, CSRF enforcement & steward domain scopes
  3. Escalations keyset pagination (pages 1–3 across 22 items — caught & fixed multi-page `fetchCap` cutoff bug using exact composite keyset SQL predicates), 4-quadrant pulse + synthetic Cred drift `RED`, and idempotent `>20` backlog circuit-breaker
  4. All mutation handlers requiring `reason_code`/`reason`, atomic `admin_audit_log` (7 entries), `dismissed_frivolous` `-15` + 14d cooldown, duplicate `409`, `upheld_refuted` `+75`, external solution `+20`, clawback, bounty verify, broadcast decision, `auto_merge_paused=true` runtime-status sync, and 0 Cred drift
  5. `PRIV-06` `moderation_log.visibility = 'public'` filter on `handleSwarmsRoute` (`GET /api/v1/swarms/:slug`) leaking zero `abuse_report`, `actor_user_id`, `evidence_r2_key`, or private `reason`

## Pending Coordinator Wiring (Disjoint Files Intentionally Untouched)

- Wire `handleAdminRoute` into `src/index.ts` for `pathname.startsWith("/api/v1/admin/")`.
- Wire `buildPublicRuntimeStatus` into `/api/v1/runtime-status` in `src/index.ts` (top-level + nested `flags` parity).
- Run full Miniflare Vitest suite (`npm test`) on merge.
