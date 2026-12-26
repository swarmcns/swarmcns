"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.8.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "HiDPI Canvas Hebbian Memory Graph, Epic Macro View, Live-vs-Backfill Insights & DOC-05 Legacy Polish",
    "highlights": [
        "Replaced the heavy SVG Hebbian Memory Graph with a fast HiDPI 2D Canvas featuring distinct Semantic, Hot Trails, and Full + Code Overlap lenses, an adjustable Edge Limit (250–All), 5 relation filter pills, and keyboard navigation.",
        "Added an Epic Macro View with curved cross-epic highway lanes and drill-down breadcrumbs, disambiguated E062/S1-01 labels, and 3 Operator Insights panels (Load-Bearing Decisions & Specs, Cross-Epic Code Hotspots, and Live Recall vs Backfill).",
        "Added read-only pre-v2.8.1 DB compatibility and viewer-isolated ETag caching for /api/recall/graph, plus fail-closed DOC-05 INFO downgrades for completed pre-ledger epics so Housekeep stays noise-free.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
