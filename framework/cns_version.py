"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.19.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Live-Now Dashboard Focus, Two-Way Chat & Board Decisions, Autonomous Runtime Scale Adaptation & Historical Micro-Swarm Estimates",
    "highlights": [
        "Live-Now Dashboard Focus & Time-Window Controller: Overview now opens directly on live and recently active epics with a quick time-window selector (5m, 30m, 1h, 3h, 24h), multi-epic concurrent focus, honest Jump to Now scrolling, active-first Kanban/Board ordering, and folded stale auto-sentinels.",
        "Two-Way Chat & Board Owner Attention Parity: Answer, drop, or discuss pending decisions right inside the Owner Attention drawer, surface active decisions automatically in IDE chat hooks, and auto-flush shipped or expired chat decisions during cns gc --shipped --apply.",
        "Autonomous Runtime Scale Adaptation & Historical Micro-Swarm Estimates: Automatically activates safe local topology overlays, loopback replica cache affinity, and $0 micro-swarm dry-run previews with 2-tick hysteresis (zero tracked Git diffs), plus historical average output cost estimates alongside worst-case bounds and critical rollout/gitleaks fixes.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
