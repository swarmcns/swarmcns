"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.19.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Neutral Multi-Repo Self-Org & Pre-Action Routing, Universal Session Title Adapter, Modular Repo-Local Rules & Declarative Hooks, Unified Owner Attention Hub & Instant Searchable Settings",
    "highlights": [
        "Neutral Multi-Repo Self-Org, Pre-Action Routing & Universal Session Title Adapter (framework/cns_selforg.py, framework/cns_session.py, framework/cns_clients.py): 4-mode zero-overhead solo-to-fleet self-organization with 0o600 ~/.cns/portfolio.yaml auto-discovery, PRIV-06-safe cooperative peer presence, OS fcntl.flock SharedRuntimeLock protecting shared upgrades, disjoint ~/.cns/fleet_owners.json coordinator slots, deterministic pre-action route-check verdicts (Lean 4 #124-#125, TLA+ #27), and loopback-only sanitized cns session title across 13 IDE/CLI clients with presence.json fallback.",
        "Modular Upgrade-Safe Repo-Local Rules & Unified Declarative Event Hooks (framework/cns_hooks.py, framework/cns_rules_lint.py, scripts/install.py, framework/cns_doctor.py): lexically discovered symlink-contained .cns/rules/*.md preserved across --upgrade and doctor --fix, plus declarative cns/cns_hooks.yaml binding 6 lifecycle events to shell=False local scripts, reflexes, and PRIV-06-redacted webhooks under a fail-closed gate (Lean 4 #126, TLA+ #28).",
        "Unified Owner Attention Hub, Nav Registry & Instant Searchable Settings (framework/cns_attention.py, framework/cns_nav_registry.py, framework/cns_control.py, framework/cns_site.py, framework/cns_mcp.py, framework/site_assets/): consolidates all 5 owner-needed categories via cns attention, read-only cns_attention_summary MCP (96 tools: 51/51/2/7/14/20/93/96, core=20 frozen), PreInvocation lines, and the Unified Attention Drawer; instant <30ms lazy-loaded Settings modal with sticky cross-tab search, Jump-to-section, collapsible accordions, 4-segment [[CNS_NAV:...]] chat deep-links with inline Config Proposal Cards (Lean 4 #127), compact stream filter, active-only sentinels, promoted module tabs, and 3,820 UI keys x 14 locales; backed by 127 Lean 4 modules (1,091 public / 204 private / 1,295 total theorems, 0 sorry, 0 axiom), 28 TLA+ models (61 configs), 30 $0 Sim-Lab scenarios, 59 handbooks, and 128 FAQs.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
