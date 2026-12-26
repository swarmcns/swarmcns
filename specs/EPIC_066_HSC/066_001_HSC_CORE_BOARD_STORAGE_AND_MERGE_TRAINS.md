# 066_001_HSC — Core SwarmCNS Hyperscale Architecture: Board, Storage, Path Leases & Merge Trains

**Parent Epic:** [066_000_HSC_MASTER_ORCHESTRATION.md](066_000_HSC_MASTER_ORCHESTRATION.md)
**Repository:** `swarmcns/swarmcns` (pure Python 3.10+ stdlib + `PyYAML`, zero new runtime dependencies)

---

## 1. Zero-Overhead Tier-0 Invariant (`1–20` Agents)

Every change in this spec preserves **zero startup and zero operational overhead** for small repositories:
- Default `storage.mode: git_plain` and `board.mode: flat` remain unchanged.
- Zero `sqlite3` module imports, zero `.cns-local/*.sqlite` files, zero background daemons, and `auto_reclaim_enabled: false` in Tier 0.
- `cns_board.py` checks `channels/manifest.json` with a single `stat()` call; if absent, it runs the existing single-file layout (with only the zero-layout bug fixes in §2.1 applied).
- When active linked worktrees exceed `20`, cards in an epic exceed `250`, or `claim_card` lock wait exceeds `500ms`, SwarmCNS emits a single non-blocking hint suggesting `cns scale enable --tier git_indexed`.
- `cns scale export-plain` (and `cns render --force`) materializes canonical `LEDGER.md`, `DAG.md`, and `STATE.md` at any time so any repo can revert cleanly from Tier 1 back to Tier 0.

---

## 2. Board, Messaging, Attention Horizon & Coordination Tree

### 2.1 Immediate Zero-Layout Bug Fixes (Applies to All Tiers)
1. **Priority-Preserving Rollover (`framework/cns_board.py:145,1815-1829,9331-9344`):**
   - Replace recency-only `messages[-MAX_BOARD_MESSAGES:]` slicing in both `_save_messages_unlocked` and `_merge_messages` with a two-bucket partition:
     - **Pinned Critical Lane:** unacked `critical`, `directive`, `escalation`, `human_owner`/`human_collaborator` messages, and unresolved `needs_human: true` items are **never evicted** by chatter rollover; they archive only on explicit ack/resolve or `archive_board(force=True)`.
     - **Ephemeral Chatter Ring:** `note`, `handoff`, `debug`, `consult`, `checkin`, and acked `high`/`normal` messages roll over at `MAX_CHANNEL_MESSAGES` (default `500`, configurable in `cns_repo_config.yaml`) into `archive/<channel>/board-NNN.jsonl` using a monotonic sequence counter in `index.json` (removing `adir.rglob` under lock at `:1775`).
   - Archive overflow during `_merge_messages` (`:9331-9344`) instead of silently dropping records.
   - Apply the same non-evicting lifecycle guarantee to `card_freed`/`card_unblocked` wake events (`cns_board.py:174,1522,1559`).
2. **Tiered Pinned-Lane Anti-Flood Quota (Resolves Zero-Loss vs. DoS Tension):**
   - `human_owner` and verified `leader` messages pin unconditionally.
   - Non-leader agents have a configurable per-sender unacked-critical cap (default `board.max_unacked_critical_per_agent: 10`), enforced on **both** local `post_message` and remote `_merge_messages` (closing the local-post gap at `:211`).
   - Overflow above a sender's quota is **never silently dropped** — it spills to `.cns-board/quarantine/priority_overflow.jsonl` and emits one coalesced `priority_quota_exceeded` alert to the Squad Lead / Program Orchestrator.
   - Soft operator warning triggers when total pinned unacked messages exceed `200`.
3. **Stop Silent `@all` Broadcast Storms (`cns_board.py:3113-3123`):**
   - Fix `_resolve_epic_recipients_unlocked` so `--to-epic <EPIC_ID>` with `>1` coordinator routes to channel `epic:<EPIC_ID>` instead of rewriting `to="@all"`.
4. **Eliminate Quadratic Scans & Unchanged Reloads:**
   - Replace `O(M²·S)` cursor scanning in `_unacked_priority_directives_unlocked` (`cns_board.py:6853-6885`) with an `O(M + S)` `id -> idx` dict.
   - In `_watch_board_wake_on_message` (`cns_board.py:7751-7753`), stat-gate `events.jsonl` and `presence.json` so unchanged files are not reparsed every tick.
   - In `cns_ambient.py:197-218`, archive `resolved` entries from `conflicts` older than `ambient.resolved_conflict_ttl_hours` (default `24h`) to `.cns-board/archive/ambient-conflicts/` so `ambient.json` stops growing monotonically.

### 2.2 Sharded Topic Channels (Tier 1: `board.mode: sharded`)
- Directory layout under `.cns-board/channels/`:
  - `global/` — owner directives, pause/resume, root escalations (low volume, high priority).
  - `epic/<EPIC_ID>/` — epic-scoped coordination.
  - `squad/<SQUAD_ID>/` — worker chatter, handoffs, consults.
  - `events/<EPIC_ID>/` — card lifecycle wakeups (`card_freed`, `card_unblocked`).
- Each channel owns its own `.lock` file (`LOCK_EX` scoped strictly to that channel — obeying existing non-nested lock ordering in `scripts/check_cns_invariants.py`) and rotates append-only segments (`seg-NNNN.jsonl`, rotated at `256 KiB` or `500` lines) with a lightweight `.idx` `(seq, id, byte_offset)` sidecar.
- Watchers stat only their subscribed channel's active segment and seek from their byte/seq offset, eliminating the `10,000`-parse thundering herd.

### 2.3 Deterministic `$0` Per-Squad / Per-Epic Digests (`cns board digest`)
```bash
cns board digest [--epic <EPIC> | --squad <SQUAD> | --tier <TIER>] [--since <SEQ|TS>] [--budget-tokens <N>] [--format md|json]
```
- Pure-stdlib `$0` synthesizer (zero LLM calls): groups messages since cursor by `thread_id` / `card_id` and emits:
  1. Unacked `critical`/`directive`/`escalation` items (deduped, capped with pointer IDs).
  2. Open blockers & ambient conflicts (spokesperson + conflict ID only).
  3. Card throughput delta (`done`, `in_progress`, `blocked`, `stale`).
  4. Single `drill_down_ref` pointer per cluster to expand raw segment lines on demand.
- **Strict `PRIV-06` Scope Partitioning:** Digest trees partition by `scope_id` (`MultiScopeVisibilityMatrix.lean:45-59`, verified by new `ShardedDigestScopeMatrix.lean` `#99`). `local_private` or incomparable `tenant:*`/`mount:*` content is never folded into a `public` Area/Domain digest; cross-scope escalations emit opaque `RedactedEscalation` pointers (`cns_orchestrator.py:1359-1362`).
- Cached atomically in `.cns-board/digests/<scope_hash>/<channel>.json` on rollover or explicit invocation.

### 2.4 Bounded `log_k(N)` Coordination Tree & Token Budgets
Fan-in factor `k = 6` (allowed range `4–8` direct children per coordinator):
- `N <= 8`: 1 tier (`Coordinator`)
- `N <= 48`: 2 tiers (`Squad Leads → Program Orchestrator`)
- `N <= 288`: 3 tiers (`Squad → Area → Program`)
- `N <= 1,728`: 4 tiers (`Squad → Area → Domain → Program`, fits existing `max_escalation_depth = 3` at `cns_orchestrator.py:758-761`)
- `N <= 10,368`: 5 tiers (`max_escalation_depth = 4`, opt-in in `v2.12` for `>= 2,000` agents)

| Tier | Direct Fan-In `k` | Reads | Writes Upward | Board Context Budget / Turn | Escalation Coalescing |
|---|---|---|---|---|---|
| **Worker** | `0` | Own card + `squad/<id>` | Progress/handoff to `squad/<id>` | `<= 4k` tokens | Direct to Squad Lead |
| **Squad Lead** | `4–8` workers | `squad/<id>` + `epic/<id>` | 1 Squad Digest to `area/<id>` | `<= 8k` tokens (`1.5k` pinned / `4k` digest / `2.5k` state) | Dedup `(card, error_class)` within 5m |
| **Area Lead** | `4–8` Squad Leads | Child Squad Digests + `area/<id>` | 1 Area Digest to `domain/<id>` | `<= 12k` tokens (`2k` pinned / `6k` digests / `4k` collisions) | Batch repeated `stale_claim` / quota breaches |
| **Domain Director** | `4–8` Area Leads | Child Area Digests + `domain/<id>` | 1 Domain Digest to `global` | `<= 16k` tokens (`3k` pinned / `8k` digests / `5k` sentinels) | Rate cap `<= 5` unbatched escalations/hr/domain |
| **Program Orchestrator** | `4–8` Domain Directors | Domain Digests + `global` + Owner Inbox | 1 Executive Digest to Root Human | `<= 24k` tokens (`4k` escapes / `12k` digests / `8k` breakers) | **Identical-envelope coalescing** for Root Human Escapes: `(action, normalized_reason_hash, scope)` → 1 inbox item with `affected_count: N` (preserves 100% logical bypass — zero agent decision authority over human escapes) |

- Add `orchestrator_tick --scope <tier>/<id>` so each coordinator evaluates only its subtree instead of scanning all epics/cards (`cns_orchestrator.py:4717-4945`).

---

## 3. Storage, 3-DB WAL Pooled Index & Trie Path Leases

### 3.1 Hybrid Canonical SoT + Rebuildable 3-DB WAL Index (Tier 1: `storage.mode: git_indexed`)
1. **Canonical Git-Native State (Inspectable Plain Text):**
   - `_cns/work/<ID>.md` stays canonical Markdown so GitHub browsing and existing tools never break.
   - High-frequency card state transitions append single-line (`<= 4 KiB`) JSONL events to `_cns/events/cards/<bucket>/<card_id>.jsonl` using a true POSIX `O_APPEND` fast path (fixing `cns_storage_git.py:2141-2240` full-file rewrite + `2× fsync` amplification) with configurable `storage.fsync_mode: strict | batch | checkpoint`.
   - `LEDGER.md`, `DAG.md`, and `STATE.md` auto-sections render **on demand and at wave/checkpoint boundaries** instead of on every `claim`/`release` (`epic.py:6314-6500,17137-17185`), eliminating tracked-file merge conflicts across concurrent workers.
2. **Rebuildable Local 3-DB WAL Index (`.cns-local/`, gitignored):**
   - Reuse and extend the existing 3-DB WAL split (`framework/cns_storage_sqlite.py:5-19`):
     - `state.sqlite` — card metadata, dependency DAG edges, card event projections, and paginated Dashboard views.
     - `leases.sqlite` — path-lease radix trie tables (`owns_paths`, `shared_additive_paths`, `reads_paths`, `ambient` leases), monotonic fencing tokens, and TTL expiry index.
     - `board.sqlite` — active `presence` heartbeats (eliminating `presence.json` hitting `MAX_SYNC_BLOB_BYTES = 2 MiB` at 1k agents), board channel cursors, and unread/digest secondary indexes.
   - **Thread-Local Connection Pooling (`cns_storage_sqlite.py:825-840`):** Replace per-call `sqlite3.connect` + `PRAGMA` + `close` with thread-local pooled WAL connections and configurable adaptive `SQLITE_MAX_RETRY_ATTEMPTS` / backoff jitter.
   - Fully rebuildable via `cns index rebuild` from Git files + `.cns-board/` segments.

### 3.2 Segment Radix Trie Path Leases & TTL Auto-Reaper
- Replace `O(N²·P²)` nested overlap loops in `epic.py:8356-8362,10467-10485,11275-11292`, `cns_preflight.py:1660-1725`, `cns_orchestrator.py:2002-2046`, `cns_ambient.py:548-583`, and `cns_storage_leases.py:807-824` with a shared **Segment Radix Trie + Static-Prefix Glob Bucket**:
  - Exact paths index by `(backend, mount, seg0, seg1, ...)`.
  - Globs index by static prefix before first `*`/`?`/`[`; overlap checks run in `O(depth + k_matches)` (`<2ms` at 10k active paths).
  - **Broad Glob Guard (`**`, `*`, top-level `src/**`):** Placed in a small explicit `wildcard_root` bucket checked in `O(|W|)`; `cns preflight` warns or requires Area-Lead confirmation when `active_agents >= 20`.
- **Out-of-Lock Stale Sweeps & TTL Auto-Reaper:**
  - Refactor `sweep_stale_claims()` (`epic.py:13539-13605`) to assess liveness *outside* `epic_lock` and reclaim expired targets in bounded shards via narrow CAS (`claim_epoch + 1`, preserving dirty worktree backup refs under `refs/cns-backups/*` before reset).
  - Keep `auto_reclaim_enabled: false` in Tier 0; default `true` in Tier 1/2 with heartbeat-renewed active TTL (`leases.default_ttl_seconds: 1800`, keeping `86400` max opt-in for explicit offline batch jobs).
  - Promote `CAS_MAX_RETRIES`, `CAS_RETRY_MAX_DELAY_SECONDS` (`cns_remote_leases.py:112-114`), and `MAX_RANGE_COMMITS` (`cns_merge_audit.py:35`) to `cns_repo_config.yaml` with wider adaptive jitter for 100–1,000 contenders.
- **Lazy Worktree Port Allocation (`cns_worktree.py:3159-3165`):**
  - Default `allocate_ports: false` for non-server agents (`--allocate-ports` opt-in), immediately eliminating the hard `6,143`-worktree ceiling (`4100..65535` in 10-port spans). Move high-churn `worktree_lineage` tracking into `leases.sqlite` in Tier 1.
- **`PRIV-06` Token-Set Replacement (`framework/cns_privacy.py:3522-3526,4594-4625`):**
  - Replace giant `"|".join(exact_private_ids)` alternation regex and `O(refs * private_epics)` loop with single-pass identifier tokenization + `frozenset` membership lookup (`O(tokens)`).

---

## 4. Speculative Merge Trains & Tier-2 Federated SPIs

### 4.1 Single-Host Speculative Merge Train (`cns merge-train`, `v2.11`)
- Workers never push directly to `main` or mutate `STATE.md`/`LEDGER.md`/`DAG.md`; they push verified task branches `cns/work/<shard>/<card_id>-e<epoch>` passing `cns_worktree_race` SHA-256 receipt checks.
- **Speculative Batch Loop (`Git >= 2.38`, zero working-tree checkout):**
  1. Dequeue an adaptive batch `B` (`4 → 8 → 16 → 32`) of verified branches.
  2. Compute the combined tree in memory via `git merge-tree --write-tree` (reusing `cns_merge_audit.py` semantics).
  3. Run batch verification once against the resulting tree; on PASS, land atomically via 3-arg `git update-ref --atomic` CAS + `outside_conflict` audit (`cns_merge_audit.py`).
  4. On conflict or test failure, **binary-bisect (`O(log B)`)** to isolate the exact offending branch, bounce it back with conflicting paths, and land the green remainder immediately.
  - Formally verified by `MergeTrainBatchGateMatrix.lean` (`#98`) and `CnsMergeTrainBisect.tla` (`#17`).

### 4.2 Tier-2 Multi-Pod Federated SPIs (`v2.12+` Extension Points)
Defined cleanly in `v2.11` interfaces (implemented in `v2.12` without breaking Tier 0/1):
- **Pod Density Cap:** `100–200` agents per host/pod (staying under OS fd/inode/CPU walls); `50–100` pods reach `10,000` agents.
- **Git `reftable` (`>= 2.45`) + `commit-graph` + `multi-pack-index`:** Eliminates loose-ref & packed-refs lock storms on shared mirrors.
- **Tiered Merge Trains:** `Squad Integration Branch → Area Integration Branch → main`.
- **Pluggable `LeaseProvider` & `BoardTransport`:** Extend `cns_storage_leases.py` and `cns_board.py:19-21` so Tier 2 can plug in a sharded remote CAS/HTTP/Postgres/Hub-DO lease & board relay behind the exact same Python protocols.

---

## 5. Cross-Pod Semantic Coherence & Collective Memory ("Shared Cortex, Local Muscle")

Sharding 1,000–10,000 agents into pods solves *mechanical* throughput (Git locks, OS fds, board chatter), **not** *semantic* coordination. On a tightly coupled problem — such as a 1,000-agent Lean 4 formal proof or a shared kernel refactor — pods working in isolation would prove duplicate lemmas, invent incompatible signatures, or repeatedly explore the same dead ends.

SwarmCNS solves this without `O(N²)` broadcast storms via a **5-mechanism Shared Cortex** layered cleanly over existing `cns_recall.py` (Hebbian GraphRAG), `leases.sqlite`, and `cns_worktree_race.py`:

1. **Global High-Signal Fact Stream (`refs/cns/cortex/*` + Hub/Relay Delta Mirror):**
   - Raw worker chatter stays strictly local inside each pod's `squad/` channel.
   - Across pods, SwarmCNS replicates ONLY four compact, structured, verified event types (`~200–500` bytes each):
     - **`PROVED` / `LANDED`:** `(symbol_id, exact_type_or_api_signature, file:line, commit_sha, verify_receipt_sha)` — emitted automatically whenever a merge train lands a `lake build`-verified lemma or passing module.
     - **`DEAD_END` (Negative Memory):** `(target_subgoal, approach_hash, blocker_or_counterexample, failed_attempts)` — published on rewind/failure so sibling pods immediately see which approaches already failed instead of burning tokens retrying them.
     - **`NEEDED_LEMMA` / Open Subgoal Contracts:** `(subgoal_id, exact_Lean_type_or_API_stub, depends_on, status: open|claimed|racing|proved)` — interface-first decomposition (`sorry`-stubbed theorem signatures or typed API stubs) allowing Pod B to build proofs *against* Pod A's lemma signature immediately before Pod A finishes.
     - **`STRATEGY_PIVOT` / Domain Digests:** Deterministic `$0` `cns board digest --tier domain` snapshots (`<= 2–4k` tokens) pushed down the tree (`Program -> Domain -> Area -> Squad`) on milestone boundaries so every pod stays aligned on the active proof frontier.
2. **Pull-Based Local Cortex Replica + Hebbian GraphRAG Recall (`O(1)` Context Tokens):**
   - Instead of pushing 10,000 events into every agent's prompt, each pod syncs a lightweight local read-replica of the Shared Cortex (even 10,000 proved lemmas + dead ends is only `~5–15 MiB` compressed over Git delta / R2 snapshot, synced every `15–60s`).
   - On `cns claim --recall` / `cns brief`, the worker runs a `<10ms` local Hebbian GraphRAG query (`cns_recall.py`, strictly `PRIV-06` scope-partitioned) injecting ONLY the top-K relevant: (a) newly proved neighboring lemmas, (b) active in-flight sibling claims, (c) known `DEAD_END` approaches on that exact subgoal, and (d) the current Domain digest. Every agent gets **global visibility over all 10,000 agents' verified results** inside a fixed **`<= 4k` token budget**.
3. **Semantic Symbol & Subgoal Leases (Beyond File Paths):**
   - Extend the Segment Radix Trie in `leases.sqlite` and Tier-2 `LeaseProvider` from filesystem paths (`path:src/...`) to logical namespaces: `symbol:<module.lemma>`, `subgoal:<ID>`, and `approach:<hash>`.
   - **Default (`exclusive`):** Prevents two pods editing different files (`ProofA.lean` vs. `ProofB.lean`) from accidentally working on the exact same theorem.
   - **Intentional Parallel Exploration (`race:<K>` via `cns worktree race`):** Explicitly authorizes `K` pods/workers to try *distinct* approaches on a hard theorem (`approach:spectral`, `approach:combinatorial`, `approach:probabilistic`). The instant ANY pod lands a verified proof, the Cortex emits `PROVED(subgoal)` → **`card_superseded` cancel/retarget wakeup** immediately frees the sibling pods to pivot to the next open subgoal!
4. **Periodic Synchronization Waves:**
   - Pods rebase/pull the latest `Area Integration Branch` (carrying newly proved lemmas and updated stub interfaces) on a short cadence (`5–15 min` or on `PROVED` wakeup of an upstream dependency), preventing long-horizon semantic drift across pods.
5. **Exact Tier-1 Table Placement (Zero Competing Schemas):**
   - `leases.sqlite`: `path_trie_leases` (supporting `path:*`, `symbol:*`, `subgoal:*`, `approach:*`), `ambient_sessions`, `ambient_conflicts` (with TTL reap for resolved conflicts).
   - `board.sqlite`: `presence` (TTL-indexed), `cursors` (`PK (agent_uid, channel)` → `O(1)` lookup), `board_messages` (`channel`, `pinned`), `digests` (`(scope_id, channel, since_seq)`), and `cortex_facts` (`PROVED`/`DEAD_END`/`NEEDED_LEMMA`/`STRATEGY_PIVOT` mirror fed into `cns_recall.py`).
