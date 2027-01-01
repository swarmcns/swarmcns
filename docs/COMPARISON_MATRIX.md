# SwarmCNS™ Comparison Matrix: Agent OS Platforms, Software Factories, Harnesses & Orchestration Frameworks

> **SwarmCNS is the agentic nervous system.**
> **A breakthrough cross-platform coordination layer for AI agents and swarms.**

How **SwarmCNS (`v2.20.0`)** compares with **managed AI agent operating systems**, **hosted and self-hosted software factories**, **cloud agent runtimes**, **native coding agent harnesses**, **multi-agent orchestration frameworks**, **visual LLM app builders**, and **traditional issue trackers**. Your coding models and IDEs are the **brains**; SwarmCNS connects the agents you already run across chats, IDEs, and machines in plain Git files — **supercharging** them with shared memory, `$0` local reflexes, collision-proof locking, tamper-evident verification, and safety homeostasis (**zero cloud server**, zero database, and zero mandatory API keys).

This guide is factual, fair, and practical — showing where each tool excels, where SwarmCNS differs architecturally, and when they work best **together**.

## Table of Contents

1. [The Core Architectural Difference](#1-the-core-architectural-difference)
2. [At-a-Glance Category Matrix](#2-at-a-glance-category-matrix)
3. [SwarmCNS vs. Managed Agent OS Platforms & Software Factories](#3-swarmcns-vs-managed-agent-os-platforms--software-factories)
4. [SwarmCNS vs. Cloud Agent Runtimes & Enterprise SDKs](#4-swarmcns-vs-cloud-agent-runtimes--enterprise-sdks)
5. [SwarmCNS vs. Native IDE & CLI Agent Harnesses](#5-swarmcns-vs-native-ide--cli-agent-harnesses)
6. [SwarmCNS vs. Multi-Agent Orchestration Frameworks & Visual Builders](#6-swarmcns-vs-multi-agent-orchestration-frameworks--visual-builders)
7. [SwarmCNS vs. Traditional Issue Trackers (Linear, Jira, GitHub Issues)](#7-swarmcns-vs-traditional-issue-trackers-linear-jira-github-issues)
8. [Using SwarmCNS Together With Your Existing Stack](#8-using-swarmcns-together-with-your-existing-stack)
9. [When to Choose SwarmCNS — And When Not To](#9-when-to-choose-swarmcns--and-when-not-to)

---

## 1. The Core Architectural Difference

Most tools in the AI agent ecosystem fall into one of four layers:

1. **Agent Harnesses** (Claude Code, OpenAI Codex, Antigravity, Cursor, Aider, `the-harness`) wrap an LLM in a tool-calling loop to read files, edit code, and run commands.
2. **Managed Agent OS & Software Factories** (SPIRITT, SuperPlane, Factory.ai Droids, Cognition Devin, OpenHands Cloud) run autonomous agents for you in isolated cloud sandboxes or self-hosted runners, connecting apps and opening pull requests asynchronously.
3. **Cloud Runtimes & Enterprise Agent SDKs** (Agno / AgentOS, AWS Strands + Bedrock AgentCore, Microsoft Agent Framework v1.0) give engineering teams production APIs, microVMs, identity, and telemetry for shipping custom agent services.
4. **Orchestration Frameworks & Visual App Builders** (LangGraph, CrewAI, Swarms, Mastra, Dify) let developers build custom stateful agent graphs, typed workflows, or visual RAG applications.

**SwarmCNS occupies a distinct layer: the Git-native, local-first control plane that coordinates the agents you already run.** Built-in IDE swarms (in Antigravity, Claude Code, Codex, and Cursor) are ephemeral and single-tool. Instead of replacing them or requiring a cloud server, SwarmCNS defaults to a clean **Thin Repo** (`<80` lines of declarative config, zero vendored Python) with automatic hidden `refs/cns/*` sync and consent-first zero-diff `cns join`.

On top of that lightweight core (`new -> claim -> verify -> release -> checkpoint`), teams can opt into **progressive 1 → 10,000+ agent scaling** (`git_indexed` 3-DB WAL + `federated_refs` multi-pod bare mirrors, Shared Cortex, and speculative `cns merge-train`), **Worktree Race Mode** with `outside_conflict` merge auditing and the **Herdr** plugin pack, **Mission Lenses** with 4-tier epistemic verification marks and sandboxed View Plugins, **Blind Review**, default-deny **Action Policy Gate** with single-use approvals, a **Zero-Secret Loopback Credential Gateway**, a loopback **A2A Protocol Bridge**, **4-step Multi-Lab Model Composition** with cross-lab blind verification, opt-in **Observational Memory Consolidation**, **9 Agent Framework Adapters**, an interactive **HiDPI Canvas Hebbian Memory Graph**, the **refreshed Live Progress Map** (Subway, Grid, Gantt with live pulsing & click-to-focus zoom), **Multi-Pod Fleet Heatmap**, **SwarmCNS Hub** (`https://hub.swarmcns.ai`) with OIDC/Sigstore attestations, composable workflows, specialist personas, named teams, dialectical panels, `cns chain` background chains, and local Constitutional Autopilot.

[↑ Back to Top](#table-of-contents)

---

## 2. At-a-Glance Category Matrix

| Dimension | **SwarmCNS (`v2.20.0`)** | Managed Agent OS & Factories *(SPIRITT, SuperPlane, Factory.ai, Devin)* | Cloud Runtimes & Enterprise SDKs *(Agno/AgentOS, AWS Strands + AgentCore, MS Agent Framework)* | Native IDE / CLI Harnesses *(Claude Code, Codex, Cursor, Aider)* | Orchestration Frameworks & Visual Builders *(LangGraph, CrewAI, Swarms, Mastra, Dify)* |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Primary Role** | Git-native control plane coordinating coding, research, and ops agents inside repos | Hosted cloud computers/runners turning tasks into PRs or business actions | Production SDKs and managed cloud runtimes for shipping custom agent services | Interactive and background coding agent loops | Libraries and visual studios for building custom LLM apps, RAG, and multi-agent flows |
| **Runs Agents For You?** | **Optional** (`cns chain`, `modules/autopilot` `cns dispatch`, opt-in `cns models` router); coordinates any agent you run | **Yes** (managed cloud sandboxes or self-hosted runners) | **Yes** (you deploy FastAPI/containers, AWS microVMs, or .NET/Python services) | **Yes** (each vendor's own model/runtime loop) | **Yes** (you author graph/workflow code or canvas nodes) |
| **Cross-IDE & Multi-Model Interop** | **Yes** (`97` MCP tools: `52/52/2/7/14/20/94/97` across `8` profiles incl. compact `core=20` & minimal `primitives=7`, 1-command `cns mcp setup`, declarative `effort` + `65536` output headroom floor, loopback **A2A Protocol Bridge**, **Multi-Lab Model Composition** [`lab(blind_verify) != lab(implement)`], `9` framework adapters, `16` `--client` presets + ACP + CLI) | Varies (mostly BYO models inside one hosted plane) | Model-agnostic; MCP and A2A supported natively | Single vendor harness (Claude-only, Codex-only, etc.) | Model-agnostic inside code or flows you build |
| **Default Repo / State Footprint** | **Thin Repo (`<80` lines, zero vendored Python)** + auto `refs/cns/*` sync + zero-diff `cns join`; Storage Substrate SPI (`git_plain`, `companion_git`, `sqlite_local`, `swarmcns.plugins`) | Vendor cloud DB / SaaS control plane (some export YAML) | Your database (Postgres/Redis/SQLite) or managed AWS AgentCore Memory/Registry | Ephemeral session transcripts + local JSON/task files | Postgres/Redis/SQLite checkpointers or self-hosted Docker DB |
| **Same-Repo File Locks & Parallel Racing** | **Built-in** (`flock`, `claim_epoch`, `owns_paths`, `protected_paths`, Remote Git CAS Leases, **Worktree Race Mode** + `outside_conflict` merge audit + Herdr pack) | Per-task sandbox or cloud computer isolation | Session/microVM isolation; repo file locks left to app code | Built-in worktrees (single vendor); no cross-IDE lock | Up to the application developer |
| **Memory & Visualization** | Git-native `DECISIONS.md`/`STATE.md`, `O(N)` GraphRAG `cns recall` + opt-in **Observational Memory Consolidation**, **Mission Lenses** (4-tier epistemic marks & View Plugins), **Shared Cortex**, **HiDPI Canvas Hebbian Memory Graph**, **Live Progress Map** (Subway/Grid/Gantt), **Multi-Pod Fleet Heatmap**, 14-locale RTL Dashboard | Vendor web dashboard and connector audit trails | Telemetry/OTel dashboards, AgentCore Observability, or Agno Control Plane | Terminal / IDE chat UI | Mastra Studio, Dify Canvas, LangSmith, or custom UIs |
| **Public Hub & Cryptographic Verification** | **Built-in** (`Owned Files SHA-256`, `HEAD`-drift & `approved_base_commit`, Holdouts, `Writer != Auditor`, **SwarmCNS Hub** `hub.swarmcns.ai` with OIDC/Sigstore attestations) | CI/preview feedback loops and action approval logs | IAM/RBAC, policy guards, and eval scorers | In-session test execution; no tamper-evident PR proof | Custom evals, scorers, and trace spans |
| **Formal Verification of Guardrails** | **132 Lean 4 modules** (`1,131` public / `1,335` total theorems, `0 sorry`) + **30 TLA+ models** (`65` configs incl. `5` `IndInv`) + **`35` `$0` Sim-Lab scenarios** + `RL-12` bloat & AST ratchets | Not documented | Not documented | Not documented | Not documented |
| **Hyperscale Scaling (Verified Receipts)** | **Progressive 3-tier Core:** **Tier 0** `git_plain` (`1–20`), **Tier 1** `git_indexed` 3-DB WAL (`20–1,000`), **Tier 2** `federated_refs` multi-pod (`1,000–10,000+`, zero artificial caps). **`$0.00` `cns sim-scale` PASS (`49.85s`):** `100` OS procs (`17.244ms` p99 steady vs `382.227ms` plain), `1,000` virtual (`0.395ms` card p95, `7/8` merge-train landed), `10,000` slope (`cpu_slope=0.900`, `mem_slope=0.965`, `0.053ms` trie p99, `0` leaks) + `4/4` `--chaos` + **3-container Git `2.47.3` `reftable` Docker E2E** (Shared Cortex, `race:2` cancel, speculative merge-train). **Hub edge:** `1,000`-agent D1 edge (`16` shards, `95.44ms` coalesce), `64`-PR Merkle heats (`128×` GH API cut), `2-of-3` federated quorum & `$200/mo` spend guards. | Scales elastically via managed cloud sandboxes / GKE microVMs (e.g., SPIRITT on Google Cloud Agent Substrate) | Scales horizontally via stateless containers, AWS AgentCore microVMs, or Kubernetes | Cloud VM scaling per vendor subscription / API tier | Scales with your hosted workers, queues, or vendor cloud |
| **Security, Blind Review & Governance** | Opt-in `Layer 0.5` AI Constitution, **Action Policy Gate** (`cns/action_policy.yaml`) + **Single-Use Approvals** + **Zero-Secret Loopback Gateway** (`cns openapi proxy`), **Blind Review** (`cns review-packet --blind`), 3-Choice Policy Studio, `8` dials, `<= 5s` kill-switch, `cns rewind` + Causal `DEC-*` Rollback Sagas | Per-integration Read/Write/Destructive rules & single-use approvals | Enterprise RBAC, SSO/SAML, IAM policies, and middleware hooks | Git undo / session checkpoints | Human-in-the-loop suspend/resume and DB checkpoints |
| **Price & License** | **100% Free** (Fair Source `FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge); zero API keys or usage markup | Commercial seat/usage/enterprise tiers (SuperPlane Apache-2.0 core + `/ee`) | Apache-2.0/MIT SDKs + pay-per-use AWS or paid control planes (Agno Pro ~$150/mo) | Subscriptions / metered tokens per vendor | Apache-2.0/MIT cores; commercial `ee/` (Mastra), multi-tenant restriction (Dify), or paid clouds |
| **Data Residency** | **100% local & Git-native** (zero outbound network calls by default; Hub is opt-in) | Cloud SaaS by default (VPC/self-host on higher tiers) | Your cloud VPC or AWS account | Local CLI or vendor cloud VMs | Wherever you deploy your service (or vendor cloud) |

[↑ Back to Top](#table-of-contents)

---

## 3. SwarmCNS vs. Managed Agent OS Platforms & Software Factories

Managed agent operating systems and software factories excel when you want a cloud service to provision isolated computers, connect SaaS apps, and execute routine backlog tickets while your laptop is closed. SwarmCNS excels when you want **multi-agent safety across IDEs you already use, local sovereignty, Git-native memory, and formally verified proof gates** with zero vendor lock-in.

| Capability | **SwarmCNS (`v2.20.0`)** | **SPIRITT** *(spiritt.ai)* | **SuperPlane (`1.1`)** | **Factory.ai (Droids)** | **Cognition Devin** | **OpenHands** |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Core Model** | Git-native control plane + opt-in local `cns dispatch` + optional Hub | Managed enterprise AI agent OS / autonomous workforce | Open-source automation engine with built-in agent runners | Multi-agent "Droids" & Missions (CLI, Desktop, CI, VPC) | Managed autonomous cloud AI software engineer | Open-source agent runtime & visual workspace |
| **License & Cost** | `FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge, `$0`, zero markup | Commercial enterprise platform (managed cloud) | Apache-2.0 core + Enterprise `/ee`; seat + usage | Commercial (Pro + metered usage; Enterprise VPC) | Commercial (Pro; Teams/Enterprise tiers) | MIT OSS (BYO keys/infra) + OpenHands Cloud |
| **App Connectors & Compute** | Zero-dep `stdio`/HTTP MCP (`97` tools), loopback A2A bridge, webhooks, trackers, pluggable `DeployTarget` SPI (incl. K8s), and local/CI runners | Dedicated cloud computers (incl. Google Cloud Agent Substrate on GKE), `1,500+` app connectors, Browser Bridge | `400+` DevOps connectors and cloud/self-hosted runners | Repo/CI/VPC Droid execution | Managed cloud VM + Slack/Linear/GitHub | Docker/VPC sandboxes or OpenHands Cloud |
| **Security & Approval Gates** | `Layer 0.5` Constitution, `owns_paths`, `writer != auditor`, Lean 4 + TLA+, `<= 5s` kill-switch | Granular Read/Write/Destructive rules per connector, external key injection, single-use approvals | CI/preview feedback loops & workspace RBAC | Automated CI guardrails & VPC isolation | Interactive feedback & PR review checks | Container isolation & sandbox test runs |
| **Cross-IDE Same-Repo Coordination** | **Built-in** (unifies `16+` tools via Thin Repo + `refs/cns/*` + Worktree Races) | Hosted workforce plane (replaces local harness silos) | Runs BYO Codex/Claude inside SuperPlane runners | Factory Droid runtime | Devin runtime | OpenHands runtime |
| **Best Fit** | Parallel local/hybrid multi-IDE teams, complex shared repos, strict privacy & verifiable proofs | Enterprise teams deploying autonomous cloud workers across `1,500+` SaaS apps with strict connector permissions | Turnkey cloud/self-hosted issue-to-PR DevOps automation | Enterprise cross-service migrations & air-gapped Droid pipelines | Hands-off async delegation of well-scoped tickets from Slack/Linear | Self-hosted, hackable open-source autonomous coding sandbox |

[↑ Back to Top](#table-of-contents)

---

## 4. SwarmCNS vs. Cloud Agent Runtimes & Enterprise SDKs

Cloud agent runtimes and enterprise SDKs are built for **application engineers deploying custom AI agent services** behind APIs, databases, or cloud microVMs. SwarmCNS is built for **developers and teams coordinating coding, research, and ops agents inside Git repositories** without standing up FastAPI servers, Postgres databases, or cloud accounts.

| Capability | **SwarmCNS (`v2.20.0`)** | **Agno / AgentOS** *(agno.com, ex-Phidata)* | **AWS Strands Agents SDK + Bedrock AgentCore** | **Microsoft Agent Framework v1.0** |
| :--- | :--- | :--- | :--- | :--- |
| **Core Model** | Git-native multi-agent control plane (zero server, zero DB) | Python SDK + production FastAPI runtime (`80+` endpoints) | Model-driven SDK (Python, TypeScript, Rust) + serverless AWS AgentCore platform | Unified **.NET + Python** successor consolidating **Semantic Kernel** + **AutoGen** |
| **License & Pricing** | `FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge (`$0`) | **Apache-2.0** SDK & AgentOS runtime (`$0` self-host) + paid Control Plane (Pro ~$150/mo, Enterprise custom) | **Apache-2.0** Strands SDK + pay-per-use managed AWS Bedrock AgentCore | **Apache-2.0 / MIT** open-source SDK (optional Azure AI Foundry hosting) |
| **Runtime & Isolation** | Local OS processes, Git worktrees, Worktree Race Mode, optional OCI sandbox | Self-hosted Docker/K8s/FastAPI inside your cloud & DB | Dedicated per-session **microVMs** on AgentCore Runtime | .NET / Python service hosting with graph-based state machines |
| **Protocols & Tooling** | `97` MCP tools (`8` profiles), loopback **A2A**, ACP, `16` IDE presets, `19` skills, Plugin SPI `1.5`, `refs/cns/*`, OIDC/Sigstore Hub | Native **MCP** & **A2A**, `100+` pre-built toolkits, JWT/RBAC, OTel | Native **MCP** & **A2A**, AgentCore Gateway, Memory, Identity, Policy/Evals, Registry | Native **MCP** & **A2A**, Sequential / Concurrent / Group Chat / **Magentic-One** orchestration |
| **Repo-Native Locks & PR Proofs** | **Built-in** (`flock`, `owns_paths`, SHA-256 PR Proof, Merge Audit, Lean 4 + TLA+) | Build in app code | Build in app code | Build in app code |
| **Best Fit** | Coordinating coding/research/ops agents across IDEs with zero cloud infra and formal proofs | Teams shipping production Python agent APIs inside their own cloud/Postgres stack | AWS-native enterprises needing managed microVM isolation, IAM identity, and serverless scale | Enterprise .NET/Python engineering teams migrating off Semantic Kernel or AutoGen onto Azure/cloud services |

[↑ Back to Top](#table-of-contents)

---

## 5. SwarmCNS vs. Native IDE & CLI Agent Harnesses

Agent harnesses are the **workers** that read code, call LLMs, and edit files. SwarmCNS sits directly beneath them as the shared operating system so multiple harnesses (or multiple chats of the same harness) never collide, repeat work, or lose context across compactions.

| Capability | **SwarmCNS (`v2.20.0`)** | **Claude Code & Agent Teams** | **OpenAI Codex (CLI / Cloud)** | **Cursor & Background Agents** | **Aider** | **`the-harness`** |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Primary Role** | Cross-harness coordination, memory, proof & safety layer | Anthropic CLI coding harness + native multi-session teams | OpenAI CLI/IDE/Cloud coding harness with worktrees | AI-first IDE + cloud VM background agents | Git-first terminal pair programmer | Lightweight open-source agent execution harness |
| **Works Across Vendors?** | **Yes** (unifies all `5` harnesses in one shared repo board) | Claude models/runtime | OpenAI models/runtime | Multi-model inside Cursor IDE/Cloud | Multi-model inside Aider CLI | Multi-model inside `the-harness` |
| **Cross-Session Memory** | Git-native `DECISIONS.md`, `STATE.md`, `O(N)` GraphRAG `cns recall`, HiDPI Hebbian Memory Graph, `cns rewind` | Shared task lists + local JSON mailboxes + `CLAUDE.md` | `AGENTS.md` + task/worktree state | IDE rules/indexing + thread history | Tree-sitter repo map + Git commits | Session memory + harness state |
| **Parallel Best-of-N Worktree Racing** | **Built-in** (**Worktree Race Mode** with disjoint ports, read-only verifier, atomic CAS land & Herdr pack) | Manual worktrees / teams | Manual worktrees | Parallel cloud agents | Single working tree | Single loop |
| **Cross-Model `Writer != Auditor`** | **Mechanical & CI-enforced** (`cns_proof` + `master_policy.yaml`) | Same-family by default | Same-family by default | Manual model switching | Manual | Manual / prompt-based |
| **Local Dashboard & FinOps** | 14-language RTL Dashboard (`3,947` keys) + Live Progress Map + Multi-Pod Fleet Heatmap + `cns top` + FinOps ledger | Terminal / IDE UI | CLI / Codex App UI | Cursor IDE / Web UI | Terminal | Terminal |

[↑ Back to Top](#table-of-contents)

---

## 6. SwarmCNS vs. Multi-Agent Orchestration Frameworks & Visual Builders

Orchestration frameworks and visual builders help you **program or draw custom multi-agent applications** (chatbots, RAG pipelines, automated workflows). SwarmCNS helps you **coordinate real coding, research, and ops agents operating directly on a Git repository** with formal verification, file locks, and tamper-evident proofs.

| Capability | **SwarmCNS (`v2.20.0`)** | **Gas Town / Beads** | **LangGraph** | **CrewAI** | **Swarms** *(swarms.ai)* | **Mastra** *(mastra.ai)* | **Dify** *(dify.ai)* |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Category** | Git-native AI control plane | Terminal/tmux dark factory + Dolt SQL graph | Stateful graph orchestration SDK | Role-based multi-agent Python SDK | Python & Rust (`swarms-rs`) multi-agent topology framework | **TypeScript-first** agent & workflow framework | Visual drag-and-drop LLM app, RAG & workflow platform |
| **License & Pricing** | `FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge (`$0`) | OSS | MIT core + paid LangSmith/Platform | MIT core + CrewAI Enterprise | **Apache-2.0** OSS + Swarms Cloud | **Apache-2.0** core + commercial `ee/` | **Dify Open Source License** *(Apache-2.0 + multi-tenant SaaS restriction)* + Cloud/Enterprise |
| **Language / Runtime** | Pure Python 3.10+ stdlib + `PyYAML`; zero DB, zero server | `tmux` + Dolt Git-versioned SQL DB | Python / JS + Postgres/Redis/SQLite | Python library | Python + Rust (`swarms-rs` ~6ms cold start) | TypeScript / Next.js / Node.js + DB adapters | Docker Compose (Community), Cloud, Enterprise VPC/Helm |
| **Key Orchestration Primitives** | Atomic claims, `cns chain`, `13` personas, `5` teams, `/cns-panel`, `/cns-flow`, Worktree Races | "Mayor" PM prompt over tmux workers | `StateGraph` nodes, edges, `interrupt()` checkpoints | `Crews` & `Flows` with role delegation | Sequential, Concurrent, Hierarchical, **`GraphWorkflow`** (`rustworkx`/DAGWorkflow), MCP | Typed Zod workflows (`.then`/`.branch`/`.parallel`), suspend/resume, memory, evals, **Mastra Studio** | Node-based Workflows & Chatflows, end-to-end **RAG Knowledge** pipeline, agent tools & MCP |
| **Repo Verification & Formal Guarantees** | SHA-256 PR Proof, Merge Audit, Hub OIDC/Sigstore, **132 Lean 4** + **30 TLA+** (`65` configs) + **`35` `$0` Sim-Lab** | No standardized PR Proof Action | Build your own | Build your own | Build your own | Built-in LLM evals/scorers & OTel spans | Workflow logs, eval integrations & Enterprise audit logs |
| **Best Fit** | Parallel multi-IDE software/research/ops teams needing locks, proofs & zero infra | Terminal-native autonomous agent colonies | Custom stateful AI apps & backend agents | Role-based Python multi-agent pipelines | High-throughput Python/Rust graph topologies & Swarms Cloud | TS/JS product teams building AI features inside Next.js/Node apps | Cross-functional teams visually building RAG chatbots & internal LLM workflows |

[↑ Back to Top](#table-of-contents)

---

## 7. SwarmCNS vs. Traditional Issue Trackers (Linear, Jira, GitHub Issues)

Linear, Jira, and GitHub Issues are built for **human project tracking** in a cloud SaaS database. They do not enforce local file-scope locks, atomic claim epochs, worktree race landing, `Owned Files SHA-256` verification receipts, or cross-model Skeptic QA.

SwarmCNS does not require you to abandon them: enable `--with-module trackers` or `--with-module github_bridge` to pull filtered active working sets from Jira, Linear, Trello, Notion, or GitHub Issues into quarantined thin SwarmCNS cards (`<= 4 KB`, fenced against prompt injection) and post compact SHA-256 verification summaries back automatically.

- **Learn more:** [Selective Tracker & CRM Bridge Handbook](handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Dual-MCP Jira & Linear Recipe](../examples/integrations/dual-mcp-jira-linear.md) · [IDE Plugins & GitHub Bridge Handbook](handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md)

[↑ Back to Top](#table-of-contents)

---

## 8. Using SwarmCNS Together With Your Existing Stack

Because SwarmCNS ships as a `<80`-line Thin Repo plus local `stdio`/HTTP MCP (`97` tools), loopback A2A, ACP, and drop-in CI checks, it composes cleanly alongside every category above:

| If you already use... | How SwarmCNS pairs with it | Recipe / Handbook |
| :--- | :--- | :--- |
| **Claude Code, Codex, Antigravity, Cursor, Gemini CLI, Zed, Goose, Amp** | Connect all of them simultaneously via `cns mcp config --client <name>` so they share one board, file locks, memory, and FinOps ledger | [Chief of Staff MCP Handbook](handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) |
| **Herdr & Parallel Worktrees** | Run best-of-N Worktree Races, audit `outside_conflict` merges, and export `PRIV-06`-safe `herdr-dagr` JSON with the thin Herdr plugin | [Worktree Race & Herdr Handbook](handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) |
| **SuperPlane** | Add `Verified by SwarmCNS` (`swarmcns/swarmcns/actions/cns-proof-check@v2`) as a required PR merge check inside `.superplane/main.yml` | [SuperPlane Recipe](../examples/integrations/superplane-verified-by-cns.md) |
| **SPIRITT / Devin / OpenHands / Factory.ai / Jules** | Dispatch cloud sandboxes on claimed SwarmCNS cards, connect scoped `cloud_worker` HTTP MCP (`14` tools), and verify PRs with SHA-256 proof packets | [Cloud Workers & Sandbox Handbook](handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) |
| **Agno / AWS Strands / MS Agent Framework / LangGraph / CrewAI / OpenAI Agents / Google ADK / Swarms / Mastra / Dify** | Connect custom agent apps via **9 zero-core-dep starter adapters** (`examples/integrations/agent-frameworks/`), `cns mcp serve` (`stdio`/HTTP), **A2A Protocol Bridge** (`cns a2a serve`), or `cns acp serve` | [A2A & Universal Agent Interop Handbook](handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **Jira, Linear, GitHub Issues, Sentry, Datadog** | Pair Atlassian Remote MCP or Linear MCP side-by-side with SwarmCNS MCP (`<= 25` tickets, zero repo OAuth keys), or sync filtered working sets into quarantined cards with opt-in SHA-256 proof write-back | [Dual-MCP Recipe](../examples/integrations/dual-mcp-jira-linear.md) · [Tracker & CRM Bridge Handbook](handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) |
| **GitLab CI & Bitbucket Pipelines** | Enforce **Verified by SwarmCNS** merge/pull-request gates (`cns check-pr --strict`) with full non-shallow Git history and `cns-proof-packet.json` artifacts | [GitLab CI Template](../examples/ci/gitlab-ci-cns-proof.yml) · [Bitbucket Pipelines Template](../examples/ci/bitbucket-pipelines-cns-proof.yml) |

[↑ Back to Top](#table-of-contents)

---

## 9. When to Choose SwarmCNS — And When Not To

- **Choose SwarmCNS when:**
  - You run multiple AI coding agents or parallel chats (across one or several tools) on shared code and want **zero file collisions**, persistent Git-native memory, **Worktree Race Mode**, and tamper-evident PR proof.
  - You want **100% free, local-first, zero-database, zero-API-key** infrastructure with a clean Thin-Repo footprint (`<80` lines), strict privacy (`PRIV-06`), and opt-in **SwarmCNS Hub** OIDC/Sigstore attestation.
  - You want **mechanical, formally verified guardrails** (Holdout Scenarios, `Writer != Auditor`, `<= 5s` kill-switch, **132 Lean 4 modules** / **30 TLA+ models** / **`35` `$0` Sim-Lab scenarios**) rather than prompt-only reminders.
- **Pair SwarmCNS with (or prefer) another tool when:**
  - You need a **hosted cloud workforce** operating `1,500+` SaaS apps (`SPIRITT`), **managed per-session cloud microVMs** (`AWS Bedrock AgentCore`), or **enterprise .NET/Python/TS app SDKs** (`Microsoft Agent Framework`, `Agno`, `Mastra`, `Swarms`, `LangGraph`).
  - You need a **visual drag-and-drop RAG & LLM app builder** (`Dify`). In all of these cases, SwarmCNS's `Verified by SwarmCNS` PR Proof Action and `stdio`/HTTP MCP server still layer seamlessly on top to coordinate repo work and verify merges.

---

*See also: [README](../README.md) · [Capabilities Directory](CAPABILITIES.md) · [DeployTarget SPI](DEPLOY_TARGET_SPI.md) · [Platform Architecture Map](PLATFORM_ARCHITECTURE_MAP.md) · [Architecture & Limits](ARCHITECTURE.md) · [All 62 Handbooks](handbooks/README.md) · [Calibrated Decisions SPI Handbook](handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Human /recap & Anti-YOLO Briefs Handbook](handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md) · [Portable Single-Namespace Kubernetes Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) · [Multi-Repo Self-Org, Modular Rules, Hooks & Unified Attention Handbook](handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [Adaptive Orchestration Handbook](handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [A2A & Universal Agent Interop Handbook](handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [Blind Review & Action Policy Handbook](handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [Mission Lenses & View Plugins Handbook](handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [Hyperscale Swarms Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [SwarmCNS Hub & Duels Handbook](handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [Worktree Race & Herdr Handbook](handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [Thin-Repo & `cns join` Handbook](handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Storage Substrate SPI Handbook](handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [FAQ (129 Q&A)](FAQ.md)*

[↑ Back to Top](#table-of-contents)
