# 066_003_HSC — `$0.00` Zero-LLM Scale Simulation, Chaos Fuzzing & Formal Verification Plan

**Parent Epic:** [066_000_HSC_MASTER_ORCHESTRATION.md](066_000_HSC_MASTER_ORCHESTRATION.md)
**Core Goal:** Prove `100 → 1,000 → 10,000`-agent safety, liveness, throughput, and complexity bounds mathematically and empirically for **`$0.00`** — zero live LLM calls, zero cloud spend, zero new required CI toolchains.

---

## 1. Three-Tier Deterministic `cns sim-scale` Harness (`$0.00`)

Existing `examples/advanced-test-lab/scale_sim.py:88-109,1376-1635` spawns 1 real OS `subprocess.Popen` per agent with file-polling barriers (`2–4ms`), which validates 20–50 agents well but hits OS PID/fd walls above ~100 procs and barely crosses `MAX_BOARD_MESSAGES = 500` (`:1665`). `cns sim-scale` (`framework/cns_sim_scale.py`, wheel-packaged + runnable via `cns sim-scale`) upgrades this into a **3-tier deterministic harness** with seeded PRNG and the existing `run_lab.py` scorecard format:

| Tier | Command | Agents | Execution Model | What It Exercises & Proves | Target Wall Time |
|---|---|---|---|---|---|
| **Tier A** | `cns sim-scale --tier a --agents 100 --seed 42` | `100` | Real OS subprocesses (`100` procs) with loopback Unix-domain-socket / pipe barriers (replacing polling files) | Real POSIX `flock`, `git_plain` vs `git_indexed` 3-DB WAL, sharded board channels, trie path leases, priority rollover, `companion_git` — asserts `0` double-claims, `0` lost criticals, `0` corrupt files, `<50ms` p99 claim | `<= 45s` |
| **Tier B** | `cns sim-scale --tier b --agents 1000 --seed 42` | `1,000` | Fixed pool of `min(cpu*2, 32)` OS worker procs multiplexing `1,000` virtual agent identities (`session_id`, `scope_id`, `squad_id`) + optional `--with-miniflare` local D1 driver | Real sharded channels, `cns board digest`, 3-DB WAL pooled SQLite, trie lease contention, single-host `cns merge-train` speculative batches + bisection, local Dashboard paginated API, and local Miniflare D1 sharded-counter / Queue coalescing throughput — measures true p50/p95/p99 latency, `SQLITE_BUSY`, and rollback rate | `<= 120s` |
| **Tier C** | `cns sim-scale --tier c --agents 10000 --seed 42` | `10,000` | Single-process deterministic discrete-event simulator (`heapq` virtual clock + seeded Zipfian contention + bounded clock/network skew) driving the **exact same production transition kernels & reducers** | Verifies scaling slope across `N ∈ {100, 1000, 10000}`: asserts `O(log N)` or `O(N log N)` CPU & memory growth (fails loudly on any `O(N²)` regression in path overlap, cursor scan, privacy lookup, or digest fan-in) + confirms `<= 24k`-token root coordinator context and `0` `PRIV-06` scope leaks | `<= 20s` |

### Chaos Crash & Collision Fuzzing Plane (`--chaos`)
Extends `scale_sim.py` Planes 5–6 (`:1174-1370`) with deterministic fault injection:
1. **Multi-`SIGKILL` mid-commit:** Kills workers mid-`claim`, mid-`release`, mid-`append_record`, and mid-merge-train batch; asserts clean recovery via `cns index rebuild` and TTL reaper with `0` partial/corrupted files and `0` double-owned paths.
2. **Clock-skew boundary jumps:** Advances virtual clocks across `[expires_at, expires_at + skew_grace]` (`60s` grace); asserts `0` premature lease steals (`InvNoPrematureSkewSteal`).
3. **Corrupt tail / half-write injection:** Truncates active JSONL segment tails and digest files; asserts fail-closed recovery without dropping prior valid lines or unacked criticals.
4. **`100×` thundering-herd CAS storm & critical-flood attack:** Fires 100 simultaneous claim contenders on 1 card + 1 rogue worker spamming `priority: critical`; asserts adaptive backoff converges, per-sender quota diverts spam to `quarantine/priority_overflow.jsonl`, and legitimate owner/leader criticals remain intact.
5. **Hub Miniflare fault injection (Tier B `--with-miniflare`):** Transient `DB.batch` failures, duplicate OIDC `jti` replay storms, bogus-`kid` burst during simulated key rotation, and concurrent `abuse_report` races.

---

## 2. Formal Verification: Reaching `100` Lean 4 Modules & `18` TLA+ Models

### 2.1 Five New Lean 4 Finite Decision Matrices (`#96–#100`, Zero Mathlib, `0 sorry`)
Extending `formal/lean/CnsFormal.lean` from `95` modules (`795` public / `975` total theorems) to **`100` modules**:

1. **`#96 BoardPriorityRolloverGateMatrix.lean`**
   - Inputs: `(msg_priority, sender_role, acked, per_sender_quota_exceeded, channel_cap_hit, scope_tier)`
   - Theorems: unacked `human_owner`/`leader` critical/directive/escalation is **never** evicted (`decision != evict`); non-leader excess routes to `quarantine_overflow` (never silent drop); acked ephemeral chatter rolls over deterministically.
2. **`#97 LeaseReapFencingGateMatrix.lean`**
   - Inputs: `(holder_alive, ttl_expired, skew_grace_elapsed, fencing_token_match, human_revoked, dirty_backup_present)`
   - Theorems: active holder or unelapsed skew grace is never stolen; expired dirty worktree always snapshots backup ref before reset; stale fencing token is unconditionally rejected.
3. **`#98 MergeTrainBatchGateMatrix.lean`**
   - Inputs: `(merge_tree_clean, batch_ci_green, outside_conflict_clean, batch_size_gt_1, base_head_match, receipt_sha_valid)`
   - Theorems: invalid receipt or outside-conflict edit is never landed; failing batch of size `>1` transitions to `bisect`, size `1` to `evict_branch`; stale base rebases rather than force-overwriting.
4. **`#99 ShardedDigestScopeMatrix.lean`**
   - Inputs: `(source_scope, target_digest_scope, viewer_cleared, bridge_grant, public_export)`
   - Theorems: strict `PRIV-06` noninterference (building on `MultiScopeVisibilityMatrix.lean:45-59`) — `local_private` or incomparable `tenant:*`/`mount:*` content never enters a `public` or foreign-scope digest (only opaque `RedactedEscalation` pointers allowed when bridge-granted).
5. **`#100 RateCapBackpressureGateMatrix.lean`**
   - Inputs: `(bucket_level, priority_class, actor_tier, global_pause, dlq_healthy)`
   - Theorems: `global_pause` halts new non-owner dispatch; `human_owner` directives bypass chatter backpressure; low-priority chatter sheds before critical/moderation lanes; failed batches route to DLQ (never silent loss).

### 2.2 Three New TLA+ Models (`#16–#18`) + Arbitrary-`N` Inductive Invariant Strategy
Closing the `N = 2..3` bounded model-checking gap across `formal/tla/*_Fixed.cfg` **without** requiring heavy new CI dependencies in `v2.11`:

1. **`#16 CnsPriorityBoardRollover.tla`** (`_Fixed.cfg` + `_Buggy.cfg`)
   - **Safety:** `InvNoUnackedCriticalEviction`, `InvDigestCausalMonotonicity`, `InvQuotaBoundedQuarantine`.
   - **Liveness (under weak fairness `WF`):** `[]<>(critical_acked)` (every pinned critical eventually surfaces and is acknowledged).
2. **`#17 CnsMergeTrainBisect.tla`** (`_Fixed.cfg` + `_Buggy.cfg`)
   - **Safety:** `InvNoBadCommitMerged`, `InvAtomicHeadMonotonicity`.
   - **Liveness (`WF`):** `InvProgressEventuallyLandsGood` (every conflict-free, CI-green branch eventually lands despite poisoned siblings in the same batch).
3. **`#18 CnsShardedCounterCoalesce.tla`** (`_Fixed.cfg` + `_Buggy.cfg`, extending `CnsHubCredLedger.tla`)
   - **Safety & Conservation:** `InvIdempotentBatchDedup`, `InvEventualExactConservation` (sum of `N=16` shards + in-flight queue deltas equals exact ledger sum under retries and transient batch failures).
4. **Arbitrary-`N` Proof Bridge (Zero New CI Deps in `v2.11`):**
   - Add symmetry reduction (`Permutations(Workers)`) in TLC configs to check `N = 4..5` in seconds.
   - Author explicit **Inductive Invariants (`IndInv`)** satisfying `Init => IndInv`, `IndInv /\ Next => IndInv'`, and `IndInv => Safety` inside `CnsRemoteCasLease.tla` and `CnsPriorityBoardRollover.tla`, verifying inductive step checks under TLC today and making them immediately ready for optional Apalache/TLAPS arbitrary-`N` verification in `v2.12`.

---

## 3. Recommended CI Cadence

- **Every PR (`<= 60s`):** Lean 4 `#96–#100` (`lake build`), TLA+ `#16–#18` paired Fixed+Buggy TLC checks, `cns sim-scale --tier c --agents 10000` (20s complexity-slope gate), and fast unit/property tests.
- **Nightly & Release Gate (Gate 1 / Gate 5):** `cns sim-scale --tier a --agents 100 --chaos` + `cns sim-scale --tier b --agents 1000 --chaos --with-miniflare`, archiving the deterministic JSON + Markdown scorecard into `_cns/evidence/`.
