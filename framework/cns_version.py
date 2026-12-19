"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.6.0"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Storage-Agnostic Substrate SPI, Full 19-Module Parity & Multi-Scope Isolation",
    "highlights": [
        "Unified Storage-Agnostic Substrate SPI across default zero-overhead `git_plain`, mounted `companion_git`, zero-dependency 3-DB WAL `sqlite_local`, and trusted `swarmcns.plugins` entry points, with full parity across all 19 secondary workflow, hygiene, and outer-loop modules and graceful `non_git_mount` handling.",
        "Backend-agnostic `cns resolve <source_id>` and MCP `cns_resolve_source_id` (87 MCP tools, `core=20` unchanged), per-scope FTS5/Hebbian recall shards, tri-state `0|1|2|3` validation with Boundary Closure, and viewer-keyed Dashboard caches/ETags and per-token HTTP MCP `allowed_scopes`.",
        "Cross-epic multi-scope hardening across CLI, MCP, Dashboard, `GitPlainStore` `flock`, `SqliteLocalStore` fencing, and scoped hooks — plus the IDE plugin MCP tilde-expansion fix, Gemini Helium pricing/detection, 5 new Lean 4 modules (83 total, 903 theorems, 0 sorry), and 14th TLA+ model (28/28 TLC configs).",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
