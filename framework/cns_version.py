"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.3"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "DOC-24 Scoped Global IDE Audit, Supply-Chain Install Hardening & CI Reliability",
    "highlights": [
        "Scoped `cns doctor` `DOC-24` on shared home-directory IDE MCP configs (`~/.gemini/config/mcp_config.json`, `~/.cursor/mcp.json`, etc.) strictly to SwarmCNS server entries and `cns_mcp_*` tokens (matching `DOC-23`), eliminating false-positive errors on unrelated third-party MCP servers while keeping full file-wide scanning on repository configs and accurate provider remediation text.",
        "Hardened install documentation (`docs/INSTALLATION.md` and `docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md`) with a supply-chain caution against third-party `skills.sh` leaderboards while preserving native OpenAI Codex `.agents/skills/` support and verified `swarmcns/swarmcns` installs.",
        "Hardened CI runner reliability with CI-only wall-clock ceilings for loaded runner contention and midnight-ET rollover safety in `cns find` / `cns today` tests.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
