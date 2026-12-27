# EPIC 066 `S3-02` — Canonical Companion `swarmcns-hub` Scale Hardening Receipt

- **Card:** `S3-02` (`specs/EPIC_066_HSC/_cns/work/S3-02.md`)
- **Companion Repository:** `swarmcns/swarmcns-hub` (zero edits performed in `S3-02` consolidation turn; read-only synthesis of verified Wave 1–4a receipts)
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Reference Spec:** `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` (§2)
- **Source Receipts:**
  - `specs/EPIC_066_HSC/evidence/wave1_companion_patch_receipt.md` (`v1.0.3`)
  - `specs/EPIC_066_HSC/evidence/wave2_companion_hub_receipt.md` (`v1.1.0`, **LIVE**)
  - `specs/EPIC_066_HSC/evidence/wave3_companion_hub_receipt.md` (`v1.2.0`, **local verified, held for Wave 4b**)
  - `specs/EPIC_066_HSC/evidence/wave4a_verification_receipt.md` (`/admin` Control Plane + `spendGuard.ts`, **local verified, held for Wave 4b**)
- **Overall Status:** **PASS** — Cold Cross-Model `@verifier` **`P0: 0 | P1: 0 | P2: 0`** on every wave (`v1.0.3`, `v1.1.0`, `v1.2.0`, Wave 4a).

---

## 1. Release & Commit Lineage

| Wave | Commit SHA(s) | Tag | Remote / Deploy State |
|---|---|---|---|
| **Wave 1 (`v1.0.3`)** | `195b296fe38fa58432b26c495a350c63674f1aa9` | `v1.0.3` | Pushed `origin/main` + tag |
| **Wave 2 (`v1.1.0`)** | `20cf42feaec4da60e83d68cf1f53ea162537fd49` | `v1.1.0` | Pushed + migrated + **LIVE** (`hub.swarmcns.ai`: `caf5eb90-597e-4a90-9cee-3cdf89e3d309`, `22ms` startup; `staging-hub.swarmcns.ai`: `bad0286e-8ff9-48d6-8467-cdc493d940db`, `21ms` startup) |
| **Wave 3 (`v1.2.0`)** | `94057ab6fe4b6042816b77b1f7bca4051177a1a1` | `v1.2.0` (target, held) | **LOCAL ONLY** (0 remote D1 migrations, 0 deploys, 0 pushes) |
| **Wave 4a (`/admin`)** | `096da13` → `5d3f777` | Held for Wave 4b | **LOCAL ONLY** (0 remote migrations, 0 deploys, 0 pushes) |

### Provisioned Live Cloudflare Infrastructure (`v1.1.0`)
- **Production Queues & DLQs:** `swarmcns-hub-sync`, `swarmcns-hub-og`, `swarmcns-hub-sync-dlq`, `swarmcns-hub-og-dlq`
- **Staging Queues & DLQs:** `swarmcns-hub-sync-staging`, `swarmcns-hub-og-staging`, `swarmcns-hub-sync-dlq-staging`, `swarmcns-hub-og-dlq-staging`
- **Secrets:** `GITHUB_WEBHOOK_SECRET` provisioned on production and staging Workers
- **Remote D1 Migrations Applied:** `0001`, `0002`, `0003` (`staging`: `6.11ms`, `production`: `6.43ms`) — migration `0004` (`batch_heats`, `federated_operators`, `federated_quorum_votes`, 4 covering `/admin` indexes) verified locally and held for Wave 4b.

---

## 2. Scale & Security Capabilities Consolidated

1. **Wave 1 (`v1.0.3`):** `0002_wave1_indexes_and_uniqueness.sql` (5 composite indexes + uniqueness), shared-edge JWKS + separate negative-`kid` cache, cached GitHub App tokens, fail-closed `treeData.truncated` moderation, atomic `UNIQUE` abuse-report batch, public `layerB.rationale` redaction, NAT-safe composite `(oidc_repo_id, pr_number)` rate limiter, R2 `ARTIFACTS.put` ordered after D1 claim, authenticated refutation checks, and deduplicated `recomputeUserCredBalances`.
2. **Wave 2 (`v1.1.0`):** `0003_wave2_hyperscale_counters_fts5.sql` (`N=16` `counter_shards` with atomic `delta = delta - observed` conservation matching `CnsShardedCounterCoalesce.tla`, materialized `leaderboard_rollups` & `rig_rollups`, 5 per-axis + 5 partial non-suspended covering leaderboard indexes, external-content FTS5 `swarms_fts` & `users_fts`, keyset cursors with `400 cursor_required` past `offset > 1000`), optimistic `elo_version` lock (3 retries → `409 elo_conflict`), `422 fast_gate_not_ranked_eligible`, Queue split (`HUB_SYNC_QUEUE` + `HUB_OG_QUEUE` + DLQs), `caches.default` SWR with strict query canonicalization + `purgeHubEdgeCache`, `POST /api/v1/webhooks/github` instant opt-out kill-switch (256 KiB cap, constant-time HMAC-SHA256, atomic `gh:<delivery_id>` replay defense), 500-repo/tick sync fan-out, tiered `max(3, ceil(log10(active_watchers) * k))` abuse quarantine, and batched provisional graduation.
3. **Wave 3 (`v1.2.0`, local verified):** `0004_wave3_batch_heats_and_quorum.sql` (`batch_heats`, `federated_operators`, `federated_quorum_votes`, rebuilt `submissions` preserving all 7 FK-dependent tables & triggers), RFC 8785 JCS + domain-separated SHA-256 Merkle `POST /api/v1/attestations/batch` (**2 GitHub API calls per 64-PR batch = `128×` reduction**), Web Crypto 2-of-3 `POST /api/v1/attestations/federated` (`Ed25519`/`ES256`/`RS256` with RFC 7638 JWK thumbprints & `ci_oidc_verified` precedence).
4. **Wave 4a (`/admin`, local verified):** 7-tab `/admin` Control Plane + 10 Wave 1–3 APIs + `spendGuard.ts` + 4 covering D1 indexes in `0004`.

---

## 3. Miniflare Benchmark & Verification Metrics (`$0.00`)

| Check / Benchmark | Wave | Key Metrics & Result |
|---|---|---|
| **Miniflare Tier-B (`scripts/bench-tier-b.mjs`)** | `v1.1.0` | **PASS** — `1,000` agents, `100` swarms, `2,500/2,500` rig solves (`0` truncation); `1,000/1,000` counters conserved across `16/16` shards `[62..64]`, `coalesce_ms: 95.44ms`; `rig_index_plan` = `idx_rig_rollups_rank`; `keyset_plan` = `idx_users_lb_nonsusp_overall` p95 **`11.79ms`**; `swarms_fts` p95 **`9.35ms`**; `users_fts` p95 **`10.76ms`** |
| **Miniflare Tier-C (`scripts/bench-tier-c.mjs`)** | `v1.2.0` | **PASS** — `parity_checks_passed: 6` `[1,2,3,5,16,64]`, `batch_64_ingest_ms: 245.7ms`, `batch_64_github_api_calls: 2` vs `256` (**`128×` reduction**), `quorum_promotions: 10`, `quorum_conflicts: 5`, `quorum_total_ms: 181.1ms` |
| **`npm run lint:invariants`** | `v1.1.0` / `v1.2.0` / W4a | **PASS** — `42` → `44` → `45` files, **`0` violations** |
| **`npm run typecheck`** | `v1.1.0` / `v1.2.0` / W4a | **PASS** — `tsc --noEmit`, **`0` errors** |
| **`npm test` (Miniflare D1 + R2)** | `v1.1.0` / `v1.2.0` / W4a | **PASS** — `109/109` (`48.58s`) → `116/116` (`56.56s`) → **`131/131`** (`64.46s`, `0` skipped) |
| **`wrangler deploy --dry-run` (all 3 envs)** | `v1.1.0` / `v1.2.0` | **PASS** — `0` non-inherited var warnings (`1349.66 KiB` → `1365.50 KiB` gzip) |
| **Live Smoke (`https://hub.swarmcns.ai`)** | `v1.1.0` | **200 OK** — `/api/v1/health` (`db: ok`), `/api/v1/runtime-status`, `/api/v1/swarms?limit=3` (`next_cursor` active) |
| **Cold Cross-Model `@verifier` (Gemini Carbon Medium)** | `v1.1.0` / `v1.2.0` / W4a | **`VERDICT: PASS (P0: 0 | P1: 0 | P2: 0)`** across all three delta audits (`#24`/`#26`, `#27`, `#31`) |

## 4. Budget & Pending Wave 4b Gate
- **Projected Monthly Cost:** Within the **`$5–$12/mo`** Cloudflare Workers/D1/Queues budget target (with `spendGuard.ts` enforced on `/admin`).
- **Pending Rollout (Held for Wave 4b & Owner Approval):** Remote D1 migration `0004`, `v1.2.0` + `/admin` staging/production deploys, and `git push` + `v1.2.0` tag.
