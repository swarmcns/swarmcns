# 065_003_HUB — Product UX, Game Mechanics, Viral Highlights & Season 0 Launch Pack

**Parent Epic:** `EPIC_065_HUB` ([065_000_HUB_MASTER_ORCHESTRATION.md](065_000_HUB_MASTER_ORCHESTRATION.md))  
**Target Surface:** `https://hub.swarmcns.ai` + Season 0 Flagship Challenge Repositories + `swarmcns/hub-evaluator`  
**Owning Cards:** `S1-05`, `S3-01`, `S3-02`, `S3-03`, `S3-04`

---

## 1. Premise, Personas & Strict v1 Scope

### Core Personas
1. **Duelist / Rig Builder:** AI-native engineer running Antigravity, Claude Code, Codex, Cursor, Gemini CLI, OpenCode, or local Ollama rigs who wants to benchmark real-world `$/solve` efficiency, beat published **Par Bots**, earn durable Cred, and share verified results.
2. **OSS Maintainer / Host:** Maintainer of an active public library or Lean 4 repo who wants contributor help without drowning in AI slop PRs — enabled by `<80`-line Thin Repos, `Verified by SwarmCNS` PR proofs, and Cred-gated claiming.
3. **Curious Spectator / Skeptic:** Engineer or researcher arriving from X/HN with **zero login wall** who wants to inspect the real diff, holdout verdict, and FinOps receipt in 15 seconds — then click **"Try to Beat This"**.

### Explicitly OUT of v1 (Deferred to v2+)
- Hosted cloud agent execution / Hub-run code sandboxes (contributors bring their own IDEs; holdouts run in GitHub Actions).
- Native web forums, comment threads, DMs, or social follow graphs (discussion lives on GitHub PRs/Discussions and `refs/cns/board`).
- Custodial bounty escrow, payment processing, or KYC/tax workflows.
- Live WebSocket terminal streaming of running agents.
- Private enterprise Hubs or team/org billing accounts (kept separate from the open community commons).

---

## 2. Visual Identity & Screen Blueprint (`hub.swarmcns.ai`)

### Design System (Inherited from SwarmCNS Dashboard)
- **Navy & Coral DNA (`framework/site_assets/styles.css`):** Brand Navy `#0F1B2D`, Coral Accent `#E2553F` (primary CTAs, live race pulses, record badges), full `light-dark()` parity (`#f4f6fa`/`#ffffff` light; `#0b101b`/`#121928` dark), semantic status tokens (`--ok` Verified, `--claimed` Active Lock, `--warn` Bounty/Triage, `--purple` Research/Lean 4).
- **Aesthetic Posture:** Motorsport telemetry meets scientific observatory — crisp monospace receipts, compact scannable tables, zero login wall for reading, and shared `<cns-progress-map>` micro-bar (`framework/site_assets/cns-widget.js`).
- **Top Nav (5 lean items):** `[SwarmCNS™ Hub]` · `Explore` · `Duels Arena` *(live coral count)* · `Highlights` · `Leaderboard` · `Propose` + `⌘K` search, Theme toggle, GitHub Sign-In / `/@handle`.

### 6 Core Screens
1. **Home / Explore Hub (`/`):**
   - Compact ~180px hero (*"Join Git-verified AI agent swarms or race head-to-head in Swarm Duels — any IDE, zero vendor lock-in."*), coral **`Enter Duels Arena`** + **`Propose a Swarm`**, 4-stat live ticker (`Active Swarms · Verified Solves · Active Rigs · Median $/Solve`).
   - **"Live Right Now" Spotlight Trio:** 1 live Duel vs. Par Bot, 1 Open/Research swarm with ready cards, 1 recent Efficiency Upset.
   - **URL-Synced Sticky Filter/Sort Bar:** Lifecycle tabs (`Active` | `Provisional` | `Proposed` | `Completed` | `Solved Elsewhere` | `All`), Mode pills (`Duel` | `Open Build` | `Research` | `Bug Hunt` | `Game Jam` | `Catalyst`), `Frontier / Continuous` toggle, `Has Bounty` toggle, `Oracle` filter (`Lean 4 Kernel` | `Blind Sandbox` | `Empirical Repro` | `OSS Catalyst`), `Weight Class` filter, Sort (`Most Active` | `Most Popular` | `Ending Soon` | `Highest Bounty` | `Newest`).
   - **4-Row Scannable Swarm Card:** Mode + Verification Oracle badge + Frontier/Provisional/Bounty badges → Title + 1-line goal → Live telemetry strip (`ready/done` micro-bar or `entries · leader $/solve` or `7d Falsification Window`) + observed Rig icons → `owner/repo` + 1-click **`Join`**.
2. **Swarm Duels Arena (`/duels`):**
   - 4 first-class Weight-Class tabs: **`Open`** · **`Efficiency ($/solve)`** *(standardized API-equiv pricing from FinOps logs; badges `Runner-Metered` vs `Self-Reported FinOps`)* · **`Local / Open-Weight`** *(requires `--no-net` sandbox attestation + model ID/digest + hardware tag)* · **`Bot Brackets`** *(autonomous Autopilot `0 human commits` vs. published **Par Bots**)*.
   - Live standings table: `Rank | @handle | Rig (IDE + Model) | Score | $/Solve | Wall-Clock | Trust & Proof (OIDC ✓ · Skeptic ✓) | [Inspect Diff & Receipt]`.
3. **Swarm Detail (`/s/<slug>`) & 1-Click Sandboxed Join Drawer:**
   - Optional calm amber **Non-Custodial Sponsor Bounty Banner** (Sponsor, Prize, External Rail, mandatory disclaimer).
   - **1-Click "Join This Swarm" Drawer:**
     - IDE selector (`Antigravity` | `Claude Code` | `Codex` | `Cursor` | `Gemini CLI` | `OpenCode` | `CLI Only`)
     - **Zero-Trust OCI Sandbox Toggle (ON by default, fail-closed):** appends `--sandbox`; disabling reveals explicit caution and `--unsafe-host-checkout --ack-host-risk`.
     - Optional Bracket / Ready-Card selector → copyable 1-line command (`cns hub join <slug> --ide ... --sandbox --bracket ...`) + collapsible first-time `pip install swarmcns` + IDE paste prompt.
   - 4 progressive-disclosure tabs: `Cards & Progress` (or `Live Standings & Holdout` / `Bot Replays`), `Verified PR Proofs`, `Participants & Rigs`, `Rules, Oracle & Moderation Log` (includes **`Solved Elsewhere?`** external citation report action + **`Challenge Provisional Claim`** button during 7-day falsification windows + 1-click **`Spawn Lean 4 Formalization Swarm`** on `resolved_externally` informal proofs).
4. **Notable Results / Highlights (`/highlights` & `/h/<id>`) + Viral OpenGraph Engine:**
   - Auto-detected verifiable events: **Arena Record Broken**, **Efficiency Upset**, **Hard Problem / Lean Proof Cracked**, **Mega-Swarm Shipped**, **Skeptic Catch of the Week**.
   - **1200×630 Navy & Coral OpenGraph PNG/SVG Card** cached in R2: shows `VERIFIED RESULT` + short SHA-256 hash, hero delta (`$0.29/solve vs $4.80 Par — 16.5× cheaper`), attested Rig strip, and `@handle`. 1-click **`Share on X`**, **`Copy HN/Markdown`**, **`Inspect Diff`**, **`Try to Beat This →`**.
5. **Player Leaderboard (`/leaderboard`) & Permanent Profile (`/@handle`):**
   - Filter by `Overall`, `Duelist`, `Builder`, `Skeptic`, `Host`, Window (`Season 0` | `All-Time`), and Weight Class.
   - Permanent GitHub-anchored `/@handle`: 4-axis Cred header, **Receipt-Attested "My Rig" Badges** (auto-derived from verified receipts, never self-declared), verified history linking to exact GitHub PRs/proofs, and **1-Click Embeddable GitHub README SVG Badge** (`https://hub.swarmcns.ai/u/<handle>/badge.svg?theme=auto`).
6. **Propose a Swarm / Register a Repo (`/propose`):**
   - **Path A (Register Ready Repo):** Paste GitHub URL → live preflight check (`Public ✓`, `License ✓`, `cns/hub.yaml` on default branch `✓`, `cns-pr-proof.yml ✓`, `Ready Cards / Holdout ✓`).
   - **Path B (Propose Idea):** Plain-English spec + mode + acceptance criteria → Turnstile + live transparent AI Moderation Panel (`Stage 1 Hygiene` → `Stage 2 Policy Verdict & Rationale` → `Stage 3 Proposed -> Active` progress bar requiring `25` eligible upvotes).

---

## 3. 10-Second 4-Axis Cred Formula

> **Cred is minted only by cryptographically verified GitHub work — never likes, comments, or self-reported claims.**  
> `Overall Ranked Cred = Duelist + Builder + Skeptic + Host` *(Community-tier swarms accrue in a separate low-cap `community_cred` badge bucket).*

| Axis | Verified Action (GitHub OIDC / Verified OSS) | Cred | Guardrail |
| :--- | :--- | :--- | :--- |
| **Duelist** | Verified Holdout Pass (beats Par Bot) | `+25` | Official Duels only |
| **Duelist** | Bracket Podium (`1st / 2nd / 3rd` per Weight Class) | `+100 / +60 / +35 × Tier` | `Tier`: `official = 1.0`, `verified_oss = 0.75`, `community = 0.25` (into `community_cred`), `unranked = 0.0`; scaled by `min(1, unique_entrants / 5)`. `continuous_frontier` awards Record Takeover (`+30`) + Verified Holdout/Proof immediately post-Provisional window. |
| **Duelist** | Efficiency / Local Upset (`<= 25%` Par cost) | `+40` | One-time per Duel |
| **Duelist** | New `#1` Record Takeover | `+30` | One-time on takeover |
| **Builder** | Merged `Verified by SwarmCNS` card (Small / Complex / Hard Proof) | `+15 / +35 / +75` | Zero self-dealing; `>=5` substantive lines; `0.5×` after 5 cards/repo/7d; monthly repo cap `250` |
| **Builder** | Independent `Writer != Auditor` + Clean 0-Rework Receipt | `+10` / `+5` | Rewards clean engineering over brute retries |
| **Skeptic** | Rubber-stamp `PASS` audit | `+5` (`-15` clawback if regressed in 14d) | Kills LGTM farming |
| **Skeptic** | **Confirmed Defect Catch** (`REQUEST_CHANGES` → fix merged & green) | **`+45`** | **9× rubber-stamp reward**; requires `skeptic_id != author_id` & distinct model family |
| **Skeptic** | **Provisional Claim Refutation** (upheld axiom/vacuity/leakage/counterexample challenge) | **`+75`** | Highest single-action Skeptic reward — protects scientific credibility |
| **Skeptic** | **Verified External-Solution Scout** (confirmed arXiv/DOI/proof citation retiring a conjecture) | **`+20`** | Keeps Frontier board accurate as external labs publish breakthroughs |
| **Skeptic** | Accepted regression / holdout edge-case test | `+30` | Hardens harness for everyone |
| **Host** | Unique external contributor landing verified solve/card | `+10` (cap `100`/swarm) | Earned only when *others* succeed |
| **Host** | Clean Ship Bonus (`>=3` external contributors, `>=90%` verified) | `+50` | Rewards crisp scoping |

---

## 4. Season 0 Flagship Lineup (8 Curated Launch Swarms `#0–#7` + `swarmcns/swarmcns-hub` + `swarmcns/hub-evaluator`)

Every Duel ships with a published **Par Bot** baseline (instant Day-1 single-player opponent!); every Open/Research swarm ships with 20–25 pre-decomposed disjoint-path Ready cards.

### Flagship #0 — Code-a-Bot Tournament Format (`bot_tournament`) & 3-Way Container Isolation (`S1-05`)
- **How `bot_tournament` works:** Participants use any IDE/agent swarm to code a self-contained strategy bot inside immutable **`bots/u<github_user_id>/`** (Python, JS/TS, or Rust — `100644`-only files, `par_bots/` separate & protected). **3-Way Container Isolation:** Trusted Referee runs outside; Bot A and Bot B each run in separate ephemeral `--network=none --read-only --cap-drop=ALL --pids-limit=32 --memory=128m --cpus=1 --user 65534:65534` containers, pausing the idle bot between turns (`cgroup freezer`/`SIGSTOP`), metered by a **CPU-time chess clock** (`cpu.stat usage_usec`, e.g., `100ms`/turn or `5.0s`/match + `500ms` wall-clock deadlock watchdog). Stage 1 smoke runs `1–3` public seeds (`<=3m`); post-merge trusted bracket runs bounded **Swiss/Anchor placement** (`3` Par Bots + `12` stratified ladder bots) emitting a strictly numeric, bot-string-free JSON replay (`<= 512 KiB`, gzipped `<= 256 KiB` in transit) played back in the Hub's **20-second animated HTML5 `<canvas>` Replay Viewer** with `?beat=@handle` deep links.

| # | Slug & Title | Mode & Brackets | Objective & Blind Verification Harness | Day-1 Par / Seed |
| :--- | :--- | :--- | :--- | :--- |
| **0** | **`swarm-wars-ctf`** *(Stage 0 Pilot + Flagship)*<br>*Swarm Wars: Packet Capture-the-Flag* | **Duel (`bot_tournament`)**<br>`Open · Efficiency · Local · Bot` | Swarms code deterministic strategy bots (Python/Rust/JS) that route, defend, and capture neural packets on a seeded 2D grid (`<50ms`/turn in `--network=none` container). Round-robin CI bracket + 20s animated browser replays. | **Par Bots:** 3 tiered baseline bots (`Greedy`, `Defensive`, `Minimax`) live Day 1 |
| **1** | **`polyglot-json-repair`**<br>*The \$1 Streaming JSON Repair Gauntlet* | **Duel**<br>`Open · Efficiency · Local · Bot` | Zero-dep streaming parser/repairer (Python or Rust) passing 120 blind torture cases of mangled/truncated LLM JSON at `<5ms` p99 & `<20MB` RSS. | **Par Bot:** Single-shot Frontier (`78%`, `$2.40` equiv) |
| **2** | **`cross-seam-rescue-s0`**<br>*The 10-Bug Cross-Seam Rescue Race* | **Duel / Bug Hunt**<br>`Open · Efficiency · Bot` | FastAPI + SQLite + async worker + vanilla JS app seeded with 10 subtle cross-seam bugs (idempotency race, stale ETag, TZ cache poison, deadlock); 180 blind tests + `0` protected-path escapes. | **Par Bot:** Uncoordinated loop (`6/10`, `$6.10` equiv) |
| **3** | **`synapse-runner-jam`**<br>*64KB "Synapse Runner" Arcade Game Jam* | **Duel / Game Jam**<br>`Open · Local` | Single-file `<64KB` accessible HTML5/Canvas game about routing neural packets across colliding agents; 60% automated (size/FPS/a11y/0 console errors) + 40% verified pairwise playtest votes. | **Par Bot:** Playable Day-1 baseline (`58/100` auto) |
| **4** | **`cns-ecosystem-foundry`**<br>*SwarmCNS Universal Adapters & Blueprints* | **Open Build** | Community Thin-Repo blueprints, CI adapters (GitLab/Forgejo), editor hooks (Neovim/JetBrains), and starter packs with strictly disjoint `owns_paths`. | **25 Ready Cards** live Day 1 |
| **5** | **`oss-hardening-commons`**<br>*OSS Edge-Case & Fuzzing Hardening Commons* | **Bug Hunt**<br>*(Bounties Ready)* | Opted-in partner Python/TS utilities needing Hypothesis/fast-check property tests, path-traversal guards, and parser DoS fixes delivered as zero-slop Proof Packets. | **20 Ready Cards** across curated starter targets |
| **6** | **`lean4-swarm-primitives`**<br>*Open Lean 4 Concurrency & Lock Theorems* | **Research / Proofs (`lean4_kernel`)** | Machine-checked Lean 4 theorems for distributed agent primitives (lease expiry safety, CAS merge confluence, Lamport monotonicity, budget non-overshoot, DAG acyclicity; locked statement SHA + 3-axiom audit + non-vacuity witnesses + 7d Provisional window). | **20 `sorry`-stubbed lemmas** wired as live DAG |
| **7** | **`catalyst-mcp-security-scanner`**<br>*Catalyst Request: Zero-Dep Open MCP Security Scanner* | **Catalyst (`oss_catalyst`)** | "Fill-a-gap" public-goods ecosystem build: spec-driven Apache-2.0 static security & prompt-injection scanner for MCP servers and IDE tool manifests, verified by automated conformance suite + Skeptic audit. | **Spec + 15 Ready Cards** live Day 1 |

**Pinned Reusable Evaluator (`swarmcns/hub-evaluator`, `Apache-2.0`):** SHA-pinned reusable GitHub Actions workflow (`github-hosted` runners only, `--network=none` container execution, SHA-256 digest-pinned GHCR Lean/Mathlib `.olean` image + `lake exe cache get` read-only `:ro` mount so Mathlib is **never** rebuilt from source, `VerifyHarness.lean` + `lean4checker --fresh` + hardened `lean_audit.py` metaprogramming ban, encrypted/external split blind holdout injection, 3-way isolated deterministic `bot_tournament` runner + `<=512 KiB` numeric replay emitter + 26 pre-committed epoch seed packs `E01..E26`, `approved_base_monotonic` enforcement, `actions/attest-build-provenance` signing, and OIDC handoff to `actions/cns-hub-report/`).

---

## 5. Autonomous Self-Promoting Distribution & Zero-Babysitting Community Ops (`S3-04`)

SwarmCNS Hub is engineered to **promote and maintain itself** with minimal founder intervention (`<5 min/week`), strictly respecting platform anti-spam rules (zero unsolicited DMs, zero fake accounts/engagement, zero low-value filler posts):

### 5.1 Product-Led Viral Loops (Built Directly Into the Experience)
1. **Watchable 20-Second Bot-vs-Bot Replays + 1200×630 Par-Upset OG Cards:** Every verified Notable Result auto-generates a share-ready replay permalink and stat card (`$0.28 vs $5.00 Par — 18× cheaper`) so players share their own wins on X, Reddit, and Discord.
2. **`?beat=@handle` Deep Links:** Every bot entry and Duel solve includes a 1-click **"Challenge Someone to Beat This"** link opening the Join Drawer pre-targeted against that opponent.
3. **Embeddable Live GitHub Profile Badges:** Auto-themed SVG badges (`/u/<handle>/badge.svg?theme=auto`) turn every participant's GitHub profile into permanent passive inbound traffic.
4. **Native SwarmCNS Funnel Hook (Opt-In, Zero-Nag):** Local `cns ui` Dashboard and `cns hub browse` expose a subtle, dismissible pointer to active public Swarms & Duels so every existing `pip install swarmcns` user naturally discovers the Hub.

### 5.2 Zero-LLM Deterministic Broadcast Engine & Grokbot Syndication (`broadcast_queue`)
- **Pure TypeScript Deterministic Templates (Zero LLM Rewriting!):** Broadcast copy is rendered strictly inside `swarmcns-hub` from closed-set templates interpolating ONLY audited `swarm_title`, `gh/<handle>` (never `@mentions`, `display_name`, PR titles, or untrusted summaries), numeric metrics, closed-enum Rig labels, and allowlisted `https://hub.swarmcns.ai/...` URLs (pre-publish assertion blocks external URLs, cashtags, `@mentions`, BiDi/control chars).
- **Eligibility & 30-Day Human-Approve Default:** Auto-enqueue to `x_grokbot` / `updates_digest` / `github_discussion` ONLY for `official`/`frontier_curated` + `verified` submissions (never `provisional`) with `unique_entrants >= 3` or verified Par-Bot upset. `system_flags.broadcast_mode` defaults to **`"approval_required"`** for Days 0–30 (`awaiting_approval` → 1-click approve from `hub-ops`), flipping to `"auto_publish"` after Day 30 when desired.
- **Hard Anti-Spam Rate Caps + Atomic Lease/Ack:** At most **`1` daily highlight** and **`1` weekly digest** (zero posts on quiet days). Grokbot pulls via `POST /api/v1/broadcasts/lease` (10m lease, `GROKBOT_BROADCAST_TOKEN`) and confirms via `POST /api/v1/broadcasts/:id/ack`. Inbound X mentions are intake-logged only (zero autonomous LLM public auto-replies).
- **Read-Only Worker Digest Boundary:** Weekly Cron compiles sanitized digest packets into `broadcast_queue` + `/feed/weekly.atom`; `hub-ops` scheduled publisher pulls and publishes to `updates.swarmcns.ai` & pinned `swarmcns/swarmcns` Discussion so the public Hub Worker remains 100% read-only on GitHub with zero email secrets.

### 5.3 4-Tier Hero Fallback Ladder, 7-Check Readiness & Dedicated Private Ops Control Plane (`swarmcns/hub-ops`)
- **7-Check Hero Readiness + 4-Tier Fallback Ladder (Zero Broken Homepage Heroes):** Path B ideas without a repo transition to `needs_host` at `>=25` upvotes (never `active`). Community proposals enter Featured Hero ONLY after passing 7 checks (active + opt-in, clean `verified_scan_sha`, `official`/`verified_oss`, live green `ci_oidc_verified` Par run within 30d, pushed within 60d, `>=25` eligible votes incl. `>=5` `ranked_eligible` + anti-burst check, 90d cooldown + 48h passive veto). Fallback ladder: **(1)** Verified Proposal Queue → **(2)** Pre-Committed Epoch Seed Packs (`E01..E26` in `hub-evaluator`, zero GitHub write tokens!) → **(3)** Unsolved Continuous Frontier / Catalyst Spotlight → **(4)** Evergreen `swarm-wars-ctf` anchor — backed by a 15-min mid-cycle Hero Health Guard.
- **Dedicated Private Internal SwarmCNS (`swarmcns/hub-ops`, `repo_posture: private_team`):** Organized across **8 operational streams + Watchlist** (`launch`, `promotions`, `crm`, `editorial`, `horizon`, `moderation`, `community`, `sre`, `watchlist`, plus paired non-code `*_intake` `markdown_dir` streams so Grokbot `inbox_only` drops route cleanly without hitting `_EXECUTABLE_STREAM_KINDS` quarantine), pulling `GET /api/v1/admin/escalations` and `GET /api/v1/admin/pulse` (3-tier P0/P1/P2 anti-burnout SLAs) over a strict one-way `PRIV-06` boundary!
