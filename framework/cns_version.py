"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.6.2"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Fast Warm-Start Dashboard Caching, Accurate FinOps Attribution & Updated MCP Guidance",
    "highlights": [
        "Faster Dashboard loads and refreshes via single-pass snapshot indexing, viewer-isolated stat-keyed caching, a default-on `0o600` warm-start disk cache (`.cns-local/dashboard_snapshot_cache.json`), non-blocking startup pre-warm, and `ETag`/`304 Not Modified` caching on secondary endpoints.",
        "More accurate Empirical FinOps tracking: self-heals corrupted prompt-cache denominators across rollups, fences cross-repo Antigravity sibling transcripts, normalizes display-name model slugs, adds `--since-days` / `?since_days=` date-window filtering, and reports `unattributed_breakdown` with `last_ingest_at`.",
        "Updated `docs/AGENT_PERMISSIONS.md` with exact least-privilege MCP tool counts (`44` readonly, `44` owner_readonly, `2` inbox_only, `20` core default, `85` cos, `87` full) and accurate loopback Streamable-HTTP (`--transport http --port 8766`) tunnel guidance for cloud assistants.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
