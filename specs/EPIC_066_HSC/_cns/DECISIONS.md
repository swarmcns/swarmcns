# Hyperscale Swarms Architecture (50 -> 10k Agents) & Zero-LLM Formal Scale Proof (v2.11) — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261226-01 — Phased v2.11 vs. v2.12+ hyperscale cut line & zero-overhead Tier 0

- **date/time (ET):** 2026-12-26 18:35
- **by:** Orchestrator
- **decision:** Keep `storage.mode: git_plain` and `board.mode: flat` as the zero-overhead default for `1–20` agent repos (zero daemons, zero SQLite imports, zero forced migration). Ship Phase 1 in `v2.11.0` targeting the real-world `50–1,000` agent sweet spot across Core, Dashboard, Hub, and Evaluator plus the complete `$0.00` 3-tier `cns sim-scale` (`100 / 1,000 / 10,000` agents) and Lean 4 `#96–#100` / TLA+ `#16–#18` formal proofs. Defer Phase 2 multi-pod execution (`reftable` mirrors, remote `LeaseProvider` service, `BoardTransport` relay, 5-tier `max_escalation_depth=4`, federated 2-of-3 quorum evaluators) to `v2.12+` behind clean SPIs defined in `v2.11.0`.
- **verbatim:** none recorded
- **rationale:** `/office-hours` premise check (`lens-proof-sec`) + Round-2 Crucible synthesis: fixes every concrete wall between 50 and 1,000 agents immediately and proves `O(log N)`/`O(N log N)` scaling to 10,000 agents at `$0.00` without bloating small repos or over-building multi-pod infra before needed.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_066_HSC/066_000_HSC_MASTER_ORCHESTRATION.md` Section 1.

## D-20261226-02 — Tier-1 hybrid storage: plain-Markdown + O_APPEND shards + rebuildable 3-DB WAL split

- **date/time (ET):** 2026-12-26 18:35
- **by:** Orchestrator
- **decision:** In Tier 1 (`storage.mode: git_indexed`, `20–1,000` agents), preserve plain-Markdown `_cns/work/<ID>.md` + true POSIX `O_APPEND` sharded event logs (`_cns/events/`) as canonical Git-inspectable state (rendering `LEDGER.md`/`DAG.md`/`STATE.md` at wave/checkpoint boundaries) while reusing the existing gitignored 3-DB WAL split (`state.sqlite`, `leases.sqlite`, `board.sqlite` from `cns_storage_sqlite.py`) with thread-local connection pooling as a fully rebuildable local index (`cns index rebuild`) and reversible export (`cns scale export-plain`).
- **verbatim:** none recorded
- **rationale:** Cross-lens consensus (`lens-git-locks`, `lens-board-coord`, `lens-hub-edge`): decouples heartbeat writes (`board.sqlite`), trie path-lease CAS (`leases.sqlite`), and paginated Dashboard queries (`state.sqlite`) without introducing a competing schema or sacrificing Git-native Markdown inspectability.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_066_HSC/066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md` Section 3.

## D-20261226-03 — Priority-preserving rollover with per-sender critical quotas, PRIV-06 digests & Root Escape coalescing

- **date/time (ET):** 2026-12-26 18:35
- **by:** Orchestrator
- **decision:** Partition board rollover (both `_save_messages_unlocked` and `_merge_messages`) into a non-evicting Pinned Critical Lane and an Ephemeral Chatter Ring (archiving overflow instead of silent drops). Pin `human_owner` and verified `leader` directives unconditionally while capping non-leader agents at `board.max_unacked_critical_per_agent` (default `10`, spilling excess to `quarantine/priority_overflow.jsonl` + alert). Partition `$0` `cns board digest` trees strictly by `scope_id` (`PRIV-06`, `ShardedDigestScopeMatrix.lean`) and coalesce identical Root Human Escapes by `(action, normalized_reason_hash, scope)` while preserving 100% logical human bypass.
- **verbatim:** none recorded
- **rationale:** Resolves the tension between zero-loss directive guarantees (`S3-10`) and priority-queue flood DoS (`lens-board-coord` + `lens-proof-sec`) while preventing 10k-agent cascades from flooding the human inbox or leaking private scopes.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_066_HSC/066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md` Section 2.

## D-20261226-04 — Hub scale under $5-$12/mo via D1 sharded counters & Queue coalescing (defer Durable Objects)

- **date/time (ET):** 2026-12-26 18:35
- **by:** Orchestrator
- **decision:** Scale `swarmcns/swarmcns-hub` within `$5–$12/mo` using D1 `N=16` `counter_shards` + Queue write-coalescing + separate `HUB_SYNC_QUEUE` and `HUB_OG_QUEUE` (each with DLQs) + 5 missing composite indexes + FTS5 + materialized `leaderboard_rollups`/`rig_rollups` + `caches.default` SWR + cached GitHub App installation tokens + composite `(oidc_repo_id, pr_number)` rate limiting + push-webhook opt-out + OIDC/moderation hardening. Defer per-swarm Durable Objects unless sustained single-swarm bursts exceed `500 writes/sec`.
- **verbatim:** none recorded
- **rationale:** `lens-hub-edge` cost & bottleneck analysis shows all current 100–10k Hub ceilings stem from missing indexes, hot-row vote/submission updates, uncached GitHub App tokens, and mixed OG/sync queues — fixable within Workers Paid `$5/mo` baseline without DO lifecycle complexity or double-write costs.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_066_HSC/066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` Section 2.

## D-20261226-05 — $0.00 3-tier sim-scale harness + Lean 4 #96-#100 & TLA+ #16-#18 with zero-new-dep IndInv

- **date/time (ET):** 2026-12-26 18:35
- **by:** Orchestrator
- **decision:** Verify `100 → 1,000 → 10,000`-agent correctness and `O(log N)`/`O(N log N)` complexity at `$0.00` via deterministic 3-tier `cns sim-scale` (Tier A 100 OS procs / Tier B 1,000 hybrid pool + Miniflare D1 / Tier C 10,000 discrete-event) + chaos crash/collision fuzzing + 5 new Lean 4 modules (`#96–#100`, `100` total) + 3 new paired TLA+ models (`#16–#18`) with symmetry reduction and explicit arbitrary-`N` `IndInv` lemmas verified under existing zero-new-dep TLC (keeping Apalache/TLAPS optional for `v2.12+`).
- **verbatim:** none recorded
- **rationale:** Proves safety, liveness, and throughput mathematically and empirically at zero LLM cost and zero new CI toolchain bloat (`lens-proof-sec`).
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** no
- **source:** 4-Lens Adversarial Crucible Round 2; `specs/EPIC_066_HSC/066_003_HSC_ZERO_LLM_SIM_AND_FORMAL_PROOFS.md` Sections 1–3.

## D-20261226-06 — Project Owner approval of Crucible rulings D-20261226-01..05 & full Tier 0/1/2 + Cross-Pod Shared Cortex mandate

- **date/time (ET):** 2026-12-26 18:52
- **by:** Project Owner
- **decision:** Approved all five Round-2 Crucible rulings (`D-20261226-01` through `D-20261226-05`), including the `v2.11`/`v2.12` cut line, Tier-1 plain-Markdown + `O_APPEND` + pooled 3-DB WAL model, `$5–$12/mo` Hub D1/Queue architecture with companion PRs, defensive scale thresholds, and `$0.00` 3-tier `cns sim-scale` + 100 Lean / 18 TLA+ proof strategy. Directed that the roadmap build the **full solution across Tier 0, Tier 1, and Tier 2**, and explicitly require **Cross-Pod Semantic Coherence & Collective Memory ("Shared Cortex")** so multi-pod swarms collaborating on tightly coupled problems (such as Lean 4 proofs) share proved symbols, negative-memory dead ends, open subgoal contracts, and semantic leases without isolated drift.
- **verbatim:** "Okay, yes, all decisions are approved... In any case, I would like to build the full solution if we can, for tier 0, tier 1, and tier 2. When we're dealing with large numbers of agents, even if we break them out into pods or whatever, we still have to make sure that they somehow see what the other pods are doing, right? If they're all working on the same problem and they're, say, working on a Lean proof or something, you can't have them working in isolation from each other."
- **rationale:** Prevents multi-pod swarms from duplicating proofs or walking down dead ends already discovered by sibling pods while preserving zero-overhead Tier 0 and `O(1)` per-agent context budgets.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 18:51 ET; `specs/EPIC_066_HSC/066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md` Section 5.

## D-20261226-07 — Three-release train (v2.10.1 -> v2.11.0 -> v2.12.0), per-release polish rounds & Hyperscale Human Dashboard UX

- **date/time (ET):** 2026-12-26 18:56
- **by:** Project Owner
- **decision:** Execute `EPIC_066_HSC` as a 3-release train building the complete Tier 0 + Tier 1 + Tier 2 solution: (1) **Wave 1 (`v2.10.1` + `swarmcns-hub v1.0.1` + `hub-evaluator v1.0.1`)** immediate live bugfix & hardening patch; (2) **Wave 2 (`v2.11.0`)** Tier 1 (`git_indexed`) + Shared Cortex Blackboard + Hyperscale Human Dashboard UX (`066_002_HSC §4`) + `$0.00` 3-tier `cns sim-scale` + Lean 4 `#96–#100` + TLA+ `#16–#18` + Hub sharded counters/Queue split; (3) **Wave 3 (`v2.12.0`)** full Tier 2 Multi-Pod (`1,000–10,000+` agents) + Cross-Pod Cortex Delta Sync + Multi-Pod Fleet Dashboard + Batched Merkle PR Heats & Federated 2-of-3 Quorum Evaluators. Every wave MUST run an Adversarial Bug/Gap/Seam/Improvement Polish Round (absorbing all non-next-wave follow-ons before finalizing) and emit the ready-to-paste `/swarm` kickoff command for the next wave upon green verification.
- **verbatim:** "Okay, I agree with you. I confirm the decisions, so let's do it: kick off release 1... That Swarm command should also, when it's actually done and everything is green and verified, give me the Swarm command for the next release... Each of these releases should include a round looking for bugs, gaps, seams, issues, and opportunities for improvement, and it should make those before it considers itself a final release... If there are UI implications for large swarms, we also have to think that through in the dashboard."
- **rationale:** Protects live production immediately, prevents big-bang regressions via mandatory per-release adversarial polish rounds, ensures human operators can visually monitor and steer 100–10,000 concurrent agents cleanly, and chains waves cleanly across fresh sessions.
- **supersedes:** []
- **amends:** [D-20261226-01]
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat 2026-12-26 18:55 ET; `specs/EPIC_066_HSC/066_000_HSC_MASTER_ORCHESTRATION.md` Section 4 & `066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md` Section 4.
