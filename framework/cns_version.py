"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.10.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Zero-Loss Priority Board Rollover, Epic Channel Routing, Lazy Worktree Ports & O(tokens) Privacy Scanning",
    "highlights": [
        "Priority-preserving board rollover and remote sync archiving never drop unacked critical, directive, escalation, owner, or needs_human messages (with UID/offline epic unpinning, monotonic archive indexing, and wake-event overflow archiving), while --to-epic routes to epic:<EPIC_ID> instead of @all.",
        "Lifted the 6,143-worktree port ceiling via lazy opt-in worktree port allocation (--allocate-ports / worktrees.allocate_ports: true; race slots keep disjoint ports), added 24h TTL archive pruning for resolved ambient conflicts, and replaced O(N) board-archive reads with streaming reverse pagination.",
        "Replaced giant alternation regexes in privacy scanning with O(tokens) frozenset matchers, fixed Hub PRIV-06 stream loading, and added strict validation for worktree.allocate_ports and ambient.resolved_conflict_ttl_hours — all with zero Tier-0 overhead and zero sqlite3 imports on git_plain.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
