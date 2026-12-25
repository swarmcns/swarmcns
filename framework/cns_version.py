"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.8.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Thin-Repo `<80`-Line Default, Automatic Cross-Machine `refs/cns/*` Sync & Consent-First `cns join`",
    "highlights": [
        "Bare `cns init` now creates a clean Thin-Repo declarative footprint (`<80` lines across 4 Apache-2.0/user-owned files, zero vendored Python) with full capability parity across all 8 modules via the installed `swarmcns` package — pass `--vendor` anytime for air-gapped vendored installs.",
        "Automatic cross-machine `refs/cns/*` sync (with batched `O(1)` lease fetching, cross-card `owns_paths` collision refusal, 60s clock-skew grace proven in TLA+, and zero-retry fork read-only fallback) keeps distributed clones aligned without pushing test or private state (`PRIV-06`).",
        "New consent-first, zero-diff `cns join` fetches live locks, ready cards, and fenced peer messages before prompting for presence publishing, while `min_cns_version` warns on read-only commands and fails closed on mutating commands during version skew.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
