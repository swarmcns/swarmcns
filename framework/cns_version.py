"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.9.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Worktree Race Mode, Merge Audit, Herdr Ecosystem Pack, Sub-500ms Progressive Dashboard & Hebbian Canvas Polish",
    "highlights": [
        "Run best-of-N parallel candidate worktrees from an immutable fork_sha with disjoint localhost port allocation, OS read-only verifier mode, pre-discard refs/cns-backups/* safety snapshots, deterministic ranking, and atomic detached CAS landing (cns worktree race/compare/land/backups, Lean 4 #88 & #89).",
        "Audit merge commits and ranges offline for outside-conflict edits via cns merge-audit, cns check-pr --audit-merges, and read-only MCP cns_merge_audit (Git >= 2.38), plus a thin Apache-2.0 Herdr plugin and PRIV-06-safe herdr-dagr JSON exporter.",
        "Sub-500ms progressive Overview-first Dashboard loading with immutable browser-cached static assets, O(Events log Cards) FinOps attribution, viewer-isolated Worktree Races & Ports panel, resolved light-dark() Hebbian Canvas colors, pop-open Legend, and 14-locale native parity (3,010 keys x 14).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
