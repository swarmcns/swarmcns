"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.14.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Adaptive Intelligence, Self-Optimizing Orchestration, Cloud Pod Auto-Recovery, Encrypted Replica Sync & 1-Command MCP Setup",
    "highlights": [
        "Adaptive Intelligence & Low-Ceremony Start: model-agnostic effort & max-tokens headroom routing (65,536 default floor), compact 7-tool primitives MCP profile, 1-command IDE wiring (cns mcp setup), and RL-12 rule/skill bloat linters with cns ship-check.",
        "Elastic Pod Scaling, Auto-Recovery & Encrypted Off-Host Backup: safe cns epic split with tombstone fencing, Tier 0/1/2 auto-scaling & Split-Before-Surge hybrid subtrees, cloud pod checkpointing with pod_epoch zombie fencing (cns pod recover), and encrypted S3/R2 replica sync (cns replica).",
        "Self-Optimizing Swarm Coordination & Formal Proofs: Zero-Back-Edge Cortex query/notify, pre-bisect STALE_CONTRACT merge-train eviction, AND-OR epistemic percolation, closed-loop S(c) priority & C0-C2 ceremony calibration, anti-gaming Thompson bandits, Impossibility Dossier, parallel Lean 4 DAG verification, $0.00 adaptive Sim-Lab, 112 Lean 4 modules (977 public / 1,181 total theorems), 22 TLA+ models (49 configs), and Handbook #56.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
