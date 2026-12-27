"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.12.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Hyperscale Swarms (1 -> 10,000+ Agents), Cross-Pod Shared Cortex, Speculative Merge Trains & Live Progress Map",
    "highlights": [
        "Three-tier scaling architecture keeping Tier 0 (git_plain, 1-20 agents) zero-overhead while unlocking Tier 1 (git_indexed, 20-1,000 agents via O_APPEND card shards, pooled 3-DB WAL, Segment Radix Trie leases, Shared Cortex blackboard, and O(log B) speculative cns merge-train) and Tier 2 (federated_refs, 1,000-10,000+ multi-pod reftable mirrors, distributed lease/board/Cortex delta sync, and tiered Squad -> Area -> main merge trains) with open SPIs and zero artificial agent caps.",
        "Verified at $0.00 end-to-end: cns sim-scale (100 OS procs / 1,000 virtual / 10,000 slope + 4/4 chaos), 100 Lean 4 proof modules (834 public / 1,028 total theorems, 0 sorry), 18 TLA+ models (38/38 TLC configs incl. IndInv), live 3-container Git 2.47.3 reftable Docker E2E, and SwarmCNS Hub v1.2.0 64-PR Merkle batch heats (128x fewer GitHub API calls), 2-of-3 federated quorum, and configurable $200/mo spend guardrails.",
        "Hyperscale Human Dashboard UX (3,168 keys x 14 locales + RTL): rebuilt Live Progress Map with dual-wave live pulsing, single-click Open Epics & click-to-focus zoom, Exception-First Triage, Virtualized Kanban, Multi-Pod Fleet Heatmap, and Core Runtime & Scale Admin controls.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
