# S2-01 Evidence — `swarmcns/swarmcns-hub` Bootstrap, D1 Schema & Miniflare Harness

**Card:** `S2-01` (`EPIC_065_HUB`)  
**Companion Repo:** `swarmcns-hub` (`Apache-2.0`, branch commit `98e126c` — **local only, nothing pushed**)

## Delivered Artifacts (`swarmcns-hub`, 18 files)

- **License & Thin-Repo Dogfood Footprint (`Swarm #1`, zero vendored Python):**
  - `LICENSE` (verbatim `Apache-2.0` license)
  - `cns/cns_repo_config.yaml` (`runtime: cli`, `privacy.repo_posture: public`, `push_policy: no_push`)
  - `cns/hub.yaml` (passes `framework/cns_hub.py` v1 validation: `decision: allow_manifest`, `0` errors, `0` warnings)
  - `specs/CNS_HOME.md`, `AGENTS.md`
- **Golden Protocol Contract:**
  - `schemas/hub-protocol-v1.schema.json` (byte-identical copy of `docs/schemas/hub-protocol-v1.schema.json`)
- **Cloudflare Workers Configuration (`wrangler.jsonc`):**
  - `compatibility_date: "2026-12-01"`, `observability: { enabled: true, traces: { enabled: true } }`
  - `assets`: `{ directory: "./public", binding: "ASSETS", not_found_handling: "single-page-application", run_worker_first: ["/api/*", "/auth/*", "/og/*", "/u/*/badge.svg", "/feed.atom", "/h/*", "/s/*", "/@*"] }`
  - Production bindings: `DB` (D1 `swarmcns-hub-db`), `ARTIFACTS` (R2 `swarmcns-hub-artifacts`), `HUB_SYNC_QUEUE` (Queues producer + consumer `swarmcns-hub-sync`), `AI` (Workers AI), `RATE_LIMITER`, `triggers.crons: ["*/15 * * * *", "0 3 * * *"]`, `HUB_ENV: "production"`, `HUB_ORIGIN: "https://hub.swarmcns.ai"`, `HUB_ALLOW_PRIVATE_REPOS: "false"`, `HUB_TURNSTILE_TEST_MODE: "false"`, `HUB_STAGING_GATE_REQUIRED: "false"`
  - Isolated `env.staging` (Owner Wave 3.5 Private Sim Lab): separate D1/R2/Queues/Rate Limiter bindings, `HUB_ENV: "staging"`, `HUB_ORIGIN: "https://staging-hub.swarmcns.ai"`, `HUB_ALLOWED_ORGS: "swarmcns,swarmcns-arena"`, `HUB_ALLOW_PRIVATE_REPOS: "true"`, `HUB_TURNSTILE_TEST_MODE: "true"`, `HUB_STAGING_GATE_REQUIRED: "true"`
  - Isolated `env.preview`: separate D1/R2/Queues/Rate Limiter bindings, `HUB_ENV: "preview"`, `HUB_ORIGIN: "https://preview-hub.swarmcns.ai"`, `HUB_TURNSTILE_TEST_MODE: "true"`, `triggers.crons: []`
  - Placeholder D1 `database_id` UUIDs remain marked for replacement after remote provisioning.
- **Normalized D1 SQLite Schema (`migrations/0001_init.sql`):**
  - All 19 logical sections / **20 physical tables**: `users`, `sessions`, `swarms`, `swarm_votes`, `submissions`, `cred_ledger`, `notable_results`, `pairwise_votes`, `moderation_log`, `bounties`, `webhook_deliveries`, `tournament_matches`, `broadcast_queue`, `external_solution_claims`, `provisional_challenges`, `system_flags`, `admin_audit_log`, `steward_roles`, `rotation_schedule`, `cron_runs`
  - `PRAGMA foreign_keys = ON`, `users.account_state` default `shadow_unclaimed`, `moderation_log.visibility` default `admin_only`, `CHECK` and `UNIQUE` constraints matching `065_002` §2, append-only `BEFORE DELETE` triggers on `cred_ledger` and `admin_audit_log`, default `system_flags` seed (8 flags incl. `broadcast_mode: "approval_required"`), **16 required composite indexes** + 6 supporting operational indexes (22 total).
- **Starter Worker, Static Assets & TypeScript Config:**
  - `tsconfig.json` (strict, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `@cloudflare/workers-types`)
  - `vitest.config.ts`
  - `src/types.ts`, `src/db/client.ts` (parameterized D1 queries, 15s isolate cache for `system_flags`, atomic `DB.batch` helper, `cron_runs` upsert), `src/index.ts` (`/api/v1/health`, `/api/v1/runtime-status` failing loudly with `503` on DB error, JSON `404` for unknown `/api/*`, `ASSETS` fallback, `queue()` and `scheduled()` handlers with structured JSON logs)
  - `public/_headers` (zero-inline-script CSP), `public/index.html`, `public/styles.css`
- **Static CI Invariant Ratchet & Zero-Mock Runtime Harness:**
  - `scripts/lint-invariants.mjs` (blocks SQL interpolation/concatenation in `.prepare()`, unallowlisted global `fetch()` outside `src/lib/hubFetch.ts`, DOM HTML sinks `innerHTML`/`outerHTML`/`dangerouslySetInnerHTML`/`document.write`/`document.writeln`/`insertAdjacentHTML`, and inline `<script>`/`on*=` attributes in HTML; exports `scanSourceText` + `scanRepository`)
  - `tests/bootstrap.test.ts` (bundles `src/index.ts` with `esbuild`, boots real `Miniflare` with real SQLite D1, real R2, `HUB_SYNC_QUEUE` producer, and `ASSETS`, runs trigger-safe `0001_init.sql` migration, checks FKs/CHECKs/UNIQUEs/triggers, verifies all 16 composite indexes via `EXPLAIN QUERY PLAN`, exercises R2 put/get, tests `/api/v1/health`, `/api/v1/runtime-status`, `404`, and `ASSETS` fallback, and runs `lint-invariants.mjs` positive/negative tests)

## Sandbox Verification Results

| Check | Result |
| :--- | :--- |
| `./node_modules/.bin/tsc --noEmit` | Exit `0` (0 errors) |
| `node scripts/lint-invariants.mjs` | `PASS (4 file(s) scanned, 0 violations)` |
| `lint-invariants` positive/negative unit matrix | `PASS (8/8)` (incl. `document.write` & `document.writeln` catch fix) |
| `cns_hub.load_and_validate_hub_manifest` (`cns/hub.yaml`) | `ok: true`, `decision: "allow_manifest"`, `posture: "public"`, `errors: []`, `warnings: []` |
| Golden schema byte comparison (`cmp`) | Identical (`hub-protocol-v1.schema.json`) |
| `wrangler.jsonc` schema key check (`config-schema.json`) | `unknownTop: []`, `unknown env.staging: []`, `unknown env.preview: []` |
| `esbuild` bundle check | `worker=7951B`, `test=13840B` |
| Node 24 `node:sqlite` (`PRAGMA foreign_keys = ON`) | `PASS` — 20 tables, 2 triggers, 8 `system_flags` (`broadcast_mode="approval_required"`), 22 indexes; FKs, CHECKs, UNIQUEs, triggers enforced; 16/16 composite indexes verified via normal `EXPLAIN QUERY PLAN` (`USING INDEX` / `USING COVERING INDEX`, 0 `TEMP B-TREE`) and forced `INDEXED BY` |
| Trigger-aware `splitSqlStatements` check | `46` statements → `20` tables, `2` triggers, `22` indexes |

## Pending Coordinator Checks (Outside Sandbox TCP Limit)

- Live Miniflare/workerd TCP tests (`npm test`) and `wrangler d1 migrations apply DB --local` are deferred to the coordinator immediately upon merge (sandboxed worker avoided loopback TCP binds and `npm install`).
- Remote Cloudflare provisioning (`wrangler d1 create`, R2/Queue creation, `database_id` replacement, secrets, and `git push`) remains gated on Project Owner approval.
