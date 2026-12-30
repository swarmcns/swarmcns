---
id: EPIC_072_MCP
title: "HTTP MCP 100x Performance, Viewer-Isolated Caching & Batch Card Creation (v2.16.1)"
status: complete
scope: "HTTP MCP 100x+ performance, viewer-isolated stat/mtime caching, pre-filtered search, bounded cns_new_cards_batch, and PRIV-05 board precision for SwarmCNS v2.16.1"
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-29"
---

# HTTP MCP 100x Performance, Viewer-Isolated Caching & Batch Card Creation (v2.16.1) — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Eliminate multi-second HTTP MCP read/search latency and GIL pileups under concurrent multi-bot load by adding thread-safe, viewer-isolated, stat/mtime-keyed in-memory caches with single-flight deduplication and immediate write invalidation, pre-filtering `cns_search` by query terms before `parse_card()`, adding bounded `cns_new_cards_batch` (`1..50` cards in one sorted `epic_lock` + single render/validate per touched epic), and fixing `PRIV-05` false positives on SwarmCNS board `MSG-*` `reply_to` thread IDs — shipping cleanly as SwarmCNS `v2.16.1`.

## Scope and non-goals

- In scope: `framework/cns_mcp.py`, `framework/cns_recall.py`, `framework/cns_board.py`, `framework/cns_privacy.py`, `framework/cns_action_policy.py`, `framework/cns_control.py`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `scripts/check_cns_invariants.py`, `tests/test_v2161_mcp_perf_and_batch.py`, `v2.16.1` manifests/docs/i18n sync, and Release Playbook Gates 0–6.
- Not in scope: breaking changes to MCP protocol schemas, weakening `ViewerContext`/`PRIV-06`/`action_policy.yaml` isolation, or altering the compact `core` (`20`) / `primitives` (`7`) / `cloud_worker` (`14`) profiles.
- Interface with other epics: none.

## Standing rules

- Follow `AGENTS.md` and `docs/RELEASE_PLAYBOOK.md` Gates 0–6.
- Preserve 100% fail-closed `ViewerContext`, `PRIV-06`, `bind_epic`/`bind_card`, and `action_policy.yaml` isolation with zero existence oracles.
- Zero private repo names or private inbox paths in any tracked public file.

## Specs

<!-- Specs of this epic, by id with suffix (SPEC_NNN_XXX). Cards cite them with `spec:`; mark each work section in a spec with an eos:work comment on or just under its heading (or list it in the spec's front matter `work_sections`) so `validate` can check every one has a card. -->

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
