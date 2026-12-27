# `069_001_A2A` — A2A Protocol Bridge, Multi-Lab Model Composition, Observational Memory & Framework Pack

## 1. Zero-Dependency A2A Protocol Server (`framework/cns_a2a.py`)

- **Command:** `cns a2a serve [--repo <path>] [--profile readonly|core|cloud_worker] [--host 127.0.0.1] [--port 8768]`
- **Loopback-First & Token-Authenticated:** Defaults strictly to `127.0.0.1` with bearer token auth (`0o600` `.cns-local/a2a_tokens.json`, mandatory TTL for `cloud_worker`, `allowed_scopes` `PRIV-06` clamping).
- **Agent Card (`GET /.well-known/agent.json`):** Publishes capabilities, supported skills (`triage_ready_cards`, `read_frontier`, `claim_and_verify_card`, `blind_audit_card`, `recall_memory`), input/output JSON schemas, and authentication requirements.
- **Task Lifecycle (`POST /a2a` JSON-RPC `tasks/send`, `tasks/get`, `tasks/cancel`):**
  - Maps A2A tasks cleanly onto SwarmCNS card claims, read-only recall/frontier queries, and verification receipts — **never** bypassing `owns_paths`, `claim_epoch`, `action_policy.yaml`, or `HUMAN_ONLY_ESCAPE_TOOLS`.
  - When a task hits a human decision or approval gate, returns A2A `input-required` state with the exact `DEC-*` / approval request ID.
- **Formal Gate (`A2aProfileGateMatrix.lean`, `#105`):** Proves monotonic ceiling clamping (`cloud_worker <= core <= full`, `readonly` strictly read-only), unconditional denial of `HUMAN_ONLY_ESCAPE_TOOLS`, and `PRIV-06` scope noninterference across A2A task responses and artifacts.

## 2. Within-Task Multi-Lab Model Composition (`cns models --compose`)

- Extends `framework/cns_models.py` and `modules/autopilot/` with step-class composition profiles in `cns_repo_config.yaml`:
  - `triage_and_format` → fast/low-cost tier (e.g., Gemini Flash / Haiku / GPT-mini)
  - `plan_and_architect` → frontier reasoning tier (Lab A)
  - `implement` → coding worker tier (Lab A or B)
  - `blind_verify` → **distinct cross-lab frontier tier** (mechanically enforced `lab(blind_verify) != lab(implement)`)
- Exposes starter presets (`balanced_multi_lab`, `budget_guarded`, `high_assurance_cross_lab`) selectable via `cns models preset apply <name>`, with FinOps step-class cost breakdown in `cns usage leaderboard --by-step-class` so operators see exact savings vs. single-model runs.

## 3. Observational Memory Consolidation (`cns recall --consolidate`)

- Opt-in (`recall.consolidate: false` default OFF on Tier 0) lifecycle pass (`cns recall --consolidate [--dry-run] [--scope public|private]`):
  - Scans archived `.cns-board/archive/` threads, closed epics, and `cns rewind` Negative Memory entries older than `consolidate_after_days` (default `14`).
  - Produces compact, cited episodic memory digests (`source_id` references preserved) with deterministic `$0` extractive mode by default (and opt-in LLM summarization via configured `triage_and_format` model).
  - Applies decay scoring & non-destructive archival pruning of low-utility duplicate observations while **never** modifying or deleting `DECISIONS.md`, verification receipts, or tracked Git history.
  - Strictly partitioned by `scope_id` (`PRIV-06`): public and private observations are consolidated in completely separate passes and shards.

## 4. Universal Agent Framework Interop Pack (`examples/integrations/agent-frameworks/`)

Expand the existing 4 zero-dep adapters (`langgraph`, `crewai`, `google_adk`, `openai_agents`) with 5 new minimal, runnable starter adapters (zero new dependencies inside SwarmCNS core):
1. **`agno/swarmcns_agno_team.py`** — Agno `AgentOS` nested team connecting to SwarmCNS via MCP + A2A with distinct builder/auditor handles.
2. **`mastra/swarmcns_mastra_workflow.ts`** — TypeScript Mastra workflow bridging SwarmCNS `stdio` MCP (`structuredContent`, `needs_human` suspend/resume).
3. **`aws_strands/swarmcns_strands_swarm.py`** — AWS Strands peer-to-peer swarm integrating SwarmCNS `core`/`readonly` MCP tools and isolated worktree verification.
4. **`microsoft_agent_framework/swarmcns_maf_orchestrator.py`** — Microsoft Agent Framework (`v1.0`) graph/Magentic-One worker connecting via MCP + A2A with human checkpoint alignment.
5. **`swarms_and_dify/`** — Thin MCP bridge recipes for Swarms (`swarms.ai`) workflows and Dify custom MCP tool nodes.

## 5. Acceptance Criteria

- `A2aProfileGateMatrix.lean` (`#105`) compiles with `0 sorry` / `0 axiom`.
- Live local `cns a2a serve` integration tests verify `.well-known/agent.json`, `tasks/send`/`get`/`cancel`, `input-required` human-gate mapping, bearer TTL expiration, and `PRIV-06` scope isolation.
- Unit & dry-run tests verify step-class cross-lab enforcement (`lab(blind_verify) != lab(implement)`), non-destructive observational consolidation with `PRIV-06` isolation, and syntax/contract validation across all 5 new framework adapters.
