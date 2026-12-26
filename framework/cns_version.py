"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.10.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "SwarmCNS™ Hub Protocol & CLI, OIDC Attestations, Upstream Lean 4 Metaprogramming Audit & Dashboard Hub/About/Support",
    "highlights": [
        "Connect any public repository to SwarmCNS™ Hub (https://hub.swarmcns.ai) via opt-in cns hub CLI commands, SSRF-pinned HTTPS client, zero-network offline manifest validator (cns/hub.yaml), Apache-2.0 OIDC + Sigstore Artifact Attestations reporter (actions/cns-hub-report/), and 6 new Lean 4 gate proofs (#90-#95 -> 95 modules, 795 public / 975 total theorems) plus TLA+ #15 (CnsHubCredLedger.tla).",
        "Hardened upstream modules/lean/lean_audit.py against metaprogramming, custom tactic/macro escapes, and optional VerifyHarness.lean checking, plus scripts/install.py --ref / --released exact-tag installs and sandbox-safe /swarm coordinator guardrails.",
        "Added 14-locale Dashboard Hub, About, and Support links (with active cns/hub.yaml opt-in dot), Handbook #51 (SwarmCNS Hub & Swarm Duels), and native GitHub Sponsors (.github/FUNDING.yml).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
