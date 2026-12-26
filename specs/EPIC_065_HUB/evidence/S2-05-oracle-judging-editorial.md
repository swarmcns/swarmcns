# S2-05 Evidence — 4-Oracle Judging, 7d Provisional Window, Horizon Radar & Editorial Desk

- **Card:** `S2-05` (`EPIC_065_HUB`)
- **Repository:** `swarmcns/swarmcns-hub`
- **Commit:** `a7312e4` (`feat(hub): S2-05 4-oracle judging, 7d provisional window, horizon radar & editorial desk`)
- **Disjointness:** Did not modify `src/index.ts`, `src/db/client.ts`, or `src/types.ts`.

## Deliverables

- `src/lib/oracles.ts` — 4-oracle mechanical verification validator (`lean4_kernel`, `empirical_repro`, `deterministic_sandbox`, `oss_catalyst`) and Two-Lane Editorial Desk helper (`evaluateEditorialProposal`):
  - `lean4_kernel`: requires `verify_harness_defeq_ok === true`, `lean4checker_ok === true`, `metaprog_clean === true`, `non_vacuity_linked === true`, constant-time `locked_statement_sha256` match, empty `metaprog_findings`, and strict axiom subset of `propext`, `Classical.choice`, `Quot.sound` (rejecting `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`, and custom axioms).
  - `empirical_repro`: deterministic blind HMAC-SHA256 re-seeding (`HMAC-SHA256(season_salt, swarm_id || commit_sha || idx)`, `K >= 3`), LCB floor check, `3/user/swarm/24h` D1 rate cap (`checkEmpiricalRateCap`), `compute_profile` (`cpu_micro | cpu_standard | external_artifact_eval` `<= 500 MiB`), label-shuffle canary check, and blinded 2-family Skeptic panel excluding the writer model family.
  - `deterministic_sandbox` / `oss_catalyst`: OSI/Fair-Source SPDX license allowlist, `--network=none` conformance suite check, `Verified by SwarmCNS` flag (`oss_catalyst`), and independent cross-model Skeptic (`Writer != Auditor`).
  - `evaluateEditorialProposal`: gates `frontier_curated` vs automated `community`/`catalyst` lanes, checks objective oracle completeness and `lean4_kernel` non-vacuity witness, and performs bounded parameterized duplicate/prior-art checks (`exact_slug`, `exact_repo`, `exact_locked_statement_sha256`, `exact_title`, and Jaccard title similarity `>= 0.75`).
- `src/lib/provisional.ts` — anti-griefing 7-day `Provisional -> Verified` falsification window engine:
  - **Class A (`machine_verifiable`)**: requires server-side verified `hub-evaluator` refutation run receipt via `hubFetch` (`api.github.com`); non-reproducing claims return instant HTTP `422` with zero DB writes and zero window stall; confirmed refutations atomically insert `provisional_challenges`, flip `submissions.status = 'refuted'`, log public moderation entry, and award `+75` Skeptic Cred (tier-scaled) in the ledger.
  - **Class B (`steward_triaged`)**: enforces `ranked_eligible`, `total_cred >= 25`, max `2` open Hub-wide per challenger, `challenge_cooldown_until`, hard `+7d` extension (`14d` total cap, `provisional_extensions_count < 1`), and blocks new Class B challenges during an active extension. Includes `resolveProvisionalChallenge` (`-15` Cred + `14d` cooldown on `dismissed_frivolous`).
  - **Atomic graduation Cron (`runProvisionalGraduationCron`)**: conditionally updates expired unchallenged submissions (`WHERE id=? AND status='provisional' AND provisional_expires_at <= ? AND NOT EXISTS (open/upheld challenge)`), records `grad:<submission_id>` idempotency marker in `webhook_deliveries`, increments `swarms.verified_submission_count`, calls `settleSubmissionCred`, and triggers `detectAndRecordNotableResults`.
- `src/lib/horizon.ts` — External-Solution Radar and `runHorizonWatcherCron`:
  - Strict citation URL allowlist (`arxiv.org`, `doi.org`, `github.com`) and outbound metadata lookups exclusively via `hubFetch` (`export.arxiv.org`, `api.crossref.org`, `api.github.com` for `teorth/erdosproblems`).
  - Raw arXiv preprints stay `under_review` and never auto-close Frontier swarms. Tier-1 corroboration (Crossref `journal-article` DOI, `teorth/erdosproblems` solved state, or steward confirmation via `confirmExternalSolutionClaim`) atomically transitions swarm to `resolved_externally`, guards against double Scout Cred farming (`409 swarm_already_resolved_externally`), preserves all prior partial-progress Cred, honors `external_published_at` cutoff (`isEligibleBeforeExternalCutoff`), awards `+20` Scout Cred (tier-scaled), and emits safe 1-click GitHub template-generator URL (`https://github.com/new?template_owner=swarmcns&template_name=lean4-formalization-template&...`).
- `src/routes/challenges.ts` — `handleChallengesRoute(request, env, pathname)` covering `POST|GET /api/v1/submissions/:id/challenges` and `POST|GET /api/v1/swarms/:id/external-claims` with `verifyHumanMutation` (Origin, `Sec-Fetch-Site`, Session, CSRF, Turnstile), `read_only_mode` check, bounded `32 KiB` body parsing, and safe URI param decoding.
- `tests/oracles_provisional.test.ts` — real Miniflare + D1 Vitest suite covering all acceptance criteria (ready for coordinator `npm test` after route wiring).

## Verification (Inside Sandbox)

1. `./node_modules/.bin/tsc --noEmit` — PASS (exit 0)
2. Strict standalone typecheck on `tests/oracles_provisional.test.ts` (`--strict --noUncheckedIndexedAccess --exactOptionalPropertyTypes`) — PASS (exit 0)
3. `node scripts/lint-invariants.mjs` — PASS (`21 file(s) scanned, 0 violations`)
4. Pure-Node `node:sqlite` (`DatabaseSync` with full `migrations/0001_init.sql` schema + append-only triggers + transactional `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` `DB.batch` adapter) bundled via `esbuild` — **6/6 verification groups PASSED**:
   - `PASS 1`: `lean4_kernel` oracle (valid 3-axiom pass + rejects `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`, custom axioms, SHA mismatch, missing non-vacuity, metaprog failure, defeq failure, `lean4checker` failure).
   - `PASS 2`: `empirical_repro` & `oss_catalyst` oracles (blind HMAC-SHA256 re-seeding, `3/user/swarm/24h` D1 cap, LCB floor, artifact size cap `<= 500 MiB`, canary, blinded 2-family Skeptic panel excluding writer family, OSI/Fair-Source license + conformance suite).
   - `PASS 3`: Class A instant `422` reject with zero window stall vs confirmed refutation (`status = 'refuted'` + `+75` Skeptic Cred + ledger sum invariants), Class B `<25` Cred `403`, `+7d` / `14d` extension cap, extension blocking, max-2 open Hub-wide `429`, frivolous dismissal (`-15` Cred + `14d` cooldown).
   - `PASS 4`: Atomic graduation Cron graduating clean expired submissions, blocking challenged/refuted/extended submissions, recording `grad:<submission_id>` marker, incrementing `verified_submission_count`, settling Cred, enqueuing `render_og_png`, and idempotent repeat run.
   - `PASS 5`: External-Solution Radar (raw arXiv blocked from auto-close, Tier-1 Crossref DOI -> `resolved_externally` + `+20` Scout Cred + preserved prior Cred + `409` double-farming guard, `external_published_at` cutoff, steward confirmation, `teorth/erdosproblems` Horizon Cron, safe GitHub template URL).
   - `PASS 6`: Two-Lane Editorial Desk duplicate SHA / missing catalyst fields / valid proposal checks + HTTP routes (`403` missing Origin, `401` unauth with Origin, `200` public GET, `201` auth+CSRF+Turnstile POST, `400` malformed path param).

## Findings Caught & Fixed During Verification

1. **Double Scout Cred farming guard:** Guarded `submitExternalSolutionClaim` against already-`resolved_externally` swarms (`409 swarm_already_resolved_externally`) and added `AND status != 'resolved_externally'` on the atomic `UPDATE swarms`.
2. **Removed stray empty `DB.batch([])` & dynamic import:** Replaced dynamic `import("./cred")` inside `runProvisionalGraduationCron` with static import of `settleSubmissionCred`.
3. **Safe path parameter decoding:** Wrapped `decodeURIComponent` in `src/routes/challenges.ts` to return `400 invalid_path_param` on malformed percent-encoding.
4. **Origin-before-session check in route test:** Added explicit missing-`Origin` (`403`) and same-origin unauthenticated (`401`) assertions in `tests/oracles_provisional.test.ts` to match `verifyHumanMutation` guard ordering.

## Pending Coordinator Steps (Post-Merge)

- Wire `handleChallengesRoute` into `src/index.ts` (before `handleSwarmsRoute`), and wire `runProvisionalGraduationCron` (`*/15 * * * *`) and `runHorizonWatcherCron` (`0 3 * * *`) into `scheduled()`.
- Run `npm test` (full Miniflare TCP Vitest suite including `tests/oracles_provisional.test.ts`).
