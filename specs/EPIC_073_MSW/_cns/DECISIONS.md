# Micro-Swarm Bulk Inference, Declarative Topologies & Replica Cache Affinity (v2.17.0) — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261229-01 — Crucible Architecture & Zero-Tax Invariants for Micro-Swarms, Topologies, and Replica Cache Affinity

- **date/time (ET):** 2026-12-29 23:42
- **by:** Orchestrator
- **decision:** Lock the Round-2 Crucible architecture for `EPIC_073_MSW` (`v2.17.0`): (1) name the inference affinity module `framework/cns_replica_router.py` (`cns models pool ...`) to avoid colliding with existing `framework/cns_replica.py` (`cns replica` S3/R2 backups); (2) keep `cns_topology.py`, `cns_replica_router.py`, and `cns_micro_swarm.py` 100% zero-raw-IO (`GitPlainStore`) and zero-direct-network (all HTTP through already-sanctioned `cns_llm_router.py`); (3) fix pre-existing P0/P1 seams `S1` (DNS-rebinding IP pinning + proxy bypass), `S2` (atomic pre-flight worst-case spend reservation), `S4` (host-bound sender identity on topology-enforced boards), and `S5` (unconditional `trust_tier="unverified_micro_swarm"` fencing even in solo mode); (4) keep compact MCP profiles (`core=20`, `primitives=7`, `cloud_worker=14`, `inbox_only=2`) frozen; (5) add zero new top-level Dashboard tabs and hide all new UI surfaces on Tier-0 repos when unused.
- **verbatim:** none recorded
- **rationale:** Synthesizes 3-lens Adversarial Crucible findings (`A01` Architecture, `A02` Red-Team Security, `A03` UX/UI & Premise) to guarantee zero dependency bloat, zero Tier-0 UX clutter, and fail-closed security/privacy boundaries.
- **supersedes:** []
- **standing:** true
- **source:** `specs/EPIC_073_MSW/073_001_MSW_CRUCIBLE_AND_ARCHITECTURE.md`

## D-20261229-02 — Private-LAN Replica Pinning & Scoped MCP Exposure Defaults (Reversible)

- **date/time (ET):** 2026-12-29 23:42
- **by:** Orchestrator
- **decision:** Default replica egress to loopback (`127.0.0.1`/`::1`/`localhost` resolved strictly to loopback) + pinned public HTTPS; permit operator-pinned private LAN GPU clusters (`10.x`/`172.16.x`/`192.168.x`) ONLY via local gitignored `0o600` `.cns-local/models.json` (never from tracked YAML/cards/MCP), with cloud metadata IPs unconditionally blocked forever. Expose `cns_topology_status` and `cns_micro_swarm_status` as read-only MCP tools and gate `cns_micro_swarm_run` strictly to `full` profile with explicit `opt_in`, `ActionPolicy(effect_class="spend")`, and atomic FinOps USD caps.
- **verbatim:** none recorded
- **rationale:** Enables multi-GPU self-hosted local/LAN inference clusters without weakening SSRF protection on tracked repos or exposing paid bursts to compact/cloud MCP profiles.
- **supersedes:** []
- **standing:** false
- **source:** `specs/EPIC_073_MSW/073_001_MSW_CRUCIBLE_AND_ARCHITECTURE.md`
