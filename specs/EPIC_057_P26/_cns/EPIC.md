---
id: EPIC_057_P26
title: "SwarmCNS v2.6.2: Dashboard Cold-Start & Cross-View Caching, FinOps Accuracy & Attribution Fixes"
status: complete
scope: "SwarmCNS v2.6.2 patch: fast warm-start Dashboard caching, FinOps cache-hit/scoping/attribution fixes, unified nested specs_root resolution, and MCP permissions/docs/i18n sync."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: []
created: "2026-12-20"
---

# SwarmCNS v2.6.2: Dashboard Cold-Start & Cross-View Caching, FinOps Accuracy & Attribution Fixes — Charter

## Goal and north star

Eliminate 13–30s Dashboard startup and cross-view reload stalls on large multi-epic repositories, fix confirmed v2.6.1 FinOps cache-hit/scoping/attribution defects with date-window and unattributed breakdown visibility, resolve nested `specs_root` repository root detection across all 7 resolvers, and ship a verified `v2.6.2` patch across all channels.

## Scope and non-goals

- In scope: `S1-01` (Dashboard single-pass snapshot + viewer-isolated stat-keyed/`0o600` warm-start disk cache + ETag/`304` secondary endpoints), `S1-02` (FinOps rollup self-heal, cross-repo fencing, model normalization, `--since-days` / MCP `since_days`, `unattributed_breakdown`), `S2-01` (14-locale Dashboard FinOps UI, client ETag cache, `docs/AGENT_PERMISSIONS.md`, `v2.6.2` manifests & 14-file `docs/i18n/` sync), `BUG-01` (nested `specs_root` resolution across all 7 resolvers), and `S3-01` (Cold Cross-Model `@verifier` + Gate 5 + Gate 5B + Gate 6 publish).
- Not in scope: Breaking schema changes or new runtime dependencies beyond Python 3.10+ stdlib and `PyYAML`.
- Interface with other epics: Promoted `INBOX/INB-030` and `INBOX/BUG-04` into `S1-01`..`S2-01`.

## Standing rules

Follow `AGENTS.md`, `docs/DOCS_STYLE_GUIDE.md`, and `docs/RELEASE_PLAYBOOK.md` (Gates 0–6). Keep Core pure Python 3.10+ stdlib + `PyYAML` with zero raw-IO/`_atomic` debt regression and full 14-locale Dashboard i18n parity.

## Specs

Tracked directly in `_cns/work/{S1-01,S1-02,S2-01,BUG-01,S3-01}.md`.

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, live state in `STATE.md`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). Stages, gates and fixed times go in `PLAN.md` (copy it from `framework/cns_templates/` when needed) and history in `LOG/`. Usage of the tool and the card schema: `framework/cns_templates/README.md`.
