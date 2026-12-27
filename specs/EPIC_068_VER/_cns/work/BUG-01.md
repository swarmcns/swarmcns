---
id: BUG-01
title: "Harden hardcoded ViewerContext.local_cli() call sites across Hub, Cloud Brief, Worktree Race, and Merge Train"
kind: bug
severity: P1
stage: S2
lane: null
gate: null
status: todo
promoted_from: "EPIC_066_HSC/BUG-06"
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
tags: [bug]
created: "2026-12-27"
created_by: owner
owns_paths: ["framework/cns_hub.py", "framework/cns_cloud_brief.py", "framework/cns_cloud.py", "framework/cns_worktree_race.py", "framework/cns_merge_train.py", "tests/test_viewer_context_scope_clamping.py"]
updated: "2026-12-27 08:18"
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

## Remaining

<What is left; 'none' when done.>
