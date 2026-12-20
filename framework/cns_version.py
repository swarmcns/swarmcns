"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.6.3"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Subscription FinOps Preset, Self-Referential Verify Exclusions & Live Parent-Repo Settings Cache",
    "highlights": [
        "New FinOps `billing_mode` preset (`api` or `subscription`) across `cns_repo_config.yaml` (`finops.billing_mode`), `cns usage leaderboard --billing-mode`, MCP `cns_finops_leaderboard(billing_mode=...)`, and the 14-locale Dashboard FinOps header and Settings toggle (`api_equivalent_estimate` / `API-equiv est.` labels in subscription mode).",
        "Self-referential `owns_paths` auto-exclusion in `cns verify` and Skeptic QA (`compute_owned_files_sha256()` automatically excludes `<epic>/evidence`, `_cns/work/<ID>.md`, `_eos/work/<ID>.md`, and ephemeral `.cns.lock`/`.eos.lock` when a directory entry covers the epic).",
        "Instant invalidation of external `orchestrator.parent_repo` configuration changes in `_STREAMS_SETTINGS_CACHE` (`GET /api/streams/settings`) via symlink- and containment-safe `lstat` signatures.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
