"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.16.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "HTTP MCP 100x+ Performance (Viewer-Isolated Caching & Pre-Filtered Search), Bounded Batch Card Creation (cns_new_cards_batch) & PRIV-05 Board Reply Fix",
    "highlights": [
        "HTTP MCP 100x+ Performance & Single-Flight Caching: adds thread-safe, viewer-isolated, stat/mtime-keyed in-memory caches for epic discovery, sidecar scope maps, mount scope roots, private-epic/card scope maps, out-of-scope viewer filters, post-upgrade doctor notices, and repo snapshots with single-flight deduplication and immediate write invalidation — cutting warm cns_search, cns_card_read, and cns_overview from 2-44s to <50ms while preserving 100% PRIV-06 / ViewerContext / zero-trust isolation.",
        "Pre-Filtered Search & Fast Recall Hot Paths: fixes _tool_search() to pre-filter cards, decisions, and inbox items by query terms BEFORE calling parse_card() (zero existence oracles, full fail-closed checks on matching hits), eliminates redundant recall_index_lock privacy scans in confirm_hebbian_followup() and warm build_or_refresh_recall_index(), and deduplicates _compute_corpus_stat_signature() directory walks.",
        "Bounded Batch Card Creation & PRIV-05 Board Fix: adds cns_new_cards_batch (cos_write, 1..50 cards, upfront atomic pre-validation, single epic_lock + single render/validate per touched epic, optional render=false burst mode; 92 total MCP tools, core=20 unchanged) and fixes PRIV-05 carrier JSONL checks to exempt SwarmCNS board MSG-* reply_to thread IDs while continuing to block email PII.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
