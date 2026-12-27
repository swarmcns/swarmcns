---
id: BUG-01
title: "Harden hardcoded ViewerContext.local_cli() call sites across Hub, Cloud Brief, Worktree Race, and Merge Train"
kind: bug
severity: P1
stage: S2
lane: null
gate: null
status: done
promoted_from: "EPIC_066_HSC/BUG-06"
owner: null
completed_by: ver-bug-01
skeptic_by: coordinator
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: ece27c3e-d382-42ed-95d1-76c51ba47b03
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_068_VER/evidence/verify-BUG-01.log"]
evidence_hashes: {"specs/EPIC_068_VER/evidence/verify-BUG-01.log": "sha256:a0a705f6440f81ac4b8746c06c63199c79ca9b7d188417c0ac95432db4381c4b"}
tags: [bug]
created: "2026-12-27"
created_by: owner
owns_paths: ["framework/cns_hub.py", "framework/cns_cloud_brief.py", "framework/cns_cloud.py", "framework/cns_worktree_race.py", "framework/cns_merge_train.py", "tests/test_viewer_context_scope_clamping.py"]
claim_epoch: 1
updated: "2026-12-27"
---

# BUG-01 — Harden hardcoded ViewerContext.local_cli() call sites across Hub, Cloud Brief, Worktree Race, and Merge Train

## Scope

Replace hardcoded ViewerContext.local_cli() calls in framework/cns_hub.py:1293, framework/cns_cloud_brief.py:706, framework/cns_cloud.py:143, framework/cns_worktree_race.py:327, and framework/cns_merge_train.py:169 with explicit scope-aware ViewerContext enforcement: unconditionally clamp cns_hub.py to ViewerContext.static_export() (public only) so non-public or custom mount:/tenant: scopes never leak into Hub manifests, telemetry, or replays; thread caller/policy-bounded ViewerContext through cns_cloud_brief.py, cns_cloud.py, cns_worktree_race.py, and cns_merge_train.py; and add regression tests proving non-public and custom scopes fail closed.

## Acceptance

cns_hub.py clamps unconditionally to ViewerContext.static_export() (public only); cns_cloud_brief.py, cns_cloud.py, cns_worktree_race.py, and cns_merge_train.py thread explicit scope-aware ViewerContext instead of hardcoded ViewerContext.local_cli(); unit tests prove non-public and custom mount:/tenant: scopes fail closed with zero leakage; cns validate --strict and check-privacy --strict pass.

## Key facts

- Promoted from `EPIC_066_HSC/BUG-06`.

## History

- 2026-12-27 08:17 ET — created (todo); promoted from EPIC_066_HSC/BUG-06 — Moved out of closing EPIC_066_HSC Wave 4b into active EPIC_068_VER isolation/verification epic so v2.12.0 closeout stays unblocked..
- 2026-12-27 08:18 ET — triaged: owns_paths updated, acceptance filled
- 2026-12-27 12:33 ET — status todo → in_progress; agent ver-bug-01 assigned. Claimed for execution
- 2026-12-27 12:39 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_viewer_context_scope_clamping.py`: PASS (exit 0, 4.146s), receipt specs/EPIC_068_VER/evidence/verify-BUG-01.log [sha256:a0a705f6440f].
- 2026-12-27 12:40 ET — status in_progress → done; cleared agent ver-bug-01 (started 2026-12-27 12:33). Merged f0e5b227; 94/94 pytest + AST ratchet PASS across Hub, Cloud Brief, Cloud, Worktree Race, and Merge Train.

## Remaining

<What is left; 'none' when done.>
