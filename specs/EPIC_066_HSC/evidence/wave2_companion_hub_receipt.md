# EPIC 066 Wave 2 Companion Hub & Evaluator Verification Receipt (`v1.1.0`)

- **Date (ET):** 2026-12-26 22:07 ET
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Reference Spec:** `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` (§2.1, §2.2, §3.1, §3.2)
- **Prior Receipt:** `specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md`
- **Status:** COMPLETE, VERIFIED GREEN (`P0: 0 | P1: 0 | P2: 0`), PUSHED, TAGGED `v1.1.0`, PROVISIONED, MIGRATED & DEPLOYED LIVE

---

## 1. Shipped Commits, Tags & Live Runtime

| Repository | Commit SHA(s) | Tag | Remote Push | Deploy / Runtime |
|---|---|---|---|---|
| `swarmcns/swarmcns-hub` (`/Users/nova/swarmcns-hub`) | `20cf42feaec4da60e83d68cf1f53ea162537fd49` | `v1.1.0` | `origin/main` + `v1.1.0` pushed | Production `hub.swarmcns.ai` (`caf5eb90-597e-4a90-9cee-3cdf89e3d309`, `22ms` startup) & Staging `staging-hub.swarmcns.ai` (`bad0286e-8ff9-48d6-8467-cdc493d940db`, `21ms` startup) |
| `swarmcns/hub-evaluator` (`/Users/nova/hub-evaluator`) | `8d5e5f6d75bac83c8f973033e667054fc4f9ac79` (runners) → `9b25c00929f3d12f27620be750c19dac82a134a1` (workflows + SHA pin) | `v1.1.0` | `origin/main` + `v1.1.0` pushed | Reusable GitHub Actions workflows live on `main` + `v1.1.0` |

### Provisioned Cloudflare Infrastructure
- **Production Queues & DLQs:** `swarmcns-hub-og`, `swarmcns-hub-sync-dlq`, `swarmcns-hub-og-dlq` (alongside existing `swarmcns-hub-sync`)
- **Staging Queues & DLQs:** `swarmcns-hub-og-staging`, `swarmcns-hub-sync-dlq-staging`, `swarmcns-hub-og-dlq-staging` (alongside existing `swarmcns-hub-sync-staging`)
- **Worker Secrets:** `GITHUB_WEBHOOK_SECRET` provisioned on both `swarmcns-hub` (production) and `swarmcns-hub-staging` (staging)

---

## 2. Implemented Wave 2 Capabilities

### A. `swarmcns/swarmcns-hub` (`v1.1.0`)
1. **D1 Schema Migration (`migrations/0003_wave2_hyperscale_counters_fts5.sql`):**
   - Added `counter_shards` (`N=16` shards + partial nonzero index `idx_counter_shards_nonzero`), materialized `leaderboard_rollups` & `rig_rollups` (with expression `idx_rig_rollups_rank` matching NULLs-last ordering), `rollup_watermarks`, `abuse_steward_holds`, and `submissions.elo_version`.
   - Added 5 per-axis leaderboard indexes leading with `(is_par_bot, account_state)` (`idx_users_lb_overall|duelist|builder|skeptic|host`) plus 5 partial non-suspended covering indexes (`idx_users_lb_nonsusp_* WHERE account_state != 'suspended'`) eliminating `TEMP B-TREE` sorts on live leaderboard queries.
   - Added external-content FTS5 virtual tables (`swarms_fts`, `users_fts`) with selective `AFTER INSERT`/`DELETE`/`UPDATE OF` triggers + initial rebuild, and seeded numeric tuning defaults in `system_flags` (`abuse_quarantine_k`, `abuse_hard_pause_multiplier`, `abuse_steward_hold_min_watchers`).
2. **Sharded Write-Coalescing Counters, Materialized Rollups & Optimistic Elo (`src/lib/counters.ts`, `src/lib/rollups.ts`, `src/lib/cred.ts`, `src/routes/swarms.ts`, `src/routes/leaderboards.ts`, `src/routes/attestations.ts`):**
   - Routed hot `vote_count`, `submission_count`, and `verified_submission_count` increments (plus symmetric R2-failure rollbacks and `'verified'` refutation `-1` decrements) through `N=16` `counter_shards` with atomic `delta = delta - observed` conservation matching `CnsShardedCounterCoalesce.tla`, starvation-free `MIN(updated_at) ASC` coalescing, 15s isolate debounce, and live effective-counter overlays across catalog/detail/status, abuse thresholds, and `host_clean_ship_bonus`.
   - Eliminated silent `MAX_RIG_SCAN_ROWS = 2000` truncation via keyset-paged materialized `leaderboard_rollups` & `rig_rollups` with single-flight rebuild guards, monotonic `updated_at` upserts, live `u.account_state != 'suspended'` filtering, watermark invalidation on admin/kill-switch mutations, and non-test async queue refresh.
   - Replaced `instr(lower(...))` ×5 and 23 `CASE WHEN` sorts with `swarms_fts`/`users_fts` (`buildSafeFtsQuery`), allowlisted static SQL sort maps, and opaque base64url keyset cursors (`swarms` Unicode ASCII-lowercase `title` & exact integer cross-multiplied `progress`; `leaderboards` `global`/`domain` incl. multi-dim `HAVING`/`swarm`/`rigs` with continuous `rank`; `offset > 1000` rejected with `400 cursor_required`).
   - Added atomic optimistic `elo_version` lock in `submitPairwiseVote` (conditional `INSERT ... SELECT ... WHERE` + guarded `UPDATE` in one `DB.batch`, up to 3 automatic retries before `409 elo_conflict`).
   - Added server-side `422 fast_gate_not_ranked_eligible` rejection in `src/routes/attestations.ts` and excluded `'paused'` swarms on `/api/v1/highlights` & `/api/v1/highlights/:id`.
3. **Queue Split, DLQs, Wrangler Hygiene & Edge SWR (`wrangler.jsonc`, `src/types.ts`, `src/index.ts`, `src/lib/edgeCache.ts`, `src/lib/notable.ts`, `src/routes/admin.ts`, `src/lib/adminControl.ts`):**
   - Split `HUB_SYNC_QUEUE` and `HUB_OG_QUEUE` across `production`, `staging`, and `preview`, each with explicit dead-letter queues (`swarmcns-hub-sync-dlq`, `swarmcns-hub-og-dlq`, plus `-staging`/`-preview`), isolated `SEARCH_RATE_LIMITER`, and explicit `TURNSTILE_SITE_KEY` in `env.staging.vars` & `env.preview.vars` (zero Wrangler non-inherited var warnings).
   - Routed public catalog & leaderboard GETs through `caches.default` (30–60s SWR) with strict per-route allowlisted query canonicalization (blocking `?cb=` cache-buster bypass), separate loose IP rate limiting (`SEARCH_RATE_LIMITER`) on `?q=` misses, and targeted `purgeHubEdgeCache` on create, pause, kill-switch, abuse quarantine, and admin/steward mutations.
   - Isolated per-message queue errors in `worker.queue(...)` so one throwing job retries without aborting sibling messages.
4. **Instant Push-Webhook Opt-Out, 500-Repo/Tick Fan-Out, Tiered Abuse Resistance & Batched Graduation (`src/routes/webhooks.ts`, `src/lib/sync.ts`, `src/lib/moderation.ts`, `src/lib/provisional.ts`):**
   - Added `POST /api/v1/webhooks/github` with 256 KiB bounded stream read, `503` fail-closed unset secret, constant-time HMAC-SHA256 verification, atomic `gh:<delivery_id>` replay defense (with `'processing'` rollback on transient errors), per-swarm `default_branch` verification, `forced`/`>=20`-commit manifest checks, instant `hub_opt_in: false` kill-switch + edge purge, and SHA-drift `moderate_listing` enqueue.
   - Added `runPagedRepoSyncFanout` (`500` repos/tick in 50-repo `sync_repo_batch` messages) replacing `LIMIT 50 / 15m` polling, plus pre-scan `verifyRepoManifest` inside `moderate_listing`.
   - Upgraded flat `ABUSE_QUARANTINE_THRESHOLD = 3` to configurable `max(3, ceil(log10(active_watchers) * k))` with provisional `abuse_steward_holds` before hard public pause for watched swarms, plus bounded Layer-B AI timeout retry queue (`retry_layer_b`) preserving the 25-vote `'proposed'` gate.
   - Batched `runProvisionalGraduationCron` via atomic `DB.batch` + `pending_finalize` sweep recovery + `HUB_SYNC_QUEUE` fan-out (`>25` submissions).
5. **Deterministic `$0.00` Miniflare Tier-B Scale Benchmark (`scripts/bench-tier-b.mjs`):**
   - Verified 1,000 simulated agents, 100 swarms, 2,500 verified submissions across 8 rigs, and 1,000 sharded counter increments (`N=16`).

### B. `swarmcns/hub-evaluator` (`v1.1.0`)
1. **PR Fast-Gate Split, Stage 2 Ranked Isolation & Immutable SHA Pin (`.github/workflows/stage1-eval.yml`, `stage2-report.yml`, `evaluate-pr.yml`, `runners/bot_tournament/run_tournament.py`):**
   - Added `eval_mode: fast_gate | full_bracket` input (default `full_bracket`) with `--fast-gate` 1-match Par-Bot smoke mode (`FAST_GATE_MAX_TURNS = 25`), mode-isolated `concurrency.group`, distinct `cns-hub-eval-fast-gate` / `cns-hub-replay-fast-gate` artifact names, dynamic `eval_artifact_name` workflow output, and fail-closed Stage 2 guards rejecting `fast_gate` / `ranked_eligible: false`.
   - Pinned `swarmcns/hub-evaluator` checkouts in `stage1-eval.yml` and `evaluate-pr.yml` to immutable Wave 2 runner commit `8d5e5f6d75bac83c8f973033e667054fc4f9ac79` (verified via `git show` in `tests/test_hub_evaluator.py` to contain `--fast-gate`).
2. **Tier-1 Batched PR Heat Manifest & Merkle Helper (`runners/batch_heat/manifest.py`, `tests/test_batch_heat.py`):**
   - Pure Python 3.9+ stdlib domain-separated SHA-256 Merkle tree (`0x00` leaves / `0x01` internal nodes, odd-node promotion), RFC 8785 JCS-compatible float/`-0.0` normalization, strict `(pr_number, commit_sha, submission_id)` sorting, duplicate `(pr_number, commit_sha)` and `submission_id` rejection, strict `swarm_slug` validation, `full_bracket`-only enforcement, batch cap `1..64`, verifier, and CLI.

---

## 3. Verification, Benchmark, Audit & Live Deploy Receipts

| Check | Scope | Result |
|---|---|---|
| `npm run lint:invariants` | `swarmcns-hub` (`42` files) | **PASS** (`0` violations) |
| `npm run typecheck` | `swarmcns-hub` (`tsc --noEmit`) | **PASS** (`0` errors) |
| `npm test` (Miniflare D1 + R2) | `swarmcns-hub` (`12` files) | **PASS** (`109/109` tests in `48.58s`) |
| Fresh local D1 migration apply | `0001` + `0002` + `0003` (`wrangler d1 migrations apply DB --local`) | **PASS** (`0001` 47 cmds ✅, `0002` 8 cmds ✅, `0003` 31 cmds ✅) |
| `wrangler deploy --dry-run` (prod / staging / preview) | `wrangler.jsonc` | **PASS** (`0` non-inherited var warnings across all 3 envs; `1349.66 KiB` gzip) |
| `npm run bench:tier-b` (`$0.00` Miniflare D1, 1,000 agents) | `scripts/bench-tier-b.mjs` | **PASS** (`1000/1000` counters conserved across `16/16` shards `[62..64]`, `coalesce_ms: 95.44ms`; `2500/2500` rig solves with `0` truncation; `rig_index_plan` = `idx_rig_rollups_rank`; `keyset_plan` = `idx_users_lb_nonsusp_overall` p95 `11.79ms`; `swarms_fts` p95 `9.35ms`; `users_fts` p95 `10.76ms`) |
| `pytest -q` | `hub-evaluator` (`tests/`) | **PASS** (`86/86` tests in `11.49s`) |
| Adversarial Polish Round | `audit-cross-seam` (Gemini Carbon Medium, `#12`) + `audit-skeptic-qa` (Gemini Neon High, `#11`) | Caught & resolved `2 P0`, `11 P1`, `7 P2` + added 9 Hub & 16 Evaluator regression tests |
| Cold Cross-Model `@verifier` | Gemini Carbon Medium (`#22` → delta `#24`/`#26`) | Caught & resolved final `1 P1` (`cred.ts` `host_clean_ship_bonus` shard overlay) + `1 P2` (`evaluate-pr.yml` `eval_artifact_name` output) → **`VERDICT: PASS (P0: 0 | P1: 0 | P2: 0)`** |
| Remote D1 Migration (Staging) | `swarmcns-hub-db-staging` (`b64d8f68-...`) | **PASS** (`0003` 31 cmds in `6.11ms` ✅) |
| Remote D1 Migration (Prod) | `swarmcns-hub-db` (`8af1e64f-...`) | **PASS** (`0003` 31 cmds in `6.43ms` ✅) |
| Staging Worker Deploy | `https://staging-hub.swarmcns.ai` | **LIVE** (`bad0286e-8ff9-48d6-8467-cdc493d940db`, `21ms` startup, `1349.73 KiB` gzip) |
| Production Worker Deploy | `https://hub.swarmcns.ai` | **LIVE** (`caf5eb90-597e-4a90-9cee-3cdf89e3d309`, `22ms` startup, `1349.73 KiB` gzip) |
| Live Health Smoke Check | `GET https://hub.swarmcns.ai/api/v1/health` | **200 OK** (`{"ok":true,"service":"swarmcns-hub","version":"1.1.0","env":"production","db":"ok"}`) |
| Live Runtime Status & Catalog Smoke | `GET /api/v1/runtime-status` & `GET /api/v1/swarms?limit=3` | **200 OK** (`total: 9`, opaque `next_cursor` active, Turnstile site key live) |

---

## 4. Wave 3 Scope Decision (`eval_mode` / `ranked_eligible` Forwarding)

- **Decision:** Keep `actions/cns-hub-report/report.py` (`project_eval_payload_v1`) forwarding of `eval_mode` + `ranked_eligible` in **Wave 3** (paired with `POST /api/v1/attestations/batch` support and the Stage 2 action SHA bump).
- **Rationale:** `hub-evaluator v1.1.0` already isolates `fast_gate` artifacts (`cns-hub-eval-fast-gate`) and fails closed in Stage 2 *before* calling `cns-hub-report`, and `swarmcns-hub v1.1.0` already enforces `422 fast_gate_not_ranked_eligible` server-side.
