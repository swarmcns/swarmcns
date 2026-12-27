---
id: BUG-04
title: "Live Progress Map defaults to INBOX, Recent Epic jumps to INBOX, and dropdown requires double-select"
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
owns_paths: ["framework/site_assets/app.js", "framework/cns_site.py", "tests/test_site_v110.py"]
claim_epoch: 1
depends_on: []
decisions: []
spec: []
evidence: ["specs/EPIC_066_HSC/evidence/verify-BUG-04.log"]
evidence_hashes: {"specs/EPIC_066_HSC/evidence/verify-BUG-04.log": "sha256:7910eb280352d7870ed8cd7abe612c32d06f958c684d842903ef7e2c30875893"}
tags: [bug, dashboard, live-progress-map, ux-bug, wave3-scope-expansion]
created: "2026-12-26"
created_by: owner
updated: "2026-12-27"
---

# BUG-04 — Live Progress Map defaults to INBOX, Recent Epic jumps to INBOX, and dropdown requires double-select

## Scope

Fix three interrelated Live Progress Map scope/selection bugs observed on Dashboard v2.10.1: (1) Initial default view selects INBOX instead of the epic(s) with live or most recent real engineering activity; (2) Clicking 'Recent Epic' jumps to INBOX (non-epic private/triage stream) instead of the actively worked-on epic; (3) Selecting 'Active Epics' (to be renamed 'Open Epics') in the epic dropdown fails on the first selection (no-op) and only loads on the second selection. Exclude non-epic triage/private back-office streams (e.g. INBOX) from defaulting as the live/recent epic unless explicitly chosen, fix the dropdown change-handler / auto-scope override race causing the double-select bug, add regression tests, and visually verify in a real browser (light + dark themes).

## Acceptance

<What 'done' means for this card, checkably.>

## Key facts

<Numbers, commits, paths, agent ids this work depends on or produced.>

## History

- 2026-12-26 22:32 ET — created (todo).
- 2026-12-26 23:21 ET — status todo → in_progress; agent map-ux assigned. Claimed for execution
- 2026-12-27 00:13 ET — verified via `/usr/bin/python3 -m pytest -q tests/test_map_ux_epic066.py`: PASS (exit 0, 1.224s), receipt specs/EPIC_066_HSC/evidence/verify-BUG-04.log [sha256:7910eb280352].
- 2026-12-27 00:13 ET — status in_progress → done; cleared agent map-ux (started 2026-12-26 23:21). Fixed INBOX/triage exclusion, progressive-hydration auto-follow, and dropdown double-select race; verified by pytest, browser QA, and Cold Verifier PASS (0 P0/P1/P2).

## Remaining

<What is left; 'none' when done.>
