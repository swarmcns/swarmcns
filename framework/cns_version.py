"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.14.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Out-of-Repo Local Git Hook Trust Pins, Top-Level Plugin Admin Tabs & CI/Canary Hardening",
    "highlights": [
        "Out-of-Repo Local Git Hook Approval (cns trust approve-hook / revoke-hook): pin legitimate executable .git/hooks/* files by SHA-256 in 0o600 ~/.cns/trusted/git_hooks.json so verify-repo and plugin extensions stay unblocked while unapproved, tampered (even by 1 byte), or symlinked hooks still fail closed as critical.",
        "Declarative Top-Level Plugin Admin Tabs: trusted swarmcns.plugins extensions can now register declarative top-level admin tabs in the Dashboard with flexible column, banner, and blocker schemas.",
        "Upstream Drift Canary & Cross-Platform CI Hardening: fixed openai-codex (npm registry) and acp-spec (SemVer) upstream watch parsing, added graceful partial-error warning mode for weekly canary runs, and hardened CI scale/snapshot timing headroom.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
