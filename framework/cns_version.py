"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Universal Cloud & Remote Agents, Scoped HTTP MCP Tokens & Conflict-Free Cloud PRs",
    "highlights": [
        "Turnkey `cns cloud init|status|verify` adapters for 7 cloud coding platforms (Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin, and OpenHands) backed by pure-POSIX `cloud_setup.sh` and `PyYAML`-free air-gapped fallback.",
        "Zero-trust `cloud_worker` HTTP MCP profile (`14`-tool allowlist, `88` total tools across `7` profiles, `core=20` unchanged) with mandatory TTL (`4h` default, `24h` max), `local_private` denial, canonical `--bind-epic`/`--bind-card` auto-revocation, `cns mcp token create|list|revoke`, and `DOC-24` cloud secret hygiene checks.",
        "Conflict-free Card-Only cloud PR workflow, Squash/Rebase `Owned Files SHA-256` receipt equivalence, `PRIV-06`-safe `cns brief --cloud`, opt-in `CLOUD_DISPATCHED` Autopilot presets, and `cns sim-lab --suite cloud` (`85` Lean 4 modules / `14` TLA+ models).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
