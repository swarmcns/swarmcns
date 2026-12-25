"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.4"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Interactive Hebbian Memory Graph in the Dashboard Graphs Tab",
    "highlights": [
        "Added a 3rd interactive graph — **Hebbian Memory** — inside the Dashboard **Graphs** tab (`GET /api/recall/graph`, read-only and privacy-partitioned across `edge_reinforcement_public` and `edge_reinforcement_private`, never embedded in static exports).",
        "Visualizes GraphRAG edge strength with live Hebbian heat coloring (`1.0× Cold` → `2.0× Myelinated` on a 90-day half-life), effective-weight line thickness, midpoint directional arrows, provenance rings, and **Semantic + Hot** / **Hot Trails** / **Full + Code Overlap** lenses.",
        "Supports non-mutating live recall query highlighting (`?reinforce=0`) to light up anchors and bridges on the network, clickable node/edge strength inspection with direct Card/Decision/Spec jump actions, SVG/PNG/JSON export parity, and full 14-locale localization (`2,894` keys × `14` locales, RTL-verified).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
