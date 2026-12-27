"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.13.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Mission Lenses, Blind Review & Action Policy, A2A Interop, Safe Mount Relocation, Purpose Wizard & Hyperscale Pod Automation",
    "highlights": [
        "Mission Lenses & Dashboard View Plugins (cns frontier + Mission tab): live Frontier Strip, Import-Depth Scrubber, hyperscale 17M-line windowed Proof-Search Tree, Experiments/Dialectical views, Epistemic Marks, zero-DOM-sink cns-lens-widget.js, and Sandbox-isolated Tier-1/Tier-2 view plugins (register_dashboard_tabs).",
        "Blind Review, Default-Deny Action Policy & Zero-Secret Gateway: reasoning-stripped cns review-packet --blind, cross-vendor cns verify-roundtrip, single-use flock-atomic cns approve-action tokens, loopback credential-isolated cns openapi proxy, volunteer lane caps (cns lane-check), and Dashboard Pending Action Approvals.",
        "A2A Protocol Bridge, Multi-Lab Composition, Safe Mount Relocation, Purpose Wizard & Hyperscale Pod Automation: loopback cns a2a serve, cross-lab cns models --compose, per-scope cns recall --consolidate, 9 zero-dep framework adapters, cns storage relocate + ProjectionSinkProvider v1.2, cns init --purpose/--wizard, cns pod plan|bootstrap|doctor|drain|rebalance, Adversarial Critic-Synthesizer (arXiv:2612.11008), 107 Lean 4 modules (912 public theorems), 19 TLA+ models (40/40 configs), 91 MCP tools, 55 handbooks, and 3,589 UI keys x 14 locales + RTL.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
