---
id: BUG-01
title: "Fix find_repo_root() returning <repo>/internal when specs_root is internal/specs with internal/specs/EOS_HOME.md"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: done
owner: null
completed_by: coordinator
skeptic_by: verifier-v262-r5
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "62af6f2c-72db-4795-b0a3-3533d315f0c7"
owns_paths: ["framework/epic.py", "tests/test_v262_find_repo_root.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_057_P26/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_057_P26/evidence/verify-BUG-01.log": "sha256:38987e9df67cc58efd003898da5060fafaab390694b441048cb082bad69cd1c8"}
tags: [bug]
created: "2026-12-20"
created_by: owner
updated: "2026-12-20"
---

# BUG-01 — Fix find_repo_root() returning <repo>/internal when specs_root is internal/specs with internal/specs/EOS_HOME.md

## Scope

Reported from Novalist (agent-exchange) on v2.6.1: find_repo_root() Pass 1 checks .git and specs/CNS_HOME.md|EOS_HOME.md in the same innermost-to-outermost loop, so a Git repo with specs_root: internal/specs and internal/specs/EOS_HOME.md resolves Epic.repo_root to <repo>/internal instead of <repo>, breaking cns verify cwd, Owned Files SHA-256, and Epic.display() relative paths. Split Pass 1 into Pass 1a (authoritative .git or explicit cns/eos/framework repo config markers) and Pass 1b (non-git specs/CNS_HOME.md|EOS_HOME.md fallback), sweep any sibling repo-root finders, and add unit tests.

## Acceptance

find_repo_root, Epic.repo_root, Epic.display, and cns verify resolve <repo> (not <repo>/internal) when specs_root: internal/specs has internal/specs/EOS_HOME.md or CNS_HOME.md; non-git workspaces with specs/CNS_HOME.md still resolve via Pass 1b; tests/test_v262_find_repo_root.py passes.

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-20 15:20 ET — created (todo).
- 2026-12-20 15:47 ET — status todo → in_progress; agent coordinator assigned. Claimed for execution
- 2026-12-20 15:47 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_v262_find_repo_root.py tests/test_verifier_r30_c.py tests/test_verifier_r31_c.py tests/test_mcp_workspace_repo_resolution.py`: PASS (exit 0, 5.107s), receipt specs/EPIC_057_P26/evidence/verify-BUG-01.log [sha256:38987e9df67c].
- 2026-12-20 15:47 ET — status in_progress → done; cleared agent coordinator (started 2026-12-20 15:47). Unified enclosing-repo specs container check across all 7 resolvers (3690997); Cold @verifier R5 PASS

## Remaining

<What is left; 'none' when done.>
