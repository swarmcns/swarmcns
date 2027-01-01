"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.20.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Portable Kubernetes & Pluggable DeployTarget SPI, Human /recap & Anti-YOLO Briefs, Calibrated Decisions SPI v1.5, Multi-IDE Safety & 5.5M-File Hyperscale Perf",
    "highlights": [
        "Portable Kubernetes & Pluggable DeployTarget SPI: Deploy single-namespace cns-mcp + companions via Helm/OCI with fail-closed security gates (Lean #129, TLA+ #30) and extend to any cloud via the zero-dep DeployTarget SPI (cns deploy targets|run, Lean #132, Sim-Lab #35).",
        "Human /recap, Anti-YOLO Decision Briefs & Dashboard UX v2: Reload full context in under 15 seconds with 5-section /recap (cns recap, cns_recap MCP, #recapDrawer), 8 blast-radius flags + custom 3rd-option replies, <50ms FTS5 session finder, persistent Focus Bar, portfolio auto-discovery, <200ms SWR overview, and 12 refreshed screenshots.",
        "Calibrated Decisions SPI v1.5, Multi-IDE Safety & 5.5M-File Hyperscale Performance: Domain-neutral closed-ended DecisionsEngine (Lean #131, Handbook #62), Multi-IDE self-trust/auto-diagnosis & CWD-independent upgrade hints, pruned SQLite/FTS5 tree index (<300ms tools/list, O(1) epic lookup), and docs/CAPABILITIES.md directory.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
