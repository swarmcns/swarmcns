# 065_002_HUB — Cloudflare Edge Architecture, D1 Schema, OIDC Anti-Cheat & Security Model

**Parent Epic:** `EPIC_065_HUB` ([065_000_HUB_MASTER_ORCHESTRATION.md](065_000_HUB_MASTER_ORCHESTRATION.md))  
**Target Repository:** `swarmcns/swarmcns-hub` *(companion repository, dogfooding Thin-Repo `cns init` as Swarm #1)*  
**Target Hostname:** `https://hub.swarmcns.ai` (Cloudflare zone `swarmcns.ai`, `2105c3625e087223473f38753e784f2d`)  
**Owning Cards:** `S2-01`, `S2-02`, `S2-03`, `S2-04`, `S2-05`

---

## 1. Cloudflare Edge Topology & Cost Profile (`$0–$5/mo`)

Deploy `hub.swarmcns.ai` as a **single Cloudflare Worker + Workers Static Assets** (modern Cloudflare recommendation over legacy Pages):

- **Static-First Asset Serving:** `assets.run_worker_first: ["/api/*", "/auth/*", "/og/*", "/u/*/badge.svg", "/feed.atom"]` so static HTML/JS/CSS/icons serve free and unlimited without invoking Worker compute.
- **Edge Caching:** Anonymous catalog & leaderboard GET endpoints (`/api/v1/swarms*`, `/api/v1/leaderboards*`, `/api/v1/highlights*`) cache in `caches.default` (30–60s TTL + `stale-while-revalidate`).
- **Observability & Types:** Enable `observability.enabled = true`, `observability.traces.enabled = true`, pin current `compatibility_date`, and generate `Env` via `wrangler types` / `cf`.

### Bindings (`wrangler.jsonc`)
| Binding | Service | Role |
| :--- | :--- | :--- |
| `ASSETS` | Workers Static Assets | SPA/MPA frontend bundle (`not_found_handling: "single-page-application"`) |
| `DB` | D1 (SQLite) | Relational store, atomic `DB.batch([...])` mutations, OAuth/session store, `webhook_deliveries` replay protection (zero KV write caps / eventual-consistency hazards!) |
| `ARTIFACTS` | R2 (`swarmcns-hub-artifacts`) | Immutable sanitized proof JSONs, Duel replay artifacts, generated 1200×630 OG PNG/SVGs (`$0` egress) |
| `HUB_SYNC_QUEUE` | Queues | Async GitHub metadata sync, AI moderation pipeline, Duel Elo/notable-result processing |
| `AI` | Workers AI (via AI Gateway) | Async safety/policy classification on proposals & abuse reports only (10,000 Neurons/day free; never on hot read path) |
| `RATE_LIMITER` | Workers Rate Limiting | Per-IP / per-user / per-repo throttles on auth, proposals, votes, attestations, abuse reports |
| `triggers.crons` | Cron Triggers | `*/15 * * * *` stale active/proposed repo GraphQL batch sync; `0 3 * * *` expired session/delivery pruning + ledger integrity audit |
| Secrets | Worker Secrets | `GITHUB_OAUTH_CLIENT_SECRET`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_WEBHOOK_SECRET`, `TURNSTILE_SECRET_KEY`, `SESSION_SIGNING_KEY` |

**Cost Profile:** `$0/mo` on Free tier at launch; `$5/mo` flat Workers Paid plan (shared across `swarmcns.ai` account) easily supports 5k–50k MAU with hard Workers Spending Limits + billing alerts + strict request body caps (`<= 256 KiB` attestations, `<= 32 KiB` forms).

---

## 2. Normalized D1 Schema (SQLite) & Index Strategy

All multi-table mutations execute atomically in a single `env.DB.batch([...])` with `PRAGMA foreign_keys = ON`, integer Unix-ms timestamps, and ULID/UUIDv7 IDs. Every browse/sort/leaderboard query hits a composite index (`O(page_size)` `rows_read`, zero unbounded `LIKE '%...%'` scans).

### Core Tables (`migrations/0001_init.sql`)
1. **`users`**: `id`, `github_id` (`INTEGER UNIQUE` — immutable anchor against renames), `handle` (`COLLATE NOCASE UNIQUE`), `display_name`, `avatar_url`, `github_created_at`, `eligibility_tier` (`probationary | voter_eligible | ranked_eligible | suspended`), `is_admin`, `duelist_cred`, `builder_cred`, `skeptic_cred`, `host_cred`, `total_cred`, `community_cred` *(separate bucket)*, `rig_badges_json` *(receipt-attested only)*, `slop_flags_30d`, `created_at`, `updated_at`.
2. **`sessions`**: `token_hash` (SHA-256 of opaque 256-bit cookie), `user_id`, `csrf_secret_hash`, `created_at`, `last_seen_at`, `expires_at`.
3. **`swarms`**: `id`, `slug` (`UNIQUE COLLATE NOCASE`), `repo_full_name`, `github_repo_id`, `title`, `summary`, `mode` (`duel | open_build | research | bug_hunt | game_jam | catalyst`), `status` (`proposed | moderating | active | judging | provisional | completed | resolved_externally | superseded | archived | quarantined | removed`), `editorial_lane` (`frontier_curated | community`), `verification_oracle` (`lean4_kernel | deterministic_sandbox | empirical_repro | oss_catalyst`), `continuous_frontier`, `provisional_window_days`, `trust_tier` (`official | verified_oss | community | unranked`), `weight_classes_json`, `external_refs_json`, `external_resolution_json`, `creator_user_id`, `verified_scan_sha`, `cns_min_version`, `has_bounty`, `bounty_usd_cents`, `vote_count`, `ready_card_count`, `done_card_count`, `submission_count`, `verified_submission_count`, `github_stars`, `github_etag`, `tags_json`, `r2_manifest_key`, `duel_closes_at`, `created_at`, `updated_at`, `synced_at`.
4. **`swarm_votes`**: `(swarm_id, user_id)` PK, `created_at` (only `voter_eligible`+ accounts count toward `Proposed -> Active` promotion).
5. **`submissions`**: `id`, `swarm_id`, `user_id`, `repo_full_name`, `github_repo_id`, `pr_number`, `commit_sha`, `git_ref`, `workflow_ref`, `job_workflow_sha`, `runner_environment` (`github-hosted | self-hosted`), `run_id`, `run_attempt`, `eval_trust` (`ci_oidc_verified | unranked_self_hosted | unranked_local`), `telemetry_trust` (`runner_metered | no_net_sandbox_attested | self_reported_local | none`), `verdict`, `passed`, `primary_metric_value`, `verified_cost_usd_micros`, `wall_clock_s`, `cross_model_distinct`, `signed_commits`, `weight_class` (`open | efficiency | local_open_weight | bot_bracket`), `rig_json`, `r2_proof_key`, `proof_sha256`, `duel_elo`, `status` (`verified | unranked_self_hosted | disputed | disqualified`), `attested_at` — with `UNIQUE (swarm_id, github_repo_id, run_id, run_attempt, commit_sha)`.
6. **`cred_ledger`** *(strictly append-only)*: `id`, `user_id`, `swarm_id`, `submission_id`, `bucket` (`ranked | community`), `axis` (`duelist | builder | skeptic | host`), `event_type`, `delta`, `idempotency_key` (`UNIQUE`), `reason_code`, `revokes_entry_id` (self-FK for clawbacks/fraud), `actor_user_id`, `entry_hash`, `created_at`.
7. **`notable_results`**: `id`, `swarm_id`, `submission_id`, `kind` (`record_broken | efficiency_upset | proof_cracked | mega_swarm_shipped | skeptic_catch`), `title`, `summary`, `hero_delta`, `og_r2_key`, `is_featured`, `created_at`.
8. **`pairwise_votes`** *(for subjective/creative Duels only)*: `id`, `swarm_id`, `submission_a_id`, `submission_b_id`, `voter_user_id`, `winner` (`a | b | tie | both_bad`), `created_at`, `CHECK (submission_a_id < submission_b_id)`, `UNIQUE (swarm_id, submission_a_id, submission_b_id, voter_user_id)`.
9. **`moderation_log`**: `id`, `target_type`, `target_id`, `action` (`approve | needs_edit | quarantine | remove | restore | suspend | clawback | ai_flag | abuse_report`), `actor_type` (`human_admin | workers_ai | static_scanner | community_report`), `actor_user_id`, `reason`, `evidence_r2_key`, `created_at`.
10. **`bounties`** *(non-custodial metadata & attribution receipts only)*: `id`, `swarm_id`, `sponsor_user_id`, `sponsor_name`, `sponsor_verified_org`, `amount_display`, `amount_usd_cents`, `currency`, `payout_rail`, `payout_url`, `terms_url`, `attribution_status` (`open | attributed | sponsor_marked_paid | disputed_external`), `winner_submission_id`, `attribution_receipt_r2_key`, `created_at`, `updated_at`.
11. **`webhook_deliveries`**: `delivery_key` (`PRIMARY KEY`: `oidc:<jti>` | `gh:<delivery_id>` | `ts:<sha256>`), `source`, `repo_full_name`, `status`, `http_status`, `received_at`, `expires_at`.
12. **`tournament_matches`** *(for `bot_tournament` Code-a-Bot Duels)*: `id`, `swarm_id`, `round_number`, `seed`, `bot_a_submission_id`, `bot_b_submission_id`, `winner` (`a | b | draw`), `score_a`, `score_b`, `replay_r2_key` *(compact `<=512 KiB` JSON replay for animated HTML5 Canvas playback)*, `attested_run_id`, `created_at`.
13. **`broadcast_queue`** *(autonomous zero-spam distribution ledger)*: `id`, `notable_result_id`, `channel` (`atom_feed | x_grokbot | updates_digest | github_discussion`), `status` (`queued | published | skipped_rate_cap | failed`), `payload_json` *(verified copy + OG image URL + replay URL + SHA-256 receipt link)*, `dedupe_key` (`UNIQUE`), `published_at`, `created_at`.
14. **`external_solution_claims`** *(External-Solution Radar)*: `id`, `swarm_id`, `reporter_user_id`, `citation_url`, `citation_source` (`arxiv | crossref_doi | erdosproblems | github_proof | journal`), `summary`, `status` (`pending | verified | rejected`), `verified_by`, `forked_formalization_swarm_id`, `created_at`, `resolved_at`.
15. **`provisional_challenges`** *(7-day Public Falsification Window)*: `id`, `submission_id`, `swarm_id`, `challenger_user_id`, `claim_kind` (`axiom_smuggle | statement_mismatch | vacuous_proof | data_leakage | counterexample | repro_failure`), `evidence_r2_key`, `status` (`open | upheld_refuted | dismissed`), `window_expires_at`, `created_at`, `resolved_at`.

### Composite Indexes
`idx_swarms_status_popular(status, vote_count DESC, created_at DESC)`, `idx_swarms_status_mode_pop(status, mode, vote_count DESC)`, `idx_swarms_status_bounty(status, has_bounty, bounty_usd_cents DESC, vote_count DESC)`, `idx_swarms_cron_sync(status, synced_at ASC)`, `idx_users_lb_total(eligibility_tier, total_cred DESC, id)`, `idx_users_lb_axis` per axis, `idx_sub_swarm_bracket(swarm_id, weight_class, status, primary_metric_value DESC)`, `idx_cred_user_recent(user_id, created_at DESC)`, `idx_notable_featured(is_featured DESC, created_at DESC)`.

---

## 3. OIDC Anti-Cheat & Server-Side Cross-Check (`POST /api/v1/attestations`)

Local `cns verify` receipts prove cooperative workflow discipline, not adversarial execution integrity. Official Duel scores and Ranked Cred are minted **exclusively** via 5 mechanical layers:

1. **RS256 OIDC JWT Verification (Web Crypto, zero heavy deps):** Allow strictly `alg: "RS256"` + non-empty `kid`; cache GitHub JWKS (`https://token.actions.githubusercontent.com/.well-known/jwks`) in `caches.default` (1h TTL, <=1 forced refresh/60s); verify `iss`, `aud == "https://hub.swarmcns.ai"`, `exp`, `nbf`, `now - iat <= 300s`.
2. **Atomic Replay Defense First:** Insert `delivery_key = "oidc:" + jti` into D1 `webhook_deliveries` (`PRIMARY KEY`) inside the atomic transaction before crediting anything. Duplicates return `200 idempotent_replay`; conflicting metrics for an existing `(swarm_id, run_id, commit_sha)` fail closed `409 attestation_conflict`.
3. **Workflow SHA & Runner Lock:** Require `repository_visibility == "public"`, match immutable numeric `repository_id`, pin `job_workflow_sha` against the registered evaluator / official `cns-hub-report` SHA, and require `runner_environment == "github-hosted"` for ranked scores (`self-hosted` is recorded as `unranked_self_hosted` with `0` Cred).
4. **Server-Side GitHub API Cross-Check (Defeats POST-Body Tampering):** Using Hub's read-only GitHub App token, query `api.github.com/repos/{owner}/{repo}/actions/runs/{run_id}` to confirm `status == "completed"`, `conclusion == "success"`, matching `head_sha`, matching `job_workflow_sha`, and (for `official` Duels) verify the uploaded `cns-hub-eval` / `cns-proof-packet` artifact digest directly from GitHub.
5. **Immutable Identity Attribution:** Credit the numeric OIDC `actor_id` / PR author `github_id` verified from GitHub — never trusting self-reported handles in the POST body.

---

## 4. 3-Layer Moderation, Anti-Trap Scanning & Anti-Slop Controls

### 4.1 Maintainer Proof-of-Ownership & Instant Kill-Switch
- A repo can ONLY be listed when `cns/hub.yaml` is committed on the **default branch** (`hub_opt_in: true`) verified via `api.github.com/repos/{owner}/{repo}/contents/cns/hub.yaml?ref={default_branch}` (never forks/PRs).
- Flipping `hub_opt_in: false`, deleting `cns/hub.yaml`, or clicking **Pause / Delist** immediately hides the listing and blocks new `cns hub join` calls.

### 4.2 3-Layer Safety Gate (Zero Untrusted Code Execution on Workers)
- **Layer A — Deterministic Static Scanner:** Fetches `cns/hub.yaml`, `README.md`, `EPIC.md`, card summaries, and trap surfaces (`.gitmodules`, `.gitattributes`, `.vscode/tasks.json`, `.devcontainer/devcontainer.json`, repo `.mcp.json`, `AGENTS.md`/`CLAUDE.md`, `package.json` install hooks, `setup.py`, unexpected tree symlinks `mode == "120000"`) via `api.github.com`. Blocks invisible BiDi/Unicode tag blocks (`U+E0000..U+E007F`), XML fence breakouts, rule-override prompt injections, shell exfiltration patterns (`curl|sh`, `~/.ssh`, `BypassSandbox`), and pins `verified_scan_sha` (pushes to trap surfaces trigger automatic re-scan).
- **Layer B — Zero-Tool Typed AI Policy Classifier (`Workers AI` via AI Gateway):** Fences untrusted text in `<untrusted_hub_listing>` and evaluates 5 hard-deny classes (unauthorized hacking targets, malware/exploits, illegal/harmful acts, spam/scams, and disguised proprietary commercial labor lacking OSI/Fair-Source license). Outputs visible rationale (`PASS`, `NEEDS_EDIT` with checklist, or `ESCALATED_TO_STEWARD`). `>= 3` eligible community abuse reports auto-quarantine a listing pending review.
- **Layer C — Client-Side Mandatory Sandbox:** `cns hub join` defaults to `--sandbox` (`cns_sandbox.py` OCI container, `--cap-drop=ALL`, `--network=none` during untrusted execution, forbidden env scrubbing) with `--unsafe-host-checkout` restricted to interactive human CLI (`HUMAN_ONLY_ESCAPE_TOOLS`).

### 4.3 Anti-Sybil, Anti-Collusion & Anti-Slop Cred Guardrails
- **Account Eligibility:** `probationary` (`<30d` or minimal GitHub history) has `0` vote weight and cannot host/rank; `voter_eligible` (`>=30d` + real public activity) can upvote `Proposed -> Active` (max 10/day); `ranked_eligible` (`>=90d` + activity OR `>=1` attested Cred) can host and rank.
- **4 Trust Tiers:** `official` (1.0× Ranked Duel + Cred) > `verified_oss` (Full Ranked Builder/Skeptic Cred, OSI license + `>=90d` + `>=3` contributors) > `community` (separate low-cap `community_cred` bucket) > `unranked` (`0` Cred).
- **Zero Self-Dealing & Reciprocal Collusion:** Self-owned/self-merged PRs mint `0` Cred. Skeptic Cred requires `skeptic_id != author_id` AND `writer_model_family != auditor_model_family`. Mutual concentration `>60%` over 30d with `<3` counterparties holds Cred for review.
- **Slop Circuit-Breaker:** Maintainer closing a Hub PR with `cns:slop` appends a `slop_penalty` ledger entry, applies a claim cooldown, and suspends `verified_oss` claiming after repeated confirmed flags.
- **Pairwise K-Factor Decay:** Subjective Duel Elo decays `K_eff = K / (1 + pair_matches_30d)` to defeat win-trading.

### 4.4 Zero-Human-Approval Autonomous PR Evaluation & Safe Auto-Merge
No human should have to manually watch or approve incoming player PRs:
1. **Zero-Secret Auto-Eval on Dedicated Challenge Repos (`auto_eval_fork_prs: true`):** Dedicated official Duel/Challenge repos hold **zero repository secrets** and run Stage 1 `pull_request` checks inside `--network=none` containers with read-only `GITHUB_TOKEN`, enabling automatic fork-PR evaluation with zero manual maintainer clicks.
2. **Benchmark / Race Duels (`auto_merge_mode: pr_eval_only`):** Entries are graded, OIDC-attested to `hub.swarmcns.ai`, and ranked live directly from the fork PR without ever needing to be merged into `main`.
3. **Code-a-Bot Ladder Repos (`auto_merge_mode: author_slot_dir`, e.g., `swarm-wars-ctf`):** Mechanical CI verifies that 100% of changed files live exclusively under `bots/<pr_author>/` (zero touches to engine, workflows, tests, or other players' bots, zero symlinks, passes static safety & size caps, passes `Verified by SwarmCNS`). A trusted `workflow_run` GitHub App step then **auto-squash-merges** the bot straight onto the live ladder with zero human approval.
4. **Formal Proof & Scoped Open Swarms (`lean_oracle` / `skeptic_verified`):** Lean 4 swarms auto-merge when `lake build` (`0 sorry`, `0 axiom`) + immutable theorem-statement guard (`approved_base_monotonic`) pass; scoped Open Swarms auto-merge disjoint card PRs once `Verified by SwarmCNS` + Cross-Model Skeptic + zero protected-path touches + blast-radius caps all pass, escalating to a human *only* on exceptions.

### 4.5 4-Oracle Judging, `Provisional → Verified` Falsification Window, External-Solution Radar & Two-Lane Editorial Desk (`S2-05`)
1. **Ironclad `lean4_kernel` Audit:** Beyond `lake build`, `swarmcns/hub-evaluator` runs independent kernel verification (`lean4checker` + `#print axioms`), rejects any axiom outside `{propext, Classical.choice, Quot.sound}` (explicitly banning `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`/`native_decide`, `unsafe`, `@[extern]`, `implemented_by`, and custom `axiom`s), enforces SHA-256 immutability of `ChallengeStatement.lean` + `lakefile.lean` + `lean-toolchain`, and requires every Lean challenge to ship a machine-checked **non-vacuity witness** (`∃ x, Hypotheses x`) *before* publication.
2. **Reproducible Empirical Audit (`empirical_repro`):** Clean-room CI execution from fixed seeds + mandatory negative controls & baseline ablations → hostile Cross-Model Skeptic Panel (`Writer ≠ Auditor`) checking data leakage, test-set contamination, p-hacking, and citation accuracy.
3. **`Provisional → Verified` 7-Day Falsification Window:** Serious `lean4_kernel` and `empirical_repro` wins land first as `provisional` (never blasted publicly on minute 1). Rival Skeptic swarms and human researchers can file reproducible refutations in `provisional_challenges` to win **`+75` Skeptic Cred** (and stop flawed claims). Only claims surviving the window with zero upheld refutations graduate to `verified` and enter `broadcast_queue`.
4. **External-Solution Radar (`resolved_externally` + Lean Auto-Fork):** Community **"Solved Elsewhere?"** reports + weekly Horizon Watcher Cron (checking `erdosproblems.com`, arXiv, Crossref DOI via allowlisted read-only APIs) verify external solutions, award **`+20` Scout Cred** to accurate reporters, transition the challenge to `resolved_externally` with full external author attribution, and offer 1-click **"Spawn Lean 4 Formalization Swarm"** when an open conjecture is solved informally elsewhere.
5. **Two-Lane Editorial Desk:** **Lane 1 (`frontier_curated`)** carries the `Official / Frontier` seal (audited statements, non-vacuity witnesses, locked oracles); **Lane 2 (`community`)** runs automated Layer A static scan + Layer B Editorial AI Review (safety, legality, duplicate/prior-art detection, objective oracle completeness, non-vacuity, anti-commercial-gruntwork) with visible checklists and automatic `Proposed -> Active` promotion at `>=25` eligible upvotes.

---

## 5. Non-Custodial Sponsored Bounties & Edge AppSec

- **Zero-Custody Legal Boundary:** Hub never holds funds, escrow, crypto keys, or tax/KYC PII. `payout_url` must match a strict HTTPS allowlist (`github.com/sponsors/*`, `polar.sh/*`, `console.algora.io/*`, `opencollective.com/*`, `issuehunt.io/*`, or verified sponsor org HTTPS domain — zero URL shorteners, zero raw crypto addresses). Every bounty card displays the mandatory non-custodial disclaimer and generates an immutable **Attribution Receipt** in R2 on verified completion.
- **Edge AppSec Invariants:**
  - GitHub OAuth PKCE (`S256`) requesting **`read:user` only**; `__Host-cns_hub_sid` (`HttpOnly; Secure; SameSite=Lax`); `Origin` + `Sec-Fetch-Site` + `X-Hub-CSRF` + Turnstile siteverify on all human mutations.
  - **Frozen `hubFetch()` SSRF Allowlist:** Worker outbound HTTP may ONLY call `api.github.com`, `token.actions.githubusercontent.com`, `challenges.cloudflare.com`, and read-only citation metadata hosts `export.arxiv.org` and `api.crossref.org` (`redirect: "manual"`, 10s timeout, `<= 2 MiB` cap). Never fetches arbitrary `payout_url` or user-supplied URLs.
  - **Zero-XSS Rendering:** Raw HTML disabled in Markdown AST renderer, zero `innerHTML`/`dangerouslySetInnerHTML`, strict per-request nonce CSP (`img-src 'self' https://avatars.githubusercontent.com`), D1 parameterized `.prepare(...).bind(...)` enforced by CI AST lint.
- **Rate-Limit-Safe Sync:** Cron `*/15 * * * *` batches up to **50 public repos per GitHub GraphQL query** (~1 point/50 repos) or REST `If-None-Match` (`304` = 0 quota) using the read-only GitHub App token, backing off via `message.retry({ delaySeconds })` if `<10%` quota remains.

---

## 6. Local Zero-Mock Verification Pyramid (`swarmcns/swarmcns-hub`)

1. **Unit (`vitest`):** 4-axis Cred math, trust-tier caps, pairwise Elo decay, static prompt-injection/BiDi scanner, URL allowlist, Markdown AST sanitizer.
2. **Real Miniflare Runtime (`@cloudflare/test-server` / `wrangler` + real SQLite D1 + real R2 + real Queues):** Real ephemeral RSA-2048 Web Crypto OIDC JWT matrix (valid, expired, wrong `aud`/`iss`, `alg:none`/`HS256`, replayed `jti`, mismatched SHA, unpinned workflow, `self-hosted` downgrade) + concurrent atomic `DB.batch` invariant tests (`SUM(cred_ledger) == users.total_cred`).
3. **Real-Browser Playwright E2E (`HUB_ENV=test` loopback OAuth/OIDC + Turnstile test keys):** Full flow with `0` console/4xx/5xx errors.
4. **Cloudflare Preview Smoke Gate:** Deploy to isolated `preview` Wrangler environment with separate preview D1/R2 before promoting to `hub.swarmcns.ai`.
