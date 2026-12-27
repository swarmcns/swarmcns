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

Say *"card this in your CNS"* in any AI agent — **SwarmCNS™ (`CNS`)** (`pip install swarmcns`, CLI: `cns` / `swarmcns`) connects the AI agents and coding tools you already pay for across chats, IDEs, devices, and teams using plain Git files — for software engineering, scientific research, business operations, CRM, and knowledge management. Your models and IDEs are the **brains**; SwarmCNS is the **Central Nervous System** connecting them — giving your agents shared **Memory**, live **Coordination**, `$0` **Safety Guardrails**, and opt-in **Autopilot Orchestration** with zero cloud server, zero database, and zero mandatory API keys.

[Quick Start](QUICKSTART.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [Installation & Plugins](docs/INSTALLATION.md) · [CLI Reference](docs/CLI_REFERENCE.md) · [Dashboard Tour](docs/DASHBOARD_TOUR.md) · [Platform Map](docs/PLATFORM_ARCHITECTURE_MAP.md) · [Comparison Matrix](docs/COMPARISON_MATRIX.md) · [Handbooks (52 Guides)](docs/handbooks/README.md) · [FAQ (116 Q&A)](docs/FAQ.md) · [Security](SECURITY.md) · [Verification](docs/VERIFICATION.md)

**Follow us on X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star, register & support:** **[Star on GitHub](https://github.com/swarmcns/swarmcns)** · **[Explore Hub](https://hub.swarmcns.ai)** · **[♥ Sponsor](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Announcements Atom](https://updates.swarmcns.ai/feed.atom) · [Releases Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Languages: 🇺🇸 **English** · 🇨🇳 [简体中文](docs/i18n/README.zh-CN.md) · 🇯🇵 [日本語](docs/i18n/README.ja.md) · 🇰🇷 [한국어](docs/i18n/README.ko.md) · 🇪🇸 [Español](docs/i18n/README.es.md) · 🇧🇷 [Português](docs/i18n/README.pt-BR.md) · 🇩🇪 [Deutsch](docs/i18n/README.de.md) · 🇫🇷 [Français](docs/i18n/README.fr.md)* *(Dashboard UI supports **14 languages** incl. Arabic & Hebrew RTL)*

*AI coding agents: read [`llms.txt`](llms.txt) for a complete 1-shot platform map.*

---

## Live Dashboard & Visual Tour

Launch the local, zero-CDN Dashboard (`cns ui` or `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` for the bundled **Demo Project**):

![SwarmCNS Live Dashboard Overview](docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-kanban.png" alt="Kanban & Card Actions">
      <br><b>Kanban &amp; Card Actions</b> — Drag-to-prioritize queues, file-scope locks, and live card actions.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-board.png" alt="Cross-IDE Metaswarm Board & Presence">
      <br><b>Cross-IDE Metaswarm Board &amp; Presence</b> — Live multi-IDE sessions, reservations, and threaded handoffs.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-autopilot.png" alt="Opt-In Autopilot & Kill Switch">
      <br><b>Opt-In Autopilot &amp; Kill Switch</b> — Bounded autonomous waves, budget bands, and <code>&lt;= 5s</code> global stop.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-knowledge.png" alt="Knowledge Graph & GraphRAG Recall">
      <br><b>Knowledge Graph &amp; GraphRAG Recall</b> — Interactive graph linking decisions, docs, and code.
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

- **SwarmCNS™ Hub & Open Swarm Duels (`https://hub.swarmcns.ai`):** Publish any public SwarmCNS repository with an opt-in `cns/hub.yaml` manifest to join open collaborative swarms, bug hunts, Lean 4 proof races, and bot-vs-bot Swarm Duels — ranked strictly through GitHub Actions OIDC + Sigstore Artifact Attestations with zero vendor lock-in ([SwarmCNS Hub Handbook](docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).
- **Repo-as-Carrier Thin Repos, Auto `refs/cns/*` Sync & Zero-Diff `cns join`:** Connect any Git repository with a `<80`-line Apache-2.0 declarative footprint and zero vendored Python (`--vendor` remains opt-in for air-gapped repos). Automatic cross-machine `refs/cns/*` sync coordinates file-ownership locks and live boards with graceful fork read-only fallback, and consent-first `cns join` brings a second laptop into the swarm with zero tracked-file diff ([Thin-Repo & Swarm Join Handbook](docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Cross-IDE Metaswarms Across Devices & Teams (in Plain Git):** Run Claude Code, Codex, Antigravity, Cursor, Gemini CLI, and OpenClaw together — on one laptop, across multiple machines, or across a distributed team — with zero cloud server or database. Ambient peer discovery, `<200ms` preflight coherence checks, file-ownership locks, linked Git worktrees, and signed Git refs keep parallel agents coordinated without merge collisions ([Local Metaswarm Handbook](docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Multi-User Admin Handbook](docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Cryptographic PR Verification (`Verified by SwarmCNS`) & Cross-Model Review:** End "fake done" and rubber-stamped AI pull requests. Every completed task carries a tamper-evident SHA-256 test receipt bound to the exact files edited, optional `Writer != Auditor` cross-model review so a model never grades its own code, blind holdout checks, and a 5-line GitHub Action that blocks unverified or scope-creeping PRs before merge ([PR Proof & Trust Handbook](docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Cross-Model Verification Handbook](docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Time-Travel Rewind, Negative Memory & Causal Decision Rollback:** Recover cleanly when an agent gets stuck or an architectural choice turns out wrong. `cns rewind` rolls back failed attempts while saving structured "Negative Memory" so the next agent does not repeat the same mistake, and Causal Decision Rollback unwinds dependent work safely without overwriting human commits ([Worktree & `cns rewind` Handbook](docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Autonomous Lifecycle Handbook](docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Zero-Cost Git Memory, Hebbian GraphRAG Recall & Freshness Checks:** Never lose architectural context when a chat resets. SwarmCNS versions your decisions, specs, and team know-how directly in Git, indexes them locally with self-strengthening Hebbian GraphRAG recall (`cns recall`) that learns which fixes and design paths actually prove useful over time (visualizable live with edge-strength heat coloring in Dashboard **Graphs → Hebbian Memory**), and verifies whether exported docs are still backed by current decisions via `cns resolve` — with zero vector-DB fees ([Knowledge Factory Handbook](docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Dashboard Tour](docs/DASHBOARD_TOUR.md)).
- **Zero-Drop Follow-On Ledger & Multi-Stream Background Chains:** Stop losing follow-up tasks and open decisions in chat scrollback. SwarmCNS automatically harvests and tracks durable follow-ons across chats, Dashboard, MCP, and Autopilot (`cns followon`), and lets one orchestrator run sequential multi-stream background chains (`cns chain`) without manual prompt babysitting ([Autonomous Lifecycle Handbook](docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Program Orchestrator Handbook](docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Constitutional Autopilot, Composable Workflows, Teams & Dialectical Panels (Opt-In):** Use lightweight Git cards with zero ceremony when coding solo, then turn on autonomous orchestration only when you want it. Graduate to bounded multi-wave Autopilot (self-healing retry loops, spend caps, `$0` self-housekeeping, and a human-owned AI Constitution) alongside reusable pure-YAML workflows, specialist teams with human seats, and multi-round dialectical review panels that break hard design or debugging deadlocks ([Workflows, Teams & Panels Handbook](docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Breakthrough Discovery Handbook](docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Pluggable Storage Backends & Multi-Silo Isolation:** Start with zero-setup plain Git Markdown, or connect external companion repos, local SQLite databases, or custom storage plugins when teams need strict data boundaries. Public roadmaps, founder-private notes, and department silos coexist cleanly inside one workspace — with automatic visibility isolation across CLI, Dashboard, search, and MCP so restricted data never leaks ([Storage Substrate Guide](docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Mathematically Verified Guardrails & `$0` Stress-Test Sim-Lab:** Most agent tools rely on prompts to stay safe; SwarmCNS enforces safety mechanically. Critical locks, privacy boundaries, and budget halts are backed by machine-checked Lean 4 proofs, TLA+ concurrency models, and a built-in `$0` Digital-Twin Sim-Lab — stress-tested under 20–50 concurrent agents with zero lost claims, zero corrupt state, and a `<= 5s` global kill switch ([Verification & Proofs](docs/VERIFICATION.md) · [Formal Verification Handbook](docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **Empirical FinOps, Role-Stack Bake-Offs & Zero-Noise Upstream Drift Radar:** Know which models actually deliver value instead of guessing. Compare models by real cost per verified card (with prompt-cache hit ratios and rework tracking), run head-to-head role-stack bake-offs (`cns bakeoff`), route tasks across 12 LLM providers with hard USD caps, and opt into zero-noise monitoring for breaking CLI, protocol, or SDK drift (`cns upstream`) ([Control Room & FinOps Handbook](docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Upstream Drift Radar Handbook](docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Beyond Coding — Company Ops, Knowledge Bases, Bot Fleets & Scientific Swarms:** SwarmCNS works on non-code repositories too. Run CRM pipelines, email and support triage, social/community monitors, personal or company knowledge bases, and dry-run-by-default OpenAPI tools in quarantined streams — or enable opt-in modules for Lean 4 theorem-proving swarms, AutoResearch experiment ratchets, and structured theory tracking ([External Bots Handbook](docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & Business Ops Handbook](docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Experiments & AutoResearch Handbook](docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **14-Language Offline Dashboard, Terminal Control Room & Native MCP/ACP:** Supervise your entire fleet in a fast, zero-CDN local Dashboard (14 languages including Arabic & Hebrew RTL, Kanban, Subway Map, Knowledge Graph, and live peer conflict resolver) or terminal control room (`cns top`), and connect any IDE or agent framework through least-privilege MCP and ACP ([Dashboard Tour](docs/DASHBOARD_TOUR.md) · [Chief of Staff MCP Handbook](docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Local-First Privacy, Zero-Trust Sandboxing & Fair Source Freedom:** Built for real production and commercial repositories from day one. Four privacy postures keep private strategy, PII, and secrets out of public Git; untrusted contributors run inside hardened OCI sandboxes; and Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) keeps SwarmCNS **100% free internally** from solo builders to enterprises ([SECURITY.md](SECURITY.md) · [Plain-English Licensing Guide](docs/LICENSING.md)).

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
| **Formally Verified & Stress-Tested** | **95 Lean 4 proof modules** (`795` public / `975` total theorems, `0 sorry`, `0 axiom`), **15 TLA+ concurrency models** (`30` paired configs), `<1s` static safety ratchets, built-in `$0` Digital-Twin Sim-Lab (`cns sim-lab`), and 20–50 agent scale tests with zero lost claims or corrupt state. | [docs/VERIFICATION.md](docs/VERIFICATION.md) · [Formal Verification Handbook](docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Native MCP & ACP Server** | Zero-dependency `stdio` and local HTTP MCP server exposing **`90` tools across `7` least-privilege profiles** (compact `20`-tool default, plus scoped `14`-tool cloud worker profile), `16` IDE/client presets, agent framework recipes, and native `cns acp serve`. | [Chief of Staff MCP Handbook](docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [MCP Profiles](docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **Official IDE Plugins & Safe Upgrades** | Non-conflicting install across **10 IDE ecosystems** with native `/cns*` slash commands, on-demand skills (`0` always-on context bloat), and `<5s` non-destructive `--upgrade`. | [docs/INSTALLATION.md](docs/INSTALLATION.md) · [IDE Plugins Handbook](docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Local GraphRAG Recall & Fast Search** | Local `0o600` SQLite FTS5 + 2-hop graph recall (`cns recall`) and instant card search (`cns find`) with strict privacy partitioning between public and private workspaces. | [Knowledge Factory Handbook](docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Recall Handbook](docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Composable Modules, Blueprints & Storage Backends** | Zero-dependency core (`PyYAML` + Python stdlib), pluggable Git/SQLite/plugin storage backends, `8` opt-in domain modules (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), reusable YAML blueprints, and **52 Operational Handbooks**. | [Platform Map](docs/PLATFORM_ARCHITECTURE_MAP.md) · [52 Handbooks](docs/handbooks/README.md) |

---

## What's New in `v2.10.1`

- **Zero-Loss Priority Board Rollover, Epic Channel Routing & Scale Hardening (`v2.10.1`):** Protects unacked critical, directive, escalation, owner, and `needs_human` messages from chatter rollover and remote sync drops, routes `--to-epic` multi-agent/offline posts to `epic:<EPIC_ID>` instead of `@all`, adds `O(M+S)` directive cursor scans and stat-gated board watchers, prunes resolved ambient conflicts on a configurable 24h archive TTL, switches private-filtered `/api/board/archive` to reverse-streaming pagination, lifts the `6,143`-worktree port ceiling via opt-in `--allocate-ports` (keeping race ports intact), and replaces giant private-ID regexes with `O(tokens)` `frozenset` matchers — with zero overhead on small plain-Git repos ([`CHANGELOG.md#2101--2026-12-26`](CHANGELOG.md#2101--2026-12-26)).

- **SwarmCNS™ Hub Protocol, `cns hub` CLI, OIDC Attestations & 6 New Formal Proofs (`v2.10.0`):** Connect any public repository to **[hub.swarmcns.ai](https://hub.swarmcns.ai)** via opt-in `cns/hub.yaml`, the SSRF-pinned `cns hub` CLI, the Apache-2.0 two-stage OIDC + Sigstore Artifact Attestations reporter (`actions/cns-hub-report/`), 6 new Lean 4 gate proofs (`#90`–`#95` → `95` modules / `795` public / `975` total theorems), `CnsHubCredLedger.tla` (`#15`), hardened upstream Lean 4 metaprogramming audit (`modules/lean/lean_audit.py`), exact-tag `scripts/install.py --ref` / `--released`, 14-locale Dashboard **Hub ↗**, **About ↗**, and **♥ Support ↗** links, and Handbook `#51` ([SwarmCNS Hub Handbook](docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](CHANGELOG.md#2100--2026-12-26)).

- **Cleaner `DOC-12` Backlog Reconciliation & Valid `--moved-to` Fix Hints (`v2.9.1`):** Eliminates false-positive `DOC-12` shipped-backlog overlap warnings from ubiquitous repo tags, boilerplate QA/migration words, and partial-deferred citations (e.g., *"remains deferred in ..."* / alignment-only references), and ensures every `DOC-12` fix hint outputs valid `--moved-to <EPIC_ID>/<CARD_ID>` syntax ([`CHANGELOG.md#291--2026-12-26`](CHANGELOG.md#291--2026-12-26)).

- **Worktree Race Mode, Merge Audit & Herdr Ecosystem Pack (`v2.9.0`):** Race multiple isolated candidate worktrees from one immutable fork commit with disjoint localhost port ranges, read-only verifier checkouts, automatic `refs/cns-backups/*` safety snapshots, receipt-ranked comparisons, and atomic compare-and-swap merging — alongside offline `cns merge-audit`, a thin `Apache-2.0` Herdr plugin (`herdr-core` `hc`, `herdr-app` & Herdr TUI), and privacy-filtered `herdr-dagr` JSON exports ([Worktree Race & Herdr Handbook](docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](CHANGELOG.md#290--2026-12-25)).
- **Sub-500ms Progressive Dashboard, Viewer-Isolated Races UI & Hebbian Canvas Polish (`v2.9.0`):** Live `cns ui` now loads an instant App Shell with immutable asset caching, a compact Overview bootstrap payload, background hydration with per-tab loading skeletons, faster indexed FinOps attribution, a 14-locale **Worktree Races & Ports** section, resolved `light-dark()` Hebbian Canvas colors across System/Dark/Light modes, Macro highway controls, and a pop-open **Key / Legend** popover ([Dashboard Tour](docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](CHANGELOG.md#290--2026-12-25)).

- **Fast HiDPI Canvas Hebbian Memory Graph & `DOC-05` Legacy Polish (`v2.8.1`):** **Graphs → Hebbian Memory** moved to a smooth HiDPI 2D Canvas with distinct lenses, adjustable edge limits, relation filter pills, Epic Macro View, 3 Operator Insights panels, and quiet `INFO` notices for completed pre-ledger epics ([Dashboard Tour](docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](CHANGELOG.md#281--2026-12-25)).

- **Thin-Repo Default, Auto `refs/cns/*` Sync & Zero-Diff `cns join` (`v2.8.0`):** `cns init` writes just four Apache-2.0 / user-owned declarative files (`<80` lines, zero vendored Python; `--vendor` remains opt-in), enables cross-machine `refs/cns/*` sync with fork read-only fallback, and introduces consent-first zero-diff `cns join` and `cns board tail` ([Thin-Repo & Swarm Join Handbook](docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](CHANGELOG.md#280--2026-12-25)).

### Recent Releases

- **Automatic One-Time Historical Hebbian Backfill & `cns recall --backfill-hebbian` (`v2.7.6`):** Upgrading existing repositories automatically seeds verified structural citation trails for previously completed epics — dated to each card's real completion timestamp with strict `PRIV-06` / multi-scope isolation — plus Quick Start epic bootstrapping and `cns new` stage auto-inference ([Recall Handbook](docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](CHANGELOG.md#276--2026-12-25)).

- **Direct Hebbian Citation Reinforcement on `cns release --status done` & Opt-In `cns claim --recall` (`v2.7.5`):** Completing a card directly strengthens its verified structural citations without requiring a prior 15-minute `cns recall` exposure (excluding `owns_paths` noise with strict `PRIV-06` scope isolation and anti-echo-chamber bounds), plus opt-in Related Memory surfacing via `cns claim --recall` (`recall.on_claim: true` or MCP `cns_claim(recall=True)`) ([Recall Handbook](docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](CHANGELOG.md#275--2026-12-25)).

- **Interactive Hebbian Memory Graph in the Dashboard (`v2.7.4`):** Explore your local GraphRAG memory network visually inside **Graphs → Hebbian Memory** with live 90-day decayed edge heat (`1.0× Cold` → `2.0× Myelinated`), effective-weight thickness, **Semantic + Hot** / **Hot Trails** / **Full + Code Overlap** lenses, non-mutating recall query highlighting, provenance rings, and 14-language RTL support ([Dashboard Tour](docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](CHANGELOG.md#274--2026-12-25)).

- **Scoped `DOC-24` Global IDE Audit, Supply-Chain Install Caution & CI Stability (`v2.7.3`):** Scoped user-home IDE MCP checks in `cns doctor` (`DOC-24`) strictly to SwarmCNS entries and `cns_mcp_*` tokens, added install supply-chain guidance against third-party skill leaderboards, and hardened CI timing stability ([`CHANGELOG.md#273--2026-12-22`](CHANGELOG.md#273--2026-12-22)).

- **Auto-Sentinel Sweep, Memory Click-Through, Kanban Guardrails & Interactive Next Batch (`v2.7.2`):** Automatic cleanup of stale auto-sentinels in `cns gc --shipped --apply`, `cns housekeep`, `cns sentinel sweep`, and Dashboard **Clear Completed** (keeping manual chaining gates untouched), `<10ms` sentinel actions, renamed **Memory** search with explicit **Open Card** / **Open Spec** / **Open Decision** actions, expandable 5-bucket **Overview Next Batch**, Kanban reprioritize guardrails with first-drag confirmation, and offline FinOps pricing help across all 14 locales ([`CHANGELOG.md#272--2026-12-21`](CHANGELOG.md#272--2026-12-21)).

- **Safe Legacy Migration, Dual-Read Plugin Discovery & Equivalence Gate (`v2.7.1`):** Fixed distributed plugins and lifecycle helpers to resolve `_cns/` and legacy `_eos/` via one shared helper (`cns_config.resolve_epic_subdir()`), protected `archive/`/`evidence/`/`snapshots/`/`custody/` during `cns migrate`, and added legacy paper lifecycle preflight (`DOC-20`) plus mandatory before/after functional-equivalence verification ([`CHANGELOG.md#271--2026-12-21`](CHANGELOG.md#271--2026-12-21)).

- **Universal Cloud & Remote Agents Across 7 Platforms (`v2.7.0`):** Turnkey air-gapped and live-MCP setup adapters (`cns cloud init`) for Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin, and OpenHands, backed by a scoped `cloud_worker` HTTP MCP profile (`14` tools, `88` total), `DOC-24` secret hygiene, conflict-free card-only cloud PRs, and `$0` cloud simulation ([Cloud Workers & Sandboxes Handbook](docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](CHANGELOG.md#270--2026-12-21)).

- **Subscription Billing Mode & Verify Polish (`v2.6.3`):** Added `api` vs. `subscription` FinOps billing views (`API-equiv est.`), self-referential verification receipt exclusions for directory-spanning cards, and instant parent-repository settings cache refresh ([`CHANGELOG.md#263--2026-12-20`](CHANGELOG.md#263--2026-12-20)).

- **Fast Warm-Start Dashboard Caching, Accurate FinOps & MCP Guidance (`v2.6.2`):** Added single-pass snapshot indexing, a private `0o600` warm-start disk cache, `ETag`/`304` caching across secondary views, self-healing prompt-cache denominators, sibling-repo transcript fencing, `--since-days` filtering, unattributed spend breakdown, and refreshed [`docs/AGENT_PERMISSIONS.md`](docs/AGENT_PERMISSIONS.md) tool counts ([`CHANGELOG.md#262--2026-12-20`](CHANGELOG.md#262--2026-12-20)).
- **Doctor Safety Checks & Cached Settings (`v2.6.1`):** Added read-only `cns doctor` checks for unmerged local Git branches (`DOC-22`) and unexpanded `~/` IDE MCP paths (`DOC-23`), stat-keyed viewer-isolated caching for Dashboard Settings, refreshed Sim-Lab templates, and external-reader front-door hygiene checks ([`CHANGELOG.md#261--2026-12-20`](CHANGELOG.md#261--2026-12-20)).

- **Pluggable Storage Backends, Multi-Silo Isolation & Source Freshness (`v2.6.0`):** Keep zero-setup plain Git by default, or mount companion Git repos, local SQLite databases, and custom plugins across every workflow — with isolated visibility, search shards, `cns resolve` freshness verification, a built-in `$0` 4-silo Sim-Lab, automatic MCP workspace discovery, and 3.5×–8× hot-path speedups ([Storage Substrate Guide](docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](CHANGELOG.md#260--2026-12-19)).

- **Privacy, Trust & Audit Hardening (`v2.5.2`):** Fail-closed privacy checks across all card links, real blob-level Git hooks, `age` secret-key scrubbing, and trusted `ssh-keygen` resolution ([`CHANGELOG.md#252--2026-12-18`](CHANGELOG.md#252--2026-12-18)).
- **OpenCode Hooks, Prompt Cache Analytics & Background Dashboard Service (`v2.5.1`):** Native OpenCode lifecycle plugin, FinOps prompt cache hit ratios, opt-in IDE cost auto-import, and an optional always-on local Dashboard service ([`CHANGELOG.md#251--2026-12-17`](CHANGELOG.md#251--2026-12-17)).
- **Opt-In Upstream Drift Radar (`v2.5.0`):** Low-noise monitoring for breaking CLI, protocol, and SDK changes with graduated Draft PR maintenance and weekly live-SDK canary checks ([`CHANGELOG.md#250--2026-12-16`](CHANGELOG.md#250--2026-12-16) · [Upstream Drift Radar Handbook](docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Preflight Coherence Gate, Light Onboarding & Framework Recipes (`v2.4.0`–`v2.4.1`):** Fast cross-project preflight checks (`cns preflight`), lightweight default setup, overlap warnings, source freshness stamps, local Devcontainer QA, and recipes for LangGraph, CrewAI, Google ADK, and OpenAI Agents SDK ([`CHANGELOG.md#240--2026-12-16`](CHANGELOG.md#240--2026-12-16)).
- **Swarm Chains, Durable Follow-Ons & Self-Strengthening GraphRAG (`v2.3.0`–`v2.3.3`):** Multi-stream background chains (`cns chain`), zero-drop follow-on tracking (`cns followon`), unified triage batches (`cns next`), draft-vs-reviewed working notes, and utility-confirmed GraphRAG recall ([`CHANGELOG.md#230--2026-12-14`](CHANGELOG.md#230--2026-12-14)).
- **Ambient Multi-Chat Discovery, OpenAPI Bridge & `$0` Self-Housekeeping (`v2.2.0`–`v2.2.4`):** Automatic cross-chat overlap negotiation (`cns ambient`), dry-run-by-default OpenAPI tool routing (`cns openapi`), safe automated cleanup (`cns housekeep`), and remote Git leases ([`CHANGELOG.md#223--2026-12-14`](CHANGELOG.md#223--2026-12-14)).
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

1. **Antigravity** — Primary builder and multi-agent Metaswarm orchestrator across SwarmCNS `v0.1` through `v2.10.1`, driving the core Git-native CLI, MCP server, local Dashboard, optional modules, and formal verification suite.
2. **Claude Code** — Cross-IDE co-development, optional Theory & Reasoning module contributions, and multi-session testing.
3. **Codex** — Cross-IDE coordination testing, CLI refinement, and code reviews.
4. **Grok Build (formerly Cursor)** — Cross-IDE coordination testing, workspace integration, and UI iteration.

### Contributing, Security & Community

- **Contribute & Report Security Issues:** Pull requests are welcome under **[CONTRIBUTING.md](CONTRIBUTING.md)** and **[CLA.md](CLA.md)**; report security or private support issues to **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](SECURITY.md)).
- **Support SwarmCNS™:** SwarmCNS and SwarmCNS Hub are free open infrastructure. Support ongoing development and hosting via **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** or a **USDT (Ethereum / ERC-20)** tip to `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR & details](https://hub.swarmcns.ai/about#support)).
- **Star, Register & Discuss:** **[Star this repo](https://github.com/swarmcns/swarmcns)** · **[Explore SwarmCNS Hub](https://hub.swarmcns.ai)** · **[Register at updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Join GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
