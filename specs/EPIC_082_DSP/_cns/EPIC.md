---
id: EPIC_082_DSP
title: "Pluggable DeployTarget SPI, Docs & Pre-v2.20.0 Curated Screenshots/README"
status: complete
scope: "Thin pluggable DeployTarget SPI + k8s wrapper + Lean 4 + Sim-Lab #35 + docs + fresh v2.20.0 screenshots & curated README"
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2027-01-01"
---

# Pluggable DeployTarget SPI, Docs & Pre-v2.20.0 Curated Screenshots/README — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: complete | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Ship a zero-dependency pluggable `DeployTarget` SPI (`framework/cns_deploy_spi.py`) with built-in `k8s` wrapper, Lean 4 `#132` `DeployTargetGateMatrix.lean`, `$0` Sim-Lab `#35`, developer docs (`docs/DEPLOY_TARGET_SPI.md`), 12 fresh visually inspected real-browser `v2.20.0` Dashboard screenshots, and timeless curated `README.md` / `docs/DASHBOARD_TOUR.md` / 7 localized front doors while keeping `CNS_VERSION` at `2.19.1` (no tag, handed off to ATC).

## Scope and non-goals

- In scope: `framework/cns_deploy_spi.py`, `cns deploy targets|run`, Lean `#132`, Sim-Lab `#35`, `docs/DEPLOY_TARGET_SPI.md`, 12 fresh `docs/images/dashboard-*.png` captures, timeless `README.md` + `docs/i18n/README.*.md` + `docs/DASHBOARD_TOUR.md`, and full verification gates.
- Not in scope: Bumping `CNS_VERSION`, cutting a `v2.20.0` Git tag, publishing to PyPI, or mutating `~/.cns` / LaunchAgents (owned by ATC).
- Interface with other epics: Resolves `INB-20261231-010` and extends `EPIC_079_K8S` (`framework/cns_deploy.py`) with 100% backwards compatibility.

## Standing rules

- Keep `CNS_VERSION` at `2.19.1`; zero tags, zero PyPI publishes, zero `~/.cns` mutations.
- Zero network imports in `framework/cns_deploy_spi.py`; fail closed on posture, `PRIV-06`, egress policy, and secret isolation.
- Zero private/sensitive repo names or internal epic/card IDs in `README.md`, `docs/i18n/`, or `docs/images/`.

## Specs

- Charter and card acceptance criteria live directly in `specs/EPIC_082_DSP/_cns/EPIC.md` and `specs/EPIC_082_DSP/_cns/work/*.md`.

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
