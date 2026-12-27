---
id: BUG-04
title: "Live Progress Map defaults to INBOX, Recent Epic jumps to INBOX, and dropdown requires double-select"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: todo
priority: 1
fast_filed: true
owner: null
owns_paths: ["framework/site_assets/app.js", "framework/cns_site.py", "tests/test_site_v110.py"]
depends_on: []
decisions: []
spec: []
evidence: []
tags: [bug, dashboard, live-progress-map, ux-bug, wave3-scope-expansion]
created: "2026-12-26"
created_by: owner
updated: "2026-12-26"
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

## Remaining

<What is left; 'none' when done.>
