---
id: BUG-01
title: "cns mcp serve resolves repo root to plugin dir (~/.gemini/config/plugins/cns) and cns_bug lacks repo param"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: done
source_repo: consumer-workspace
owner: null
completed_by: coordinator-056
skeptic_by: verifier
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "62af6f2c-72db-4795-b0a3-3533d315f0c7"
owns_paths: ["framework/cns_mcp.py", "framework/epic.py", "tests/test_mcp_workspace_repo_resolution.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_056_P2M/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_056_P2M/evidence/verify-BUG-01.log": "sha256:de90af49b083309b8a12cc799ba87300cc16b5684481832449293a8a99c4deac"}
tags: [bug, mcp, plugin, antigravity]
created: "2026-12-19"
created_by: owner
updated: "2026-12-19"
---

# BUG-01 — cns mcp serve resolves repo root to plugin dir (~/.gemini/config/plugins/cns) and cns_bug lacks repo param

## Scope

When an IDE plugin launches the SwarmCNS MCP server via `~/.gemini/config/plugins/cns/mcp_config.json` (`cns mcp serve --profile cos`), the MCP process starts with `cwd` set to the plugin installation directory (`~/.gemini/config/plugins/cns`). Calling `cns_bug(epic='EPIC_049_IDE', ...)` from an active workspace repository fails with `CnsError: Epic 'EPIC_049_IDE' not found under <plugin-dir>`. Furthermore, repo-scoped MCP tool schemas expose no optional `repo` parameter to override the target repository path (unlike CLI `cns bug --repo <path>`).

## Acceptance

1. `cns mcp serve` resolves the active workspace repo cleanly (via workspace env fallback, MCP `initialize` roots / `roots/list`, and optional per-call `repo` / `repo_path` override on unpinned local stdio sessions, while remaining fail-closed on HTTP MCP, `inbox_only`, `multi_user`, scope-restricted, and `--repo`-pinned servers). 2. Calling `cns_bug` from a workspace repo when the MCP server process `cwd` is `~/.gemini/config/plugins/cns` succeeds without looking under the plugin directory. 3. Add unit/regression tests covering plugin-dir `cwd`, env/initialize/`roots/list`, explicit `repo` override, slug collision safety, and security boundaries.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-19 13:50 ET — created (todo).
- 2026-12-19 13:58 ET — status todo → in_progress; agent coordinator-056 assigned. Claimed for execution
- 2026-12-19 22:50 ET — verified via `/usr/bin/python3 -B -m pytest -p no:cacheprovider -q tests/test_mcp_workspace_repo_resolution.py tests/test_mcp_v190.py`: PASS (exit 0, 14.83s), receipt specs/EPIC_056_P2M/evidence/verify-BUG-01.log [sha256:de90af49b083].
- 2026-12-19 22:51 ET — status in_progress → done; cleared agent coordinator-056 (started 2026-12-19 13:58). Fixed MCP stdio plugin-dir workspace resolution, roots/list, and optional local stdio repo/repo_path override; verified by verifier-r44/r45/r47 PASS (0 P0/0 P1/0 P2)

## Remaining

<What is left; 'none' when done.>
