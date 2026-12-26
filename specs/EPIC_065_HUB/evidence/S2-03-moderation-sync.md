# S2-03 — 3-Layer Moderation, Voting, Cron/Queue GraphQL Sync & Non-Custodial Bounties

## Deliverables (`swarmcns/swarmcns-hub`)

- `src/lib/moderation.ts`:
  - Safe zero-dependency `cns/hub.yaml` parser (`parseHubYaml`) rejecting prototype-pollution keys.
  - Default-branch maintainer proof-of-ownership verifier (`verifyRepoManifest`) via `hubFetch` (`api.github.com/repos/{owner}/{repo}/contents/cns/hub.yaml?ref={default_branch}`) rejecting forks, private repos outside staging allowlist, symlinked manifests, and `hub_opt_in: false`.
  - Instant kill-switch (`applyKillSwitch`) moving swarms to `paused`/`removed` and logging moderation outcome.
  - Layer A deterministic static scanner (`scanTextForHazards`, `scanGitTreeForTraps`, `runLayerAScan`, `scanRepositoryLayerA`) checking `cns/hub.yaml`, `README.md`, `EPIC.md`, `.gitmodules`, `.gitattributes`, `.vscode/tasks.json` (`runOn: "folderOpen"`), `.devcontainer/devcontainer.json`, `.mcp.json`, `AGENTS.md`, `CLAUDE.md`, `package.json` install hooks (`preinstall`/`install`/`postinstall`), `setup.py`, and tree symlinks (`mode === "120000"`) for BiDi overrides, Unicode tag blocks (`U+E0000..U+E007F`), XML fence breakouts, rule-override prompt injections, and shell exfiltration (`curl|sh`, `~/.ssh`, `BypassSandbox`), pinning `verified_scan_sha`.
  - Layer B zero-tool typed Workers AI classifier (`fenceUntrustedListing`, `runLayerBClassifier`) fencing untrusted text inside `<untrusted_hub_listing>`, evaluating 5 hard-deny classes (`unauthorized_hacking_targets`, `malware_or_exploits`, `illegal_or_harmful_acts`, `spam_or_scams`, `disguised_proprietary_labor`), and failing safe to `ESCALATED_TO_STEWARD` when `ai_moderation_paused` is enabled or AI output is unavailable/malformed.
  - Community abuse report handler (`handleAbuseReport`) writing `visibility = 'admin_only'` rows (zero reporter PII on public routes) and auto-quarantining (`status = 'quarantined'`) at `>= 3` distinct `voter_eligible`+ active reporters.
- `src/lib/bounties.ts`:
  - Strict non-custodial HTTPS allowlist validator (`validateBountyInput`) covering `github_sponsors`, `polar`, `algora` (`console.algora.io`), `opencollective`, `issuehunt`, and `direct_verified_org` (marked pending org verification). Rejects URL shorteners, non-HTTPS URLs, embedded credentials, IP literals, non-443 ports, and raw crypto wallet strings (BTC/ETH/SOL and crypto URI schemes). Never fetches `payout_url` or `terms_url`.
  - Mandatory `NON_CUSTODIAL_DISCLAIMER` helper (`buildBountyPublicView`) and immutable R2 Attribution Receipt writer (`recordBountyAttributionReceipt`) gated strictly on `submissions.status === 'verified'`.
- `src/lib/sync.ts`:
  - 50-repo batched GitHub GraphQL sync (`runScheduledRepoSync`) using parameterized GraphQL variables (`$owner0..$owner49`), checking `hub_opt_in: false` / archived / fork kill-switch and `verified_scan_sha` drift (`moderate_listing` queue enqueue).
  - Conditional REST `If-None-Match` (`304 Not Modified`) sync (`syncSingleRepoRest`), `<10%` `X-RateLimit-Remaining` backoff calculator (`computeQuotaBackoffSeconds`), and queue consumer (`processSyncQueueBody`, `handleSyncQueueMessage`) calling `message.retry({ delaySeconds })`.
- `src/routes/swarms.ts`:
  - Exports `handleSwarmsRoute(request, env, pathname)` covering `GET /api/v1/swarms` (static parameterized composite filters, zero `LIKE '%...%'` scans, hides `paused`/`quarantined`/`removed`), `GET /api/v1/swarms/:owner/:repo` (or `:slug`, strictly `visibility = 'public'` `moderation_log` projection stripping `actor_user_id`/`evidence_r2_key`/`reason`, bounties with disclaimer, recent submissions), `POST /api/v1/swarms` (Path A ready repo + Path B idea proposal, CSRF + Turnstile + `registrations_paused`), `POST /api/v1/swarms/:id/votes` (`voter_eligible`+, 10/day cap, atomic `DB.batch` promoting Path A `proposed -> active` and Path B without repo `proposed -> needs_host` at 25 votes), `POST /api/v1/swarms/:id/report`, `POST /api/v1/swarms/:id/pause`, and `POST /api/v1/swarms/:id/bounties`.
- `src/lib/hubFetch.ts` *(bug fix found during verification)*:
  - Allowed conditional HTTP `304 Not Modified` responses through `assertNotRedirect` strictly when `!response.redirected && !response.headers.has("Location")`; `302` and `304` with `Location` remain blocked (`redirect_blocked`).
- `tests/moderation_sync.test.ts`:
  - Real Miniflare + D1 + R2 Vitest suite covering Layer A traps, Layer B fencing/verdicts/fallbacks, fork & `hub_opt_in: false` rejection, `>=3` eligible abuse report auto-quarantine + `PRIV-06` public projection, 25-vote Path A `active` vs Path B `needs_host` promotion, 50-repo GraphQL/ETag `304`/`<10%` quota backoff + Queue retry, and non-custodial bounty allowlist + R2 Attribution Receipt.

## Verification (Sandboxed)

- `tsc --noEmit`: PASS (0 errors; `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`).
- `node scripts/lint-invariants.mjs`: PASS (`13 file(s) scanned, 0 violations`).
- `esbuild` bundle check on `tests/moderation_sync.test.ts`: PASS (`130.0kb`, 0 errors).
- Pure-Node `node:sqlite` + in-memory R2/AI/Queue end-to-end execution:
  - 7/7 core suites PASS (Layer A traps, Layer B fencing/verdicts/pause/error fallback, `verifyRepoManifest` fork/`hub_opt_in: false`, abuse report auto-quarantine + `PRIV-06` projection, 25-vote Path A `active` vs Path B `needs_host`, 50-repo GraphQL + ETag `304` + `429` retry backoff, bounty allowlist + R2 receipt).
  - Edge-case suite PASS (`302` and `304 + Location` blocked by `hubFetch`, plain `304` allowed, Path B + Path A `POST /api/v1/swarms`, non-creator pause `403` vs creator pause `200`, daily 10-vote cap `429`, composite browse filters, missing CSRF `403`).

## Wiring Note for Coordinator

- `src/index.ts`, `src/routes/attestations.ts`, and `src/types.ts` were intentionally left untouched.
- Wire `handleSwarmsRoute(request, env, url.pathname)` in `src/index.ts` for `/api/v1/swarms*`, `handleSyncQueueMessage(message, env)` for `github_sync` / `moderate_listing` queue messages, and `runScheduledRepoSync(env)` in `scheduled()`, then run real-Miniflare `npm test` on merge.
