---
id: EPIC_075_HRD
title: "Herdr v2 Native Mod, Layout, Link Handler & HC Protocol Bridge"
status: complete
scope: "Upgrade plugins/herdr-swarmcns into a substantive Apache-2.0 native Herdr v2 herdr-app mod, cockpit layout, link handler, OSC 7501/7577 + hc bridge, offline test suite, docs, and awesome-herdr PR draft"
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-30"
---

# Herdr v2 Native Mod, Layout, Link Handler & HC Protocol Bridge — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: complete | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Upgrade `plugins/herdr-swarmcns/` (Apache-2.0) into a substantive, standalone **Herdr v2** integration featuring a native `herdr-app` GPUI-Kit mod, cockpit layout, terminal link handler, keymap, Gallery recipe, `herdr-core` (`hc`) protocol bridge (`OSC 7501`/`OSC 7577`, `HC_TERMINAL_ID`, `hc run`/`send`/`label`), agent templates, full offline verification, and `awesome-herdr` re-submission readiness.

## Scope and non-goals

- In scope: `plugins/herdr-swarmcns/` (`mods/swarmcns/`, `layouts/swarmcns.json`, `keys.json`, `RECIPE.md`, `templates/`, `scripts/`, `README.md`, `SKILL.md`, `herdr-plugin.toml`), `scripts/install_plugin.py` Herdr `.py` mode & `--target all --upgrade` parity, `docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md`, `examples/integrations/herdr-with-swarmcns.md`, and `tests/test_herdr_v2_native_mod.py`.
- Not in scope: Breaking `herdr-plugin.toml` v1 TUI compatibility, changing `CNS_VERSION` or SwarmCNS Core MCP/Lean/TLA+ contracts, or opening external GitHub PRs without explicit owner approval.
- Interface with other epics: Extends the `plugins/herdr-swarmcns/` edge plugin introduced in `EPIC_064_WTR` while preserving all existing `tests/test_herdr_ecosystem_v290.py` and `tests/test_v290_surfaces.py` contracts.

## Standing rules

- Follow `AGENTS.md` (Apache-2.0 edge licensing, `PRIV-06` public/private separation, `push_policy: no_push`).
- Keep `plugins/herdr-swarmcns/` 100% standalone and offline-testable with zero external package dependencies.

## Specs

- [075_000_HRD_MASTER_ORCHESTRATION.md](../075_000_HRD_MASTER_ORCHESTRATION.md)
- [075_001_HRD_NATIVE_MOD_AND_HC_BRIDGE.md](../075_001_HRD_NATIVE_MOD_AND_HC_BRIDGE.md)

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
