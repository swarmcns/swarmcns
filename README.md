<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — The Central Nervous System for AI Coding Agents](docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Git-Native Control Plane for AI Coding Agents

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](requirements.txt)

**SwarmCNS™ stops AI coding agents from losing context on chat resets or overwriting each other's work — from one developer on a laptop to thousands of always-on agents across an enterprise.** Your AI tools do the coding; SwarmCNS coordinates them in plain Git files with shared memory, file locks, verified test proof, and human-owned guardrails — zero cloud server, zero database, and free for personal and commercial use.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[Quick Start](QUICKSTART.md) · [**Capabilities Directory**](docs/CAPABILITIES.md) · [Dashboard Tour](docs/DASHBOARD_TOUR.md) · [Comparison](docs/COMPARISON_MATRIX.md) · [Security](SECURITY.md) · [All 62 Guides](docs/handbooks/README.md)

*Languages: 🇺🇸 **English** · 🇨🇳 [简体中文](docs/i18n/README.zh-CN.md) · 🇯🇵 [日本語](docs/i18n/README.ja.md) · 🇰🇷 [한국어](docs/i18n/README.ko.md) · 🇪🇸 [Español](docs/i18n/README.es.md) · 🇧🇷 [Português](docs/i18n/README.pt-BR.md) · 🇩🇪 [Deutsch](docs/i18n/README.de.md) · 🇫🇷 [Français](docs/i18n/README.fr.md)* *(Dashboard UI supports **14 languages** incl. Arabic & Hebrew RTL · AI agents: read [`llms.txt`](llms.txt))*

---

![SwarmCNS Live Local Dashboard Overview](docs/images/dashboard-overview.png)
*Local, zero-CDN Dashboard (`cns ui`) for tracking active work, instant context recaps, dependency maps, and owner approvals — see the [Dashboard Tour](docs/DASHBOARD_TOUR.md).*

---

## Why Teams & Enterprises Adopt SwarmCNS

Adopt SwarmCNS without changing your AI vendor, standing up a SaaS database, or locking your engineering org into one platform. Start with one developer in 60 seconds and scale to a company-wide control plane using the same plain Git files.

| Operating Mode | Setup | Who It's For | How It Works |
| :--- | :--- | :--- | :--- |
| **1. Solo Local** | 1 IDE on 1 laptop | Individual developers | Keeps decisions, active tasks, and instant recaps in Git so chat resets never wipe project context ([Quick Start](QUICKSTART.md)). |
| **2. Multi-IDE on One Device** | Parallel IDEs & chats on 1 repo | Power devs & tech leads | Shares memory and atomic file locks across Claude Code, Codex, Cursor, and Antigravity so parallel sessions stop colliding ([Local Metaswarm](docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. Multi-Device & Distributed Teams** | Teammates & laptops via Git | Engineering squads & OSS teams | Syncs shared state over hidden Git refs with zero central server, fork-safe read-only fallbacks, and verified PR checks ([Multi-User Admin](docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. Remote 24/7 & Enterprise Cloud** | CI, Kubernetes & custom targets | Regulated orgs & platform teams | Runs always-on agents in single-namespace Kubernetes or any internal cloud via the pluggable DeployTarget SPI ([DeployTarget SPI](docs/DEPLOY_TARGET_SPI.md) · [Kubernetes Guide](docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **Scales from 1 to 10,000+ agents with zero complexity tax:** Plain Git Markdown by default; opt-in indexed pools, merge trains, and federated multi-pod mirrors only when your fleet grows.
- **Zero vendor lock-in:** Connect through 97 MCP tools across 8 least-privilege profiles, native ACP, and loopback A2A with 19 on-demand IDE skills and Plugin SPI 1.5.
- **Formally verified safety, not prompt hopes:** Core locking, privacy, and failover rules are backed by **132 Lean 4 proof modules** (`1,131` public / `1,335` total theorems, `0 sorry`), **30 TLA+ models** (`65` configs), and a **`<= 5s` global kill switch** ([Verification](docs/VERIFICATION.md)).
- **Total human control & free for internal enterprise use:** Fair Source (`FSL-1.1-Apache-2.0`, auto-converts to `Apache-2.0` after 2 years; edge plugins & CI Actions are `Apache-2.0`), zero outbound cloud calls by default, and human-owned approval gates ([Licensing](docs/LICENSING.md)).

*Works with: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · and any MCP, ACP, or A2A client.*

---

## Quick Start (60 Seconds)

Requires **Git** and **Python 3.10+** (`PyYAML`). Install once, initialize a lightweight Thin Repo (four declarative files, zero vendored Python), and open the local loopback Dashboard:

```sh
pip install swarmcns
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns ui
```

Once connected, tell any AI agent *"card this in your CNS"* or run `/recap` to reload context in under 15 seconds — or paste the [Get Started Prompt](instructions/GET_STARTED_PROMPT.md) (or test on a copy with the [Dry Run Prompt](instructions/DRY_RUN_PROMPT.md)). For air-gapped vendored installs, IDE plugins, and safe upgrades, see the [Installation Guide](docs/INSTALLATION.md).

<details>
<summary><b>60-Second Disposable Trial (Zero Risk — Delete With Zero Trace)</b></summary>

Try capture, instant `/recap`, and risk-flagged decision briefs inside a temporary folder ([full agent prompt](instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)), or explore the bundled synthetic **Demo Project** with `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`.

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

</details>

---

## Live Dashboard & Visual Tour

The zero-CDN, 14-language local Dashboard binds strictly to loopback (`127.0.0.1`) and runs read-only unless `--writable` is passed. Explore Kanban, Board & Swarms, Owner Attention, FinOps, Orchestration, and Light Mode in the [Dashboard Tour](docs/DASHBOARD_TOUR.md).

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-recap-drawer.png" alt="Instant Human Recap Foldout">
      <br><b>Instant Human Recap Foldout</b> — Reload full context in under 15 seconds with goals, key decisions, open questions, and next moves.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-dag.png" alt="Dependency Map and Critical Path">
      <br><b>Dependency Map &amp; Critical Path</b> — Zoomable work graph with active-epic focus, critical-path highlighting, and live minimap.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-knowledge-graph.png" alt="Knowledge Graph Multi-Scale Zoom">
      <br><b>Knowledge Graph (Macro / Meso / Micro)</b> — Multi-scale zoom connecting specs, decisions, cards, and verification evidence.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-knowledge.png" alt="Memory Graph and Local Recall">
      <br><b>Memory Graph &amp; Local Recall</b> — Live view of connected project knowledge, relation filters, and operator insights.
    </td>
  </tr>
</table>

<details>
<summary><b>More Views: Mission Lenses, Setup Wizard, Scaling Planner &amp; A2A Bridge</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-mission-lens.png" alt="Mission Lenses and Proof Frontier">
      <br><b>Mission Lenses &amp; Proof Frontier</b> — Track Lean 4 proof trees, experiment climbs, and verification marks.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-purpose-wizard.png" alt="Repository Purpose Setup Wizard">
      <br><b>Repository Purpose Setup Wizard</b> — Tailor coding, Lean 4, research, and ops modules in one click.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/images/dashboard-pods-scaling.png" alt="Scaling and Hyperscale Pods Planner">
      <br><b>Scaling &amp; Pod Planner</b> — Size Tier 0/1/2 topologies and partition epics with clean drain and collapse controls.
    </td>
    <td width="50%">
      <img src="docs/images/dashboard-a2a-models.png" alt="A2A Bridge and Multi-Lab Models">
      <br><b>A2A Bridge &amp; Multi-Lab Models</b> — Loopback agent bridge and cross-lab model presets with scope guardrails.
    </td>
  </tr>
</table>

</details>

---

## What Stops Breaking

- **Context resets stop wiping progress:** Decisions, active tasks, and local graph recall live in Git, so every new session reloads full context in seconds instead of starting from scratch.
- **Parallel edits stop colliding:** Atomic card locks, declared file ownership, and linked Git worktrees prevent concurrent IDEs and agents from overwriting each other's changes.
- **Fake-done claims stop passing review:** Completed work carries SHA-256 test receipts tied to owned files, backed by optional blind and cross-model checks ([PR Proof Handbook](docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **Runaway loops stop burning budget:** Stall watchdogs, retry breakers, hard USD caps, and a `<= 5s` global kill switch halt wasted spend before it spreads.
- **Vendor lock-in disappears:** Plain Git files, open SPIs, and opt-in [workflows, teams, personas, and review panels](docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) stay portable across every AI provider and IDE.

---

## Scale, Formal Safety & SwarmCNS Hub

SwarmCNS keeps plain Git Markdown as the default so small repos pay zero overhead, unlocking indexed storage and multi-pod federation only as your fleet grows ([Hyperscale Swarms Handbook](docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| Tier | Mode | Fleet Size | Architecture |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(default)* | `1–20` agents | Plain Markdown, zero SQLite imports, zero daemons, atomic locks, and priority-preserving boards. |
| **Tier 1** | `git_indexed` *(opt-in)* | `20–1,000` agents | Sharded cards, pooled WAL databases, fast trie leases, shared blackboard recall, and speculative merge trains. |
| **Tier 2** | `federated_refs` *(multi-pod)* | `1,000–10,000+` agents | Multi-pod bare Git mirrors, pluggable lease/board/sync SPIs, tiered merge trains, and fleet heatmaps. |

Core safety and routing invariants are verified by **132 Lean 4 proof modules** (`1,131` public / `1,335` total theorems, `0 sorry`, live-exported from Python), **30 TLA+ concurrency models** (`65` configs), **35 `$0` Sim-Lab scenarios**, **3,947 UI keys × 14 locales**, **62 operational Handbooks**, and **129 FAQs** ([Verification & Proofs](docs/VERIFICATION.md)). *Note: automated CI enforces Python-to-Lean parity, static safety ratchets, and simulation tests on every change; full `lake` Lean compilation requires a Lean 4 toolchain.*

Join public collaborative swarms and OIDC/Sigstore-verified Swarm Duels on **[SwarmCNS Hub](https://hub.swarmcns.ai)** ([Hub Handbook](docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). Browse every module, deploy target, and all 62 guides in the **[Capabilities Directory](docs/CAPABILITIES.md)**.

---

## Essential CLI (6 Daily Commands)

| Command | Purpose |
| :--- | :--- |
| `cns join` | Consent-first, zero-diff join on a cloned repo with automatic hidden Git ref sync |
| `cns ready --epic specs/EPIC_001_APP` | List work cards whose dependencies are satisfied |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Atomically lock a card and declare owned file paths |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Record a SHA-256 verification receipt from real tests |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Release the lock and mark work complete |
| `cns recap` | Print a concise 5-section human context recap in under 15 seconds |

See every subcommand, Metaswarm board operation, sandbox check, and MCP server flag in the [CLI Reference](docs/CLI_REFERENCE.md).

---

## What's New in `v2.20.0`

- **Portable Kubernetes & Pluggable `DeployTarget` SPI (`v2.20.0`):** Deploy single-namespace `cns-mcp` and companion services via Helm/OCI with fail-closed security gates, or plug in any cloud or on-prem target via the zero-dep `DeployTarget` SPI ([DeployTarget SPI](docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](CHANGELOG.md#2200--2027-01-01)).
- **Human `/recap`, Anti-YOLO Decision Briefs & Dashboard UX v2:** Reload full context in under 15 seconds with 5-section `/recap`, 8 blast-radius risk flags, `<50ms` cross-session search (`cns find-session`), persistent Focus Bar, `<200ms` SWR overview, portfolio auto-discovery, and 12 fresh Dashboard screenshots ([Dashboard Tour](docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](CHANGELOG.md#2200--2027-01-01)).
- **Calibrated Decisions SPI v1.5, Multi-IDE Safety & 5.5M-File Hyperscale Perf:** Domain-neutral closed-ended DecisionsEngine, hardened multi-IDE self-trust and auto-diagnosis, pruned SQLite/FTS5 tree index (`<300ms` `tools/list`), and the new [Capabilities Directory](docs/CAPABILITIES.md) ([`CHANGELOG.md#2200--2027-01-01`](CHANGELOG.md#2200--2027-01-01)).

Read the full release history in [CHANGELOG.md](CHANGELOG.md) or subscribe at [updates.swarmcns.ai](https://updates.swarmcns.ai).

---

## Fair Source License, How It Was Built & Community

### Enterprise & Fair Source Licensing

- **Free for personal, academic, research, and internal enterprise use:** Core is licensed under **`FSL-1.1-Apache-2.0`** (`Copyright (c) 2026 Nova Spivack`) and converts automatically to **`Apache-2.0`** after 2 years ([LICENSE](LICENSE) · [Licensing Guide](docs/LICENSING.md)).
- **`Apache-2.0` edge components:** CI Actions, IDE plugins, skills, and workflow templates are permissively licensed under **`Apache-2.0`**. Historical releases `<= v1.10.x` remain `AGPL-3.0-only`.
- **Platform support & commercial inquiries:** Native on macOS and Linux (Windows supported for CLI and Task Scheduler services). For commercial OEM/hosted licensing or private security reports, contact **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](SECURITY.md)).

### How SwarmCNS Was Built & Multi-Agent Provenance

Created and maintained by **Nova Spivack**, SwarmCNS grew out of coordinating roughly 15 million lines of agentic code — and now coordinates multi-IDE Metaswarms on its own codebase across:

1. **Antigravity** — Primary builder and multi-agent Metaswarm orchestrator across `v0.1` through `v2.20.0`.
2. **Claude Code** — Cross-IDE co-development, optional Theory module contributions, and multi-session testing.
3. **Codex** — Cross-IDE coordination testing, CLI refinement, and code reviews.
4. **Grok Build (formerly Cursor)** — Cross-IDE coordination testing, workspace integration, and UI iteration.

### Community & Sponsors

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **Join & follow:** [Star on GitHub](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [Announcements Atom](https://updates.swarmcns.ai/feed.atom) · [Releases Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Contribute](CONTRIBUTING.md) · [CLA](CLA.md)
- **Optional project support:** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · Optional USDT (ERC-20) tip: `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([details](https://hub.swarmcns.ai/about#support))

*AI coding agents: read [`llms.txt`](llms.txt) for a complete single-shot platform map.*
