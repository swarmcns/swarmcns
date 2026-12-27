# A2A Protocol Bridge, Multi-Lab Model Composition & Universal Agent Interop Handbook

A practical guide to exposing SwarmCNS over the loopback-first Agent-to-Agent (A2A) protocol, composing distinct AI model labs inside a single task for lower cost and unbiased verification, running non-destructive memory consolidation, and connecting 9 external agent frameworks with zero core dependencies. Written for both **developers integrating external agent runtimes** and **operators hardening multi-lab governance**.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Teams rarely standardize on a single agent framework or model vendor forever. SwarmCNS keeps your repository as the shared control plane while adding four interoperable building blocks that work with zero cloud servers and zero new core dependencies.

- **Loopback-First A2A Protocol Bridge (`cns a2a`):** Exposes your SwarmCNS board, frontier, recall, and card-claim skills over standard A2A JSON-RPC (`GET /.well-known/agent.json` and `POST /a2a`). Binds strictly to `127.0.0.1` by default with bearer token authentication and strict scope clamping.
- **Within-Task Multi-Lab Model Composition (`cns models --compose`):** Assigns specialized tiers to four step classes (`triage_and_format`, `plan_and_architect`, `implement`, `blind_verify`) so cheap models handle formatting while a **different model lab** performs blind verification.
- **Observational Memory Consolidation (`cns recall --consolidate`):** Opt-in cleanup pass that distills aged board archives, closed epics, and rewind notes into compact, cited digests using deterministic `$0` extraction by default. Never modifies decisions, verification receipts, or tracked Git history.
- **Universal 9-Framework Interop Pack:** Ready-to-run starter adapters in `examples/integrations/agent-frameworks/` bridge LangGraph, CrewAI, Google ADK, OpenAI Agents SDK, Agno, Mastra, AWS Strands, Microsoft Agent Framework, and Swarms/Dify into SwarmCNS via MCP and A2A.

All four capabilities stay **opt-in and non-destructive** — existing solo and multi-IDE workflows keep zero extra overhead until you turn them on.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role / Team | Trigger | Capability Used | Practical Outcome |
| :--- | :--- | :--- | :--- |
| **Multi-Framework Platform Teams** | Connecting Agno, Mastra, LangGraph, or Strands agents to one shared repo board | `cns a2a serve` + 9 Framework Adapters | External frameworks discover skills via Agent Card and stop cleanly on `input-required` gates |
| **Cost-Conscious Engineering Leads** | Paying frontier rates for trivial triage and formatting steps | `cns models preset apply` + `cns usage leaderboard --by-step-class` | Routes triage to low-cost models, tracks savings per step class, and enforces cross-lab verification |
| **Compliance & Security Teams** | Keeping sensitive repository data off non-compliant providers | Per-scope egress policy (`standard` / `zdr_only` / `local_only`) | Rejects model steps whose provider violates the scope's egress policy |
| **Long-Running Research Swarms** | Aged board archives and rewind notes cluttering recall queries | `cns recall --consolidate` | Distills aged observations into cited episodic digests partitioned strictly by privacy scope |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose a team runs a Mastra TypeScript orchestrator alongside an Agno Python auditor on the same SwarmCNS repository.

1. **Issue scoped A2A tokens:** The operator creates a short-lived `readonly` token scoped to `public` for the Agno auditor and inspects the public Agent Card.
2. **Apply a balanced multi-lab preset:** From the Dashboard (**Settings → Models & AI → A2A Bridge & Model Composition**) or CLI, the operator selects `balanced_multi_lab`. Fast triage runs on Gemini Flash, implementation runs on Claude Sonnet, and blind verification is locked to Gemini Pro so `lab(blind_verify) != lab(implement)`.
3. **Run tasks over A2A:** An external client calls `tasks/send` on `http://127.0.0.1:8768/a2a`. Read queries return structured JSON immediately; any task hitting a human approval gate returns state `input-required` with the exact request or decision ID.
4. **Review FinOps savings:** After several cards complete, `cns usage leaderboard --by-step-class` breaks down token spend across triage, planning, implementation, and blind verification compared against a single-model baseline.
5. **Consolidate aged memory:** Once a sprint archive ages past 14 days, a dry-run followed by a real consolidation pass summarizes duplicate observations into cited digests while keeping `DECISIONS.md` and verification receipts untouched.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Inspect the Agent Card, Mint a Token & Start the A2A Server

Verify your A2A metadata first, mint a scoped bearer token stored in `0o600` `.cns-local/a2a_tokens.json`, and run the loopback server.

```bash
# Print the public /.well-known/agent.json Agent Card
cns a2a card --profile readonly

# Create a scoped bearer token (default profile: readonly)
cns a2a token create --label agno-auditor --profile readonly --scope public

# List token metadata (never prints raw tokens or SHA-256 hashes)
cns a2a token list

# Validate server settings without binding a socket
cns a2a serve --profile readonly --check-only

# Start the loopback-only A2A JSON-RPC server (default 127.0.0.1:8768)
cns a2a serve --profile readonly --host 127.0.0.1 --port 8768

# Revoke a token when finished
cns a2a token revoke --label agno-auditor
```

### Step 2: Inspect & Apply Multi-Lab Model Composition Presets

Preview the built-in presets before writing configuration, then apply your choice to `cns/cns_repo_config.yaml` (or use the writable Dashboard under **Settings → Models & AI → A2A Bridge & Model Composition**).

```bash
# List built-in starter presets
cns models preset list

# Inspect the effective 4-step composition plan for a privacy scope
cns models --compose --scope public

# Preview a preset without modifying config
cns models preset apply balanced_multi_lab --dry-run

# Apply a starter preset (balanced_multi_lab, budget_guarded, or high_assurance_cross_lab)
cns models preset apply balanced_multi_lab
```

### Step 3: Check Per-Step-Class FinOps Savings

Compare actual cost across the four step classes against a single-model baseline run.

```bash
# Emit per-step-class cost breakdown and composition savings
cns usage leaderboard --by-step-class

# Machine-readable JSON output for reporting
cns usage leaderboard --by-step-class --json
```

### Step 4: Run Opt-In Observational Memory Consolidation

Always preview with `--dry-run` before persisting digests. Consolidation is disabled by default on lightweight repositories.

```bash
# Preview deterministic $0 consolidation on observations older than 14 days
cns recall --consolidate --dry-run --scope public --after-days 14

# Persist cited public-scope digests (never alters DECISIONS.md or receipts)
cns recall --consolidate --scope public --after-days 14

# Run a separate isolated pass for local private observations
cns recall --consolidate --scope local_private --after-days 14
```

### Step 5: Connect Any of the 9 Agent Frameworks

Install only the external framework SDK you want inside your worker environment — never inside SwarmCNS core. Generate a matching MCP config block alongside your A2A server:

```bash
# Generate least-privilege MCP config for an external builder agent
cns mcp config --repo /path/to/your-repo --profile core --client generic --agent framework-worker

# Generate read-only MCP config for an external auditor agent
cns mcp config --repo /path/to/your-repo --profile readonly --client generic --agent framework-auditor
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 A2A Protocol Endpoints, Profiles & Formal Gate

| Surface | Path / Command | Behavior & Guardrails |
| :--- | :--- | :--- |
| **Agent Card** | `GET /.well-known/agent.json` | Emits static public capability metadata (`protocolVersion: "0.2.5"`, supported skills, bearer auth scheme, and input/output schemas) with zero non-public scope names or counts |
| **JSON-RPC Endpoint** | `POST /a2a` | Handles `tasks/send`, `tasks/get`, and `tasks/cancel`; maps human approval or decision gates to A2A `input-required` with exact request/decision IDs |
| **Loopback Default** | `--host 127.0.0.1 --port 8768` | Accepts `127.0.0.1`, `::1`, and `localhost` only; non-loopback binds fail closed unless `--allow-non-loopback` is passed explicitly |
| **Token Store** | `0o600` `.cns-local/a2a_tokens.json` | Stores SHA-256 token digests only, enforces `60s..86400s` TTLs for `cloud_worker` tokens, and uses constant-time comparison |
| **Profile Ceiling** | `readonly`, `cloud_worker`, `core`, `full` | Monotonic clamping proved in `A2aProfileGateMatrix.lean` (`readonly` strictly read-only; human-only escape tools always denied) |

Supported A2A skills include `triage_ready_cards`, `read_frontier`, `claim_and_verify_card`, `blind_audit_card`, and `recall_memory`.

### 5.2 Multi-Lab Model Composition Presets & Egress Policies

| Preset | `triage_and_format` | `plan_and_architect` | `implement` | `blind_verify` | Baseline |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `balanced_multi_lab` | Gemini `gemini-2.5-flash` (low) | Anthropic `claude-sonnet-4-6` (standard) | Anthropic `claude-sonnet-4-6` (standard) | Google `gemini-2.5-pro` (frontier) | `claude-sonnet-4-6` |
| `budget_guarded` | Gemini `gemini-2.5-flash` (low) | OpenAI `gpt-5-mini` (low) | OpenAI `gpt-5-mini` (low) | Google `gemini-2.5-flash` (low) | `claude-sonnet-4-6` |
| `high_assurance_cross_lab` | Gemini `gemini-2.5-flash` (low) | Anthropic `claude-opus-4-6` (frontier) | Anthropic `claude-sonnet-4-6` (standard) | OpenAI `gpt-5.4` (frontier) | `claude-opus-4-6` |

- **Cross-lab enforcement:** Every valid plan enforces `lab(blind_verify) != lab(implement)` mechanically so the implementing vendor never grades its own work.
- **Egress policies:** Per-scope settings support `standard`, `zdr_only` (zero data retention providers only), and `local_only` (loopback/local runtimes such as `local`, `ollama`, `lmstudio`, `vllm`, or `llamacpp`).
- **Dashboard API & UI:** `GET /api/a2a-composition` returns Agent Card metadata, owner-gated token metadata, the resolved composition plan, and built-in presets. When the Dashboard runs with `--writable` and local owner clearance, `POST /api/models/composition-preset` applies presets with CSRF validation; read-only mode displays the CLI command fallback. All UI strings are localized across all 14 supported locales including Arabic and Hebrew RTL layout.

### 5.3 Observational Memory Consolidation Safety Rules

| Option | Default | Behavior |
| :--- | :--- | :--- |
| `--dry-run` | Off | Computes deterministic consolidation counts without persisting digests |
| `--scope` | All permitted | Partitions scans and persisted digests strictly by privacy scope (`public`, `repo_private`, `local_private`, or custom scope IDs) |
| `--after-days` | `14` | Minimum age in days before archived threads, closed epics, or rewind notes become eligible |
| Mode (`recall.consolidate.mode`) | `extractive` | Deterministic `$0` extractive mode by default; opt-in `triage_model` mode uses the configured `triage_and_format` model |

- **Immutability guarantee:** Consolidation preserves `source_id` citations and **never** edits or deletes `DECISIONS.md`, verification receipts, or tracked Git history.

### 5.4 All 9 Agent Framework Adapters (`examples/integrations/agent-frameworks/`)

| Framework | Entry Point | Integration Highlights |
| :--- | :--- | :--- |
| **LangGraph** | `langgraph/swarmcns_langgraph_worker.py` | `MultiServerMCPClient`, `structuredContent` parsing, and `interrupt()` on `needs_human` |
| **CrewAI** | `crewai/swarmcns_crewai_worker.py` | `MCPServerAdapter` pairing a `readonly` auditor with a `core` builder |
| **Google ADK** | `google_adk/swarmcns_adk_worker.py` | `MCPToolset` reading `2025-06-18` `ToolAnnotations` and `structuredContent` |
| **OpenAI Agents SDK** | `openai_agents/swarmcns_openai_worker.py` | `MCPServerStdio` with `tool_filter` blocking human-only escape tools |
| **Agno (`AgentOS`)** | `agno/swarmcns_agno_team.py` | Nested `AgentOS` team combining MCP and A2A `blind_audit_card` with `--self-test` |
| **Mastra (TypeScript)** | `mastra/swarmcns_mastra_workflow.ts` | Erasable-TypeScript workflow bridging `stdio` MCP and `suspend()`/`resume` interrupts |
| **AWS Strands** | `aws_strands/swarmcns_strands_swarm.py` | Peer-to-peer swarm with linked Git worktree checks and `readonly` filtering |
| **Microsoft Agent Framework (`v1.0`)** | `microsoft_agent_framework/swarmcns_maf_orchestrator.py` | Magentic-One / graph orchestrator with non-bypassable human checkpoint objects |
| **Swarms & Dify** | `swarms_and_dify/swarmcns_swarms_recipe.py`, `swarms_and_dify/dify_mcp_tool_node.json` | Thin `SequentialWorkflow` recipe for Swarms and declarative MCP/A2A tool node JSON for Dify |

### 5.5 Honest Limits

- The A2A server intentionally disables streaming and push notifications (`streaming: false`, `pushNotifications: false`) to stay zero-dependency and loopback-safe.
- Default model compositions rely on provider identifiers; always confirm your configured API keys and ZDR agreements before selecting `zdr_only` or switching presets in production.
- Starter framework adapters keep zero dependencies inside SwarmCNS core; optional SDK packages must be installed and version-pinned in your external worker environment.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Handbooks Index](README.md)
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)
- [Optional Per-Task Model Routing & API Keys Handbook](MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- [Blind Review, Action Policy Gate & Credential Gateway Handbook](BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- [Cross-Model Verification & Skeptic Handbook](CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- [Comparison Matrix](../COMPARISON_MATRIX.md)
- [Agent Framework Integrations README](../../examples/integrations/agent-frameworks/README.md)
- [Security Model](../../SECURITY.md)

[↑ Back to Top](#table-of-contents)
