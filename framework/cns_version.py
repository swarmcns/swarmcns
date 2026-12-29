"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.14.4"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Configurable Epic Size Warning Thresholds (500/400 Default)",
    "highlights": [
        "Configurable Epic Size Warnings: customize soft validation thresholds via epic.size_warn_cards and epic.size_warn_decisions in cns/cns_repo_config.yaml (supports 1..1,000,000 or 0 to disable) instead of a hardcoded constant.",
        "Ergonomic 500/400 Default Preserved: unconfigured repositories retain the proven 500-card / 400-decision default across all storage tiers and standing streams, with full monkeypatch compatibility.",
        "Actionable Split & Config Guidance: epic size warnings now point directly to cns epic split, archiving completed cards, and epic.size_warn_cards / epic.size_warn_decisions configuration.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
