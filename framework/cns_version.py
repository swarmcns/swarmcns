"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.6.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Doctor Unmerged-Branch & MCP Hygiene Checks, Cached Settings & External-Reader Front Doors",
    "highlights": [
        "New read-only `cns doctor` checks: `DOC-22` surfaces unmerged local Git branches before pushing or cutting a release, and `DOC-23` flags unexpanded `~/` paths in repo-local and global IDE MCP configs.",
        "Viewer-isolated stat-keyed caching for `GET /api/streams/settings` in the local Dashboard (`framework/cns_site.py`), plus updated `cns sim-lab` emitted templates and bumped `pytest-xdist>=3.9.0,<4`.",
        "Refreshed external-reader `README.md` across all 7 front-door translations, cleaned public docs, and a static CI ratchet preventing internal dev jargon from leaking into public front doors.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
