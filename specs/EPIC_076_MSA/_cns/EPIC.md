---
id: EPIC_076_MSA
title: "Autopilot Micro-Swarm, Scale Advisor, Core SPI v1.4, Hub v1.3 Schema & Reactive Watch (v2.18.0)"
status: complete
scope: "Zero-cost scale/workload advisor (hints/next/doctor), opt-in Autopilot micro-swarm step routing, neutral Core SPI v1.4-min (pinned Python >=3.10 runtime, SPI v1.3 context/CSRF fixes, portfolio tabs), Hub v1.3 schema mirror, native kqueue/inotify board watcher heartbeat & Pre-Push Unread-HOLD barrier, Lean 4/TLA+ proofs, Sim-Lab, and 14-locale UI/docs."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-30"
---

# Autopilot Micro-Swarm, Scale Advisor, Core SPI v1.4, Hub v1.3 Schema & Reactive Watch (v2.18.0) — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Deliver `v2.18.0`: a zero-cost read-only Scale & Workload Advisor (`cns hints`, `cns next`, `cns doctor` `DOC-25`, Tier-0 hidden Dashboard banner), opt-in Autopilot `micro_swarm` step routing under strict spend/quarantine/kill-switch/human-approval guardrails, neutral Core Plugin SPI `v1.4-min` (pinned non-symlink Python `>=3.10` runtime, SPI `v1.3` context/CSRF fixes, `scope="portfolio"` tabs + domain-separated CSRF + per-repo trust quarantine), Hub `v1.3` schema mirror (`topology_preset`, `micro_swarm_rubric`), native `kqueue`/`inotify` reactive board watcher with live presence heartbeat & deterministic Pre-Push Unread-HOLD barrier (exit code `12`), plus `repo_private` recall-scope preservation and example PII hygiene.

## Scope and non-goals

- In scope: `S1-01..S1-05` core implementations, `S2-01` Lean 4 `#120–#123` + TLA+ `#26` + `$0` Sim-Lab + AST ratchets, `S2-02` 14-locale RTL Dashboard UI, `S2-03` full docs/handbooks/assistant/14-locale `docs/i18n/` + `2.18.0` manifest sync, `S3-01` Cross-Seam Bug Hunt, full pytest, Cold Cross-Model `@verifier` PASS, and Gate 5B live QA.
- Not in scope: Granting micro-swarm outputs direct write/claim/mutation authority; commercial or private extension payloads inside public Fair-Source Core.
- Interface with other epics: Builds on `EPIC_074_MST` (`v2.17.0` micro-swarm, topology, and replica pool primitives) and Hub Protocol `v1.3` (`docs/schemas/hub-protocol-v1.schema.json`).

## Standing rules

- Follow repository `AGENTS.md`, `docs/DOCS_STYLE_GUIDE.md`, and `docs/RELEASE_PLAYBOOK.md` Gates 0–6.
- Zero network calls and zero noise below thresholds in Scale Advisor; fail-closed kill-switch, atomic spend reserve, `PRIV-06` remote clamping, `S5` `<untrusted_micro_swarm>` quarantine, and zero mutation authority in Autopilot micro-swarm steps.
- Maintain 100% neutral Fair-Source Core (no private/commercial references or local filesystem paths in tracked public files).

## Specs

- `076_000_MSA` (`076_000_MSA_MASTER_ORCHESTRATION.md`)
- `076_001_MSA` (`076_001_MSA_CRUCIBLE_AND_ARCHITECTURE.md`)

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
