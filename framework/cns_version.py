"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.5"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Direct Hebbian Citation Reinforcement on Release & Opt-In Claim Recall",
    "highlights": [
        "Completing a card via `cns release --status done` (CLI or MCP `cns_release`) now directly reinforces its verified structural citations (`decisions`, `spec`, `depends_on`, `promoted_from`, `supports`, `derives_from`, `governs`, `supersedes`) so Hebbian memory trails grow naturally during everyday work — even without a prior 15-minute `cns recall` exposure.",
        "Preserves strict `PRIV-06` and multi-scope noninterference (`edge_reinforcement_private` / LUB shard isolation, live on-disk privacy checks) and anti-echo-chamber bounds (`owns_paths` and tension edges excluded, `16`-edge per-release cap, same-release dedup, and 15-minute per-edge cooldown).",
        "Adds opt-in Related Memory recall on `cns claim --recall` (`--no-recall` override, repo config `recall.on_claim: true`, and MCP `cns_claim(recall=True)`) while keeping default `cns claim` fast and silent.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
