# EPIC 066 Wave 3 Companion Hub, Evaluator & Report Action Verification Receipt (`v1.2.0`)

- **Date (ET):** 2026-12-26 23:08 ET
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Reference Spec:** `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` (§2.1, §3.2, §3.3)
- **Prior Receipt:** `specs/EPIC_066_HSC/evidence/wave2_companion_hub_receipt.md`
- **Status:** COMPLETE & VERIFIED GREEN LOCALLY (`P0: 0 | P1: 0 | P2: 0`) — **REMOTE MIGRATIONS, DEPLOYS, PUSHES & TAGS HELD FOR WAVE 4 PER PROJECT OWNER RULING (2026-12-26 22:31 ET)**

---

## 1. Local Verified Commits (Held Unpushed Pending Wave 4 & Project Owner Approval)

| Repository | Local Commit SHA(s) | Target Tag (Held) | Push / Deploy State |
|---|---|---|---|
| `swarmcns/swarmcns-hub` | `94057ab6fe4b6042816b77b1f7bca4051177a1a1` | `v1.2.0` | **LOCAL ONLY** (0 remote D1 migrations, 0 deploys, 0 pushes) |
| `swarmcns/hub-evaluator` | `0d745c4d5cf491c334c04ab6648636672804e35c` (Commit 1: Wave 3 runners + tests) → `124973dd65d6a8e60c10eb61b780f43b5d3e0ef1` (Commit 2: `batch-heat-eval.yml` + immutable `v1.2.0` runner SHA pins) | `v1.2.0` | **LOCAL ONLY** (0 pushes, 0 tags) |
| `swarmcns/swarmcns` (`actions/cns-hub-report/` + receipt) | `b5e2f13925da487bf03e1c8a6848c2e240eb44fb` (`actions/cns-hub-report` + unit tests) | Held for Wave 4 (`v2.12.0`) | **LOCAL ONLY** (0 pushes) |

---

## 2. Implemented Wave 3 Capabilities

### A. `swarmcns/swarmcns-hub` (`v1.2.0`)
1. **D1 Migration (`migrations/0004_wave3_batch_heats_and_quorum.sql`):**
   - Added `batch_heats` (`heat_id` PK, `swarm_id` FK, `epoch_pack_id`, `merkle_root`, `manifest_sha256` UNIQUE, `entry_count` CHECK `1..64`, `runner_environment`, `run_id`, `run_attempt`, `r2_manifest_key`, `attested_at`) + 3 composite covering indexes (`idx_batch_heats_swarm_attested`, `idx_batch_heats_swarm_epoch`, `idx_batch_heats_merkle`).
   - Added `federated_operators` (`operator_id` PK, `display_name`, `public_key_jwk_json`, `key_alg` IN `('Ed25519','ES256','RS256')`, RFC 7638 `key_fingerprint_sha256`, `runner_pool_kind`, `status`, audit columns; zero hardcoded secrets) + `idx_fed_ops_status` + partial unique index `idx_fed_ops_key_fp_active` blocking single-key Sybil 2-of-3 quorum.
   - Added `federated_quorum_votes` (`PRIMARY KEY (submission_digest, operator_id)`, `verdict`, `metric_value`, `attestation_sha256`, `signature_b64url`, `quorum_state`, `promoted_submission_id`, timestamps) + 4 composite covering indexes (`idx_fed_quorum_digest_state`, `idx_fed_quorum_swarm_created`, `idx_fed_quorum_operator_created`, `idx_fed_quorum_attestation`).
   - Rebuilt `submissions` cleanly with `PRAGMA defer_foreign_keys = ON;` (snapshotting and restoring all 7 FK-dependent tables including `ORDER BY (revokes_entry_id IS NOT NULL) ASC, created_at ASC` on `cred_ledger` and preserving `trg_cred_ledger_no_delete`, all triggers, columns incl. `elo_version`, and all indexes) to support `eval_trust = 'federated_attested'`, `runner_environment = 'federated'`, nullable `batch_heat_id` FK, and widened `UNIQUE (swarm_id, github_repo_id, run_id, run_attempt, pr_number, commit_sha)`.
2. **Tier-1 Batched PR Heat Endpoint (`src/lib/batchHeat.ts`, `src/routes/attestations.ts`, `src/lib/notable.ts`, `src/index.ts`):**
   - Implemented RFC 8785 JCS / ES2015 `Number::toString` canonical JSON + domain-separated SHA-256 Merkle tree (`0x00` leaves / `0x01` internal nodes, odd-node promotion without self-duplication) matching `hub-evaluator/runners/batch_heat/manifest.py` byte-for-byte.
   - Added `POST /api/v1/attestations/batch` verifying RS256 OIDC JWT, `read_only_mode`, repo visibility, rate limiting on `(repository_id, 'batch:' + heat_id)`, pinned workflow SHA (`batch_pinned_workflow_sha` or `pinned_workflow_sha`), Stage 2 `workflow_run`/`schedule`/`workflow_dispatch` on `default_branch`, DSSE provenance against `manifest_sha256` (**2 GitHub API calls per 64-PR batch = 128× reduction**), `swarm_slug` + `repo_full_name` binding, fail-closed `422` on `lean4_kernel`/`empirical_repro`/`fast_gate`/`ranked_eligible: false`/size `> 64`, duplicate `(pr_number, commit_sha)` or `submission_id` rejection, atomic `DB.batch` persistence + `counter_shards` + post-D1 R2 manifest storage with full D1 rollback on R2 error, `passed: false` disqualification + `AND s.passed = 1` across ranked queries (`leaderboards.ts`, `rollups.ts`, `provisional.ts`, `users.ts`), pre-batch `#1` record baseline (`previousBestOverride`) in `notable.ts`, post-settlement `enqueueRollupRefreshDebounced`, and `purgeHubEdgeCache`.
3. **Tier-2 Federated 2-of-3 Quorum Pool (`src/lib/federatedQuorum.ts`, `src/routes/admin.ts`, `src/lib/cred.ts`, `src/lib/rollups.ts`):**
   - Added admin-managed operator registry endpoints (`GET/POST /api/v1/admin/federated-operators`, `POST /api/v1/admin/federated-operators/:id/revoke`) with `admin_audit_log` entries, RFC 7638 canonical JWK thumbprints, private-JWK field rejection, and duplicate active key `409` defense.
   - Added `POST /api/v1/attestations/federated` and `GET /api/v1/attestations/federated/:digest` enforcing `read_only_mode`, split unauth/operator rate limiting, Web Crypto signature verification (`Ed25519`/`ES256`/`RS256`) over `"cns-hub-federated-vote:v1:" + canonicalJson(votePayload)`, `QUORUM_TOTAL_SLOTS = 3` cap, `CnsFederatedQuorum` 2-of-3 agreement with metric tolerance `max(1e-9, 1e-6 * max(|a|, |b|))`, `409 duplicate_pr_commit` protection preserving `github-hosted` (`ci_oidc_verified`) gold oracle precedence, concurrent 2nd+3rd vote race recovery, best-effort R2 cleanup + rollback, Cred/rollup inclusion for promoted `federated_attested` submissions while keeping `rotation.ts` Par-Bot health strictly `ci_oidc_verified`-only.
4. **Tier-C Scale & Interop Harness (`scripts/bench-tier-c.mjs`, `tests/wave3_batch_quorum.test.ts`):**
   - Bumped `package.json` & `src/version.ts` to `1.2.0`; added `npm run bench:tier-c` and `.gitignore` coverage for `.miniflare-bundle/`.

### B. `swarmcns/swarmcns` (`actions/cns-hub-report/` Companion Update)
- Updated `project_eval_payload_v1` in `actions/cns-hub-report/report.py` to validate and preserve `eval_mode` and `ranked_eligible`, added fail-closed `assert_ranked_attestation_eligible` rejecting `fast_gate` / `ranked_eligible is False` across `build_canonical_attestation`, `_do_prepare`, `_do_submit`, and `post_attestation` before posting to `/api/v1/attestations`.
- Added pure-stdlib `--batch-manifest` validation (RFC 8785 / ES2015 float formatting matching `manifest.py` & `batchHeat.ts` up through `MAX_SAFE_INTEGER` and `1e21`), `post_batch_attestation` to `/api/v1/attestations/batch`, `_set_output` newline/NUL guard, and `actions/cns-hub-report/action.yml` `batch-manifest` input + `manifest-sha256` output + `subject-digest: sha256:${manifest_sha256}` Sigstore binding.

### C. `swarmcns/hub-evaluator` (`v1.2.0`)
- Added `runners/batch_heat/{collect_heat.py,submit_batch.py}` and `.github/workflows/batch-heat-eval.yml` (`workflow_call`/`schedule`/`workflow_dispatch`, `K = 16..64` bounded `ubuntu-latest` matrix shards, `refs/pull/<pr>/head` + `FETCH_HEAD` check, protected-path & file-mode preflight, `--pr-author-id`, `/base:ro` Lean mount, `check=False` per-PR fault isolation, Sigstore `subject-digest: sha256:${manifest_sha256}` gated on `dry_run != true`, and single batched OIDC POST).
- Added pure-Python 3.9+ stdlib `runners/federated_quorum/{ed25519_stdlib.py,quorum.py}` with RFC 8032 cofactor-8 verification + low-order torsion point rejection, RFC 7638 OKP JWK thumbprints, deterministic `eval_sha256` helper, nullable `metric_value` support, 2-of-3 quorum evaluator, and CLI (`keygen | sign | verify | tally | submit`).
- Executed strict 2-commit SHA pin sequence pinning `batch-heat-eval.yml`, `stage1-eval.yml`, and `evaluate-pr.yml` to immutable Wave 3 runner commit `0d745c4d5cf491c334c04ab6648636672804e35c` (`# pinned-v1.2.0-runners`), verified via `git show` in `tests/test_hub_evaluator.py`.

---

## 3. Verification, Benchmark & Adversarial Audit Receipts

| Check | Scope | Result |
|---|---|---|
| `npm run lint:invariants` | `swarmcns-hub` (`44` files) | **PASS** (`0` violations) |
| `npm run typecheck` | `swarmcns-hub` (`tsc --noEmit`) | **PASS** (`0` errors) |
| `npm test` (Miniflare D1 + R2) | `swarmcns-hub` (`13` files) | **PASS** (`116/116` tests in `56.56s`, `0` skipped; live Python `manifest.py` + `quorum.py` parity & E2E included) |
| `wrangler deploy --dry-run` (prod / staging / preview) | `swarmcns-hub` (`wrangler.jsonc`) | **PASS** (`3702.49 KiB / gzip 1365.50 KiB`, `0` non-inherited var warnings across all 3 envs) |
| `npm run bench:tier-c` (`$0.00` Miniflare D1 + R2) | `swarmcns-hub/scripts/bench-tier-c.mjs` | **PASS** (`parity_checks_passed: 6` `[1,2,3,5,16,64]`, `batch_64_ingest_ms: 245.7ms`, `batch_64_github_api_calls: 2` vs `256` = **`128×` reduction**, `quorum_promotions: 10`, `quorum_conflicts: 5`, `quorum_total_ms: 181.1ms`) |
| `pytest -q` (post-SHA-pin) | `hub-evaluator` (`tests/`) | **PASS** (`101/101` tests in `11.69s`, incl. RFC 8032 vectors, Node.js Web Crypto Ed25519 bidirectional interop, ES2015 float parity up to `1e21`, and `git show` runner SHA pin check) |
| `pytest -q tests/test_cns_hub_ci_reporter.py tests/test_cns_hub_invariants.py` | `swarmcns` (`actions/cns-hub-report/`) | **PASS** (`27/27` tests in `1.01s`) |
| `python3 scripts/check_cns_invariants.py` | `swarmcns` | **PASS** (`OK: all SwarmCNS AST, lock-order, HTTP-gate, asset, ops-PII, Unicode, isolation, secret-hygiene, context-budget, v1.9.3-privacy, brand-token, dashboard-i18n, front-door i18n, and formal sync invariants passed`) |
| Adversarial Polish Round | `audit-cross-seam` (Gemini Carbon Medium, `#9`) + `audit-skeptic-qa` (Gemini Neon High, `#10`) | Caught & resolved all `3 P0`, `11+ P1`, and `4 P2` findings across all 3 repos |
| Cold Cross-Model `@verifier` | Gemini Carbon Medium (`#19` → delta `#27`) | Caught & resolved final `2 P1` (`MAX_SAFE_INTEGER` float parity, `previousBestOverride` pre-batch `#1` baseline) + `1 P2` (hardcoded home paths) → **`VERDICT: PASS (P0: 0 | P1: 0 | P2: 0)`** |

---

## 4. Deferred Until Wave 4 & Project Owner Approval

- **Remote D1 migration `0004` (`staging` & `production`), Staging/Production Worker `v1.2.0` deploys, and public `git push` / `v1.2.0` tagging** for `swarmcns/swarmcns-hub`, `swarmcns/hub-evaluator`, and `swarmcns/swarmcns` are intentionally **held locally** per Project Owner ruling (2026-12-26 22:31 ET) until Wave 4 (`BUG-04`, `BUG-05`, `S5-05`, `S5-06`, `S5-07`) completes.
