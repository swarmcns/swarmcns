# S2-04 Evidence — Append-Only 4-Axis Cred Ledger, Anti-Cheat & Notable Results

- **Card:** `S2-04` (`EPIC_065_HUB`)
- **Repository:** `swarmcns/swarmcns-hub`
- **Commit:** `d391b3c` (`feat(hub): S2-04 append-only 4-axis Cred ledger, anti-cheat & Notable Results`)
- **Disjointness:** Did not modify `src/index.ts`, `src/routes/attestations.ts`, or `src/types.ts`.

## Deliverables

- `src/lib/cred.ts` — atomic `DB.batch([...])` 4-axis Cred settlement (`duelist`, `builder`, `skeptic`, `host`), 4 Trust Tiers (`official = 1.0`, `verified_oss = 0.75`, `community = 0.25` into separate `community_cred` bucket, `unranked = 0.0`), zero self-dealing, `<5` substantive diff line filter, independent cross-model Skeptic enforcement, `9x` defect-catch multiplier (`+45` vs `+5`), `+75` Provisional refutation, `+20` External-Solution Scout, reciprocal collusion hold (`>60%` mutual concentration over 30d with `<3` distinct counterparties, excluding `host` axis to avoid false positives on repeat contributors), weekly `0.5x` diminishing returns after 5 Builder cards/7d, monthly `250` Builder Cred/repo cap, `cns:slop` circuit-breaker (`applySlopPenalty`), append-only `revokes_entry_id` clawbacks (`revokeCredEntry`), receipt-attested `rig_badges_json` updater (supporting `ide`, `model`, `models`, `model_family`, `harness`, `harness_source`, `runtime`, `local_model`, `hardware`, `os`, `tools`), and canonical pairwise Elo voting (`a < b`, self-vote block, `voter_eligible`+ enforcement, `K_eff = K / (1 + pair_matches_30d)`).
- `src/lib/notable.ts` — idempotent `detectAndRecordNotableResults(env, submissionId)` gated strictly on `status === 'verified'` (never `provisional`), detecting `record_broken`, `efficiency_upset` (`<= 25%` Par), `proof_cracked` (`lean4_kernel`), `mega_swarm_shipped`, `skeptic_catch`, and `bot_match_of_the_day`, and enqueuing `render_og_png` on `HUB_SYNC_QUEUE`.
- `src/routes/leaderboards.ts` — `GET /api/v1/leaderboards`, `GET /api/v1/highlights`, `GET /api/v1/highlights/:id`, and `POST /api/v1/swarms/:id/pairwise-votes` (guarded by `verifyHumanMutation` CSRF/Origin/`Sec-Fetch-Site`/Turnstile + `voting_paused`/`read_only_mode` flags).
- `src/routes/users.ts` — `GET /api/v1/users/:handle` returning permanent 4-axis Cred, separate `community_cred`, receipt-attested `rig_badges`, `badge_svg_url`, and recent verified submissions.
- `tests/cred_engine.test.ts` — real Miniflare + D1 Vitest suite covering all acceptance criteria and HTTP routes (ready for coordinator `npm test` run after route wiring).

## Verification (Inside Sandbox)

1. `./node_modules/.bin/tsc --noEmit` — PASS (exit 0)
2. Strict standalone typecheck on `tests/cred_engine.test.ts` (`--strict --noUncheckedIndexedAccess --exactOptionalPropertyTypes`) — PASS (exit 0)
3. `node scripts/lint-invariants.mjs` — PASS (`13 file(s) scanned, 0 violations`)
4. Pure-Node `node:sqlite` (`DatabaseSync` with full `migrations/0001_init.sql` schema + append-only triggers + transactional `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` `DB.batch` adapter) bundled via `esbuild` — **7/7 verification groups PASSED**:
   - `PASS 1`: concurrent duplicate settlement idempotency, exact bucketed SUM invariants (`total_cred == SUM(ranked settled)`, `duelist + builder + skeptic + host == total_cred`, `community_cred == SUM(community settled)`), community bucket isolation, receipt-attested `rig_badges_json`.
   - `PASS 2`: zero self-dealing, `<5` substantive lines, same-model Skeptic rejection, `unranked` podium `0`.
   - `PASS 3`: `9x` Skeptic defect catch (`+45`) vs rubber-stamp (`+5`), Provisional refutation (`+75`), External-Solution Scout (`+20`).
   - `PASS 4`: reciprocal collusion `held_review` (`>60%` mutual concentration, `<3` counterparties), weekly `0.5x` diminishing returns, monthly `250` Builder cap.
   - `PASS 5`: append-only `revokes_entry_id` clawback, SQLite `trg_cred_ledger_no_delete` trigger rejection, `cns:slop` circuit-breaker (duplicate idempotency, escalating cooldown, `verified_oss` suspension at 3 flags).
   - `PASS 6`: canonical `pairwise_votes` ordering (`a < b` with winner flip), self-vote block, `probationary` rejection, duplicate vote `409`, K-factor decay (`32 -> 16`).
   - `PASS 7`: Notable Results silent on `provisional`, firing on `#1` takeover / `<=25%` Par upset / `bot_match_of_the_day` with `render_og_png` queue enqueues, idempotent re-run, and HTTP routes (`leaderboards`, `highlights`, `highlights/:id`, `users/:handle`, `pairwise-votes` `401` unauth / `201` auth+CSRF+Turnstile).

## Findings Caught & Fixed During Verification

1. **Repeat-contributor false positive in collusion check:** Excluded `axis != 'host'` inside `detectReciprocalCollusionHold` so a host's `+10` `host_unique_contributor` credit does not count as a reverse collusion edge against a legitimate contributor submitting multiple PRs to the same host's swarm.
2. **Concurrent idempotency in `applySlopPenalty` / `revokeCredEntry`:** Guarded `UPDATE users` and `moderation_log` inserts with `EXISTS (SELECT 1 FROM cred_ledger WHERE id = ?)` and computed `slop_flags_30d` from live 30d ledger `COUNT(*)` so concurrent duplicate calls never double-increment flags or write duplicate audit rows.
3. **`rig_badges_json` key alignment:** Added `models` array and `harness_source` support to `extractRigBadgesFromJson` to match `hub-protocol-v1` attestation payloads.

## Pending Coordinator Steps (Post-Merge)

- Wire `handleLeaderboardRoute` and `handleUsersRoute` into `src/index.ts`, and invoke `settleSubmissionCred` / `detectAndRecordNotableResults` from `src/routes/attestations.ts` (and Provisional graduation cron).
- Run `npm test` (full Miniflare TCP Vitest suite including `tests/cred_engine.test.ts`).
