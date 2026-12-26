# 065_000_HUB — Master Orchestration: SwarmCNS Hub (`hub.swarmcns.ai`) & Swarm Duels Community Registry

**Epic:** `EPIC_065_HUB`  
**Status:** Planned (Design & 4-Specialist Adversarial Crucible Complete — Ready for Implementation)  
**Target Surface:** `https://hub.swarmcns.ai` (Cloudflare Workers + Workers Static Assets + D1 + R2 + Queues + Workers AI/AI Gateway + Turnstile) + SwarmCNS Core/Edge Protocol & CLI (`v2.10.0`+)  
**Child Specifications:**
- [065_001_HUB_PROTOCOL_CLI_AND_OIDC_BRIDGE.md](065_001_HUB_PROTOCOL_CLI_AND_OIDC_BRIDGE.md) — Declarative `cns/hub.yaml`, Zero-Network Core Gates, SSRF-Pinned CLI (`cns hub` / `cns join --hub`), Apache-2.0 Two-Stage OIDC CI Reporter, & Lean 4 `#90–#93` (`S1-01`..`S1-04`)
- [065_002_HUB_CLOUDFLARE_EDGE_AND_SECURITY.md](065_002_HUB_CLOUDFLARE_EDGE_AND_SECURITY.md) — Cloudflare Edge Architecture (`swarmcns/swarmcns-hub`), Normalized D1 Schema, GitHub OAuth PKCE & OIDC Server-Side Cross-Check, 3-Layer Moderation, 4-Tier Anti-Cheat/Anti-Slop Cred Ledger, & Non-Custodial Bounties (`S2-01`..`S2-04`)
- [065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md](065_003_HUB_UX_GAME_MECHANICS_AND_SEASON_ZERO.md) — `/office-hours` Premise & Scope, Navy & Coral UI Blueprint, Code-a-Bot Tournament Replay Arena, 4-Axis Cred & Weight Classes, Viral OpenGraph Highlights, Autonomous Self-Promoting Distribution & Community Ops Engine, Zero-Throwaway Stage 0 Pilot, & Season 0 Flagship 7-Swarm Launch Pack (`S1-05`, `S3-01`..`S3-04`)

**Live Execution State:** `_cns/STATE.md`, `_cns/work/`, `_cns/DECISIONS.md`, `_cns/generated/LEDGER.md`, `_cns/generated/DAG.md`

---

## 1. Objective & Product Vision

**SwarmCNS Hub (`hub.swarmcns.ai`)** is the open, free, zero-friction **community registry and competitive arena** for live, joinable SwarmCNS swarms.

- **Core Reframe (Not a Social Network):** Hub is a **verifiable scoreboard, cryptographic proof gallery, and 1-command launcher**. Coding, PR review, and live agent coordination stay in GitHub and developers' own IDEs (`cns join`, `refs/cns/*`). Hub indexes `Verified by SwarmCNS` SHA-256 Proof Packets, blind holdout verdicts, and FinOps telemetry into discoverable, spectator-worthy artifacts.
- **Two-Tier Content Architecture (Buzz Arena + Serious Frontier & Catalyst):**
  - **The Arena — Swarm Duels & Wars (Top-of-Funnel Buzz):** Head-to-head & free-for-all races — including **Code-a-Bot Tournaments (`bot_tournament`)** where swarms write strategy bots that battle in deterministic round-robin brackets with watchable 20-second animated browser replays — pitting participants' multi-IDE/multi-model rigs against published **Par Bot** baselines across 4 weight classes (*Open*, *Efficiency `$/solve`*, *Local/Open-Weight*, *Bot Bracket*).
  - **The Frontier — Serious Science, Open Conjectures, Continuous Bounds & Catalyst Builds:** Long-horizon Lean 4 formalizations & open math/science problems, **Continuous Optimization Frontiers** (beat-the-best-known-bound math/engineering targets that never expire), **"Fill a Gap in the World" Catalyst Requests (`catalyst`)** that ignite missing open-source public goods, and verified Open Builds / Bug Hunts protected against AI slop PRs.
- **4-Oracle Mechanical Judging & `Provisional → Verified` Credibility Gate (`D-20261226-09`):** Every challenge declares an explicit Verification Oracle (`lean4_kernel` with SHA-256 locked statement + strict 3-axiom allowlist banning `native_decide`/`sorryAx`/custom axioms + mandatory pre-publication non-vacuity witness; `deterministic_sandbox`; `empirical_repro` clean-room CI + hostile Skeptic panel; or `oss_catalyst`). Serious scientific/mathematical breakthroughs enter a **7-day `Provisional` Public Falsification Window** before graduating to `Verified`, paired with an **External-Solution Radar (`resolved_externally` + Scout Cred + 1-click Auto-Fork of informal proofs into Lean 4 Formalization Swarms)** and a **Two-Lane Editorial Desk** (Curated Frontier + Automated Community/Catalyst).
- **Open, Free Community Commons + Non-Custodial Sponsored Bounties:** `$0` to browse, join, propose, or compete. Sponsors can optionally attach non-custodial bounties pointing to external payout rails (GitHub Sponsors, Polar, Algora, Open Collective); Hub provides verifiable attribution receipts and **never** custodies funds, escrow, or KYC/tax PII.

---

## 2. Adversarial Crucible Synthesis & Round-2 Resolutions

Before locking this epic, a 4-specialist read-only Adversarial Crucible evaluated the design across Protocol/SwarmCNS (`Lens 1`), Cloudflare Edge/Data (`Lens 2`), Red-Team Defensive Security (`Lens 3`), and Product/UX/Game Mechanics (`Lens 4`). Five cross-lens tensions were resolved into binding architectural decisions:

1. **Repo Placement & Clean Core Boundary (Unanimous `Lens 1 + Lens 2`):**
   - **Keep `swarmcns/swarmcns` 100% pure Python zero-dep:** Only the protocol schema (`docs/schemas/hub-protocol-v1.schema.json`), offline gates (`framework/cns_hub.py`), opt-in SSRF-pinned CLI client (`framework/cns_hub_client.py`), Thin-Repo allowlist (`framework/cns_trust.py`), Lean 4 `#90–#93` + TLA+ model, and Apache-2.0 CI Edge reporter (`actions/cns-hub-report/`) live in `swarmcns/swarmcns`.
   - **Host the Cloudflare Web/API app in a dedicated companion repo (`swarmcns/swarmcns-hub`):** Prevents Node/TypeScript/Wrangler lockfiles from polluting PyPI wheels or triggering the 7-job Python CI matrix, decouples Cloudflare Worker/D1 deploy cadence from SwarmCNS PyPI releases, and turns `swarmcns/swarmcns-hub` itself into **Swarm #1** dogfooding Thin-Repo `cns init` + `Verified by SwarmCNS`.
2. **Orthogonal `mode` vs. `bounty` Taxonomy (`Lens 1 + Lens 4` + `D-20261226-09`):**
   - Canonical `mode` enum: `duel | open_build | research | bug_hunt | game_jam | catalyst` (6 values, plus optional `continuous_frontier: true` flag for unbounded optimization targets).
   - Sponsored bounties are an orthogonal optional metadata block (`has_bounty` + `bounties` table) applicable to *any* mode.
3. **Canonical 4 Weight Classes & Trust Separation (`Lens 4 + Lens 1 + Lens 3`):**
   - Canonical `weight_class` enum: `open | efficiency | local_open_weight | bot_bracket`.
   - Strict separation between **`eval_trust`** (`ci_oidc_verified` vs. `unranked_local`) and **`telemetry_trust`** (`runner_metered` vs. `no_net_sandbox_attested` vs. `self_reported_local`). Local `cns verify` receipts alone **never** mint Ranked Cred or official Duel scores.
4. **Defeating OIDC POST-Body Tampering & Zero-KV Replay Protection (`Lens 3 + Lens 2`):**
   - Two-stage fork-safe CI (`pull_request` untrusted run uploads sanitized artifacts → `workflow_run` on default branch with zero fork checkout mints GitHub Actions OIDC JWT `aud: https://hub.swarmcns.ai`).
   - Hub Worker verifies RS256 JWKS, pins `job_workflow_sha` and `runner_environment == "github-hosted"` for ranked scores, **cross-checks the run & artifact digest server-side via its read-only GitHub App token against `api.github.com`**, and stores `oidc:<jti>` in D1 `webhook_deliveries` (`PRIMARY KEY`) atomically inside `env.DB.batch([...])` (zero KV eventual-consistency races, zero KV write caps).
5. **10-Second 4-Axis Cred + 4-Tier Anti-Farming Rules (`Lens 4 + Lens 3 + Lens 2`):**
   - Human-readable 4-axis Cred (`Duelist + Builder + Skeptic + Host`, with confirmed Skeptic defect catches paying `9×` rubber-stamping) backed by 4 Trust Tiers (`official | verified_oss | community | unranked`), zero self-dealing, independent cross-model Skeptic requirement, reciprocal-collusion detection, slop circuit-breaker (`cns:slop`), per-repo monthly caps, and an append-only D1 `cred_ledger` with `revokes_entry_id`.

---

## 3. Repository, Licensing & Cloudflare Topology

| Component | Repository | License | Deployment / Distribution |
| :--- | :--- | :--- | :--- |
| **SwarmCNS Core Hub Protocol, Gates & CLI** (`framework/cns_hub.py`, `framework/cns_hub_client.py`, `formal/lean/CnsFormal/Hub*.lean`) | `swarmcns/swarmcns` | `FSL-1.1-Apache-2.0` | PyPI `swarmcns` (`pip install swarmcns`) — strictly opt-in network only on `cns hub` / `cns join --hub` |
| **SwarmCNS Edge Hub CI Reporter** (`actions/cns-hub-report/`, `examples/ci/cns-hub-report.yml`, opt-in `hub-attest` in `actions/cns-proof-check/`) | `swarmcns/swarmcns` | `Apache-2.0` | GitHub Actions (`uses: swarmcns/swarmcns/actions/cns-hub-report@<sha>`) |
| **Hosted Hub Service & Web UI** (`https://hub.swarmcns.ai`) | `swarmcns/swarmcns-hub` *(companion repo)* | `Apache-2.0` *(approved `D-20261226-05`)* | Cloudflare Workers + Workers Static Assets + D1 + R2 + Queues + Cron + Workers AI/AI Gateway + Turnstile on existing `swarmcns.ai` zone (`2105c3625e087223473f38753e784f2d`), est. `$0–$5/mo` |
| **Pinned Reusable Duel Evaluator** | `swarmcns/hub-evaluator` *(companion repo)* | `Apache-2.0` | SHA-pinned reusable GitHub Actions workflow (`--network=none` container, `lean4checker`/3-axiom audit, blind holdout & `bot_tournament` grading) |
| **Internal Hub Management SwarmCNS** | `swarmcns/hub-ops` *(private companion repo, `repo_posture: private_team`)* | Private internal | Dedicated SwarmCNS ops control plane for Editorial AI, Grokbot syndication, Horizon Watcher, `support_public_quarantined` abuse/collusion/clawback triage, Sponsor CRM, and Cloudflare SRE (strict one-way `PRIV-06` Private → sanitized Public boundary) |

---

## 4. Wave & DAG Architecture (15 Cards — 5 Stages, Zero File Collisions)

| Stage / Wave | Cards | Target Repo | Parallelism & Dependency Flow |
| :--- | :--- | :--- | :--- |
| **Wave 0 / Marquee Duel** | `S1-05` | `swarmcns/swarm-wars-ctf` | Marquee Season 0 Duel #0 (`swarm-wars-ctf` Code-a-Bot Tournament using real `cns/hub.yaml` + deterministic round-robin CI + animated 20s HTML5 replay viewer, built alongside the full system per `D-20261226-07`) |
| **Wave 1A (Core Protocol)** | `S1-01` | `swarmcns/swarmcns` | Protocol JSON schema (6 modes incl. `catalyst`, 4 Verification Oracles, `lean_audit` 3-axiom/lock/non-vacuity block, `bot_tournament`, `auto_merge_mode`, `external_refs`), `cns/hub.yaml` Thin-Repo allowlist (`cns_trust.py`), pure offline `framework/cns_hub.py`, Lean 4 `#90–#94` |
| **Wave 1B (CLI, CI & Companion Bootstrap)** | `S1-02`, `S1-03`, `S2-01` | `swarmcns` + `swarmcns-hub` | 3 parallel tracks after `S1-01`: `S1-02` (SSRF client + `cns hub` / `cns join --hub --sandbox`), `S1-03` (`Apache-2.0` `actions/cns-hub-report/`), `S2-01` (`swarmcns/swarmcns-hub` `Apache-2.0` bootstrap, `wrangler.jsonc`, D1 `0001_init.sql` 15 tables, Miniflare harness) |
| **Wave 1C (Core Invariants & Edge Auth/OIDC)** | `S1-04`, `S2-02` | `swarmcns` + `swarmcns-hub` | 2 parallel tracks: `S1-04` (`CnsHubCredLedger.tla`, AST ratchets, Handbook #51, `<cns-progress-map>` micro-bar, Knowledge sync); `S2-02` (GitHub OAuth PKCE, CSRF/Turnstile, `hubFetch()` allowlist incl. arXiv/Crossref, RS256 OIDC + server-side artifact cross-check) |
| **Wave 2 (Moderation, Cred & Rigorous Judging)** | `S2-03`, `S2-04`, `S2-05` | `swarmcns/swarmcns-hub` | 3 parallel tracks after `S2-02`: `S2-03` (3-layer moderation, `Proposed -> Active` voting, Cron/Queue 50-repo GraphQL sync, non-custodial bounties); `S2-04` (append-only 4-axis Cred ledger, trust tiers, anti-slop/collusion/pairwise-Elo, Notable Results detector); `S2-05` (4-Oracle Judging Engine incl. `lean4_kernel` 3-axiom/lock/non-vacuity & `empirical_repro` Skeptic panel, 7-day `Provisional -> Verified` falsification window, External-Solution Radar `resolved_externally` + Scout Cred + Lean auto-fork, Two-Lane Editorial Desk) |
| **Wave 3 (Web UI, Highlights, Season 0 & Auto-Growth)** | `S3-01`, `S3-02`, `S3-03`, `S3-04` | `swarmcns-hub`, `hub-evaluator`, `hub-ops` | `S3-01` (`hub.swarmcns.ai` Navy & Coral UI, Code-a-Bot HTML5 Replay Viewer, Oracle/Provisional/Catalyst views, Solved-Elsewhere modal & Join Drawer) → `S3-02` (1200×630 OG PNG/SVG cards, GitHub README SVG badge, `?beat=@handle` deep links, Atom feed) → `S3-04` (Autonomous Broadcast Feed, Grokbot/`@swarmcns`/`updates.swarmcns.ai` syndication, biweekly auto-rotation, Horizon Watcher & `swarmcns/hub-ops` private SwarmCNS bootstrap); parallel `S3-03` (`swarmcns/hub-evaluator` incl. `lean4checker`/axiom audit + remaining Season 0 flagship swarms with Par Bots) |
| **Wave 4 (Verification & Full-System Launch Gate)** | `S4-01` | Cross-repo | Full zero-mock verification (Pytest, Lean `#90–#94`, TLA+, Vitest/Miniflare RS256 OIDC + 4-Oracle matrix, Playwright real-browser QA), Cold Cross-Model `@verifier` (`0 P0/P1/P2`), approval-gated Cloudflare + GitHub App provisioning, full-system Season 0 launch |

---

## 5. Standing Invariants & External Action Gates

1. **Zero-Network Core Default:** Normal local `cns` commands perform zero outbound network calls; only explicit `cns hub ...` / `cns join --hub ...` invoke `framework/cns_hub_client.py` (which uses stdlib HTTPS pinned via `_PinnedSSRFHTTPSHandler`).
2. **Sandbox-First Untrusted Join:** `cns hub join <slug>` defaults to `--sandbox` (`cns_sandbox.py` OCI container + `cns_trust.verify_repo_security()`). `--unsafe-host-checkout` requires interactive human consent and is registered in `HUMAN_ONLY_ESCAPE_TOOLS`.
3. **Zero-Custody Bounty Boundary:** Hub never holds funds, escrow, bank/crypto details, or KYC/tax PII; `payout_url` is allowlisted HTTPS only and carries the mandatory non-custodial disclaimer.
4. **No Autonomous External Provisioning:** Creating new GitHub repos (`swarmcns/swarmcns-hub`, `swarmcns/hub-evaluator`, private `swarmcns/hub-ops`, Season 0 challenge repos), registering the GitHub OAuth/App, and provisioning Cloudflare Workers/D1/R2/Queues/Turnstile/DNS on `swarmcns.ai` all require explicit Project Owner approval before execution.
5. **No Autonomous Push:** Respect `push_policy: no_push` on `swarmcns/swarmcns`; push only when release/gate approval is explicitly granted.
