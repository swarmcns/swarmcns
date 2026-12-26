# S3-04 Evidence — Autonomous Distribution Engine, Broadcast Queue, Biweekly Rotation & Quarantined Ops

**Card:** `S3-04` (`EPIC_065_HUB`)  
**Scope:** Local implementation across `swarmcns-hub` (`Apache-2.0`) and `hub-ops` (`private_team`), zero remote pushes and zero external social/cloud mutations.  
**Decisions applied:** `D-20261226-11`.

## Deliverables in `swarmcns-hub`

1. **Zero-LLM Deterministic Broadcast Engine (`src/lib/broadcasts.ts`)**
   - Closed-set pure TypeScript templates interpolating only audited `swarm_title`, `gh/<handle>` (never `@mentions`, `display_name`, PR titles, or untrusted summaries), numeric metrics, closed-enum Rig labels, and allowlisted Hub URLs (`https://hub.swarmcns.ai/...` or `env.HUB_ORIGIN`).
   - Strict pre-publish validator rejecting `@mentions`, `$CASHTAG` tokens (while permitting USD prices such as `$0.29`), external non-Hub URLs, bare `www.*` links, BiDi/invisible Unicode/control chars, and `> 280` code points on `x_grokbot`.
   - `enqueueBroadcastForNotableResult`: gated strictly to `official`/`frontier_curated` + `verified` passing submissions (never `provisional`) with `unique_entrants >= 3` or verified Par-Bot upset; enforces `dedupe_key` idempotency, honors `system_flags.broadcast_mode` (default `approval_required` -> `awaiting_approval`; `auto_publish` -> `approved`) and `broadcast_paused`, and caps `<= 1` daily highlight / 24h (overflow recorded as `skipped_rate_cap`).
   - Atomic `leaseNextBroadcast` (`DB.batch`, 10m default TTL, defense-in-depth re-validation before lease), `ackBroadcast` (`leased -> published | failed`), `reclaimExpiredBroadcastLeases` (`leased` past `leased_until -> approved`), and `compileWeeklyDigestBroadcast` (zero posts on quiet weeks, `<= 1/7d` per digest channel).
2. **Biweekly Hero Rotation & 7-Check Readiness (`src/lib/rotation.ts`)**
   - Pre-committed `EPOCH_SEED_PACKS` (`E01`..`E26`) requiring zero GitHub write tokens.
   - `evaluateHeroReadiness`: (1) `status='active'` & repo opt-in, (2) clean `verified_scan_sha`, (3) `trust_tier IN ('official','verified_oss')`, (4) live green `ci_oidc_verified` Par run within 30d, (5) `synced_at` within 60d, (6) `>= 25` eligible votes incl. `>= 5` `ranked_eligible` + 1h anti-burst guard, (7) 90d `last_featured_at` cooldown & 48h veto window clear.
   - 4-Tier Hero Fallback Ladder (`selectNextHeroCandidate`): Tier 1 Verified Proposal Queue -> Tier 2 Epoch Seed Packs (`E01`..`E26`) -> Tier 3 Unsolved Continuous Frontier / Catalyst Spotlight -> Tier 4 Evergreen `swarm-wars-ctf` anchor.
   - `runBiweeklyRotationCron` (records `rotation_schedule`, enforces `T-48h` `veto_preview`, honors `auto_rotation_paused`) and `runHeroHealthGuard` (15m mid-cycle failover if active hero leaves `active`).
3. **HTTP Broadcast Router & Cron Wiring (`src/routes/broadcasts.ts`, `src/index.ts`)**
   - `GET /api/v1/broadcasts` (`broadcast:consume` | `ops:read` | `admin:full`)
   - `POST /api/v1/broadcasts/lease` (`broadcast:consume` | `admin:full`)
   - `POST /api/v1/broadcasts/:id/ack` (`broadcast:consume` | `admin:full`)
   - Wired `reclaimExpiredBroadcastLeases` + `runHeroHealthGuard` into `*/15 * * * *` and `compileWeeklyDigestBroadcast` + `runBiweeklyRotationCron` into `0 3 * * *`.
4. **Miniflare + D1 Test Suite (`tests/broadcasts_rotation.test.ts`)**
   - Covers deterministic template safety, `awaiting_approval` default, rate caps, quiet-week zero-post behavior, atomic lease/ack + 10m lease recovery, HTTP auth scopes, 7-check Hero Readiness, all 4 Fallback Ladder tiers, `T-48h` veto preview, and 15m health guard failover.

## Deliverables in `hub-ops`

1. **`scripts/pull_escalations.py`** (pure Python 3.9+ stdlib, zero third-party deps)
   - HMAC-SHA256 request signing matching `swarmcns-hub/src/lib/adminAuth.ts` (`METHOD\nPATH\nTS\nNONCE\nSHA256(BODY)`).
   - Pulls `GET <CNS_HUB_URL>/api/v1/admin/escalations` and `GET <CNS_HUB_URL>/api/v1/admin/pulse`, routes drops into `intake/<stream>/` matching `cns/cns_routing.yaml` with `PRIV-06` credential-key redaction, safe `--dry-run` default (`--apply` writes drops & cursor), and 4-quadrant pulse summary.
2. **`scripts/grokbot_broadcast_worker.py`** (pure Python 3.9+ stdlib, zero third-party deps)
   - Calls `POST <CNS_HUB_URL>/api/v1/broadcasts/lease`, runs local pre-publish safety assertions blocking `@mentions`, `$CASHTAG`s, external URLs, BiDi/control chars, and `> 280` chars on `x_grokbot`, supports safe `--dry-run` default (read-only preview) and `--apply` lease/ack (auto-acking `failed` on safety rejection), plus `format_weekly_digest_markdown` for `updates.swarmcns.ai` and GitHub Discussions.
3. **`tests/test_hub_ops_scripts.py`**
   - Verifies HMAC canonical signature format, pagination cursor & `intake/` routing + redaction, pulse formatting, broadcast safety filter, dry-run vs apply lease/ack lifecycle, and weekly digest formatters.

## Sandbox Verification Receipts

- `swarmcns-hub`: `tsc --noEmit` PASS (exit 0); `node scripts/lint-invariants.mjs` PASS (34 files scanned, 0 violations).
- `swarmcns-hub` pure-Node `node:sqlite` harness + cross-language Python/TS HMAC byte-for-byte check: PASS.
- `hub-ops`: `python3 -m pytest -q` PASS (5 passed in 0.06s).

## Untested Limits / Coordinator Follow-Up

- Live Miniflare TCP Vitest execution (`npm test` including `tests/broadcasts_rotation.test.ts`) was deferred to coordinator on merge per worker sandbox policy.
- Live Grokbot X posting, `updates.swarmcns.ai` publishing, and GitHub Discussions posting remain gated behind explicit Project Owner approval and provisioned secrets.
