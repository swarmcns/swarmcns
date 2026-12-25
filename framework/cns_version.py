"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.6"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Automatic Historical Hebbian Backfill, `cns recall --backfill-hebbian` & Quick Start Fix",
    "highlights": [
        "Added an automatic, one-time idempotent historical Hebbian backfill (`HEBBIAN_BACKFILL_MARKER`, `backfill_verified_card_citations()`) inside `build_or_refresh_recall_index()` so already-completed (`status: done`) epics automatically populate their verified structural citation trails (`decisions`, `spec`, `depends_on`, `promoted_from`, `supports`, `derives_from`, `governs`, `supersedes`) on your next index refresh or Dashboard **Hebbian Memory** refresh.",
        "Timestamps every backfilled trail with each card's real completion date (`updated_epoch`, clamped `<= now`) so older epics decay truthfully on the 90-day Hebbian half-life while recent epics glow hotter — using `INSERT OR IGNORE` so existing higher reinforcement counts are never overwritten or double-counted, plus explicit `cns recall --backfill-hebbian`.",
        "Fixed the README Quick Start end-to-end flow (adding `cns init-epic` and explicit `--stage S1`) and made `cns new` auto-infer `--stage` from dash-prefixed card IDs (e.g., `S1-01` → `S1`).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
