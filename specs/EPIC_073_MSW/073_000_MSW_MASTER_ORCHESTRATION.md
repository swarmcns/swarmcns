---
id: 073_000_MSW
epic: EPIC_073_MSW
title: "Micro-Swarm Bulk Inference, Declarative Topologies & Replica Cache Affinity (v2.17.0) — Master Orchestration"
status: active
created: "2026-12-29"
updated: "2026-12-29"
---

# 073_000_MSW — Micro-Swarm Bulk Inference, Declarative Communication Topologies & Stable Replica Prefix-Cache Affinity (`v2.17.0`)

> **1-Sentence Theme:** Equip Fair-Source SwarmCNS Core with opt-in high-concurrency small-model micro-swarm bursts, declarative per-role communication topologies with hard send/model/char budgets, and deterministic agent-to-replica KV prefix-cache affinity — while hardening pre-existing LLM-router SSRF/spend races, keeping Tier-0 solo repos at zero tax, and proving every safety boundary in Lean 4 and TLA+.

---

## Scope & Standing Invariants

- **Zero-Dependency Core & Zero Raw IO:** Pure Python 3.10+ stdlib + PyYAML only. Every new module under `framework/` (`cns_topology.py`, `cns_replica_router.py`, `cns_micro_swarm.py`) obeys `_LEGACY_RAW_IO_DEBT = 0` and `_LEGACY_ATOMIC_DEBT = 0` (routing all disk persistence through `cns_storage` / `GitPlainStore`) and carries **zero direct network imports** (all outbound HTTP stays inside already-sanctioned `framework/cns_llm_router.py`).
- **Zero-Overhead Tier-0 Default:** When no micro-swarm burst, custom topology, or multi-replica pool is configured, CLI/MCP/Board/Dashboard behavior and startup latency remain unchanged, and all new Dashboard panels stay hidden (`host.hidden = true`).
- **Frozen Compact MCP Profiles:** `core` (`20`), `primitives` (`7`), `cloud_worker` (`14`), and `inbox_only` (`2`) remain byte-for-byte untouched. Only `readonly`/`owner_readonly`/`cos`/`full` receive `cns_topology_status` and `cns_micro_swarm_status`, and `full` alone receives opt-in `ActionPolicy`-gated `cns_micro_swarm_run`.
- **Naming Safety:** Never collide with existing `framework/cns_replica.py` (`cns replica`, encrypted S3/R2 off-host repository backup replicas). The inference affinity router lives in `framework/cns_replica_router.py` and surfaces under `cns models pool ...`.
- **Strict Security & `PRIV-06` Privacy:** Loopback + public HTTPS by default; operator-pinned private LAN GPU pods (`10.x`/`172.16.x`/`192.168.x`) permitted ONLY via local gitignored `0o600` `.cns-local/models.json` (never from tracked YAML/cards/MCP), with cloud metadata IPs unconditionally blocked forever. All micro-swarm completions are unconditionally fenced as `trust_tier="unverified_micro_swarm"` (`<untrusted_micro_swarm ...>`) even in solo mode, and remote GPU prompts fail closed to `ViewerContext.public_only()` unless explicitly authorized.
- **Dashboard & Localization:** Zero new top-level Dashboard tabs, zero DOM HTML sinks (`innerHTML`), full 14-locale `i18n` parity + RTL (`.ltr-iso` for URLs/IDs/CLI) + `390×844` mobile layout + `$0` Chat Assistant (`CNS_ASSISTANT_KNOWLEDGE.md` + `cns_control.py`).

---

## Child Specifications

- [073_001_MSW_CRUCIBLE_AND_ARCHITECTURE.md](073_001_MSW_CRUCIBLE_AND_ARCHITECTURE.md) — Complete 3-lens Adversarial Crucible findings (`A01` Architecture & Seams, `A02` Red-Team Security, `A03` UX/Dashboard/Premise), Round-2 cross-examination, resolved contracts, pre-existing seam fixes (`S1`–`S5`), Lean 4 `#117`–`#119` & TLA+ `#24`–`#25` specifications, and Dashboard UI blueprint.

---

## Workstream DAG Overview

Live card statuses, claims, and receipts live exclusively in `_cns/STATE.md` and `_cns/work/`.

- **Stage 1 — Core Hardening, Engines & Formal Proofs (`S1-01`..`S1-04`):**
  - `S1-01`: LLM Router SSRF IP-pinning (`S1`), atomic pre-flight spend reservation (`S2`), `vllm`/`sglang`/`llamacpp` presets, JSON-schema/regex/`enable_thinking` wire traits, secret scrubbing.
  - `S1-02`: `framework/cns_topology.py` + `cns_board.py` / `cns_pods.py` / `/cns-panel` integration (host-bound identity `S4`, non-nested `board_lock`, `human_owner` override) + Lean `#118` + TLA+ `#25`.
  - `S1-03`: `framework/cns_replica_router.py` + `cns_finops.py` prefix-cache hit/stickiness telemetry + Lean `#119`.
  - `S1-04`: `framework/cns_micro_swarm.py` + unconditional `<untrusted_micro_swarm>` fencing (`S5`) + `PRIV-06` remote egress gate + Lean `#117` + TLA+ `#24`.
- **Stage 2 — CLI, MCP, Dashboard UI, 14-Lang i18n, Docs & Adversarial Tests (`S2-01`..`S2-03`):**
  - `S2-01`: CLI subcommands (`cns topology`, `cns micro-swarm`, `cns models pool`, `cns panel --topology`), scoped MCP tools (`core=20` frozen), `cns_trust.py`, Lean export wiring, CI AST ratchets.
  - `S2-02`: Dashboard HTTP routes + zero-tab-bloat pure-DOM UI + 14-locale `i18n` + RTL + `390×844` + `$0` Chat Assistant.
  - `S2-03`: Handbook `#57`, FAQ, front doors (`README.md` + 7 `docs/i18n/`), and full adversarial security/concurrency test suite.
- **Stage 3 — Release Verification Gate (`S3-01`):**
  - `S3-01`: Cross-seam bug hunt, `lake build` (`0 sorry`, `0 axiom`), TLC (`#24`–`#25`), full pytest + invariants, Gate 3B Stranger E2E, Gate 5B live upgrade + real-browser QA, Cold Cross-Model `@verifier` (`0 P0 / 0 P1 / 0 P2`), `docs/VERIFICATION.md` + `CHANGELOG.md` + `v2.17.0` release gate.
