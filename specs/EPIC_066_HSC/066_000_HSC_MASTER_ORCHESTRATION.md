# EPIC_066_HSC — Hyperscale Swarms Architecture & Zero-LLM Scale Proof (`v2.11.0`)

**Master Orchestration Specification**
**Target Release:** `SwarmCNS™ v2.11.0` (Phase 1: `50 → 1,000` agents + `$0` 10k proof harness) with clean SPIs for `v2.12+` (Phase 2: multi-pod `1,000 → 10,000+` agents)
**Expands Deferred Card:** `specs/EPIC_065_HUB/_cns/work/S3-10.md`
**Companion Repo Specs (Design-Only Here — No Edits Until Approved):** `swarmcns/swarmcns-hub`, `swarmcns/hub-evaluator`
**Live Status & Card Ownership:** Maintained exclusively in `_cns/STATE.md`, `_cns/EPIC.md`, and `_cns/work/*.md` (never duplicated here).

---

## 1. Executive Summary & `/office-hours` Premise Check

SwarmCNS `v2.10.0` is proven up to 20–50 concurrent local agents (`examples/advanced-test-lab/scale_sim.py`), where plain Git-native Markdown files, a single `.cns-board/messages.jsonl`, and single-file POSIX `flock` keep setup zero-dependency and effortless. Between **50 and 1,000 concurrent agents**, however, four independent walls hit hard:

1. **Silent message & wakeup loss + lock convoys:** `MAX_BOARD_MESSAGES = 500` (`framework/cns_board.py:145,1815-1829,9331-9344`) evicts unacked critical directives purely by recency, `_resolve_epic_recipients_unlocked` (`:3113-3123`) silently broadcasts multi-coordinator `--to-epic` messages to `@all`, a single `.board.lock` serializes all posts/acks/heartbeats/ambient leases, and `ambient.json` (`framework/cns_ambient.py:197-218`) never prunes resolved conflicts.
2. **Quadratic path checks, lock contention & Git hot-file storms:** `epic_lock` holds full `load_cards()` + `O(N²·P²)` `owns_paths` scans (`framework/epic.py:1623-1664,10467-10485`, `framework/cns_preflight.py:1660-1725`), `cns_storage_git.py:2141-2240` rewrites full JSONL logs with `2× fsync` per append, every checkpoint rewrites global `STATE.md`/`LEDGER.md`/`DAG.md`, and `spawn_worktree` unconditionally allocates 10-port blocks (`framework/cns_worktree.py:3159-3165`), hard-failing at **6,143 worktrees**.
3. **Hub & Evaluator edge walls:** `swarmcns-hub` hits D1 hot-row serialization on `swarms`/`users`, missing composite indexes + `instr(lower(...))` full-table scans, `LIMIT 50 / 15m` repo-sync lag (`5h @ 1k`, `50h @ 10k`), uncached GitHub App token minting (`~8` API calls/attestation → `~625/hr` cap), IP-only `RATE_LIMITER` breaking shared GitHub Actions NAT egress, single queue mixing `resvg-wasm` PNG rendering with moderation, and `hub-evaluator` missing `concurrency: cancel-in-progress`.
4. **Local Dashboard & privacy scan ceilings:** `cns_site.py` runs `max_depth=6` `os.lstat` tree walks on every poll and permanently disables its disk cache once snapshots exceed `_DISK_CACHE_MAX_BYTES = 64 MiB`; `cns_privacy.py:3522-3526` compiles a giant alternation regex over all private card IDs.

### Premise & Anti-Bloat Cut Line (`v2.11` vs. `v2.12+`)

| Principle | Commitment |
|---|---|
| **Zero-Overhead Tier 0 (`1–20` agents)** | `storage.mode: git_plain` remains the immutable default: zero daemons, zero `.cns-local/*.sqlite` creation, zero `sqlite3` imports at startup, single `.cns-board/messages.jsonl`, `auto_reclaim_enabled: false`. Only zero-layout bug fixes (priority-preserving rollover, `O(M+S)` cursors, ambient pruning, `epic:<ID>` routing, privacy token-set, lazy ports) apply transparently. |
| **Phase 1 — `v2.11.0` (`50–1,000` sweet spot + `$0` 10k proof)** | Everything that actually breaks today from 50 to 1,000 agents across Core, Dashboard, Hub, and Evaluator — **plus** the complete `$0.00` 3-tier `cns sim-scale` (100 / 1,000 / 10,000 agents), Lean 4 `#96–#100` (reaching **100 modules**), and TLA+ `#16–#18` with arbitrary-`N` inductive lemmas. |
| **Phase 2 — `v2.12+` (`1,000–10,000+` multi-pod execution)** | Multi-pod federated `refs/cns/*` + Git `reftable` (`>= 2.45`), pluggable remote HTTP/DO/Postgres `LeaseProvider`, `BoardTransport` distributed relay, 5-tier `max_escalation_depth = 4`, batched Merkle attestation envelopes (`POST /api/v1/attestations/batch`), federated 2-of-3 quorum evaluators, and per-swarm Durable Objects *only* if sustained single-swarm bursts exceed `500 writes/sec`. |

---

## 2. Three-Tier Progressive Architecture

```mermaid
flowchart LR
    T0["Tier 0: git_plain (1-20 agents)\nSingle host, plain Markdown + JSONL\nZero daemons, zero SQLite"] -->|"Opt-in or >20 agents / >250 cards"| T1["Tier 1: git_indexed (20-1,000 agents, v2.11)\nCanonical Markdown + O_APPEND shards\nRebuildable 3-DB WAL (state/leases/board)\nTrie leases + TTL reaper + Merge Train"]
    T1 -->|"Multi-pod SPI (v2.12+)"| T2["Tier 2: federated_refs (1,000-10,000+ agents)\n50-100 pods x 100-200 agents/pod\nreftable mirrors + Tiered Merge Trains\nRemote LeaseProvider + BoardTransport relay"]
    T1 -.->|"cns scale export-plain"| T0
```

**Core Design Contract (Round-2 Crucible Consensus):**
- **Plain-Markdown SoT + Existing 3-DB WAL Split:** Rather than inventing a competing monolithic `index.sqlite` or abandoning Git-native Markdown, Tier 1 keeps `_cns/work/<ID>.md` + true `O_APPEND` sharded event logs (`_cns/events/`) as canonical Git state and reuses the existing gitignored 3-DB WAL split (`framework/cns_storage_sqlite.py:5-19`: `state.sqlite`, `leases.sqlite`, `board.sqlite`) with **thread-local connection pooling**. Keeping the 3 DBs separate prevents heartbeats (`board.sqlite`) from contending with path-lease CAS (`leases.sqlite`) or paginated Dashboard reads (`state.sqlite`).

---

## 3. Power-of-10 Scale Matrix (`50 → 100 → 1,000 → 10,000` Agents)

| Subsystem / Seam | Breaks Today (`path:line`) | 50 Agents | 100 Agents | 1,000 Agents | 10,000 Agents | Architectural Fix (`v2.11` / `v2.12`) | Verified Ceiling & `$0` Proof |
|---|---|---|---|---|---|---|---|
| **Board Rollover & Sync** | `cns_board.py:145,1815-1829,9331-9344,1522,1559` (`MAX_BOARD_MESSAGES=500` recency slice; silent drop in `_merge_messages`) | Bursty chatter nears cap | Unacked directives evicted in minutes | Silent loss in `<1 min`; wakeups dropped | Continuous loss | **v2.11:** Priority-preserving rollover (Pinned Critical Lane + per-sender quota + `priority_overflow.jsonl` quarantine) + archive-on-overflow + `events.jsonl` protection | `0` lost criticals at 10k msgs/min; `BoardPriorityRolloverGateMatrix` (`#96`), `CnsPriorityBoardRollover.tla`, `sim-scale` Tiers A–C |
| **Board Locks, Channels & Watchers** | `cns_board.py:941-953,3113-3123,6853-6885,7751-7753`; `cns_ambient.py:197-218` (global `.board.lock`, `@all` fallback, `O(M²·S)` scan, unpruned conflicts) | Queuing jitter; ambient radar cuts at 3 peers | Convoy spikes; `@all` storms; 50–100 MB/s rewrites | `presence.json` hits `2 MiB` sync limit; 1k full parses/s | Serialization & CPU collapse | **v2.11:** Per-channel locks (`global`, `epic/<E>`, `squad/<S>`, `events/<E>`), `O_APPEND` segments, `epic:<E>` routing, `O(M+S)` cursors, `board.sqlite` presence/cursors, ambient conflict TTL pruning. **v2.12:** `BoardTransport` relay | `<15ms` p99 post @ 1k local; linear across shards @ 10k; `sim-scale` Tiers A–C |
| **Coordinator Attention & Escalation** | `cns_board.py:6929-6941`; `cns_orchestrator.py:758-761,1559-1915,4717-4945` (unbudgeted directives, zero coalescing, flat tick) | Manageable | Context bloat; full repo scan per tick | Coordinator context overflow; human inbox flooded | Unreadable inbox; tick hangs | **v2.11:** `$0` `cns board digest` (`PRIV-06` scope-partitioned), `k=4..8` coordination tree + explicit token budgets (`4k→24k`), scoped `orchestrator_tick`, identical-envelope coalescing for Root Human Escapes. **v2.12:** Opt-in `max_escalation_depth=4` (5 tiers → `10,368` agents) | Bounded `<=24k` root context at `N=10,000`; `ShardedDigestScopeMatrix` (`#99`), `sim-scale` Tier C |
| **Card Storage, Locks & Hot Files** | `epic.py:244,1623-1664,6314-6500,17137`; `cns_storage_git.py:732-755,2141-2240`; `cns_storage_sqlite.py:825-840` | Tail latency 1–5s | `STATE`/`LEDGER`/`DAG` merge conflicts; `O(N²)` append bytes | IOPS saturation; giant unmergeable diffs; 16 MB cap | Hard wall | **v2.11:** Sharded `O_APPEND` card events + wave-boundary `LEDGER`/`DAG`/`STATE` render + pooled 3-DB WAL (`state`/`leases`/`board.sqlite`) + configurable `fsync`. **v2.12:** Multi-pod federated bare mirrors + `reftable` (`Git >=2.45`) | `>500` card transitions/s single host; `10k` across 50–100 pods; `sim-scale` Tiers A–C + chaos `SIGKILL` |
| **Path Leases & Crash Recovery** | `epic.py:10467-10485,13539-13605`; `cns_preflight.py:1660-1725`; `cns_remote_leases.py:105-114`; `cns_worktree.py:3159-3165` | `<50ms` scan; `max_worktrees=40` warn | `100–500ms` lock hold; stale claims accumulate | `10⁸` pair checks under lock; CAS livelock | Minutes/claim; **hard fail at 6,143** ports | **v2.11:** Segment Radix Trie + static-prefix glob bucket (`O(depth+k)`) + `wildcard_root` guard + out-of-lock TTL auto-reaper (`Tier 1/2`) + lazy worktree ports + adaptive CAS jitter. **v2.12:** Pluggable remote `LeaseProvider` SPI | `<2ms` overlap check @ 10k paths; `0` premature steals; `LeaseReapFencingGateMatrix` (`#97`), `CnsRemoteCasLease.tla` `IndInv` |
| **Merge Storms** | `cns_worktree.py:577-780`; `cns_merge_audit.py:35` (`MAX_RANGE_COMMITS=500`, direct `main` pushes) | Occasional ref lock | `.git/index.lock` & packfile churn | Loose-ref explosion; push contention wall | Single bare repo saturated | **v2.11:** Single-host `cns merge-train` using `git merge-tree --write-tree` (`Git >=2.38`, zero checkout) speculative batches + `O(log B)` bisection + atomic `update-ref`. **v2.12:** Tiered Squad → Area → `main` trains | `O(log B)` fault isolation; `0` bad commits landed; `MergeTrainBatchGateMatrix` (`#98`), `CnsMergeTrainBisect.tla` |
| **Local Dashboard (`cns_site.py`)** | `cns_site.py:1184-1215,11037,11989-12113,15599-15602`; `cns_hub_client.py:424-426,922-941` | `200–400ms` | `0.5–1.5s` sig scans; every heartbeat invalidates cache | Exceeds `64 MiB` disk cache cap; multi-sec GIL stalls | OOM / `>10s` per poll | **v2.11:** Incremental SQLite-backed keyset pagination (`/api/items`, `/api/events`, aggregate `/api/overview.json`), pre-encoded gzip bytes, fix `/api/board/archive` `limit=100_000`, `cns_hub_client` cursor + LRU cache | `<50ms` API p95 @ 10k cards / 100k events; `sim-scale` Tier B bench |
| **Privacy & Abuse Boundaries** | `cns_privacy.py:3522-3526,4594-4625`; `swarmcns-hub/src/lib/oidc.ts:120-136`, `moderation.ts:870,1138-1150,1221-1305` | Fine | Regex compile lag; flat `threshold=3` fragile | `O(private_cards)` regex CPU wall; JWKS `kid` cooldown DoS; duplicate abuse races | Severe CPU & steward queue flood | **v2.11:** Token-set `frozenset` lookup in `cns_privacy.py`; Hub edge JWKS + negative-`kid` cache, `treeData.truncated` fail-closed, `UNIQUE` abuse batch + tiered threshold, `rationale` redaction | `O(tokens)` privacy scan; `0` `PRIV-06` leaks; `RateCapBackpressureGateMatrix` (`#100`), chaos replay tests |
| **Hub Edge (D1 / Queues / R2)** | `swarmcns-hub/wrangler.jsonc:23,37,61,70,80`; `src/routes/swarms.ts:368-431,908-928`; `src/lib/cred.ts:316-1750`; `src/lib/sync.ts:24` | Occasional NAT 429; 60/hr unauth refutation | Cross-repo 429s; OG stalls moderation; `30m` sync lag | Hot-row D1 stall; `rig_json` silent truncation; `5h` kill-switch lag | `50h` sync lag; D1 write & read-billing wall | **v2.11 (Companion):** `N=16` `counter_shards` + Queue coalescing + split `HUB_OG_QUEUE`/DLQ + 5 covering indexes + FTS5 + `caches.default` SWR + cached App tokens + `(oidc_repo_id, pr_number)` rate limit + push-webhook opt-out (`~$5–$12/mo`). **v2.12:** Optional per-swarm DO if `>500 w/s` | `~$5–$12/mo` @ 1k–10k agents; `CnsShardedCounterCoalesce.tla`, Miniflare D1 `sim-scale` Tier B |
| **GitHub Actions & Evaluator** | `hub-evaluator/.github/workflows/*.yml`; `src/routes/attestations.ts:565-605,1058-1215` (`~8` calls/attestation, zero `concurrency`) | Fine | 50–100 jobs queue behind Actions cap | `~8k req/hr` breaks 5k/hr App quota; 2× VM churn | `~80k req/hr` (16× over); hours of backlog | **v2.11 (Companion):** `concurrency: cancel-in-progress` + pinned SHA + cached App tokens (`3–5` calls) + fast PR smoke check. **v2.12:** Batched PR Heats (`K=16–64`, `POST /api/v1/attestations/batch`, 16–64× API cut) + federated 2-of-3 quorum runners | 16–64× API & VM reduction; verified via `sim-scale` Tier B/C |

---

## 4. Child Specifications & DAG Structure

| Spec | File | Scope |
|---|---|---|
| **Child Spec 1** | [066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md](066_001_HSC_CORE_BOARD_STORAGE_AND_MERGE_TRAINS.md) | Board priority rollover, sharded channels, `$0` `cns board digest`, `log_k(N)` tree budgets, 3-DB WAL pooled index, `O_APPEND` card events, trie leases + TTL reaper, speculative merge train, `cns_privacy.py` token-set, Tier-2 SPIs. |
| **Child Spec 2** | [066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md](066_002_HSC_HUB_DASHBOARD_AND_EVALUATOR_SCALE.md) | Paginated SQLite-backed Dashboard (`cns_site.py`, `cns_hub_client.py`), `$5–$12/mo` Hub D1/Queue/FTS5/caching/OIDC/moderation architecture (`swarmcns-hub`), and PR concurrency/batched heats (`hub-evaluator`). |
| **Child Spec 3** | [066_003_HSC_ZERO_LLM_SIM_AND_FORMAL_PROOFS.md](066_003_HSC_ZERO_LLM_SIM_AND_FORMAL_PROOFS.md) | 3-tier `$0.00` `cns sim-scale` (100 OS procs / 1,000 hybrid + Miniflare D1 / 10,000 discrete-event), chaos crash/collision fuzzing, Lean 4 `#96–#100`, TLA+ `#16–#18` + `IndInv` arbitrary-`N` strategy. |

### 3-Release Execution Train (Cards Tracked in `_cns/work/`)
Every wave includes a **mandatory Adversarial Bug/Gap/Seam/Improvement Polish Round** (absorbing all non-next-wave follow-ons before Gate 1–6 release) and emits the ready-to-paste `/swarm` command for the next wave upon green verification (`D-20261226-07`):

- **Wave 1 — Immediate Hardening Patch (`SwarmCNS v2.10.1` + `swarmcns-hub v1.0.1` + `hub-evaluator v1.0.1`):**
  - `BUG-01` (`swarmcns` live bugfixes: priority rollover + `_merge_messages` archive, `ambient.json` conflict pruning, `--to-epic` `@all` fix, `O(M+S)` cursors, `/api/board/archive` `limit` fix, lazy worktree port allocation, `cns_privacy.py` token-set)
  - `BUG-02` (companion `swarmcns-hub v1.0.1` & `hub-evaluator v1.0.1` live bugfixes: OIDC JWKS/negative-`kid`, moderation `treeData.truncated` + `UNIQUE` abuse-report race + `rationale` redaction, NAT-safe composite rate limiter, authenticated `provisional.ts` refutation, R2-after-D1, drop duplicate Cred recomputes, 5 missing D1 indexes + purge cron, `hub-evaluator` `concurrency: cancel-in-progress` + pinned SHA)
  - `BUG-03` (Wave 1 Adversarial Bug/Gap/Seam Polish Round + non-deferred follow-on absorption + `v2.10.1` Gate 1–6 Release + Wave 2 `/swarm` Handoff Prompt)
- **Wave 2 — Full Tier 1 + Shared Cortex + Hyperscale Human Dashboard UX + `$0.00` Scale-Sim & 100 Lean Proofs (`SwarmCNS v2.11.0`):**
  - `S1-01` (Board anti-flood per-sender critical quotas, `priority_overflow.jsonl` quarantine & `events.jsonl` wakeup protection)
  - `S1-02` (Sharded topic channels + `$0` `PRIV-06` `cns board digest` + `k=4..8` coordination tree & Root Escape coalescing)
  - `S1-03` (Tier-1 3-DB WAL pooled index + `O_APPEND` sharded card events + wave-boundary render + `cns scale` CLI)
  - `S1-04` (Segment Radix Trie path leases + out-of-lock TTL reaper + adaptive CAS/range config)
  - `S1-05` (Shared Cortex Blackboard — `PROVED`/`DEAD_END`/`NEEDED_LEMMA`/`STRATEGY_PIVOT`, semantic `symbol:*`/`subgoal:*`/`approach:*` leases, `card_superseded` race cancel wakeup & `<10ms` Hebbian recall sync)
  - `S2-01` (Single-host speculative `cns merge-train` via `git merge-tree --write-tree` + `O(log B)` bisection + Tier-2 `LeaseProvider`/`BoardTransport` SPI contracts)
  - `S2-02` (Paginated SQLite-backed Dashboard API + `cns_hub_client.py` cursor/LRU cache)
  - `S2-03` (Lean 4 `#96–#100` finite decision matrices → `100` modules + TLA+ `#16–#18` with `IndInv`)
  - `S2-04` (Hyperscale Human Dashboard Visual UX — Virtualized Kanban/Lists, Exception-First Cockpit, Macro-to-Micro Canvas Semantic Zoom, Collective Frontier & Merge-Train Live Strip, 14-locale RTL + `@2x` browser QA)
  - `S3-01` (3-tier `$0.00` `cns sim-scale` — `100 / 1,000 / 10,000` agents + chaos crash/collision fuzzing)
  - `S3-02` (Companion `swarmcns-hub` Wave 2: `N=16` `counter_shards` + Queue coalescing + split `HUB_OG_QUEUE`/DLQs + FTS5 + `leaderboard_rollups`/`rig_rollups` + `caches.default` SWR + push-webhook opt-out + Miniflare Tier-B bench)
  - `S3-03` (Companion `hub-evaluator` Wave 2: fast PR smoke gate split + batched heat contract spec)
  - `S4-01` (Wave 2 Adversarial Bug/Gap/Seam Polish Round + Handbook `#52` / 14-locale docs & UI sync + close `EPIC_065_HUB/S3-10` + `v2.11.0` Gate 1–6 Release + Wave 3 `/swarm` Handoff Prompt)
- **Wave 3 — Full Tier 2 Multi-Pod `1,000–10,000+` Execution & Batched Evaluator Heats (`SwarmCNS v2.12.0`):**
  - `S5-01` (Tier-2 Multi-Pod Engine: Git `reftable` `>=2.45` bare mirrors, tiered `Squad -> Area -> main` merge trains, 5-tier `max_escalation_depth=4` [`10,368` agents], distributed `LeaseProvider` + `BoardTransport` relay)
  - `S5-02` (Cross-Pod Shared Cortex Delta Sync `refs/cns/cortex/*` + R2/HTTP mirror, `15–60s` sync waves, multi-pod `race:<K>` cancel broadcast & Multi-Pod Fleet Heatmap in Dashboard UI)
  - `S5-03` (Companion `hub-evaluator` & `swarmcns-hub` Wave 3: Batched Merkle PR Heats `K=16–64` via `POST /api/v1/attestations/batch` [`16–64×` API cut] + Federated 2-of-3 Quorum Runner Pools)
  - `S5-04` (Wave 3 Live Multi-Container/Multi-Pod E2E Proof + Adversarial Bug/Gap/Seam Polish Round + Docs/14-Locale Sync + `v2.12.0` Gate 1–6 Release & `EPIC_066_HSC` Closeout)

---

## 5. Approved Decisions (Project Owner Signed Off)

All architectural decisions are approved (`D-20261226-01` through `D-20261226-07` in `_cns/DECISIONS.md`). Execution begins with Wave 1 (`BUG-01` + `BUG-02` → `BUG-03`).
