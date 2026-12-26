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
| **Duelist** | Bracket Podium (`1st / 2nd / 3rd` per Weight Class) | `+100 / +60 / +35 × Tier` | Scaled by `min(1, unique_entrants / 5)` |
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

## 4. Season 0 Flagship Lineup (7 Curated Launch Swarms + Code-a-Bot Tournament + `swarmcns/hub-evaluator`)

Every Duel ships with a published **Par Bot** baseline (instant Day-1 single-player opponent!); every Open/Research swarm ships with 20–25 pre-decomposed disjoint-path Ready cards.

### Flagship #0 — Code-a-Bot Tournament Format (`bot_tournament`) & Zero-Throwaway Stage 0 Pilot (`S1-05`)
- **How `bot_tournament` works:** Participants use any IDE/agent swarm to code a self-contained strategy bot (Python, JS/TS, or Rust — obeying strict per-tick CPU & memory limits inside `--network=none` containers). On every verified PR, CI runs a deterministic multi-seed round-robin match against the Par Bot and current ladder bots, computes exact Elo/win-rate standings, and emits a compact JSON match log (`<= 512 KiB`, stored in R2) played back in the Hub's **20-second animated HTML5 `<canvas>` Replay Viewer** with 1-click **`Challenge / Beat This Bot` (`?beat=@handle`)** deep links.
- **Zero-Throwaway Stage 0 Pilot Guarantee:** Pilot #0 (`swarmcns/swarm-wars-ctf`) is **not** a throwaway prototype — it IS Season 0 Swarm #1 using the exact `cns/hub.yaml` manifest and `actions/cns-hub-report/` schema from Day 1. Its lightweight static replay scoreboard serves as the temporary `hub.swarmcns.ai` Phase 0 landing page and is **replaced in-place** when the full Cloudflare Worker (`S3-01`) deploys, ingesting every Pilot #0 commit and OIDC attestation verbatim (zero orphaned sites or duplicate repos).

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

**Pinned Reusable Evaluator (`swarmcns/hub-evaluator`, `Apache-2.0`):** SHA-pinned reusable GitHub Actions workflow (`github-hosted` runners only, `--network=none` container execution, encrypted/external blind holdout injection, deterministic multi-seed `bot_tournament` runner + `<=512 KiB` replay emitter, `approved_base_monotonic` enforcement, secret-scrubbed `cns-hub-eval.json` artifact emission, and OIDC handoff to `actions/cns-hub-report/`).

---

## 5. Autonomous Self-Promoting Distribution & Zero-Babysitting Community Ops (`S3-04`)

SwarmCNS Hub is engineered to **promote and maintain itself** with minimal founder intervention (`<5 min/week`), strictly respecting platform anti-spam rules (zero unsolicited DMs, zero fake accounts/engagement, zero low-value filler posts):

### 5.1 Product-Led Viral Loops (Built Directly Into the Experience)
1. **Watchable 20-Second Bot-vs-Bot Replays + 1200×630 Par-Upset OG Cards:** Every verified Notable Result auto-generates a share-ready replay permalink and stat card (`$0.28 vs $5.00 Par — 18× cheaper`) so players share their own wins on X, Reddit, and Discord.
2. **`?beat=@handle` Deep Links:** Every bot entry and Duel solve includes a 1-click **"Challenge Someone to Beat This"** link opening the Join Drawer pre-targeted against that opponent.
3. **Embeddable Live GitHub Profile Badges:** Auto-themed SVG badges (`/u/<handle>/badge.svg?theme=auto`) turn every participant's GitHub profile into permanent passive inbound traffic.
4. **Native SwarmCNS Funnel Hook (Opt-In, Zero-Nag):** Local `cns ui` Dashboard and `cns hub browse` expose a subtle, dismissible pointer to active public Swarms & Duels so every existing `pip install swarmcns` user naturally discovers the Hub.

### 5.2 Event-Driven Autonomous Broadcast & Grokbot Syndication (`broadcast_queue`)
- Hub emits structured, cryptographically verified broadcast envelopes (`GET /api/v1/broadcasts` + `/feed.atom`) strictly triggered by real verified events (`record_broken`, `efficiency_upset`, `bot_match_of_the_day`, `weekly_duel_kickoff`, `mega_swarm_shipped`).
- **Hard Anti-Spam Rate Caps:** At most **`1` daily highlight** and **`1` weekly digest**; if no real verified milestone occurred, zero posts are emitted.
- **Turnkey Channel Connectors:**
  - **Grokbot / `@swarmcns` X Syndication:** Pulls verified daily highlight packets (factual delta + OG image + replay link + SHA-256 proof link) for scheduled publishing under Owner-configured policy (auto-publish or 1-click approve).
  - **`updates.swarmcns.ai` + GitHub Discussions Weekly Digest:** Automated weekly Cron compiles Top-3 leaderboard movers, wildest efficiency upset, and next featured Duel into an Atom + subscriber digest and pinned `swarmcns/swarmcns` Discussion.

### 5.3 Self-Sustaining Challenge Rotation & Dedicated Private Ops Control Plane (`swarmcns/hub-ops`)
- **Biweekly Auto-Rotation Cron:** Automatically rotates the featured Duel slot by either promoting the `#1` moderated & eligible-upvoted community proposal (`>=25` votes) OR advancing deterministic Season seeds (new `swarm-wars-ctf` map layouts / fresh blind holdout seeds) so the board stays alive with zero manual challenge writing.
- **Dedicated Private Internal SwarmCNS (`swarmcns/hub-ops`, `repo_posture: private_team`):** All internal Hub and community operations run inside a dedicated private SwarmCNS repository (`D-20261226-10`) rather than inside the public `swarmcns/swarmcns-hub` codebase — organizing multi-agent ops across 5 private streams:
  1. **`editorial_frontier`** — AI editorial research drafts, vetted open conjectures, non-vacuity checks, and steward promotion queue.
  2. **`moderation_escalations`** — `support_public_quarantined` abuse reports, collusion/anti-cheat investigations, `cns:slop` patterns, and Cred clawback reviews (kept strictly private to prevent evasion playbooks and protect reporter PII).
  3. **`broadcast_and_horizon`** — Grokbot/`@swarmcns` syndication logs, weekly `updates.swarmcns.ai` digest drafts, and Horizon Watcher external-solution leads.
  4. **`sponsor_bounty_crm`** — Non-custodial sponsor verification, partner OSS maintainer onboarding, and bounty coordination.
  5. **`sre_cloudflare_ops`** — Cloudflare Workers/D1/R2 alerts, rate-limit tuning, and incident runbooks.
- **Strict One-Way `PRIV-06` Boundary:** `swarmcns/hub-ops` references public `swarmcns/swarmcns-hub` and publishes only sanitized public outputs (approved featured challenges, redacted transparency summaries, weekly digests) — zero private ops data, PII, or anti-cheat heuristics ever enter public Git.
