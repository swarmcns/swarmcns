---
id: BUG-05
title: "Missing live-activity node/epic pulsing animation across Subway Map, Completion Grid & Gantt Timeline"
kind: bug
severity: P1
stage: BUG
lane: null
gate: null
status: todo
priority: 1
fast_filed: true
owner: null
owns_paths: ["framework/site_assets/app.js", "framework/site_assets/styles.css"]
depends_on: []
decisions: []
spec: []
evidence: []
tags: [bug, dashboard, live-progress-map, pulse-animation, wave3-scope-expansion]
created: "2026-12-26"
created_by: owner
updated: "2026-12-26"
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

## Remaining

<What is left; 'none' when done.>
