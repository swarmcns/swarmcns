# `069_000_A2A` — A2A Protocol Bridge, Multi-Lab Model Composition, Observational Memory & Universal Framework Pack (`v2.15.0`)

## 1. Executive Summary

While **MCP** has standardized how agents call tools, **A2A (Agent-to-Agent)** has emerged as the cross-runtime standard for agents discovering and delegating tasks to other agent platforms (Google ADK, Microsoft Agent Framework, Agno AgentOS, Alibaba AgentScope). Meanwhile, multi-agent systems are rapidly adopting step-level multi-lab model composition (cheap/fast models for triage and formatting, frontier models for coding, distinct cross-lab frontier models for blind verification) and automated observational memory consolidation.

**`EPIC_069_A2A`** positions SwarmCNS as the universal, zero-dependency control plane across both MCP and A2A ecosystems:
1. **Zero-Dependency A2A Protocol Server (`cns a2a serve` + `.well-known/agent.json`)** clamped to SwarmCNS's existing least-privilege profiles and `PRIV-06` boundaries (Lean 4 `#105`).
2. **Within-Task Multi-Lab Model Composition (`cns models --compose`)** pairing step-class model routing with empirical FinOps cost-per-verified-card tracking.
3. **Observational Memory Consolidation (`cns recall --consolidate`)** distilling noisy multi-day board threads and Negative Memory into concise, cited, `PRIV-06`-partitioned episodic memory summaries.
4. **Expanded Universal Framework Interop Pack (`examples/integrations/agent-frameworks/`)** adding zero-dependency MCP/A2A starter adapters for **Agno (`AgentOS`)**, **Mastra (TypeScript)**, **AWS Strands Agents**, **Microsoft Agent Framework (`v1.0`)**, and **Swarms / Dify** alongside existing LangGraph, CrewAI, Google ADK, and OpenAI Agents SDK adapters.

## 2. Child Specification

- **`069_001_A2A`** — [069_001_A2A_PROTOCOL_COMPOSITION_MEMORY_AND_INTEROP.md](069_001_A2A_PROTOCOL_COMPOSITION_MEMORY_AND_INTEROP.md): Full technical contracts for `framework/cns_a2a.py`, `cns models --compose`, `cns recall --consolidate`, `A2aProfileGateMatrix.lean` (`#105`), and the 5 new framework interop adapters.

## 3. Sequencing & Execution Gates

- **Stage `S1` (A2A Protocol & Formal Gate):** `S1-01` (`framework/cns_a2a.py` + `cns a2a serve` + `.well-known/agent.json` + `A2aProfileGateMatrix.lean` `#105`).
- **Stage `S2` (Model Composition, Observational Memory & Framework Adapters):** `S2-01` (Step-class multi-lab `cns models --compose` presets + Autopilot/Workflow/FinOps integration), `S2-02` (`cns recall --consolidate` observational memory distillation + staleness/pruning lifecycle), `S2-03` (Zero-dep adapters in `examples/integrations/agent-frameworks/` for Agno, Mastra TS, AWS Strands, Microsoft Agent Framework v1.0, and Swarms/Dify + runnable contract tests).
- **Stage `S3` (Dashboard/Docs/i18n & Release Gates):** `S3-01` (14-locale Dashboard A2A & Composition Settings + Handbook #55 `A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md` + `docs/COMPARISON_MATRIX.md` & `CNS_ASSISTANT_KNOWLEDGE.md` sync), `S3-02` (Cross-seam audit, cold cross-model `@verifier` `0 P0/P1/P2`, Release Playbook Gates 1–5).

_Live execution state lives exclusively in `_cns/STATE.md` and `_cns/work/*.md`._
