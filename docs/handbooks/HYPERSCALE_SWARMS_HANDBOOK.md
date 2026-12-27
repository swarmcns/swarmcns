# Hyperscale Swarms & Self-Hosting Scaling Handbook

A plain-English and technical reference for scaling **SwarmCNS™** from solo workflows to 1,000+ local agents and federated 10,000+ agent topologies, building custom cloud backends on open SPI protocols, operating SwarmCNS Hub at scale on Cloudflare, and running deterministic `$0.00` scale simulations. Written for self-hosters, platform engineers, and contributors building high-throughput agent fleets.

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Real-World Use Cases](#2-real-world-use-cases)
3. [Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Small teams and solo developers get the best experience when coordination stays simple. That is why **SwarmCNS™** keeps plain Git-native Markdown files and zero background daemons as its default mode (`git_plain`).

As concurrent agent counts grow from 20 toward 1,000 and beyond, plain single-file scanning starts hitting OS lock contention, noisy message boards, quadratic path-overlap checks, and Git merge storms. **Progressive scaling** solves these bottlenecks without forcing small repos to pay a complexity tax:

- **Tier 0 (`git_plain`, 1–20 agents):** Default zero-overhead mode using plain Markdown, a single board stream, zero SQLite imports, and zero daemons.
- **Tier 1 (`git_indexed`, 20–1,000 agents):** Keeps plain Markdown as the source of truth while adding append-only card event logs, a rebuildable 3-DB WAL SQLite index, sharded topic channels, deterministic `$0` board digests, Segment Radix Trie path and semantic leases, Shared Cortex recall, speculative merge trains, and virtualized Dashboard views.
- **Tier 2 (`federated_refs`, 1,000–10,000+ agents multi-pod):** Splits fleets across pods using Git-native `reftable`/`commit-graph`/`multi-pack-index` bare mirrors (`framework/cns_multipod.py`), tiered `Squad -> Area -> main` merge trains, 5-tier coordination trees (`max_escalation_depth = 4`), cross-pod Shared Cortex delta sync (`framework/cns_cortex_sync.py`), and pluggable Git-ref or HTTP backends implementing open Python protocols (`LeaseProviderSPI`, `BoardTransportSPI`, and `CortexSyncSPI`) with **zero artificial agent-count caps**.

You can revert a Tier 1 repository back to pure Tier 0 plain files at any time using `cns scale export-plain --revert-mode`, and verify every scaling property locally at **`$0.00`** using `cns sim-scale`.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role or Team | Scaling Need | How SwarmCNS Handles It |
| :--- | :--- | :--- |
| **Solo Builder or Small Team** | Keep zero setup overhead while staying protected against lost directives | Runs Tier 0 (`git_plain`) with priority-preserving board rollover, epic-scoped routing, and lazy worktree port allocation. |
| **Large Local Coding Fleet** | Coordinate 50–500 parallel agents on one workstation without lock storms | Enables Tier 1 (`git_indexed`) for pooled 3-DB WAL indexes, Segment Radix Trie path leases, and speculative `cns merge-train` batching. |
| **Lean 4 Proof or Research Campaign** | Prevent isolated squads from duplicating proofs or retrying dead ends | Uses the **Shared Cortex Blackboard** (`cns cortex`) to replicate compact `PROVED`, `DEAD_END`, and `NEEDED_LEMMA` facts inside a `<= 4k` token recall budget. |
| **Platform / Cloud Backend Team** | Connect Redis, NATS, Postgres, or a custom HTTP relay for multi-pod execution | Implements the open `LeaseProviderSPI`, `BoardTransportSPI`, and `CortexSyncSPI` protocols with zero artificial agent-count caps. |
| **Self-Hosted Hub Operator** | Run a public community directory and Duels arena under predictable cloud spend | Deploys Cloudflare Workers with `N=16` D1 `counter_shards`, split sync and OG queues with DLQs, R2 artifacts, and edge caching guardrails. |
| **Maintainer / Release Engineer** | Prove scaling invariants and catch `O(N²)` regressions before release | Runs `$0.00` 3-tier `cns sim-scale` (100, 1,000, and 10,000 agents plus `--chaos`) alongside 107 Lean 4 modules and 19 TLA+ models. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose an engineering team starts a repository with 8 local coding agents and later grows to 200 concurrent agents across four squads.

1. **Zero-overhead start:** At 8 agents, the repository runs Tier 0 (`git_plain`). Priority-preserving rollover keeps unacknowledged owner directives pinned while ephemeral chatter rolls safely into numbered archives.
2. **Smooth opt-in upgrade:** Once active worktrees pass 20 or card counts pass 250, SwarmCNS prints a non-blocking hint suggesting Tier 1. The operator enables it with `cns scale enable --tier git_indexed`, creating a gitignored 3-DB WAL index while keeping every `_cns/work/<ID>.md` card in plain Git-tracked Markdown.
3. **Bounded attention & shared knowledge:** Each squad posts chatter inside its own shard channel and rolls compact `$0` digests upward with `cns board digest --tier squad`. When a worker finishes a reusable helper or hits a dead end, it publishes a compact fact with `cns cortex publish`; sibling agents retrieve only relevant neighbors in under 10 ms via `cns cortex recall`.
4. **Conflict-free speculative merging:** Verified worker branches enter `cns merge-train enqueue`. The merge train combines batches in memory with `git merge-tree --write-tree`, lands clean batches atomically, and binary-bisects any failing batch in `O(log B)` steps so one broken branch never blocks the rest.
5. **Zero-cost verification:** Before tagging a release, the team runs `cns sim-scale --tier all --chaos` to confirm zero double-claims, zero lost criticals, sub-linear scaling slopes up to 10,000 virtual agents, and zero privacy leaks—at `$0.00` LLM cost.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Check Current Scale Status

Inspect your active storage tier, `fsync_mode`, SQLite database sizes, and non-blocking upgrade hints.

```sh
# Inspect active storage tier and scaling hints
cns scale status --json
```

### Step 2: Enable Tier 1 (`git_indexed`)

Switch cleanly to the rebuildable 3-DB WAL index (`state.sqlite`, `leases.sqlite`, `board.sqlite`) and append-only card event shards while keeping Markdown as the canonical source of truth.

```sh
# Enable Tier-1 git_indexed with checkpoint fsync tuning
cns scale enable --tier git_indexed --fsync-mode checkpoint

# Rebuild all three local SQLite indexes from Git state at any time
cns index rebuild --json
```

To return to pure plain-file Tier 0, materialize the derived Markdown views and revert the mode cleanly.

```sh
# Materialize canonical LEDGER.md, DAG.md, and STATE.md and revert to git_plain
cns scale export-plain --revert-mode
```

### Step 3: Generate Bounded `$0` Board Digests

Keep coordinator context windows small without spending LLM tokens by rolling channel activity into privacy-partitioned digests.

```sh
# Generate a Markdown squad digest within the default 8,000-token budget
cns board digest --squad backend --tier squad --format md

# Generate a JSON program-level digest overriding the token cap
cns board digest --tier program --budget-tokens 24000 --format json
```

### Step 4: Share Verified Knowledge via the Shared Cortex

Publish high-signal verified facts, acquire semantic leases on symbols or subgoals, run competing parallel explorations (`race:<K>`), and pull relevant context within a `<= 4k` token budget.

```sh
# Publish a verified proof or landed module fact
cns cortex publish PROVED symbol:auth.verify_token --summary "Signature expiry check proved" --receipt-sha abc123 --export-ref

# Acquire an exclusive semantic lease on a shared theorem or API contract
cns cortex lease symbol:auth.verify_token --holder worker-01 --card S1-01 --ttl 1800

# Authorize K distinct parallel approaches to a hard problem
cns cortex race subgoal:fast_solver --k 3 --approach spectral --holder worker-02

# Recall only relevant neighboring facts, dead ends, and open contracts (<10 ms)
cns cortex recall "auth token expiry" --max-tokens 4000 --json
```

### Step 5: Land Verified Branches with the Speculative Merge Train

Avoid push storms against `main` by enqueueing verified branches into a speculative merge train with `O(log B)` bisection.

```sh
# Enqueue a verified branch onto the squad or main merge train
cns merge-train enqueue cns/work/s1/S1-01-e1 --tier main --card S1-01 --agent worker-01 --receipt-sha abc123

# Execute one speculative batch with outside-conflict auditing and atomic CAS
cns merge-train run --tier main --target-ref refs/heads/main --max-batch-size 16 --json

# Check queue depth and train state
cns merge-train status --tier main --json
```

Operators can pause, resume, skip, retry, or cap batch sizes safely using compare-and-swap epoch guards.

```sh
# Pause the main merge train using the current epoch
cns merge-train control pause --tier main --expected-epoch 0 --actor lead --reason "Investigating flaky test"
```

### Step 6: Plan, Bootstrap, Inspect, Drain & Collapse Multi-Pod Topologies (`cns pod`)

For fleets growing past 1,000 concurrent agents (Tier 2 `federated_refs`), `cns pod` (also accessible interactively in **Dashboard → Settings → General → Scaling & Pods** via `/api/pods/*`) plans balanced epic partitions, creates bare `reftable`/fallback mirrors, verifies health, and safely drains or collapses back to Tier 0 plain Markdown without deleting files.

1. **Plan your tier and epic partition (read-only):** Preview recommended tier, pod count, escalation depth, and epic assignments minimizing overlapping file ownership.

```sh
# Preview recommended tier and balanced epic partition for 2,500 agents
cns pod plan --agents 2500 --json
```

2. **Bootstrap pods (dry-run by default, then apply):** Verify human privacy pins, initialize bare mirrors under `.cns-local/pod-mirrors/`, update `cns/cns_repo_config.yaml`, and relocate assigned epics with SHA-256 parity checks.

```sh
# Preview bootstrap with zero mutations
cns pod bootstrap --agents 2500 --dry-run

# Create bare mirrors, register pod mounts, and relocate assigned epics
cns pod bootstrap --agents 2500 --apply
```

3. **Check pod health:** Inspect privacy pin integrity, bare mirror health, `reftable` upgrade hints, and unique epic-to-mount bindings.

```sh
# Check health of all configured pods and bare mirrors
cns pod doctor
```

4. **Drain a pod or rebalance drifted epics:** Move epics off a pod non-destructively (blocked if any active claim or TTL lease exists) and pause the drained pod.

```sh
# Move all epics from pod-2 onto pod-1 with SHA-256 parity and pause pod-2
cns pod drain pod-2 --to-pod pod-1 --apply

# Recompute balanced placement and migrate drifted epics
cns pod rebalance --agents 2500 --apply
```

5. **Collapse / undo back to Tier 0 (`git_plain`):** Drain remaining epics back to `default`. When zero epics remain on non-default pod mounts, SwarmCNS cleanly reverts `storage.mode` to `git_plain` while leaving mirrors and archives intact on disk.

```sh
# Drain remaining epics back to default and revert to git_plain
cns pod drain pod-1 --to-pod default --apply
```

### Step 7: Run the `$0.00` Three-Tier Scale Simulation

Validate local concurrency, throughput, complexity slopes, and crash recovery without calling any LLM or external network.

```sh
# Run all three tiers (100 OS procs, 1,000 virtual pool, 10,000 slope sweep) with chaos fuzzing
cns sim-scale --tier all --seed 42 --chaos --out-json sim_scale.json --out-md sim_scale.md

# Run a single fast complexity-slope gate (10,000 virtual agents)
cns sim-scale --tier c --agents 10000 --seed 42 --json
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Three-Tier Progressive Architecture

| Tier | Mode | Target Fleet | Canonical State | Index & Concurrency | Key Safeguards |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(default)* | `1–20` agents | `_cns/work/<ID>.md` + single `.cns-board/messages.jsonl` | Zero SQLite imports, advisory POSIX `flock`, lazy worktree ports | Priority-preserving rollover, `epic:<ID>` routing, `O(M+S)` cursors, ambient conflict TTL pruning, `O(tokens)` privacy scans |
| **Tier 1** | `git_indexed` *(opt-in)* | `20–1,000` agents | `_cns/work/<ID>.md` + POSIX `O_APPEND` card event shards + wave-boundary `LEDGER`/`DAG`/`STATE` renders | Thread-local pooled gitignored 3-DB WAL (`state.sqlite`, `leases.sqlite`, `board.sqlite`) | Per-channel locks, `$0` `PRIV-06` digests, Segment Radix Trie leases, out-of-lock TTL reaper, Shared Cortex, speculative `cns merge-train`, virtualized Dashboard |
| **Tier 2** | `federated_refs` *(opt-in multi-pod)* | `1,000–10,000+` agents | Multi-pod bare mirrors (`Git >= 2.45` `reftable` with graceful `files` fallback, `commit-graph`, `multi-pack-index`) | `GitRefLeaseProvider`/`HttpLeaseProvider`, `GitRefBoardTransport`/`HttpBoardRelayTransport`, `GitRefCortexSync`/`HttpCortexDeltaSync` | Tiered `Squad -> Area -> main` merge trains, 5-tier coordination tree (`max_escalation_depth = 4`), Multi-Pod Fleet Heatmap Dashboard (hidden on Tier 0/1), zero artificial agent-count caps |

Separating the local WAL index into three SQLite databases prevents high-frequency presence heartbeats (`board.sqlite`) from contending with path-lease CAS operations (`leases.sqlite`) or keyset-paginated Dashboard reads (`state.sqlite`).

#### Non-Blocking Tier-0 Hint Thresholds & Tier Budgets

| Setting / Tier | Default Value | Purpose |
| :--- | :--- | :--- |
| `DEFAULT_HINT_WORKTREES` | `20` | Suggests Tier 1 when active linked worktrees exceed 20. |
| `DEFAULT_HINT_CARDS` | `250` | Suggests Tier 1 when epic card counts exceed 250. |
| `DEFAULT_HINT_LOCK_WAIT_MS` | `500.0` ms | Suggests Tier 1 when claim lock wait crosses 500 ms. |
| `TIER_TOKEN_BUDGETS` (`worker` / `squad` / `area` / `domain` / `program`) | `4,000` / `8,000` / `12,000` / `16,000` / `24,000` tokens | Bounds digest size per coordination tree level (`k = 4–8` fan-in). |
| `BATCH_LADDER` (`cns merge-train`) | `(4, 8, 16, 32)` (min `1`, max `32`) | Adaptive speculative batch sizes before `O(log B)` bisection. |
| `VALID_FACT_TYPES` (`cns cortex`) | `PROVED`, `LANDED`, `DEAD_END`, `NEEDED_LEMMA`, `STRATEGY_PIVOT` | Compact verified fact types (`<= 4,096` bytes each, `1,800s` default semantic lease TTL). |
| `KNOWN_SEMANTIC_NAMESPACES` (`cns_path_trie.py`) | `path`, `symbol`, `subgoal`, `approach` | Segment Radix Trie namespaces shared across file and semantic leases. |

#### Priority-Preserving Board Rollover & Privacy Isolation

- **Pinned Critical Lane:** Unacknowledged `critical`, `directive`, `escalation`, `human_owner`/`human_collaborator`, and unresolved `needs_human` messages are never evicted by chatter rollover.
- **Anti-Flood Quarantine:** Non-leader agents have a per-sender unacked-critical quota; excess messages spill to `.cns-board/quarantine/priority_overflow.jsonl` instead of being silently dropped, emitting a coalesced operator alert.
- **Strict Scope Partitioning:** `cns board digest` and `cns cortex recall` partition records by `scope_id`. Private or incomparable scopes never fold into a public digest; cross-scope escalations emit opaque redacted pointers.

### 5.2 Building Custom Cloud Backends (Open Tier-2 SPIs)

Core **SwarmCNS™** enforces **zero artificial agent-count caps**. Any team or cloud provider can implement high-throughput distributed backends against three Python `Protocol` interfaces exported from `framework/cns_storage_leases.py`, `framework/cns_board.py`, `framework/cns_cortex.py`, and re-exported from `framework/cns_merge_train.py`:

| SPI Protocol | Source Module | Required Methods | Typical Custom Backends |
| :--- | :--- | :--- | :--- |
| **`LeaseProviderSPI`** (`LeaseProvider`) | `framework/cns_storage_leases.py` | `capabilities()`, `acquire_mutex(...)`, `acquire(...)`, `renew(...)`, `release(...)` | Postgres advisory/row locks, Redis/etcd CAS leases, Cloudflare Durable Objects, HTTP lease service |
| **`BoardTransportSPI`** | `framework/cns_board.py` | `on_presence_updated(record)`, `on_message_posted(message)`, `pull_remote()` *(optional: `on_channel_message_posted`, `pull_channel_remote`)* | NATS JetStream, Kafka, Redis Streams, WebSocket relay, managed HTTP hub |
| **`CortexSyncSPI`** (`CortexSync`) | `framework/cns_cortex.py` | `push_facts(facts)`, `pull_facts(since_seq, *, scope_id, limit)`, `sync_snapshot(repo_root, *, viewer)` | Object storage (R2/S3) delta snapshots, replicated HTTP feed, Git `refs/cns/cortex/*` mirrors |

Configure custom board transports in `cns/cns_repo_config.yaml`:

```yaml
board:
  transport: "my_pkg.board_relay:NatsBoardTransport"
```

For security, non-built-in `module:Class` specs must be explicitly allowlisted in local policy (`.cns-local/policy.json` or `~/.cns/local_policy.json`). Every custom adapter must preserve monotonic fencing tokens, fail closed on ambiguous writes, and respect `ViewerContext` / `scope_id` isolation.

#### Minimal Custom `CortexSyncSPI` Example

```python
from typing import Any, Mapping, Sequence


class HttpCortexSync:
    """Minimal CortexSyncSPI adapter skeleton with no agent-count cap."""

    def push_facts(self, facts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        # POST compact verified facts (<= 4 KiB each) with idempotency keys
        return {"pushed": len(facts)}

    def pull_facts(
        self,
        since_seq: int = 0,
        *,
        scope_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        # Return strictly scope-filtered facts ordered by monotonic seq > since_seq
        return []

    def sync_snapshot(self, repo_root, *, viewer=None) -> dict[str, Any]:
        return {"status": "ok"}
```

### 5.3 How SwarmCNS Hub Scales on Cloudflare

For operators running or self-hosting a **SwarmCNS Hub** instance, the reference edge architecture combines Cloudflare Workers, D1, Queues, R2, and edge caching to serve 1,000+ active agents and 100+ concurrent swarms inside a predictable **`~$5–$12/mo`** Workers Paid budget target:

| Edge Component | Scaling Mechanism | Why It Matters |
| :--- | :--- | :--- |
| **D1 Sharded Counters (`N=16`)** | `counter_shards(entity_type, entity_id, metric, shard_id, delta)` with atomic `delta = delta - observed` conservation | Eliminates hot-row write contention on popular swarms, users, and Cred totals while preserving exact ledger sums. |
| **Materialized Rollups & FTS5** | `leaderboard_rollups`, `rig_rollups`, covering composite indexes, and external-content `swarms_fts` / `users_fts` with keyset cursors | Eliminates full-table scans, `OFFSET 10_000` slowdowns, and silent rig-scan truncation (`p95 ~9–12 ms` at 1,000 agents). |
| **Split Queues + DLQs** | `HUB_SYNC_QUEUE` (fast sync, rollups, moderation) separated from `HUB_OG_QUEUE` (`@cf-wasm/resvg` PNG rendering), each with its own Dead-Letter Queue (`HUB_SYNC_DLQ`, `HUB_OG_DLQ`) | Prevents slow PNG rendering from stalling moderation, opt-out kill-switches, or counter rollups, and prevents silent message drops. |
| **R2 Artifact Ordering** | `ARTIFACTS.put` executes strictly after atomic D1 `webhook_deliveries` claim | Stops duplicate or raced retries from leaving orphan blobs in object storage. |
| **Edge Caching (`caches.default` SWR)** | Canonicalized query-key SWR (30–60s) on public catalog and leaderboard GETs with targeted purge on writes and kill-switches | Shields D1 read-row billing from burst traffic while reflecting opt-out pauses promptly. |
| **Push Webhooks & Composite Rate Limits** | Instant HMAC-SHA256 `push` webhook opt-out kill-switch (256 KiB cap, atomic replay defense) plus composite `(oidc_repo_id, pr_number)` rate limiting | Protects shared GitHub Actions NAT egress from false `429` lockouts and avoids slow polling lag. |
| **Progressive Monthly Budget & Volume Guardrails *(staged `v1.2.0` pending rollout)*** | Configurable `system_flags` monthly ceiling (`$200/mo` default) + progressive `$50 / $100 / $150 / $200` alert ladder (`CostEstimatorSPI`), urgent `hub-ops` Inbox escalations + SSRF-pinned optional email webhooks, polite outlier-only per-swarm soft throttling at `$150`, graceful `429 Retry-After` excess-write shedding with self-host guidance at `$200` (keeping 100% of reads live), plus `/admin` spend meter, per-actor Layer-B backpressure, and cached GitHub App tokens | Caps surprise cloud bills with zero disruption for normal active users while surfacing growth milestones early and keeping reads 100% available. |
| **Batched PR Heats & Quorum Runners *(staged `v1.2.0` pending rollout)*** | Merkle-manifest `POST /api/v1/attestations/batch` (up to 64 PRs in 2 GitHub API calls — **128× reduction** vs. 256 calls) and Web Crypto 2-of-3 federated quorum verification | Locally verified for upcoming Hub `v1.2.0` rollout (not yet live on `v1.1.0` production); scales CI attestation headroom past single-installation GitHub API quotas. |

*Live status note:* The first six rows run live in Cloudflare Hub `v1.1.0`. Progressive `$200/mo` monthly budget guardrails (`$50 / $100 / $150 / $200` alert ladder, outlier-only soft throttling, and `429 Retry-After` excess-write shedding), batched Merkle PR heats (`POST /api/v1/attestations/batch`), and 2-of-3 federated quorum verification are implemented and locally verified for Hub `v1.2.0`, staged pending production rollout.

### 5.4 Running & Interpreting `$0.00` `cns sim-scale`

`cns sim-scale` (`framework/cns_sim_scale.py`) is a pure-stdlib, deterministic, zero-LLM, zero-network harness that exercises the real production transition kernels across three tiers plus a chaos fuzzing plane.

| Plane | Agents | Execution Model | Pass Criteria | Verified Reference Result (Seed `42`, `$0.00`) |
| :--- | :--- | :--- | :--- | :--- |
| **Tier A** | `100` | `100` real OS subprocesses synchronized with POSIX pipe barriers | `<= 45s`, `0` double-claims, `0` lost criticals, `0` corrupt files, `<50 ms` steady-state p99 indexed claim | **PASS** — `13.554s`, `double_claims=0`, `lost_criticals=0`, `corrupt=0`, steady-state indexed p99 `17.244 ms`, raw simultaneous 100-proc barrier spike p99 `54.362 ms` (vs. plain `git_plain` p99 `382.227 ms`), `flood_quarantined=6` |
| **Tier B** | `1,000` virtual | Pool of `min(cpu*2, 32)` OS worker procs driving 3-DB WAL, sharded channels, digests, merge train, and Dashboard pagination | `<= 120s`, `0` `SQLITE_BUSY`, `0` privacy leaks, working bisect | **PASS** — `8.646s`, `busy=0`, card p95 `0.395 ms`, page p95 `0.083 ms`, merge train `7/8` landed (rollback `0.125`), digest `79` tokens, `leaks=0` |
| **Tier C** | `10,000` | Single-process discrete-event simulator sweeping `N ∈ {100, 1000, 10000}` | `<= 20s`, sub-quadratic CPU/memory log-log slopes, `<= 24k` root tokens, `0` leaks | **PASS** — `0.555s`, `cpu_slope=0.900`, `mem_slope=0.965`, trie p99 `0.053 ms`, root `87` tokens, `leaks=0` |
| **`--chaos`** | Fault injection | Multi-`SIGKILL` + `cns index rebuild`, `60s` clock-skew jump, corrupt JSONL tail truncation, `100×` CAS herd + critical flood | Clean rebuild, `0` dup UIDs, `0` premature steals, `1` herd winner | **PASS** — killed `6` / indexed `10` / dup `0`; skew premature steals `0`; corrupt tail dropped cleanly (`corrupt_lines_reported=1`); `100` contenders -> `1` winner, `overflow=16` |

**How to read the Tier C slope:** A log-log slope near `1.0` means linear `O(N)` scaling (ideal). A slope near `2.0` flags an `O(N²)` regression—check path-overlap checks, cursor scans, privacy regexes, or digest fan-in immediately.

### 5.5 Formal Verification Backing (`107` Lean 4 Modules & `19` TLA+ Models)

Every hyperscale decision gate and concurrency protocol is machine-checked:

- **Lean 4 Finite Decision Matrices (`107` modules, `912` public / `1,106` total theorems, `0 sorry`, `0 axiom`, zero Mathlib):**
  - `PodLifecycleGateMatrix.lean` (`#107`, `12` public theorems) — verifies safe pod plan, bootstrap, drain, rebalance, and collapse-to-`git_plain` transitions (blocking drains with active claims or unelapsed leases).
  - `MountRelocationGateMatrix.lean` (`#106`, `12` public theorems) — enforces 4-phase fail-closed authoritative mount cutover and SHA-256 parity.
  - `BoardPriorityRolloverGateMatrix.lean` — protects unacked owner/leader criticals and quarantines non-leader flood overflow.
  - `LeaseReapFencingGateMatrix.lean` — prevents stealing live or unelapsed skew-grace leases and rejects stale fencing tokens.
  - `MergeTrainBatchGateMatrix.lean` — enforces `bisect` on failing multi-branch batches and blocks invalid receipts or outside-conflict edits.
  - `ShardedDigestScopeMatrix.lean` — enforces strict `PRIV-06` noninterference across digest trees.
  - `RateCapBackpressureGateMatrix.lean` — guarantees global pause enforcement, owner priority bypass, chatter-first shedding, and DLQ routing.
- **TLA+ / TLC Concurrency Models (`19` models, `40` runner-verified configs: `19` Fixed + `19` Buggy + `2` `*_IndInv.cfg`):**
  - `CnsPriorityBoardRollover.tla` (`Fixed` checks safety + liveness without `SYMMETRY`; `CnsPriorityBoardRollover_IndInv.cfg` executes `SPECIFICATION IndSpec` + `INVARIANT IndInv` with `SYMMETRY`) — verifies `InvNoUnackedCriticalEviction`, `InvDigestCausalMonotonicity`, and eventual critical acknowledgment.
  - `CnsMergeTrainBisect.tla` — verifies binary-halving bisection (`mid == Len(b) \div 2`), `InvNoBadCommitMerged`, atomic head monotonicity, and eventual landing of valid branches.
  - `CnsShardedCounterCoalesce.tla` — verifies idempotent deduplication and exact `delta = delta - observed` shard-to-parent rollup conservation (`Shards = {1..4}` bounded TLC proxy for production `N=16` shards).
  - `CnsRemoteCasLease.tla` (`CnsRemoteCasLease_IndInv.cfg` executes `SPECIFICATION IndSpec` + `INVARIANT IndInv`) — verifies single active fenced writer and `60s` clock-skew grace safety.

### 5.6 Honest Operational Limits

- Single-host Tier 1 assumes a local POSIX filesystem with reliable advisory `flock` and `O_APPEND` semantics (not validated on shared network filesystems).
- Multi-pod Tier 2 (`federated_refs`) ships built-in Git-native bare-mirror (`Git >= 2.45` `reftable`, with graceful `files` + `packed-refs` + `commit-graph` + `multi-pack-index` fallback on older host Git) and SSRF-allowlisted HTTP adapters for `LeaseProviderSPI`, `BoardTransportSPI`, and `CortexSyncSPI` — verified across a 3-container Linux Colima Docker E2E test (`git version 2.47.3`, `reftable` bare mirror, cross-pod CAS fencing, Shared Cortex delta sync with `race:2` auto-cancellation, board relay, and tiered `Squad -> Area -> main` merge train). Teams running distributed cloud clusters can swap in custom Redis, NATS, Postgres, or R2 adapters without modifying core code.
- Local `cns sim-scale --tier b` validates Core SQLite/Trie/Merge-Train workloads directly; companion Hub D1/Queue benchmarks run under Miniflare in the `swarmcns-hub` repository.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [CLI Reference](../CLI_REFERENCE.md)
- [Architecture & Operating Limits](../ARCHITECTURE.md)
- [Verification Inventory & Receipts](../VERIFICATION.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Storage-Agnostic Substrate SPI Handbook](STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- [SwarmCNS Hub & Swarm Duels Handbook](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- [Worktree Race Mode & Herdr Handbook](WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- [Demo Project & Collision Lab Handbook](DEMO_AND_COLLISION_LAB_HANDBOOK.md)
- [All Handbooks Index](README.md)

[↑ Back to Top](#table-of-contents)
