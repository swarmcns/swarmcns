# EPIC_066_HSC Wave 1 Companion Patch Verification Receipt (`BUG-02`)

**Recorded:** 2026-12-26 19:42 ET
**Status:** VERIFIED & PUSHED (`swarmcns/swarmcns-hub@v1.0.3`, `swarmcns/hub-evaluator@v1.0.1`)

## 1. `swarmcns/swarmcns-hub` (`v1.0.3` — Commit `195b296fe38fa58432b26c495a350c63674f1aa9`)
- **Tag:** `v1.0.3` (pushed to `origin/main` & `origin/refs/tags/v1.0.3`)
- **Commit Subject:** `fix(scale,security): harden OIDC JWKS, moderation, attestations, provisional auth, Cred dedupe, and D1 indexes (v1.0.3)`
- **Scope Verified (`34 files changed, 4062 insertions(+), 978 deletions(-)`):**
  - `migrations/0002_wave1_indexes_and_uniqueness.sql` — 5 missing D1 composite indexes + uniqueness constraints + expiry purge support.
  - `src/lib/oidc.ts` & `src/lib/githubAppAuth.ts` — shared-edge JWKS + separate negative-`kid` cache (stopping 60s rotation DoS) + cached GitHub App tokens.
  - `src/lib/moderation.ts` — `treeData.truncated` fail-closed check, atomic `UNIQUE` abuse-report batch, and public `layerB.rationale` redaction.
  - `src/routes/attestations.ts` & `src/routes/swarms.ts` — composite `(oidc_repo_id, pr_number)` NAT-safe rate limiter and R2 `ARTIFACTS.put` ordered after D1 `webhook_deliveries` claim.
  - `src/lib/provisional.ts` — authenticated refutation lookup.
  - `src/lib/cred.ts` — dropped duplicate `recomputeUserCredBalances`.
  - `tests/wave1_scale_security.test.ts` (+1,502 lines) & updated Vitest suites across all touched domains.

## 2. `swarmcns/hub-evaluator` (`v1.0.1` — Commit `b9d637a98cfa562bd267a42ca98c1ebb7017e15a`)
- **Tag:** `v1.0.1` (pushed to `origin/main` & `origin/refs/tags/v1.0.1`)
- **Commit Subject:** `fix(ci): add stage-namespaced PR concurrency groups and pin hub-evaluator checkout SHA (v1.0.1)`
- **Scope Verified (`5 files changed, 85 insertions(+), 2 deletions(-)`):**
  - `.github/workflows/evaluate-pr.yml`, `stage1-eval.yml`, `stage2-report.yml` — stage-namespaced `concurrency: cancel-in-progress` groups and immutable SHA pinning.
  - `tests/test_hub_evaluator.py` (+55 lines).
