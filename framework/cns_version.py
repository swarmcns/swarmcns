"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.16.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Cross-CNS Transfer & Federated Links SPI, 100% Live-Exported Lean 4 Parity (116 Modules / 1,001 Public Theorems) & MCP Extension Hardening",
    "highlights": [
        "Cross-CNS Transfer & 4-Topology Federated Links SPI: adds canonical cns+repo:// and enclave-only cns+enc:// URI parsers, cross-repo status: moved / moved_from / inherited_from validation, non-oracle opaque_unavailable resolution, opt-in cns recall --federated (CLI + MCP), Hebbian edge & recent-exposure pruning (prune_hebbian_edges), and privacy-suppressed relocate_mount(..., suppress_source_markers=True) paired with SwarmCNS Enclaves v0.4.0.",
        "100% Live-Exported Lean 4 Formal Parity & 23rd TLA+ Model: closes table-to-model parity across all 116/116 Lean 4 proof modules (1,001 public / 1,205 total theorems, 0 sorry, 0 axiom) with zero bare asserts in export_cns_tables_to_lean.py, python3 -O + table_matches_model AST ratchets, CrossCnsFederatedLinkMatrix (#115, 1,024 states), TransferPostureDowngradeMatrix (#116, 384 states), and CnsCrossRepoTransfer.tla (23 TLA+ models / 51 TLC configs).",
        "HTTP MCP Scope-Clearance Clarity & Resilient Extension Loading: surfaces accurate deny_mcp_scope_clearance remediation hints, preserves is_http across repo-scoped server copies, scrubs all 4 CNS URI schemes in errors, and prevents transient extension trust/load rejections from poisoning the MCP extension cache across restarts.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
