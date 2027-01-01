<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — The Central Nervous System for AI Coding Agents](docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Fair Source, Git-native Central Nervous System for AI agents

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

Say *"card this in your CNS"* in any AI agent — **SwarmCNS™ (`CNS`)** (`pip install swarmcns`, CLI: `cns` / `swarmcns`) captures your decisions, open risks, and active work quietly in plain Git files so you get an **instant `<= 20`-line `/recap`**, **vacation-proof continuity**, and **Anti-YOLO decision briefs** — alongside collision-proof multi-agent coordination across Claude Code, Codex, Antigravity, Cursor, and teams. Your models and IDEs are the **brains**; SwarmCNS is the **Central Nervous System** connecting them with zero cloud server, zero database, and zero mandatory API keys.

[Quick Start](QUICKSTART.md) · [60s Disposable Trial](instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [Installation & Plugins](docs/INSTALLATION.md) · [CLI Reference](docs/CLI_REFERENCE.md) · [Dashboard Tour](docs/DASHBOARD_TOUR.md) · [Platform Map](docs/PLATFORM_ARCHITECTURE_MAP.md) · [Comparison Matrix](docs/COMPARISON_MATRIX.md) · [Handbooks (62 Guides)](docs/handbooks/README.md) · [FAQ (129 Q&A)](docs/FAQ.md) · [Security](SECURITY.md) · [Verification](docs/VERIFICATION.md)

**Follow us on X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star, register & support:** **[Star on GitHub](https://github.com/swarmcns/swarmcns)** · **[Explore Hub](https://hub.swarmcns.ai)** · **[♥ Sponsor](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Announcements Atom](https://updates.swarmcns.ai/feed.atom) · [Releases Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Languages: 🇺🇸 **English** · 🇨🇳 [简体中文](docs/i18n/README.zh-CN.md) · 🇯🇵 [日本語](docs/i18n/README.ja.md) · 🇰🇷 [한국어](docs/i18n/README.ko.md) · 🇪🇸 [Español](docs/i18n/README.es.md) · 🇧🇷 [Português](docs/i18n/README.pt-BR.md) · 🇩🇪 [Deutsch](docs/i18n/README.de.md) · 🇫🇷 [Français](docs/i18n/README.fr.md)* *(Dashboard UI supports **14 languages** incl. Arabic & Hebrew RTL)*

*AI coding agents: read [`llms.txt`](llms.txt) for a complete 1-shot platform map.*

---

## Live Dashboard & Visual Tour

Launch the local, zero-CDN Dashboard (`cns ui` or `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` for the bundled **Demo Project**) — featuring **`v2.19.1` Live-Now Dashboard Focus (`5m`–`24h` window), Two-Way Chat ↔ Board Owner Decisions, Autonomous Runtime Scale Adaptation & Historical Micro-Swarm Estimates**, **`v2.19.0` Multi-Repo Self-Org & Pre-Action Routing, Universal `cns session title`, Upgrade-Safe `.cns/rules/*.md` & Declarative Hooks, Unified Owner Attention Hub & Instant Searchable Settings**, **`v2.18.0` Zero-Cost Scale & Workload Advisor, Opt-In Autopilot Micro-Swarm Routing, Plugin SPI v1.4, Hub v1.3 Schema Mirror & Reactive Board Subloop**, **`v2.17.0` Opt-In Micro-Swarm Bulk Inference, Declarative Communication Topologies, Stable Replica KV Prefix-Cache Affinity & Native Herdr v2 Integration**, **`v2.16.1` HTTP MCP 100×+ Performance, Viewer-Isolated Caching & Bounded Batch Card Creation (`cns_new_cards_batch`)**, **`v2.16.0` Cross-CNS Transfer & Federated Links SPI + 100% Live-Exported Lean 4 Parity**, **`v2.15.1` Stream-Aware GraphRAG Recall, Federated Enclave Recall & Opt-In CRDT Hebbian Sync**, **`v2.15.0` Plugin SPI (Standing Streams, External Event Triggers, DMZ Inbound Webhooks & Compacted Promotion)**, **`v2.14.4` Configurable Epic Size Warnings**, **`v2.14.3` Human-Readable Exception Triage, Chat Explain-This & Pop-Out Hardening**, **`v2.14.0` Adaptive Orchestration & Pod Recovery**, **Mission Lenses**, the **Hebbian Memory Graph**, **Pending Action Approvals**, and the **Live Progress Map** (**Subway**, **Grid**, and **Gantt** views) alongside **Repository Purpose**, **Scaling & Pods**, and **A2A / Composition** controls across **14 languages** (including Arabic & Hebrew RTL):

![SwarmCNS Live Dashboard Overview](docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-board.png" alt="Board & Swarms Live Coordination">
      <br><b>Board &amp; Swarms</b> — Live multi-IDE sessions, file reservations, team roster, and threaded handoffs.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-kanban.png" alt="Kanban & Card Actions">
      <br><b>Kanban &amp; Card Actions</b> — Drag-to-prioritize queues, file-scope locks, and live card actions.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-knowledge.png" alt="Hebbian Memory Graph & GraphRAG Recall">
      <br><b>Hebbian Memory Graph &amp; Recall</b> — HiDPI 2D Canvas graph with edge-strength heat, filter pills, and 1-click <code>Run cns recall</code>.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-approvals.png" alt="Pending Action Approvals & Policy Gate">
      <br><b>Pending Action Approvals &amp; Policy Gate</b> — Default-deny <code>action_policy.yaml</code> review queue with single-use human approval tokens.
    </td>
  </tr>
</table>

See 20+ screenshots and multi-window walkthroughs in the **[Dashboard Tour (`docs/DASHBOARD_TOUR.md`)](docs/DASHBOARD_TOUR.md)**.

---

## Why SwarmCNS Exists

Built-in agent swarms inside Claude Code, Codex, Antigravity, and Cursor are ephemeral and trapped inside a single chat. Like a biological **Central Nervous System**, SwarmCNS connects every agent and tool through four layers — **Shared Memory** (Git-versioned work, decisions, and local GraphRAG recall), **Live Nerves** (cross-IDE coordination, file locks, and external bot intake), **`$0` Safety Reflexes** (human-owned rules, stall breakers, and a `<= 5s` kill switch), and **Opt-In Orchestration** (teams, panels, and Autopilot when you want them).

Together, they solve the seven real pain points of multi-agent work:

- **Context rot & session amnesia:** Chat resets wipe decisions and history — SwarmCNS keeps decisions, work history, and local GraphRAG recall right in Git so new sessions pick up without re-explaining everything.
- **Colliding agents & branch drift:** Parallel sessions silently overwrite each other's files — atomic card claims, file-ownership locks, and isolated Git worktrees stop collisions before merge conflicts happen.
- **"Fake done" claims:** Agents declare victory without running tests — SwarmCNS binds completed work to tamper-evident test receipts, blind holdout checks, and optional cross-model review.
- **Runaway spend & silent loops:** Unsupervised agents burn tokens repeating broken edits — retry breakers, spend caps, and stall watchdogs stop waste automatically.
- **Cloud & vendor lock-in:** Hosted factories trap your state behind SaaS subscriptions — SwarmCNS runs locally in plain Git files with zero cloud server, zero database, and zero mandatory API keys.
- **Blind external bots:** Email, social, CRM, and support bots work without shared context — SwarmCNS funnels external intake into quarantined triage streams with clean handoffs.
- **Missing human guardrails:** Autonomous tools need hard stops — SwarmCNS enforces a human-owned AI Constitution, strict local privacy boundaries, and a `<= 5s` global kill switch.

Compare SwarmCNS side-by-side with hosted factories, harnesses, and frameworks in the **[Comparison Matrix (`docs/COMPARISON_MATRIX.md`)](docs/COMPARISON_MATRIX.md)**.

---

## Breakthrough Capabilities

- **Zero-Ceremony `/recap`, Anti-YOLO Decision Briefs & Cross-Session Finder:** Come back after a break, a context reset, or a week away and reload full context in under 15 seconds with `/recap` or `cns recap` — a strict `<= 20`-line brief across Goal, Key Decisions & Settled Battles, Open Questions & Risks, Artifacts Touched, and Exact Next Move. High-stakes Owner Attention items include deterministic **Anti-YOLO blast-radius flags** (`secrets`, `prod_deploy`, `destructive_delete`, `public_visibility`, `iam_auth`, `billing_spend`, `schema_migration`, `external_comms`) with structured options and a custom 3rd-option reply. Ask *"which chat did I do X in?"* with `<50ms` local privacy-partitioned FTS5 search (`cns find-session`) ([Human `/recap` & Anti-YOLO Briefs Handbook](docs/handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)).
- **SwarmCNS™ Hub & Open Swarm Duels (`https://hub.swarmcns.ai`):** Publish any public SwarmCNS repository with an opt-in `cns/hub.yaml` manifest to join open collaborative swarms, bug hunts, Lean 4 proof races, and bot-vs-bot Swarm Duels — ranked strictly through GitHub Actions OIDC + Sigstore Artifact Attestations with zero vendor lock-in ([SwarmCNS Hub Handbook](docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).
- **Repo-as-Carrier Thin Repos, Auto `refs/cns/*` Sync & Zero-Diff `cns join`:** Connect any Git repository with a `<80`-line Apache-2.0 declarative footprint and zero vendored Python (`--vendor` remains opt-in for air-gapped repos). Automatic cross-machine `refs/cns/*` sync coordinates file-ownership locks and live boards with graceful fork read-only fallback, and consent-first `cns join` brings a second laptop into the swarm with zero tracked-file diff ([Thin-Repo & Swarm Join Handbook](docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Cross-IDE Metaswarms Across Devices & Teams (in Plain Git):** Run Claude Code, Codex, Antigravity, Cursor, Gemini CLI, and OpenClaw together — on one laptop, across multiple machines, or across a distributed team — with zero cloud server or database. Ambient peer discovery, `<200ms` preflight coherence checks, file-ownership locks, linked Git worktrees, and signed Git refs keep parallel agents coordinated without merge collisions ([Local Metaswarm Handbook](docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Multi-User Admin Handbook](docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Cryptographic PR Verification (`Verified by SwarmCNS`) & Cross-Model Review:** End "fake done" and rubber-stamped AI pull requests. Every completed task carries a tamper-evident SHA-256 test receipt bound to the exact files edited, optional `Writer != Auditor` cross-model review so a model never grades its own code, blind holdout checks, and a 5-line GitHub Action that blocks unverified or scope-creeping PRs before merge ([PR Proof & Trust Handbook](docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Cross-Model Verification Handbook](docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Time-Travel Rewind, Negative Memory & Causal Decision Rollback:** Recover cleanly when an agent gets stuck or an architectural choice turns out wrong. `cns rewind` rolls back failed attempts while saving structured "Negative Memory" so the next agent does not repeat the same mistake, and Causal Decision Rollback unwinds dependent work safely without overwriting human commits ([Worktree & `cns rewind` Handbook](docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Autonomous Lifecycle Handbook](docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Zero-Cost Git Memory, Hebbian GraphRAG Recall & Freshness Checks:** Never lose architectural context when a chat resets. SwarmCNS versions your decisions, specs, and team know-how directly in Git, indexes them locally with self-strengthening Hebbian GraphRAG recall (`cns recall`) that learns which fixes and design paths actually prove useful over time (visualizable live with edge-strength heat coloring in Dashboard **Graphs → Hebbian Memory**), and verifies whether exported docs are still backed by current decisions via `cns resolve` — with zero vector-DB fees ([Knowledge Factory Handbook](docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Dashboard Tour](docs/DASHBOARD_TOUR.md)).
- **Zero-Drop Follow-On Ledger & Multi-Stream Background Chains:** Stop losing follow-up tasks and open decisions in chat scrollback. SwarmCNS automatically harvests and tracks durable follow-ons across chats, Dashboard, MCP, and Autopilot (`cns followon`), and lets one orchestrator run sequential multi-stream background chains (`cns chain`) without manual prompt babysitting ([Autonomous Lifecycle Handbook](docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Program Orchestrator Handbook](docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Constitutional Autopilot, Composable Workflows, Teams & Dialectical Panels (Opt-In):** Use lightweight Git cards with zero ceremony when coding solo, then turn on autonomous orchestration only when you want it. Graduate to bounded multi-wave Autopilot (self-healing retry loops, spend caps, `$0` self-housekeeping, and a human-owned AI Constitution) alongside reusable pure-YAML workflows, specialist teams with human seats, and multi-round dialectical review panels that break hard design or debugging deadlocks ([Workflows, Teams & Panels Handbook](docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Breakthrough Discovery Handbook](docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Pluggable Storage Backends & Multi-Silo Isolation:** Start with zero-setup plain Git Markdown, or connect external companion repos, local SQLite databases, or custom storage plugins when teams need strict data boundaries. Public roadmaps, founder-private notes, and department silos coexist cleanly inside one workspace — with automatic visibility isolation across CLI, Dashboard, search, and MCP so restricted data never leaks ([Storage Substrate Guide](docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Mathematically Verified Guardrails & `$0.00` Scale Simulation:** Most agent tools rely on prompts to stay safe; SwarmCNS enforces safety mechanically. Critical locks, privacy boundaries, human `/recap` & Anti-YOLO briefs, scale advisories, autopilot micro-swarm routing, unread-HOLD barriers, portfolio extension isolation, cross-CNS federation/transfer gates, micro-swarm dispatch, communication topologies, replica cache affinity, Kubernetes deploy gates, action policies, rollover quotas, pod failover, inbound webhooks, and budget halts are backed by **131 Lean 4 proof modules** (`0 sorry`, live-exported from Python), **30 TLA+ concurrency models**, **34 `$0` Sim-Lab scenarios**, and a built-in **`$0.00` `cns sim-scale`** suite verified across `100 → 1,000 → 10,000` agents plus chaos fuzzing ([Verification & Proofs](docs/VERIFICATION.md) · [Formal Verification Handbook](docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **Portable Single-Namespace Kubernetes Installer:** Run SwarmCNS inside any standard Kubernetes cluster (EKS, AKS, GKE, k3s, kind, or OpenShift) with a cloud-agnostic Helm chart, offline `cns deploy` renderer/auditor, out-of-band read-only secret bootstrap, bundled or TLS-enforced external Postgres, and zero cluster-wide permissions or DNS lock-in ([Kubernetes Deployment Handbook](docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)).
- **Empirical FinOps, Role-Stack Bake-Offs & Zero-Noise Upstream Drift Radar:** Know which models actually deliver value instead of guessing. Compare models by real cost per verified card (with prompt-cache hit ratios and rework tracking), run head-to-head role-stack bake-offs (`cns bakeoff`), route tasks across 12 LLM providers with hard USD caps, and opt into zero-noise monitoring for breaking CLI, protocol, or SDK drift (`cns upstream`) ([Control Room & FinOps Handbook](docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Upstream Drift Radar Handbook](docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Beyond Coding — Company Ops, Knowledge Bases, Bot Fleets & Scientific Swarms:** SwarmCNS works on non-code repositories too. Run CRM pipelines, email and support triage, social/community monitors, personal or company knowledge bases, and dry-run-by-default OpenAPI tools in quarantined streams — or enable opt-in modules for Lean 4 theorem-proving swarms, AutoResearch experiment ratchets, and structured theory tracking ([External Bots Handbook](docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & Business Ops Handbook](docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Experiments & AutoResearch Handbook](docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **14-Language Offline Dashboard, Terminal Control Room & Native MCP/ACP:** Supervise your entire fleet in a fast, zero-CDN local Dashboard (14 languages including Arabic & Hebrew RTL, Kanban, Subway Map, Knowledge Graph, and live peer conflict resolver) or terminal control room (`cns top`), and connect any IDE or agent framework through least-privilege MCP and ACP ([Dashboard Tour](docs/DASHBOARD_TOUR.md) · [Chief of Staff MCP Handbook](docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Opt-In Micro-Swarms, Communication Topologies & Replica Cache Affinity:** Run high-concurrency bursts of small-model tasks (`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`) with `$0` dry-run estimates first, strict JSON schemas, and unconditional `<untrusted_micro_swarm>` quarantine even in solo mode. Constrain noisy boards with declarative YAML topologies (`peer_to_peer_groups` chord bridges, `hierarchical`, `debate`, `relay`) enforcing host-bound roles, send/char/model budgets, and human-owner overrides. Keep self-hosted `vLLM`, `SGLang`, and `llama.cpp` KV prefix caches warm via deterministic Jump Consistent Hash affinity (`cns models pool`) with DNS-rebinding IP pinning and local-only private-LAN opt-in — alongside the native Herdr v2 cockpit mod (`plugins/herdr-swarmcns/`) ([Micro-Swarms & Topologies Handbook](docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Worktree Race & Herdr Handbook](docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)).
- **Local-First Privacy, Zero-Trust Sandboxing & Fair Source Freedom:** Built for real production and commercial repositories from day one. Four privacy postures keep private strategy, PII, and secrets out of public Git; untrusted contributors run inside hardened OCI sandboxes; and Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) keeps SwarmCNS **100% free internally** from solo builders to enterprises ([SECURITY.md](SECURITY.md) · [Plain-English Licensing Guide](docs/LICENSING.md)).

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-mission-lens.png" alt="Mission Lenses & Lean 4 Proof-Solving Frontier">
      <br><b>Mission Lenses &amp; Proof-Solving Frontier</b> — Import-Depth Scrubber, zoomable Proof-Search Tree, pulsing live nodes, and Epistemic Marks.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-purpose-wizard.png" alt="Repository Purpose Setup Wizard">
      <br><b>Repository Purpose Setup Wizard</b> — Tailor Coding, Lean 4, Research, and Ops modules, lenses, and blind review in one click.
    </td>
  </tr>
</table>

---

## Scaling from 1 to 10,000 Agents

SwarmCNS scales progressively so small repositories never pay a complexity tax — keeping plain Git Markdown as the default while unlocking indexed local pools, a Shared Cortex blackboard, speculative merge trains, and federated multi-pod mirrors as your fleet grows (full guide: **[Hyperscale Swarms Handbook](docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**).

| Tier | Mode | Fleet Size | Verified Architecture & `$0.00` Receipt Metrics |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(default)* | `1–20` agents | Plain Markdown, zero SQLite imports, zero daemons, priority-preserving board rollover, `epic:` routing, and lazy worktree ports. |
| **Tier 1** | `git_indexed` *(opt-in)* | `20–1,000` agents | `O_APPEND` card shards + pooled 3-DB WAL (`state`/`leases`/`board`), Segment Radix Trie leases, **Shared Cortex** (`<10ms` Hebbian recall), and speculative `O(log B)` `cns merge-train`. **`100` OS procs:** `17.24ms` p99 steady (`54.36ms` spike) vs `382.23ms` plain (`0` double-claims, `0` lost criticals, `0` corrupt). **`1,000` virtual:** `0.395ms` card p95, `0.083ms` page p95, `7/8` merge-train landed, `0` leaks. |
| **Tier 2** | `federated_refs` *(multi-pod)* | `1,000–10,000+` agents | Multi-pod bare mirrors (`reftable` + `commit-graph` + `midx`), open SPIs (`LeaseProviderSPI`, `BoardTransportSPI`, `CortexSyncSPI`), 5-tier trees (`max_escalation_depth = 4`), tiered `Squad → Area → main` merge trains, and Fleet Heatmap. **`10,000` slope:** `cpu_slope=0.900`, `mem_slope=0.965`, `0.053ms` trie p99, `87` root tokens, `0` leaks. |

Every release is checked with **`$0.00` `cns sim-scale --tier all --chaos`** (`4/4` chaos checks PASS: multi-`SIGKILL` + index rebuild, `60s` clock-skew grace, corrupt JSONL tail truncation, and `100×` CAS herd) and a live **3-container Git 2.47.3 `reftable` Docker E2E** (`0.768s` cross-pod Cortex delta sync lag, competing `race:2` auto-supersede, `O(log B)` merge train, and zero cross-scope leaks).

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-pods-scaling.png" alt="Scaling & Hyperscale Pods Planner">
      <br><b>Hyperscale Pod Planner &amp; Lifecycle</b> — Automatic Tier 0/1/2 topology sizing, overlap-minimizing epic partitioning, and non-destructive drain/collapse.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-a2a-models.png" alt="A2A Protocol Bridge & Multi-Lab Model Composition">
      <br><b>A2A Bridge &amp; Multi-Lab Composition</b> — Loopback A2A agent card plus 4-step cross-lab model presets with per-scope egress guardrails.
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub & Open Swarm Duels

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)** is the free, open community directory of live joinable SwarmCNS repositories spanning competitive **Duels**, **Open Builds**, **Research**, **Bug Hunts**, **Game Jams**, and **Catalyst** builds — ranked strictly through cryptographic proof instead of self-reported screenshots ([SwarmCNS Hub Handbook](docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).

- **4-Oracle OIDC + Sigstore Judging:** Local receipts stay unranked telemetry; official rankings and four-axis Cred are minted only by fork-safe GitHub Actions OIDC runs verified against GitHub Artifact Attestations (`lean4_kernel`, `deterministic_sandbox`, `empirical_repro`, `oss_catalyst`).
- **Sharded Cloudflare Workers/D1 Edge Scale (`v1.2.0`):** Tested at **1,000-agent edge scale** with `N=16` D1 `counter_shards` (`11.79ms` p95 keyset leaderboard, `9.35ms` FTS5 search), split sync/OG Queues with DLQs, and edge caching.
- **64-PR Batched Merkle Heats & 2-of-3 Federated Quorum:** RFC 8785 JCS + SHA-256 Merkle batch attestations cut GitHub API usage **`128×`** (`2` API calls per `64`-PR heat vs `256`), paired with Web Crypto 2-of-3 federated quorum promotion (`Ed25519`/`ES256`/`RS256`).
- **Predictable Cost Controls & `/admin`:** Configurable **`$200/mo` spend guardrails** with `$50/$100/$150/$200` progressive alert thresholds, soft-then-hard rate guards, and a 7-tab `/admin` Control Plane.

---

## 60-Second Disposable Repo Trial (Zero Risk)

Try zero-ceremony capture, instant `/recap`, and Anti-YOLO decision briefs in a throwaway temp folder — then delete it with zero trace in your real repos or IDE settings ([Disposable 60s Trial Prompt](instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)):

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys for RS256 cutover" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

---

## Quick Start (60 Seconds)

Requires **Git** and **Python 3.10+** (`PyYAML`) on macOS or Linux.

```sh
# 1. Install the SwarmCNS CLI & MCP server from PyPI
pip install swarmcns

# 2. Thin-Repo init (<80 lines, zero vendored Python; add --vendor for air-gapped repos)
cns init --repo .

# 3. Create an epic, then create, claim, verify with real tests, and release a work card
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. On a second laptop: consent-first, zero-diff join (automatic refs/cns/* sync + fork read-only fallback)
cns join
cns board tail

# 5. Open the live local Dashboard (loopback 127.0.0.1 only)
cns ui
```

Or paste the **[Get Started Prompt](instructions/GET_STARTED_PROMPT.md)** into any coding agent (or try an isolated copy first with the **[Dry Run Prompt](instructions/DRY_RUN_PROMPT.md)**). See **[QUICKSTART.md](QUICKSTART.md)** and **[docs/INSTALLATION.md](docs/INSTALLATION.md)** for full setup, IDE plugins, and safe upgrades.

**Works with:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · and any MCP or ACP client.

---

## Ways to Use SwarmCNS

**Lightweight core by default** — start with simple Git cards and turn on cross-model review, specialist teams, workflows, or Autopilot only when your project needs them:

- **Solo Builder:** Keep decisions, work history, linked worktrees, and `cns rewind` Negative Memory in Git so solo sessions never lose context across chat resets ([User Guide](docs/USER_GUIDE.md) · [Worktree & `cns rewind` Handbook](docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)).
- **Multi-IDE Metaswarm:** Run multiple coding IDEs and parallel chats on one repository with atomic file locks, live handoff boards, and zero-trust sandboxing ([Local Metaswarm Handbook](docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Security Model](SECURITY.md)).
- **Teams, Workflows & Review Panels (Opt-In):** Add ready-made agent teams, read-only specialist personas, multi-round dialectical review panels, and pure-YAML reusable workflows ([Workflows, Teams, Personas & Panels Handbook](docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)).
- **External Bot Hub (Beyond Coding):** Route email bridges, social watchers, CRM pipelines, and support alerts into quarantined triage queues so bots collaborate safely without direct repo write access ([External Bots Handbook](docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Inbox & Email Bridge Handbook](docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)).
- **Opt-In Autopilot & `$0` Self-Housekeeping:** Graduate safely across Autonomy Levels 0–5 under a human-owned AI Constitution, budget caps, and a `<= 5s` kill switch — or test-drive everything offline at `$0` in the **[Advanced Test Lab](examples/advanced-test-lab/README.md)** ([Autonomous Project Lifecycle Handbook](docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).

### Choose Your Autonomy Level (Levels 0–5)

| Level | Mode | How You Start | Key Guardrails |
| :--- | :--- | :--- | :--- |
| **0–1** | **Solo Git Memory & Guided Queue** | `cns new` → `claim` → `verify` → `release` | Zero ceremony, atomic file locks, SHA-256 test receipts |
| **2** | **Coordinated Swarms, Teams & Panels** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | Disjoint file-ownership locks, read-only reviewer personas, human checkpoints |
| **3–4** | **Autopilot Canary & Bounded Multi-Wave** | `/cns-autopilot dry-run` → `start --once` | Isolated worktrees, spend caps, cross-model verification, `<= 5s` kill switch |
| **5** | **Reflex-Driven Continuous Autopilot** | `cns reflex eval` + `cns service install` | Human-owned AI Constitution, decision rollback, hard human approval boundaries |

---

## Platform Capabilities at a Glance

| Capability | What SwarmCNS Gives You | Deep Dive |
| :--- | :--- | :--- |
| **Formally Verified & Stress-Tested** | **131 Lean 4 proof modules** (`1,124` public / `1,328` total theorems, `0 sorry`, `0 axiom`, live-exported from Python), **30 TLA+ concurrency models** (`65` configs), **34 `$0` Sim-Lab scenarios**, `<1s` static safety ratchets, **`$0.00` `cns sim-scale`** (`100 → 1,000 → 10,000` agents + adaptive chaos), and live 3-container Git 2.47.3 `reftable` Docker E2E. | [docs/VERIFICATION.md](docs/VERIFICATION.md) · [Formal Verification Handbook](docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Native MCP, ACP & A2A Server** | Zero-dependency `stdio` and local HTTP MCP server exposing **`97` tools across `8` least-privilege profiles** (compact `20`-tool `core` default, `7`-tool `primitives` lead profile, scoped `14`-tool `cloud_worker` profile, read-only `cns_recap` & `cns_attention_summary`, `full`-only `cns_micro_swarm_run`) with `allowed_profiles` guidance on denied known tools, viewer-isolated caching (`<50ms` warm reads/search), bounded batch card creation (`cns_new_cards_batch`), 1-command `cns mcp setup`, `16` IDE/client presets, **`9` zero-dep agent framework adapters**, native `cns acp serve`, and loopback **`cns a2a serve`** JSON-RPC 2.0 bridge. | [Chief of Staff MCP Handbook](docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A & Universal Interop Handbook](docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **Official IDE Plugins & Safe Upgrades** | Non-conflicting install across **10 IDE ecosystems** with native `/cns*` slash commands, on-demand skills (`0` always-on context bloat), bloat linting via `cns ship-check`, and `<5s` non-destructive `--upgrade`. | [docs/INSTALLATION.md](docs/INSTALLATION.md) · [IDE Plugins Handbook](docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Local GraphRAG Recall & Fast Search** | Local `0o600` SQLite FTS5 + 2-hop graph recall (`cns recall`), instant card search (`cns find`), and cross-session lookup (`cns find-session`) with strict privacy partitioning between public and private workspaces. | [Knowledge Factory Handbook](docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Recall Handbook](docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Composable Modules, Blueprints & Storage Backends** | Zero-dependency core (`PyYAML` + Python stdlib), pluggable Git/SQLite/plugin storage backends, encrypted S3/R2 replica sync (`cns replica`), portable single-namespace Kubernetes installer (`cns deploy`), `8` opt-in domain modules (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), reusable YAML blueprints, and **62 Operational Handbooks**. | [Platform Map](docs/PLATFORM_ARCHITECTURE_MAP.md) · [62 Handbooks](docs/handbooks/README.md) |

---

## What's New in `v2.19.1`

- **Live-Now Dashboard Focus & Two-Way Chat ↔ Board Decision Parity (`v2.19.1`):** Overview opens directly on live and recently active epics with a compact **5m / 30m / 1h / 3h / 24h** time-window controller (keeping older untouched open epics separate under **Open Epics**), honest **Jump to Now** target scrolling, active-first Kanban/Board ordering, inline **Reply / Drop / Discuss in Chat** right inside the Owner Attention drawer, automatic `[CNS OWNER DECISIONS]` chat surfacing in IDE hooks, and `cns gc --shipped --apply` auto-flushing of shipped/expired decisions ([Dashboard Tour](docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](CHANGELOG.md#2191--2026-12-31)).
- **Autonomous Runtime Scale Adaptation & Historical Micro-Swarm Estimates (`v2.19.1`):** Automatically applies safe local ephemeral topology overlays (zero tracked Git diffs, 2-tick hysteresis), loopback replica KV-cache affinity, and `$0` micro-swarm dry-run previews (`auto_adapt_mode: "safe_local"`), adds historical average-output cost estimates alongside worst-case bounds, tightens presence liveness to 30m, and adds a permanent Screenshot Freshness Gate — backed by **131 Lean 4 modules (`1,124` public / `1,328` total theorems, `0 sorry`)**, **30 TLA+ models (`65` configs)**, **34 `$0` Sim-Lab scenarios**, **3,947 UI keys × 14 locales**, **62 handbooks**, and **129 FAQs** ([docs/VERIFICATION.md](docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](CHANGELOG.md#2191--2026-12-31)).
- **Rollout & Security Fixes (`v2.19.1`):** Fixes `owner` `@all` broadcast under `cns/topology.yaml`, prevents `ERR_SHARED_RUNTIME_BUSY` false positives on maintenance `HOLD` posts, adds `cns doctor --fix-stale-versions`, and eliminates `gitleaks` entropy false positives across vendored downstream repos ([`CHANGELOG.md#2191--2026-12-31`](CHANGELOG.md#2191--2026-12-31)).

### Recent Releases

- **Neutral Multi-Repo Self-Org, Session Titles, Modular Rules/Hooks, Unified Owner Attention Hub & Instant Searchable Settings (`v2.19.0`):** Added 4-mode solo-to-fleet self-organization (`cns portfolio presence`, `SharedRuntimeLock`, `cns ambient route-check`), loopback-only `cns session title` across 13 clients, upgrade-safe `.cns/rules/*.md` and 6-event `cns/cns_hooks.yaml`, 5-category `cns attention` + read-only `cns_attention_summary` MCP (`96` tools, `core=20` frozen), and `<30ms` searchable accordion Settings with `[[CNS_NAV:...]]` chat deep-links ([Self-Org, Hooks & Attention Handbook](docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](CHANGELOG.md#2190--2026-12-31)).

- **Zero-Cost Scale Advisor, Autopilot Micro-Swarms, Plugin SPI `v1.4` & Reactive Board Subloop (`v2.18.0`):** Added offline read-only threshold hints (`cns hints`, `DOC-25`, hidden-when-empty Overview banner), opt-in Autopilot `micro_swarm` step routing with kill-switch preemption and quarantine, Python `>=3.10` runtime pinning with portfolio-scoped tabs and hard-locked POST CSRF, Hub `v1.3` preset/rubric mirroring, sub-second `kqueue`/`inotify` board wake watchers, and pre-push Unread-HOLD checks (exit `12`) ([Micro-Swarms, Topologies & Cache Affinity Handbook](docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](CHANGELOG.md#2180--2026-12-30)).

- **Micro-Swarms, Topologies, Replica Cache Affinity & Herdr v2 (`v2.17.0`):** Added dry-run-first small-model bursts with unconditional `<untrusted_micro_swarm>` quarantine (`cns micro-swarm`), declarative per-role YAML communication topologies (`cns topology`), deterministic Jump Consistent Hash KV prefix-cache affinity (`cns models pool`) with DNS-rebinding IP pinning, native Herdr v2 cockpit mod, Handbook `#57` & `#58`, `ProfileDeniedError` `allowed_profiles` hints, and solo-TTY owner done-card re-seal support ([Micro-Swarms, Topologies & Cache Affinity Handbook](docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2170--2026-12-30`](CHANGELOG.md#2170--2026-12-30)).

- **Out-of-Repo Local Git Hook Trust Pins, Top-Level Plugin Admin Tabs & Canary Hardening (`v2.14.1`):** Adds content-addressed SHA-256 local `.git/hooks/*` approvals (`cns trust approve-hook` / `revoke-hook`, `0o600` `~/.cns/trusted/git_hooks.json`), top-level declarative Dashboard plugin admin tabs, and hardened Upstream Drift Canary and CI timing budgets ([`CHANGELOG.md#2141--2026-12-28`](CHANGELOG.md#2141--2026-12-28)).

- **Adaptive Intelligence, Self-Optimizing Orchestration, Pod Auto-Recovery & Encrypted Replica Sync (`v2.14.0`):** Added model-agnostic `effort` & `65,536` headroom floors, compact `7`-tool `primitives` MCP profile, 1-command `cns mcp setup`, `cns ship-check`, safe `cns epic split`, continuous cloud pod checkpointing (`cns pod recover`), encrypted S3/R2 replica sync (`cns replica`), Zero-Back-Edge Cortex queries, pre-bisect `STALE_CONTRACT` eviction, closed-loop `S(c)` priority & `C0..C2` ceremony calibration, Impossibility Dossier, `112` Lean 4 modules (`977` public theorems), `22` TLA+ models (`49/49` configs), `$0.00` adaptive Sim-Lab, and Handbook `#56` ([Adaptive Orchestration Handbook](docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](CHANGELOG.md#2140--2026-12-28)).

- **Mission Lenses, Blind Review, Action Policy, A2A Bridge & Pod Automation (`v2.13.0`):** Added the Solution Frontier Engine and Mission Lenses (`cns frontier`), reasoning-stripped blind review, default-deny `cns/action_policy.yaml` with single-use approval tokens, loopback credential gateway, loopback A2A bridge, cross-lab model composition, 4-phase `cns storage relocate`, Purpose Setup Wizard, and pod lifecycle automation ([Mission Lenses Handbook](docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [Blind Review & Action Policy Handbook](docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](CHANGELOG.md#2130--2026-12-27)).

- **Hyperscale Core (`1 → 10,000+` Agents), Shared Cortex, Speculative Merge Trains & Hub `v1.2.0` (`v2.12.0`):** Ships `11` hyperscale modules keeping Tier 0 (`git_plain`) zero-overhead while unlocking Tier 1 (`git_indexed`, pooled 3-DB WAL, Segment Radix Trie leases, Shared Cortex blackboard, `O(log B)` `cns merge-train`) and Tier 2 (`federated_refs`, multi-pod `reftable` mirrors, Fleet Heatmap), verified by live 3-container Git 2.47.3 Docker E2E and `$0.00` `cns sim-scale`, paired with Hub `v1.2.0` 64-PR Merkle heats (`128×` API cut), 2-of-3 quorum, and `$200/mo` spend guardrails ([Hyperscale Swarms Handbook](docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](CHANGELOG.md#2120--2026-12-27)).

- **Zero-Loss Priority Board Rollover, Epic Channel Routing & Scale Hardening (`v2.10.1`):** Protects unacked critical, directive, escalation, owner, and `needs_human` messages from rollover drops, routes `--to-epic` posts to `epic:` channels, adds `O(M+S)` cursor scans and stat-gated watchers, prunes resolved ambient conflicts on a 24h TTL, streams `/api/board/archive`, makes worktree port slots opt-in (`--allocate-ports`), and switches privacy scans to `O(tokens)` matchers ([`CHANGELOG.md#2101--2026-12-26`](CHANGELOG.md#2101--2026-12-26)).
- **SwarmCNS™ Hub Protocol, `cns hub` CLI, OIDC Attestations & 6 Hub Proofs (`v2.10.0`):** Connects public repos to **[hub.swarmcns.ai](https://hub.swarmcns.ai)** via opt-in `cns/hub.yaml`, SSRF-pinned `cns hub` CLI, Apache-2.0 OIDC + Sigstore reporter (`actions/cns-hub-report/`), 6 Lean 4 Hub proofs, `CnsHubCredLedger.tla`, hardened Lean metaprogramming audit, exact-tag `scripts/install.py --ref` / `--released`, 14-locale Hub/About/Support links, and Handbook `#51` ([`CHANGELOG.md#2100--2026-12-26`](CHANGELOG.md#2100--2026-12-26)).
- **Cleaner Backlog Reconciliation (`v2.9.1`), Worktree Race Mode & Herdr Pack (`v2.9.0`):** Eliminates false-positive shipped-backlog warnings, adds Best-of-N `cns worktree race` with disjoint localhost ports, read-only verifiers, `refs/cns-backups/*` snapshots, offline `cns merge-audit`, thin `Apache-2.0` Herdr plugin, and sub-500ms progressive Dashboard hydration ([Worktree Race & Herdr Handbook](docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](CHANGELOG.md#290--2026-12-25)).
- **HiDPI Hebbian Canvas (`v2.8.1`), Thin-Repo Default & Zero-Diff `cns join` (`v2.8.0`):** Smooth HiDPI 2D Canvas **Graphs → Hebbian Memory** with Epic Macro View and Operator Insights, `<80`-line zero-Python Thin-Repo default with automatic `refs/cns/*` sync, fork read-only fallback, and consent-first zero-diff `cns join` ([Thin-Repo & Swarm Join Handbook](docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](CHANGELOG.md#280--2026-12-25)).
- **Cloud Agents, Dual-Read Migration, Hebbian Backfill & Foundation (`v2.4.0`–`v2.7.6`):** Turnkey adapters across 7 cloud platforms (`cns cloud init`, 14-tool `cloud_worker` MCP), safe legacy migration, auto-sentinel cleanup, direct Hebbian reinforcement + backfill, pluggable storage backends, upstream drift radar, preflight coherence gates, swarm chains, ambient discovery, and OpenAPI routing ([`CHANGELOG.md#270--2026-12-21`](CHANGELOG.md#270--2026-12-21)).
- **Stay Updated:** Subscribe to release announcements and Atom feeds at **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** or read the full technical history in **[CHANGELOG.md](CHANGELOG.md)**.

---

## Essential CLI (6 Daily Commands)

| Command | Purpose |
| :--- | :--- |
| `cns join` / `cns board tail` | Consent-first zero-diff join on a new clone and pull latest remote board messages |
| `cns ready --epic specs/EPIC_001_APP` | List work cards whose dependencies are all satisfied |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Atomically lock a card and declare owned file paths |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Record a SHA-256 tamper-evident verification receipt |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Release the lock and mark work complete |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | Search local GraphRAG memory or emit a local strategy brief |
| `cns portfolio presence` / `cns ambient route-check` | Inspect peer repos read-only or check pre-action routing |
| `cns recap` / `cns find-session "RS256"` | `<= 20`-line 5-section human context recap or `<50ms` local FTS5 cross-session finder |
| `cns session title "My task"` / `cns attention` | Sync live session title or view all 5 owner attention queues with Anti-YOLO briefs |
| `cns chain status` / `cns followon list` / `cns doctor` | Inspect background chains, follow-on ledger, or repo health |

```sh
# Join a cloned repo with zero diff, pull latest board messages, then run the daily loop
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# Multi-stream chains, durable follow-ons, local strategy brief & optional upstream radar
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

See every subcommand, Metaswarm board operation, sandbox check, and MCP server flag in the full **[CLI Reference (`docs/CLI_REFERENCE.md`)](docs/CLI_REFERENCE.md)**.

---

## Fair Source License, How It Was Built & Community

### Fair Source License (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)

- **100% free for personal, academic, research, and internal company use:** Individuals, startups, and enterprises can freely use SwarmCNS (`FSL-1.1-Apache-2.0`, `Copyright (c) 2026 Nova Spivack`) inside personal or commercial repositories, automatically converting to **`Apache-2.0`** after 2 years ([LICENSE](LICENSE) · [Plain-English Licensing Guide (`docs/LICENSING.md`)](docs/LICENSING.md)).
- **`Apache-2.0` Edge Components:** Repo-touching CI Actions (`actions/cns-proof-check/`, `actions/cns-hub-report/`), IDE plugins (`plugins/`), skills, and CI templates (`examples/ci/`) are licensed under **`Apache-2.0`**. *(Historical releases `<= v1.10.x` remain `AGPL-3.0-only`; commercial OEM/hosted licenses are available via **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Operational Boundaries:** SwarmCNS is a local Git-native control plane — individual file writes are crash-atomic, multi-file checkpoints are coordinated single-writer updates, and the local Dashboard binds strictly to loopback (`127.0.0.1` / `localhost` / `::1`) and runs read-only unless `--writable` is passed ([Architecture](docs/ARCHITECTURE.md) · [Security Model](SECURITY.md)).

### How SwarmCNS Was Built & Multi-Agent Provenance

SwarmCNS grew out of writing roughly **15 million lines of agentic code** across Cursor, Claude Code, Codex, and Antigravity — then using SwarmCNS itself to coordinate multi-IDE Metaswarms on its own codebase. Created and maintained by **Nova Spivack**, SwarmCNS has been built collaboratively across:

1. **Antigravity** — Primary builder and multi-agent Metaswarm orchestrator across SwarmCNS `v0.1` through `v2.19.1`, driving the core Git-native CLI, MCP server, local Dashboard, optional modules, and formal verification suite.
2. **Claude Code** — Cross-IDE co-development, optional Theory & Reasoning module contributions, and multi-session testing.
3. **Codex** — Cross-IDE coordination testing, CLI refinement, and code reviews.
4. **Grok Build (formerly Cursor)** — Cross-IDE coordination testing, workspace integration, and UI iteration.

### Contributing, Security & Community

- **Contribute & Report Security Issues:** Pull requests are welcome under **[CONTRIBUTING.md](CONTRIBUTING.md)** and **[CLA.md](CLA.md)**; report security or private support issues to **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](SECURITY.md)).
- **Support SwarmCNS™:** SwarmCNS and SwarmCNS Hub are free open infrastructure. Support ongoing development and hosting via **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** or a **USDT (Ethereum / ERC-20)** tip to `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR & details](https://hub.swarmcns.ai/about#support)).
- **Star, Register & Discuss:** **[Star this repo](https://github.com/swarmcns/swarmcns)** · **[Explore SwarmCNS Hub](https://hub.swarmcns.ai)** · **[Register at updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Join GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
