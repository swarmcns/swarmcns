---
id: BUG-06
title: "Harden hardcoded ViewerContext.local_cli() call sites across Hub, Cloud Brief, Worktree Race, and Merge Train"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: moved
moved_to: "EPIC_068_VER/BUG-01"
owner: null
depends_on: []
decisions: []
spec: []
evidence: []
tags: [bug]
created: "2026-12-27"
created_by: owner
updated: "2026-12-27 08:17"
---

# BUG-06 — Harden hardcoded ViewerContext.local_cli() call sites across Hub, Cloud Brief, Worktree Race, and Merge Train

## Scope

Replace hardcoded ViewerContext.local_cli() calls in framework/cns_hub.py:1293, framework/cns_cloud_brief.py:706, framework/cns_cloud.py:143, framework/cns_worktree_race.py:327, and framework/cns_merge_train.py:169 with explicit scope-aware ViewerContext enforcement: unconditionally clamp cns_hub.py to ViewerContext.static_export() (public only) so non-public or custom mount:/tenant: scopes never leak into Hub manifests, telemetry, or replays; thread caller/policy-bounded ViewerContext through cns_cloud_brief.py, cns_cloud.py, cns_worktree_race.py, and cns_merge_train.py; and add regression tests proving non-public and custom scopes fail closed.

## Acceptance

<What 'done' means for this card, checkably.>

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-27 08:16 ET — created (todo).
- 2026-12-27 08:17 ET — status todo → moved. Promoted to EPIC_068_VER/BUG-01 — Moved out of closing EPIC_066_HSC Wave 4b into active EPIC_068_VER isolation/verification epic so v2.12.0 closeout stays unblocked.
- 2026-12-27 08:17 ET — Cleared fast_filed on promotion (triage continues on the promoted card)

## Remaining

<What is left; 'none' when done.>
