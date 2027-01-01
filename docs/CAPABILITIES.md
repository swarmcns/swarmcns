# SwarmCNS™ Capabilities Directory

> **🌐 Front-Door Languages (8):** 🇺🇸 **English** · 🇨🇳 [简体中文](i18n/CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](i18n/CAPABILITIES.ja.md) · 🇰🇷 [한국어](i18n/CAPABILITIES.ko.md) · 🇪🇸 [Español](i18n/CAPABILITIES.es.md) · 🇧🇷 [Português](i18n/CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](i18n/CAPABILITIES.de.md) · 🇫🇷 [Français](i18n/CAPABILITIES.fr.md)
>
> *These 8 pages are the multilingual capabilities directory — the interactive **SwarmCNS Dashboard UI** supports **14 languages** (including Arabic & Hebrew RTL) via **Settings → Language**.*

SwarmCNS™ keeps its default footprint lightweight: plain Git files, atomic task locks, and zero cloud servers or daemons. Every advanced workflow, scale tier, and specialized domain module below is strictly opt-in, so teams only turn on the depth they need.

Start with the [README](../README.md) or [Quick Start](../QUICKSTART.md), look up key terms in the [Vocabulary](VOCABULARY.md), or browse common answers in the [FAQ (129 Q&A)](FAQ.md).

## Table of Contents

1. [Operating Modes Quick Router](#operating-modes-quick-router)
2. [Domain 1 — Getting Started & Daily Context](#domain-1--getting-started--daily-context)
3. [Domain 2 — Multi-Agent Swarms, Worktrees & Team Sync](#domain-2--multi-agent-swarms-worktrees--team-sync)
4. [Domain 3 — Shared Memory, Knowledge & Problem Discovery](#domain-3--shared-memory-knowledge--problem-discovery)
5. [Domain 4 — Orchestration, Autonomy & Governance](#domain-4--orchestration-autonomy--governance)
6. [Domain 5 — Verification, Trust, Security & Privacy](#domain-5--verification-trust-security--privacy)
7. [Domain 6 — Visibility, FinOps & Human Supervision](#domain-6--visibility-finops--human-supervision)
8. [Domain 7 — Scale, Storage, Deployment & Extensibility](#domain-7--scale-storage-deployment--extensibility)
9. [Domain 8 — Integrations, Ecosystem & Operations](#domain-8--integrations-ecosystem--operations)
10. [Domain 9 — Scientific Research, AutoResearch & Lean 4 Proof Swarms](#domain-9--scientific-research-autoresearch--lean-4-proof-swarms)
11. [Core Reference & Governance](#core-reference--governance)

---

## Operating Modes Quick Router

| Operating Mode | Typical Setup | Who It's For | Start Here |
| :--- | :--- | :--- | :--- |
| **1. Solo Local** | 1 IDE on 1 laptop | Individual developers | [Domain 1](#domain-1--getting-started--daily-context) · [Domain 3](#domain-3--shared-memory-knowledge--problem-discovery) · [Domain 6](#domain-6--visibility-finops--human-supervision) |
| **2. Multi-IDE on One Device** | Parallel chats & IDEs on 1 repo | Power devs & tech leads | [Domain 2](#domain-2--multi-agent-swarms-worktrees--team-sync) · [Domain 4](#domain-4--orchestration-autonomy--governance) · [Domain 5](#domain-5--verification-trust-security--privacy) |
| **3. Multi-Device & Distributed Teams** | Teammates & laptops via Git | Engineering squads & OSS teams | [Domain 2](#domain-2--multi-agent-swarms-worktrees--team-sync) · [Domain 5](#domain-5--verification-trust-security--privacy) · [Domain 8](#domain-8--integrations-ecosystem--operations) |
| **4. Remote 24/7 & Enterprise Cloud** | CI, Kubernetes & custom targets | Regulated orgs & platform teams | [Domain 7](#domain-7--scale-storage-deployment--extensibility) · [Domain 8](#domain-8--integrations-ecosystem--operations) · [Domain 9](#domain-9--scientific-research-autoresearch--lean-4-proof-swarms) |

> **Enterprise & Procurement Snapshot**
>
> - **Local-first by default:** Zero outbound network calls, zero cloud servers, and zero required databases or API keys out of the box.
> - **Fair Source & free for internal enterprise use:** Core is `FSL-1.1-Apache-2.0` (auto-converts to `Apache-2.0` after 2 years); IDE plugins, CI Actions, and templates are `Apache-2.0` ([Licensing](LICENSING.md)).
> - **Platform support:** Native on macOS and Linux; Windows is supported for CLI and Task Scheduler background workflows.
> - **Commercial licensing & security contact:** Reach [support@swarmcns.ai](mailto:support@swarmcns.ai) for OEM/hosted licensing or private security reports ([Security](../SECURITY.md)).

[↑ Back to Top](#table-of-contents)

---

## Domain 1 — Getting Started & Daily Context

- **Minimal Repo Setup & Zero-Risk Trial:** Connect any Git repository with four small declarative files and zero vendored Python, or try a throwaway folder with zero trace on your real projects. → [Installation Guide](INSTALLATION.md) · [Thin-Repo & Swarm Join Handbook](handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [60s Disposable Trial](../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [Get Started Prompt](../instructions/GET_STARTED_PROMPT.md) · [Dry Run Prompt](../instructions/DRY_RUN_PROMPT.md)
- **Adopting Existing Repos & Daily Habits:** Onboard active codebases without renaming existing docs or roadmaps, backed by proven scoping, privacy, and review checklists. → [Adopting an Existing Repo Handbook](handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [Best Practices Handbook](handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [User Guide](USER_GUIDE.md)
- **Instant Human Recap & Risk-Flagged Decision Briefs:** Reload project context in under 15 seconds with a concise 5-section brief, blast-radius flags on sensitive owner decisions, and fast local cross-session search. → [Human Recap & Anti-YOLO Briefs Handbook](handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **End-to-End Starter Recipes:** Follow opinionated workflows combining quick setup, parallel worktrees, failure rollback, PR proof checks, and build replays. → [Power Workflows Handbook](handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 2 — Multi-Agent Swarms, Worktrees & Team Sync

- **Multi-IDE Teams on One Machine:** Coordinate Claude Code, Codex, Antigravity, Cursor, and Gemini CLI concurrently with atomic file-ownership locks, live handoff boards, and stall detection. → [Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **Linked Git Worktrees & Failure Rollback Notes:** Isolate parallel branches cleanly in linked worktrees, rewind failed attempts without losing history, and leave structured notes so future agents avoid dead ends. → [Worktree & Rewind Handbook](handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Best-of-N Worktree Races & Merge Safety:** Launch competing candidate implementations from one snapshot with isolated local ports, audit merge resolutions for hidden regressions, and integrate with Herdr. → [Worktree Race & Herdr Handbook](handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **Multi-Device Sync & Distributed Team Admin:** Synchronize boards and locks over hidden Git refs with zero central server, invite teammates with expiring links, and publish zero-PII progress portals. → [Multi-User Metaswarm Admin Handbook](handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Community Swarm Portal Handbook](handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **Program & Multi-Repo Supervision:** Oversee concurrent or chained swarms, enforce monotonic safety ceilings across teams, and coordinate multi-repo fleets without runtime collisions. → [Program Orchestrator Handbook](handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Master Orchestrator Handbook](handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Self-Org, Hooks & Attention Handbook](handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 3 — Shared Memory, Knowledge & Problem Discovery

- **Git-Native Knowledge Factory:** Store team skills, domain notes, and governing decisions in versioned Markdown linked to the code they govern, with non-destructive freshness reminders. → [Knowledge Factory Handbook](handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Knowledge Base & Non-Code Handbook](handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **Hybrid Local Recall & Reactive Triggers:** Search past decisions, shipped cards, and sessions locally with privacy-partitioned graph recall, evaluate zero-cost wake triggers, and compare role stacks with bake-off scorecards. → [Recall, Triggers & Bake-Offs Handbook](handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **Breakthrough Discovery & Structured Design Reviews:** Break deadlocks with divergent idea generation, counterexample hunting, and multi-critic design reviews tailored to UI, API, or system redesign tasks. → [Breakthrough Discovery Handbook](handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [Rigorous Design Methodology Handbook](handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 4 — Orchestration, Autonomy & Governance

- **Composable Workflows, Teams, Personas & Review Panels:** Layer read-only specialist personas, named agent teams with human seats, multi-round dialectical panels, and pure-YAML workflows on top of the lightweight core. → [Workflows, Teams, Personas & Panels Handbook](handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Templates, Blueprints & Decks Handbook](handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, Safety Kernel & Human-Owned AI Constitution:** Graduate safely from solo manual mode to bounded multi-wave automation protected by a human-owned constitution, budget pacing, reactive reflexes, causal decision rollback, and a 5-second kill switch. → [Autonomous Project Lifecycle Handbook](handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot, Reflex & ACP Handbook](handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **Adaptive Orchestration & Lightweight Agent Bursts:** Calibrate effort and ceremony automatically, run dry-run-first small-model bursts behind untrusted quarantine tags, constrain noisy boards with YAML topologies, and keep local KV caches warm. → [Adaptive Orchestration & Metacognition Handbook](handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Micro-Swarms, Topology & Cache Affinity Handbook](handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **Calibrated Decisions & Rule Hygiene:** Pair deterministic hard gates with optional zero-output-token semantic checks in shadow mode, and lint repo and personal rules for precedence conflicts before agents collide. → [Calibrated Decisions SPI Handbook](handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Rules & Conflict Linter Handbook](handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 5 — Verification, Trust, Security & Privacy

- **Cryptographic PR Proofs & Cross-Model Verification:** Tie completed work to SHA-256 test receipts bound to owned files, block unverified PRs in CI, and require independent model families so a model never grades its own edits. → [PR Proof Packets & Trust Handbook](handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Cross-Model Verification & Skeptic Handbook](handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **Blind Review, Action Approvals & Credential Isolation:** Strip anchoring narrative during reviews, gate sensitive actions behind default-deny single-use approvals, and keep API credentials isolated in a loopback proxy. → [Blind Review & Action Policy Handbook](handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **Quality Gates, Remote Leases & Fork Safety:** Add opt-in plan and QA gates, isolated read-only reviewer sandboxes, cross-machine Git leases, and safe workflows for external contributors. → [Quality Gates, Remote Leases & Fork Mode Handbook](handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **Formal Assurance & Security Model:** Back core lock, privacy, budget, and routing invariants with 132 live-exported Lean 4 proof modules, 30 TLA+ concurrency models, static CI ratchets, and clear permission boundaries. → [Formal Verification Handbook](handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Verification & Proofs](VERIFICATION.md) · [Security Model](../SECURITY.md) · [Agent Permissions](AGENT_PERMISSIONS.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 6 — Visibility, FinOps & Human Supervision

- **Zero-CDN 14-Language Dashboard & Mission Lenses:** Supervise work locally in the browser with live progress maps, dependency and knowledge graphs, Arabic and Hebrew RTL support, and domain-specific proof or experiment lenses. → [Dashboard Tour](DASHBOARD_TOUR.md) · [Mission Lenses & View Plugins Handbook](handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **Terminal Control Room & Empirical FinOps:** Monitor active fleets in the terminal, track actual cost per verified card across providers, compare cache hit rates, and route tasks across 12 model providers with hard USD caps. → [Terminal Control Room & FinOps Handbook](handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Model Routing & API Keys Handbook](handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **Demo Showcase, Collision Lab & Zero-Cost Test Lab:** Explore a realistic 16-epic synthetic project, run multi-process claim-collision stress tests, and exercise 35 deterministic offline scenarios at zero token cost. → [Demo & Collision Lab Handbook](handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [Advanced Test Lab](../examples/advanced-test-lab/README.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 7 — Scale, Storage, Deployment & Extensibility

- **Progressive Scaling (1 → 10,000+ Agents):** Start in plain Git Markdown with zero daemon overhead, then opt into indexed local pools, shared memory blackboards, speculative merge trains, and federated multi-pod mirrors. → [Hyperscale Swarms Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **Pluggable Storage & Multi-Silo Isolation:** Mount companion Git repos, use local SQLite, or plug in custom storage backends while keeping public and private scopes strictly isolated across CLI, UI, search, and MCP. → [Storage Substrate SPI Handbook](handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **Cloud Workers, Sandboxes & OS Background Services:** Run remote coding agents and elastic Docker or GPU workers inside hardened OCI containers, and enable opt-in OS background services for macOS, Linux, or Windows. → [Cloud Workers & Sandbox Handbook](handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Background Services & Auto-Start Handbook](handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **Portable Kubernetes & Pluggable Deploy Targets:** Deploy into any standard Kubernetes cluster inside one namespace with read-only secret mounts, or write a compact custom adapter for Docker, Railway, Fly.io, Modal, E2B, or Cloudflare. → [DeployTarget SPI](DEPLOY_TARGET_SPI.md) · [Kubernetes Portable Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **Custom Modules & Out-of-Tree Plugins:** Extend SwarmCNS with optional domain modules or installable Python entry-point plugins (Plugin SPI 1.5) adding CLI commands, scoped MCP tools, and Dashboard tabs without modifying core. → [Plugin SPI & External Extensions Handbook](handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Custom Modules Development Handbook](handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [Optional Modules Overview](../modules/README.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 8 — Integrations, Ecosystem & Operations

- **MCP, A2A, ACP & Official IDE Plugins:** Connect 16+ coding clients and 9 agent frameworks via 97 MCP tools across 8 least-privilege profiles, loopback A2A, ACP, and non-conflicting IDE plugins shipping 19 on-demand skills. → [Chief of Staff MCP Handbook](handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A & Universal Agent Interop Handbook](handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [IDE Plugins & GitHub Bridge Handbook](handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [Agent Framework Adapters](../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub & Open Swarm Duels:** Publish or join public collaborative swarms, benchmark bots in verified Swarm Duels, and report rankings strictly through fork-safe OIDC and Sigstore attestations. → [SwarmCNS Hub & Duels Handbook](handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **Trackers, Webhooks, Quarantined Intake & Drift Monitoring:** Pull filtered tickets from Jira, Linear, Trello, Notion, or observability exports; send signed outbound alerts; quarantine email and social drops; and monitor upstream CLI or SDK changes with zero noise. → [Tracker & CRM Bridge Handbook](handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Webhooks & Automation Bridges Handbook](handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [Inbox Triage & Email Bridge Handbook](handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [Upstream Drift Radar Handbook](handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **Releases, SRE Incidents, Profiling & Support Ops:** Standardize release playbooks and blameless postmortems, run read-only SRE sweeps, profile hot paths before rewriting code, and manage two-tier public and private support queues. → [Releases & Postmortems Handbook](handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [Release Playbook](RELEASE_PLAYBOOK.md) · [SRE & Incident Ops Handbook](handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [Incident & Recovery Runbook](handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [Hot-Path Profiling & Speedup Handbook](handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [Community Support Control Plane Handbook](handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **Business Ops, Bot Fleets & Non-Code Teams:** Coordinate CRM pipelines, partner outreach, and autonomous bot fleets on private Git repos with strict PII and boundary controls. → [CRM, Outreach & Ops Handbook](handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Autonomous Bot Fleet & Company Ops Handbook](handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [External Bots & Automated Streams Handbook](handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Domain 9 — Scientific Research, AutoResearch & Lean 4 Proof Swarms

- **Scientific Research & Theory Programmes:** Track hypotheses, typed reasoning links, stale-premise alerts, and literature pipelines integrated with arXiv and Zenodo. → [Research & Theory Handbook](handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [OpenResearch & Scientific Swarms Handbook](handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **Autonomous Optimization & AutoResearch Ratchets:** Run mechanical-oracle optimization loops across ML, math, and symbolic benchmarks with greedy or beam frontiers and automatic regression rollback. → [Experiments & AutoResearch Handbook](handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **Large-Scale Lean 4 Proof Swarms:** Coordinate 5–100+ parallel agents proving Lean 4 theorems against frozen statement interfaces with disjoint leaf DAGs, dead-branch pruning, and axiom soundness audits. → [Lean 4 Proof Swarms Handbook](handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## Core Reference & Governance

- **Commands & Architecture:** [CLI Reference](CLI_REFERENCE.md) · [Platform Architecture Map](PLATFORM_ARCHITECTURE_MAP.md) · [Architecture](ARCHITECTURE.md) · [Comparison Matrix](COMPARISON_MATRIX.md) · [Documentation Style Guide](DOCS_STYLE_GUIDE.md)
- **Catalogs & Agent Context:** [All 62 Operational Handbooks](handbooks/README.md) · [FAQ (129 Q&A)](FAQ.md) · [Vocabulary](VOCABULARY.md) · [`llms.txt`](../llms.txt)
- **Licensing, History & Contributing:** [Licensing Guide](LICENSING.md) · [Changelog](../CHANGELOG.md) · [Contributing](../CONTRIBUTING.md) · [CLA](../CLA.md) · [Provenance](../PROVENANCE.md) · [Security](../SECURITY.md)

[↑ Back to Top](#table-of-contents)
