---
id: EPIC_061_DXP
title: "Auto-Sentinel Sweep, Instant Sentinel Controls & FinOps Pricing Help (v2.7.2)"
status: complete
scope: "Sweep completed auto-sentinels in GC/housekeep/CLI/Dashboard, make POST /api/sentinels instant with button busy state, and add inline pricing help + FinOps Handbook link across all 14 Dashboard locales."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-21"
---

# Auto-Sentinel Sweep, Instant Sentinel Controls & FinOps Pricing Help (v2.7.2) — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Ship **SwarmCNS v2.7.2**, resolving five high-impact Dashboard UX and sentinel-lifecycle gaps identified during live operator inspection: automatic cleanup of completed `origin: auto` sentinels, instant `<10ms` `POST /api/sentinels` controls with immediate busy feedback and full scoped-sentinel safety, inline FinOps pricing guidance across all 14 locales, plain-English **Memory** search with universal Open Card/Spec/Decision navigation, Kanban drag-to-reprioritize guardrails, and an interactive 5-bucket Overview **Next Batch** queue.

## Scope and non-goals

- In scope: `cns_sentinel.py`, `cns_gc.py`, `cns_housekeep.py`, `cns_control.py`, `cns_site.py`, `epic.py`, `site_assets/{index.html,app.js,styles.css,i18n/*.json}`, docs/handbooks/14 front doors, 14 version manifests (`2.7.2`), and full regression tests.
- Not in scope: breaking changes to legacy `_eos/` dual-read compatibility or removal of manual `origin: explicit` overnight-chaining sentinels.
- Interface with other epics: closes all 5 live Dashboard UX items filed after `v2.7.1` (`EPIC_060_MGC`).

## Standing rules

<!-- Rules specific to THIS epic, quoted verbatim in every agent brief (`epic.py brief`). Point to a workspace rule by name instead of restating it. Delete this comment and write the rules; until then every brief warns that there are none. Repository-wide rules belong in AGENTS.md and the configurable safety footer `framework/footers/portable.md`. No authorization is inferred from a template. -->

## Specs

<!-- Specs of this epic, by id with suffix (SPEC_NNN_XXX). Cards cite them with `spec:`; mark each work section in a spec with an eos:work comment on or just under its heading (or list it in the spec's front matter `work_sections`) so `validate` can check every one has a card. -->

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
