"""Single source of truth for the shipped SwarmCNS framework version."""

from __future__ import annotations

from typing import Any

CNS_VERSION = "2.7.1"
EOS_VERSION = CNS_VERSION

CNS_WHATS_NEW: dict[str, Any] = {
    "version": CNS_VERSION,
    "headline": "Safe Legacy Migration, Dual-Read Plugin Discovery & Functional Equivalence Verification",
    "highlights": [
        "Fixed distributed plugins and lifecycle helpers (`paper_trail.py`, `paper_changes.py`, `optional_audit.py`, `audit_state.py`, `knowledge.py`, and `paper_trail_legacy.py`) to share dual-read `_cns/` / `_eos/` directory resolution via `cns_config.resolve_epic_subdir()`, enforced by a permanent AST ratchet.",
        "Hardened `cns migrate` with positive `EPIC.md` identification, automatic protection of historical `archive/`, `evidence/`, `snapshots/`, and `custody/` paths, and explicit `--epic`, `--exclude`, `--active-only`, and `--include-archived` scope controls.",
        "Added read-only legacy paper lifecycle schema preflight (`detect_paper_lifecycle_schema()` + `cns doctor` `DOC-20` compatibility guidance, `--allow-legacy-plugins` opt-in) and mandatory before/after functional-equivalence verification across cards, decisions, plugins, and lifecycle chains.",
    ],
    "release_url": f"https://github.com/swarmcns/swarmcns/releases/tag/v{CNS_VERSION}",
}
