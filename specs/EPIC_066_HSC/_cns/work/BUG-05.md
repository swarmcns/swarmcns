---
id: BUG-05
title: "Missing live-activity node/epic pulsing animation across Subway Map, Completion Grid & Gantt Timeline"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: done
priority: 1
fast_filed: true
owner: null
completed_by: map-ux
skeptic_by: cold-verifier
writer_tool: antigravity
cross_model_attestation: transcript_corroborated
session_tool: antigravity
session_id: "19520af8-ebee-456c-84be-cf54ce2f4bf3"
owns_paths: ["framework/site_assets/app.js", "framework/site_assets/styles.css"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_066_HSC/evidence/verify-BUG-05.log"]
evidence_hashes: {"specs/EPIC_066_HSC/evidence/verify-BUG-05.log": "sha256:2cc531c4123ff532507d3b666bd0a1e18b79866461b4d80c9acecf6be3d0f432"}
tags: [bug, dashboard, live-progress-map, pulse-animation, wave3-scope-expansion]
created: "2026-12-26"
created_by: owner
updated: "2026-12-27"
---

# BUG-05 — Missing live-activity node/epic pulsing animation across Subway Map, Completion Grid & Gantt Timeline

## Scope

Investigate and fix missing live-activity pulsing animation on actively worked-on nodes and epics in the Dashboard Live Progress Map. Active/in-progress nodes and live-activity epics must show clear, unmistakable live pulsation across ALL Live Progress Map views (Subway Map, Completion Grid, Gantt Timeline) and both Status and Agent color/grouping modes. Verify animation CSS/canvas repaint loop works without breaking prefers-reduced-motion or 60fps performance, add regression tests, and visually verify in a real browser across all 3 views and both themes.

## Acceptance

<What 'done' means for this card, checkably.>

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-26 22:32 ET — created (todo).
- 2026-12-26 23:21 ET — status todo → in_progress; agent map-ux assigned. Claimed for execution
- 2026-12-27 00:13 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_map_ux_epic066.py`: PASS (exit 0, 0.497s), receipt specs/EPIC_066_HSC/evidence/verify-BUG-05.log [sha256:2cc531c4123f].
- 2026-12-27 00:14 ET — status in_progress → done; cleared agent map-ux (started 2026-12-26 23:21). Restored GPU-composited live pulsing across Subway Map, Completion Grid, and Gantt Timeline in Status & Agent modes (respecting prefers-reduced-motion); verified in real browser & Cold Verifier PASS.

## Remaining

<What is left; 'none' when done.>
