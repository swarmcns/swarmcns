---
id: EPIC_056_P2M
title: "Storage Substrate SPI Wave 2: Secondary Module Parity Migration"
status: active
scope: "Migrate the remaining 19 card/epic-touching secondary modules onto ArtifactStoreProvider, LeaseProvider, SnapshotProvider, ChangeSetProvider, and ViewerContext so sqlite_local, cloud DBs, and external plugins reach 100% feature parity."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-18"
---

# Storage Substrate SPI Wave 2: Secondary Module Parity Migration — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Bring non-POSIX storage backends (`sqlite_local`, relational/cloud databases, and external `swarmcns.plugins` adapters) to 100% SwarmCNS workflow parity by migrating the remaining 19 secondary card- and epic-touching modules onto the `EPIC_055_SUB` Substrate SPI and burning their `_LEGACY_RAW_IO_DEBT` AST ceilings down to zero.

## Scope and non-goals

- In scope: Migrating `cns_intake.py`, `cns_routing.py`, `cns_bulk.py`, `cns_review.py`, `cns_human_wait.py`, `cns_triggers.py`, `cns_blueprints.py`, `cns_hygiene.py`, `cns_gc.py`, `cns_housekeep.py`, `cns_digest.py`, `cns_rollback.py`, `cns_chain.py`, `cns_bakeoff.py`, `cns_autopilot_kernel.py`, `cns_reflex.py`, `cns_cross_repo.py`, `cns_init.py`, and `cns_publish_audit.py` onto `ArtifactStoreProvider`/`LeaseProvider`/`SnapshotProvider`/`ChangeSetProvider`/`ViewerContext`, burning down `_LEGACY_RAW_IO_DEBT` in `scripts/check_cns_invariants.py`, multi-backend parity tests, and docs/assistant sync.
- Not in scope: Inherently local OS/container/IDE/network utilities (`cns_service`, `cns_sandbox`, `cns_finops_parsers`, `cns_webhooks`, `cns_openapi`, etc.), legacy file-native research tools (`knowledge.py`, `audit_state.py`, `claim_store.py`, `paper_trail.py`), or third-party DB drivers in Core.
- Interface with other epics: Strictly downstream of `EPIC_055_SUB` (must not start until `EPIC_055_SUB` completes `16/16` cards). Never touches `local/epic-053-enc-hold`.

## Standing rules

1. **Wait for `EPIC_055_SUB` completion first:** Do not edit repo files until `EPIC_055_SUB` is `16/16` done and its sentinel is `READY`.
2. **Zero overhead on `git_plain`:** Preserve literal `0` `sqlite3` imports and `0` `entry_points()` scans on routine `git_plain` CLI invocations.
3. **Fail-closed 3-state reads & noninterference:** Never coerce `Locked`/`Redacted` to `""`; honor `ViewerContext` across all 19 migrated modules.
4. **Zero-third-party-dep Core & vendor neutrality:** Pure Python 3.10+ stdlib + `PyYAML` only.

## Specs

- `056_000_P2M` ([056_000_P2M_MASTER_ORCHESTRATION.md](../056_000_P2M_MASTER_ORCHESTRATION.md)) — Master Orchestration (`§1`–`§5`).

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
