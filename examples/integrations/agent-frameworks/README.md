# SwarmCNS™ Agent Framework Integrations (`MCP 2025-06-18` + `A2A` + Isolated Worktrees)

Connect **9 agent frameworks** directly to **SwarmCNS** over `stdio` MCP (`~/.cns/bin/cns mcp serve --profile core|readonly`), the loopback-first A2A bridge (`~/.cns/bin/cns a2a serve`), and Autopilot isolated worktree runners — with zero core dependencies.

## Table of Contents

1. [Shared Architecture & Security Contracts](#1-shared-architecture--security-contracts)
2. [Framework Adapters (All 9 Integrations)](#2-framework-adapters-all-9-integrations)
3. [Autopilot Isolated Worktree Runner](#3-autopilot-isolated-worktree-runner)

---

## 1. Shared Architecture & Security Contracts

Every adapter in this directory follows the same five SwarmCNS execution invariants:

| Invariant | How Adapters Enforce It |
| :--- | :--- |
| **Least-Privilege MCP & A2A Profiles** | Builders run with `--profile core`; researchers, planners, and auditors run with `--profile readonly`. Human-only escapes remain unconditionally `deny_human_only`. |
| **`MCP 2025-06-18` Annotations & `structuredContent`** | Tool routers inspect `annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`, `effect_class`) and parse `result["structuredContent"]` directly. |
| **`Writer != Auditor` Separation** | Builder and auditor/reviewer sessions use distinct `--agent` handles (for example, `agno-builder` vs `agno-auditor`). |
| **`needs_human` & `input-required` Escalation** | When MCP returns `outcome_state == "needs_human"` (or `"refused"`) or A2A returns `status.state == "input-required"`, workers pause/interrupt cleanly with `approval_request_id` / `decision_id` without bypassing `cns/action_policy.yaml`. |
| **`PRIV-06` & `<untrusted_*>` Fencing** | Recall/overview calls pass `exclude_private=True` by default, and `<untrusted_*>` fenced payloads are treated strictly as inert data. |

Generate a starter MCP config block or start the loopback A2A bridge for any external runtime:

```sh
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile core --client generic --agent framework-worker
```

```sh
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile readonly --client generic --agent framework-auditor
```

```sh
~/.cns/bin/cns a2a serve --repo /path/to/your-repo --profile readonly --host 127.0.0.1 --port 8768
```

[↑ Back to Top](#table-of-contents)

---

## 2. Framework Adapters (All 9 Integrations)

| Framework | Adapter Entry Point | Guide | Highlighted Pattern |
| :--- | :--- | :--- | :--- |
| **LangGraph** | [`langgraph/swarmcns_langgraph_worker.py`](langgraph/swarmcns_langgraph_worker.py) | — | `MultiServerMCPClient`, `structuredContent` parsing, and `interrupt()` on `needs_human`. |
| **CrewAI** | [`crewai/swarmcns_crewai_worker.py`](crewai/swarmcns_crewai_worker.py) | — | `MCPServerAdapter` dual-role pattern: `readonly` auditor paired with `core` builder. |
| **Google ADK** | [`google_adk/swarmcns_adk_worker.py`](google_adk/swarmcns_adk_worker.py) | — | `MCPToolset` + `StdioServerParameters` reading `2025-06-18` `ToolAnnotations` and `structuredContent`. |
| **OpenAI Agents SDK** | [`openai_agents/swarmcns_openai_worker.py`](openai_agents/swarmcns_openai_worker.py) | — | `MCPServerStdio` + `tool_filter` enforcing profile allowlists and `HUMAN_ONLY_ESCAPE` exclusion. |
| **Agno (`AgentOS`)** | [`agno/swarmcns_agno_team.py`](agno/swarmcns_agno_team.py) | [`agno/README.md`](agno/README.md) | Nested `AgentOS` team combining `core`/`readonly` MCP with A2A `blind_audit_card` and `--self-test`. |
| **Mastra (TypeScript)** | [`mastra/swarmcns_mastra_workflow.ts`](mastra/swarmcns_mastra_workflow.ts) | [`mastra/README.md`](mastra/README.md) | Erasable-TypeScript workflow bridging `stdio` MCP (`structuredContent`) and `suspend()`/`resume` interrupts. |
| **AWS Strands** | [`aws_strands/swarmcns_strands_swarm.py`](aws_strands/swarmcns_strands_swarm.py) | [`aws_strands/README.md`](aws_strands/README.md) | Peer-to-peer swarm with linked Git worktree check, `readonly` predicate filtering, and handoff gating. |
| **Microsoft Agent Framework (`v1.0`)** | [`microsoft_agent_framework/swarmcns_maf_orchestrator.py`](microsoft_agent_framework/swarmcns_maf_orchestrator.py) | [`microsoft_agent_framework/README.md`](microsoft_agent_framework/README.md) | Magentic-One / graph orchestrator pairing MCP + A2A with non-bypassable human checkpoint objects. |
| **Swarms & Dify** | [`swarms_and_dify/swarmcns_swarms_recipe.py`](swarms_and_dify/swarmcns_swarms_recipe.py), [`swarms_and_dify/dify_mcp_tool_node.json`](swarms_and_dify/dify_mcp_tool_node.json) | [`swarms_and_dify/README.md`](swarms_and_dify/README.md) | Thin `SequentialWorkflow` recipe for Swarms and declarative MCP/A2A tool node JSON for Dify. |

Install optional framework dependencies only in your external worker environment (never inside SwarmCNS core):

```sh
pip install langgraph langchain-mcp-adapters
```

```sh
pip install crewai crewai-tools mcp
```

```sh
pip install google-adk mcp
```

```sh
pip install openai-agents mcp
```

```sh
pip install agno mcp
```

```sh
npm install @mastra/core @mastra/mcp
```

```sh
pip install strands-agents mcp
```

```sh
pip install agent-framework
```

[↑ Back to Top](#table-of-contents)

---

## 3. Autopilot Isolated Worktree Runner

Use [`autopilot_worktree_runner_example.py`](autopilot_worktree_runner_example.py) to execute any external framework worker inside an isolated linked Git worktree with fail-closed environment scrubbing and `cns verify` receipt capture:

```sh
python3 examples/integrations/agent-frameworks/autopilot_worktree_runner_example.py \
  --worktree /path/to/repo-wt-S1-01 \
  --epic specs/EPIC_001_APP \
  --card S1-01 \
  --agent langgraph-worker \
  -- python3 examples/integrations/agent-frameworks/langgraph/swarmcns_langgraph_worker.py
```

The wrapper refuses primary checkouts when isolation is required, strips sensitive host credentials (`AWS_*`, `GITHUB_*`, `OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`, `*_TOKEN`, `*_KEY`, `*_SECRET`, `DOCKER_HOST`, `SSH_AUTH_SOCK`) before launching the subprocess (`shell=False`), and captures `cns verify <card> --epic <epic> --json` output into a structured receipt summary.

[↑ Back to Top](#table-of-contents)
