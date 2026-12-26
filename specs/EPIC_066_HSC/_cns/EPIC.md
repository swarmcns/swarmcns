---
id: EPIC_066_HSC
title: "Hyperscale Swarms Architecture (50 -> 10k Agents) & Zero-LLM Formal Scale Proof (v2.11)"
status: active
scope: "Design and build the v2.11.0 3-tier Hyperscale Architecture across SwarmCNS, SwarmCNS Hub, and Hub Evaluator (50 -> 100 -> 1,000 -> 10,000 concurrent agents) with zero overhead on 1-20 agent repos and a $0.00 zero-LLM verification & formal-proof harness."
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-26"
---

# Hyperscale Swarms Architecture (50 -> 10k Agents) & Zero-LLM Formal Scale Proof (v2.11) — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Scale SwarmCNS, Local Dashboard, SwarmCNS Hub, and Hub Evaluator cleanly across powers of 10 (`50 -> 100 -> 1,000 -> 10,000` concurrent agents) while preserving zero overhead for `1–20` agent repos and proving every safety, liveness, throughput, and complexity ceiling for `$0.00` via deterministic simulation (`cns sim-scale`), Lean 4 `#96–#100`, and TLA+ `#16–#18`.

## Scope and non-goals

- In scope (Full 3-Release Train — Tier 0 + Tier 1 + Tier 2):
  - **Wave 1 (`v2.10.1` + `swarmcns-hub v1.0.1` + `hub-evaluator v1.0.1`):** Immediate live security, data-loss & scale bugfix patch across all 3 repos + Adversarial Polish Round (`BUG-01..03`).
  - **Wave 2 (`v2.11.0`):** Sharded topic channels, anti-flood critical quotas, `$0` `PRIV-06` `cns board digest` & `k=4..8` coordination tree budgets, Tier-1 hybrid `O_APPEND` sharded card events + pooled 3-DB WAL (`state`/`leases`/`board.sqlite`), Segment Radix Trie (paths + semantic `symbol:*`/`subgoal:*` leases) + TTL reaper, Shared Cortex Blackboard (`PROVED`/`DEAD_END`/`NEEDED_LEMMA`/`card_superseded` + Hebbian recall), single-host speculative `cns merge-train`, Hyperscale Human Dashboard Visual UX (virtualized Kanban, Exception-First Cockpit, Macro-to-Micro Semantic Zoom Canvas, Collective Frontier), 3-tier `$0.00` `cns sim-scale` (`100 / 1,000 / 10,000`) + chaos fuzzing, Lean 4 `#96–#100` (`100` modules), TLA+ `#16–#18` + `IndInv`, Hub `$5–$12/mo` D1 sharded counters/Queue split/FTS5, and Wave 2 Adversarial Polish Round (`S1-01..S4-01`).
  - **Wave 3 (`v2.12.0`):** Full Tier-2 Multi-Pod (`1,000–10,000+` agents) — Git `reftable` (`>=2.45`) bare mirrors, tiered `Squad -> Area -> main` merge trains, 5-tier `depth=4` (`10,368` agents), distributed `LeaseProvider` + `BoardTransport` relay, Cross-Pod Shared Cortex Delta Sync (`refs/cns/cortex/*` + R2/HTTP mirror) + Multi-Pod Fleet Dashboard Heatmap, Batched Merkle PR Heats (`16–64×` API cut) + Federated 2-of-3 Quorum Evaluators, Live Multi-Container Multi-Pod E2E Proof, and Wave 3 Adversarial Polish Round (`S5-01..S5-04`).
- Not in scope: Per-swarm Cloudflare Durable Objects (explicitly deferred unless sustained single-swarm load exceeds `500 writes/sec`, per `D-20261226-04`).
- Interface with other epics: Expands and supersedes deferred card `specs/EPIC_065_HUB/_cns/work/S3-10.md` (to be closed on `S4-01` completion); companion repo changes in `swarmcns/swarmcns-hub` and `swarmcns/hub-evaluator` require explicit Project Owner approval before execution.

## Standing rules

- Zero-overhead Tier 0 invariant: `storage.mode: git_plain` and `board.mode: flat` remain default for `1–20` agent repos (zero daemons, zero `sqlite3` startup imports, zero forced migration).
- Design-before-build gate: Project Owner approved `D-20261226-01..07`; execution proceeds strictly Wave 1 (`BUG-01..03`) -> Wave 2 (`S1-01..S4-01`) -> Wave 3 (`S5-01..S5-04`), each ending with a mandatory Adversarial Bug/Gap/Seam/Improvement Polish Round, follow-on absorption, and next-wave `/swarm` handoff prompt.
- Cross-repo boundary: Companion PRs in `/Users/nova/swarmcns-hub` and `/Users/nova/hub-evaluator` are Project-Owner-authorized (`D-20261226-06`, `D-20261226-07`) and execute inside their dedicated repo checkouts with receipts logged under `specs/EPIC_066_HSC/evidence/`.
- `PRIV-06` noninterference: All sharded board channels, digests, and SQLite views must strictly partition by `scope_id` and obey `ShardedDigestScopeMatrix.lean`.
- Follow `AGENTS.md` and `docs/RELEASE_PLAYBOOK.md` (Gates 0–6) before shipping `v2.11.0`.

## Specs

- `066_000_HSC` — [066_000_HSC_MASTER_ORCHESTRATION.md](../066_000_HSC_MASTER_ORCHESTRATION.md) (Master Orchestration, Power-of-10 Scale Matrix, 3-Tier Architecture & Decisions)
- `066_001_HSC` — [066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md](../066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md) (Core Board, Coordination Tree, 3-DB WAL Storage, Trie Leases & Merge Trains)
- `066_002_HSC` — [066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md](../066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md) (Paginated Dashboard, `$5–$12/mo` SwarmCNS Hub Edge & GitHub Evaluator Scale)
- `066_003_HSC` — [066_003_HSC_ZERO_LLM_SIM_AND_FORMAL_PROOFS.md](../066_003_HSC_ZERO_LLM_SIM_AND_FORMAL_PROOFS.md) (`$0.00` 3-Tier `cns sim-scale`, Chaos Fuzzing, Lean 4 `#96–#100` & TLA+ `#16–#18`)

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
