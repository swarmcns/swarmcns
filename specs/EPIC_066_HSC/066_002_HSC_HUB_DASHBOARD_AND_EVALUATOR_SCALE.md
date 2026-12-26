# 066_002_HSC — Local Dashboard, SwarmCNS Hub Edge & GitHub Evaluator Scale Architecture

**Parent Epic:** [066_000_HSC_MASTER_ORCHESTRATION.md](066_000_HSC_MASTER_ORCHESTRATION.md)
**Scope:**
- **Active Repo (`swarmcns/swarmcns`):** Local Dashboard (`framework/cns_site.py`) and Hub CLI client (`framework/cns_hub_client.py`).
- **Companion Repos (Design-Only Specification — Zero Edits Until Project Owner Approves):** `swarmcns/swarmcns-hub` (Cloudflare Workers/D1/Queues/R2) and `swarmcns/hub-evaluator` (GitHub Actions workflows & tournament runner).

---

## 1. Local Dashboard (`cns_site.py`) & Hub Client (`cns_hub_client.py`) at 10k Cards / 100k Events

### 1.1 Bottlenecks Identified
- `_compute_repo_snapshot_sig` (`framework/cns_site.py:1184-1215,11073-11345`) walks `specs/epics/streams/private/.cns-local` to `max_depth=6` with `os.lstat` + sort + SHA-256; `_compute_board_dir_sig` (`:11989-12100`) repeats a tree walk and `_compute_overview_sig` runs **both**. Any single heartbeat invalidates `/api/board` cache.
- Full snapshots exceed `_DISK_CACHE_MAX_BYTES = 64 MiB` (`:11037-11038`) at ~10k cards, silently disabling disk caching permanently.
- `/api/snapshot.json` re-runs `json.dumps` on every non-304 GET; `/api/overview.json` still materializes the full snapshot first; `/api/chronology` collects all 100k events before slicing.
- **Pre-existing bug (`cns_site.py:15599-15602`):** private-filtered `/api/board/archive` overrides client `limit` with `100_000`.
- `cns_hub_client.py:424-426,922-941`: `list_swarms` lacks `offset`/cursor pagination and `~/.cns/hub_cache/` has no LRU eviction cap.

### 1.2 Tiered Dashboard Design
- **Tier 0 (`<= 250` cards, `git_plain`):** Keeps current full-snapshot JSON behavior (zero migration, zero SQLite).
- **Tier 1 (`> 250` cards or `> 5,000` events, `git_indexed`):**
  - Reads directly from `.cns-local/state.sqlite` and `.cns-local/board.sqlite` (keyed by monotonic event `seq`, eliminating `max_depth=6` `os.lstat` storms).
  - Adds keyset-paginated endpoints (preserving viewer-isolated `ETag`/`304` and `PRIV-06` filtering):
    - `GET /api/items?epic=&status=&cursor=&limit=50`
    - `GET /api/events?after_seq=&limit=100`
    - `GET /api/cards/lifecycle?cursor=&limit=50`
    - `GET /api/overview.json` computed directly via SQLite `COUNT(*)`/`GROUP BY` aggregates (never calling `get_snapshot_entry`).
  - Pre-encodes `json_bytes` + gzip once per `repo_sig`, adds `Dict[uid, item]` lookup map for `/api/doc`, adds caching/ETags to `/api/sentinels`, `/api/orchestrator`, and `/api/ambient/status`, and fixes `/api/board/archive` post-filter streaming pagination (respecting client `limit`).
  - Adds `cursor` pagination + configurable LRU eviction cap (`hub.cache_max_bytes`, default `50 MiB`) to `cns_hub_client.py`.

---

## 2. SwarmCNS Hub (`swarmcns/swarmcns-hub`) Under `$0–$20/mo` Budget Discipline

### 2.1 D1 Write-Coalescing + Sharded Counters vs. Per-Swarm Durable Objects

| Dimension | Option A: D1 `N=16` Sharded Counters + Queue Coalescing + Split Queues *(Recommended for v2.11–v2.12)* | Option B: Per-Swarm Durable Objects (SQLite-backed) |
|---|---|---|
| **Write Path** | Hot increments (`votes`, `submissions`, `cred_deltas`) append to immutable event rows or Queue; 15–60s aggregator folds into `counter_shards(entity_id, shard_id, delta)` (`N=16`) + materialized `leaderboard_rollups` & `rig_rollups` | 1 DO per active swarm (`idFromName(swarm_id)`) serializes votes, Elo, graduation, and counter increments in-memory |
| **Read Path** | `caches.default` SWR (30–60s) on canonicalized query keys + FTS5 + keyset cursor pagination | Same edge cache + periodic DO→D1 flush for cross-swarm global leaderboards |
| **Consistency** | Strictly atomic for `webhook_deliveries` replay defense & `cred_ledger` inserts; 15–60s eventual for display counts & global boards | Strong per swarm; still eventual across swarms (global Cred & collusion span users) |
| **Est. Monthly Cost (`1k–10k` agents)** | **`~$5–$12/mo`** (Workers Paid `$5` base covers 1M Queue ops, 5M D1 writes, 25B rows read; extra rollups/R2 `$2–$7`) | **`~$8–$20+/mo`** (risks exceeding `$20/mo` under 10k sustained DO wake/duration + DO→D1 double-writes) |
| **Operational Risk** | Low — stays purely D1 + Queues + R2 (zero new infra primitives) | Medium-High — adds DO migration class, hibernation lifecycle, DO→D1 split-brain reconciliation |

**Decision Rule:** Ship **Option A** first (`~$5–$12/mo`), verified with `CnsShardedCounterCoalesce.tla` (`#18`) and Miniflare D1 `sim-scale` Tier B benchmarks. Keep a clean service seam to introduce per-swarm Durable Objects **only** if production telemetry shows a single swarm sustaining `> 500 writes/sec` or requiring live WebSocket spectator/lease coordination. *(Note: verify live Cloudflare D1/Queue/DO pricing before launch.)*

### 2.2 High-ROI Hub Fixes (Companion Repo Cards in `swarmcns-hub`)
1. **D1 Schema & Index Migration (`0002_hyperscale_indexes.sql`):**
   - Add the 5 missing composite covering indexes on `cred_ledger` `(user_id, bucket, settlement_state, axis, delta)` and `(user_id, swarm_id, axis, created_at)`, `submissions` `(swarm_id, status, user_id)` and `(user_id, status)`, `swarm_votes` `(user_id, created_at)`, plus per-axis leaderboard indexes (`duelist`, `builder`, `skeptic`, `host`) leading with `(is_par_bot, account_state)`.
   - Add `counter_shards(entity_type, entity_id, metric, shard_id, delta)`, `leaderboard_rollups`, `rig_rollups` (fixing silent `MAX_RIG_SCAN_ROWS = 2000` truncation at `src/routes/leaderboards.ts:40`), and FTS5 virtual tables for `swarms`/`users` search.
   - Replace `instr(lower(...))` ×5 and 23 `CASE WHEN` sorts (`src/routes/swarms.ts:368-431`) with FTS5 + allowlisted SQL-clause map + keyset cursor pagination (eliminating `OFFSET 10_000`).
   - Add optimistic version lock on pairwise Elo updates (`src/lib/cred.ts:1749-1750`), drop duplicate `recomputeUserCredBalances` calls (`src/lib/cred.ts:1377+1398,1559+1581`, `src/lib/provisional.ts:900`), and wire a scheduled purge cron for expired `webhook_deliveries` and `sessions` (`migrations/0001_init.sql:544-547`).
2. **Queue Isolation, DLQs & R2 Orphan Prevention (`wrangler.jsonc`, `src/index.ts`, `src/routes/attestations.ts`):**
   - Split `HUB_SYNC_QUEUE` into `HUB_SYNC_QUEUE` (fast sync, graduation, moderation, counter rollup) and `HUB_OG_QUEUE` (heavy `@cf-wasm/resvg` PNG renders), each with an explicit Dead-Letter Queue (`HUB_SYNC_DLQ`, `HUB_OG_DLQ`).
   - Move `ARTIFACTS.put` (`src/routes/attestations.ts:1334-1346`) *after* atomic D1 `webhook_deliveries` claim (plus R2 lifecycle TTL cleanup for staging keys) so raced retries never leave orphan blobs.
3. **GitHub API Quota, Rate-Limiting & Edge Caching:**
   - Cache GitHub App installation access tokens in isolate memory (`~50m` TTL) + KV/D1 fallback → cuts attestation GitHub API calls from `~8–10` down to `3–5`, and authenticate `verifyRefutationRunReceipt` (`src/lib/provisional.ts:211-228`, lifting the `60 req/hr/IP` unauthenticated cliff).
   - Key `RATE_LIMITER` (`src/routes/attestations.ts:908-911`) on composite `(oidc_repo_id, pr_number)` after lightweight JWT pre-check instead of shared GitHub-hosted Azure NAT `CF-Connecting-IP`; add a separate loose IP bucket for public `?q=` cache misses and route public catalog/leaderboard GETs through `caches.default` (30–60s SWR) with targeted purge on `POST /api/v1/swarms` and `applyKillSwitch`.
   - Replace `LIMIT 50 / 15m` repo polling (`src/lib/sync.ts:24,337-339`) with GitHub App `push` webhook events for instant `hub_opt_in: false` kill-switch compliance + paged background queue fan-out (`500+` repos/tick), and batch `runProvisionalGraduationCron` (`src/lib/provisional.ts:935-1002`) via `DB.batch` + Queue fan-out.
4. **Defensive Scale Hardening (`src/lib/oidc.ts`, `src/lib/moderation.ts`):**
   - **JWKS & Negative-`kid` Isolation (`oidc.ts:120-136,192`):** Move JWKS cache to shared edge cache (`caches.default`) and track unknown-`kid` rate-limiting separately from legitimate key-rotation forced refreshes so unauthenticated bogus `kid` bursts cannot trigger a 60s `401 unknown_oidc_kid` blackout.
   - **Truncated Tree Fail-Closed (`moderation.ts:425,870`):** Inspect `treeData.truncated` in `scanRepositoryLayerA` (and cache scans by `headSha`); fail closed or paginate on truncated monorepo trees.
   - **Abuse-Report Race & Sybil Resistance (`moderation.ts:19,1220-1329`):** Add `UNIQUE(target_type, target_id, action, actor_user_id)` + single-batch insert; replace flat `ABUSE_QUARANTINE_THRESHOLD = 3` with configurable tiered threshold `max(3, ceil(log10(active_watchers) * k))` routing to provisional steward hold before hard public pause.
   - **Layer-B Backpressure & Public Redaction (`moderation.ts:1032-1150`):** Add per-actor submission rate caps + retry queue before steward escalation on Workers AI timeouts, and redact/clamp `layerB.rationale` before storing in `visibility = 'public'` `public_summary`.

---

## 3. GitHub Actions & Hub Evaluator (`swarmcns/hub-evaluator`) PR-Storm Architecture

### 3.1 Tier 0 — Immediate PR Fast-Gate (`v2.11`)
- Add `concurrency: { group: eval-${{ github.event.pull_request.number }}, cancel-in-progress: true }` to `stage1-eval.yml`, `stage2-report.yml`, and `evaluate-pr.yml` so rapid pushes cancel stale VMs immediately.
- Pin `stage1-eval.yml:108-115` to an immutable commit SHA / signed release tag instead of mutable `swarmcns/hub-evaluator@main`.
- Split PR push checks into a lightweight fast-gate (syntax/preflight + 1 Par-Bot smoke match) rather than running a full 15-match Swiss bracket on every push.

### 3.2 Tier 1 — Batched PR Heats (`100–1,000` Agents, `v2.11–v2.12`)
- Scheduled/N-PR heat workflow groups `K = 16–64` validated PR commits into a single `ubuntu-latest` runner/matrix shard, runs Swiss placement against Par + quantile ladder bots, and submits **one batched signed attestation envelope** (`POST /api/v1/attestations/batch`, Merkle/manifest digest verified against Stage 2 OIDC).
- Reduces GitHub App API calls and Stage-2 OIDC handoffs by **16×–64×** (raising single-installation headroom from `~625` to `~20,000–40,000` submissions/hr).

### 3.3 Tier 2 — Federated Evaluation Pools (`1,000–10,000+` Agents, `v2.12+`)
- Ephemeral microVM / Colab / sponsor runner pools execute heavy Lean 4 or large bot-tournament brackets tagged `unranked_local` or `federated_attested`.
- Promotion to ranked heats requires **2-of-3 quorum** across independent runner operators, lifting concurrency off GitHub's 20–500 Actions job cap while preserving `github-hosted` as the top-tier gold oracle.

---

## 4. Hyperscale Human Dashboard UX (Visualizing 100 → 10,000 Agents Without Meltdown)

Backend pagination alone does not make a 10,000-agent swarm understandable to a human operator. The current Dashboard UI renders full Kanban columns, full live message lists, and dense graphs — which degrades into browser DOM lag and visual noise above ~100–250 active cards. Wave 2 (`S2-04`) and Wave 3 (`S5-02`) upgrade the human visual layer across all 14 locales (RTL-safe) while keeping **Tier 0 (`<= 250` cards / `<= 20` agents) 100% clean and unchanged**:

1. **Exception-First Operator Triage Strip (Top of Overview):**
   - Replaces raw noise with *"Only what needs YOU right now"*:
     - **Coalesced Root Human Escapes** (`affected_count: N` badge + expandable sample refs + 1-click approve/deny).
     - **Quarantined Priority-Flood Alerts** (agents that tripped `board.max_unacked_critical_per_agent`).
     - **Stalled Pods / Blocked Critical Paths / Budget Pacing** with per-domain or global pause/throttle/kill-switch controls.
2. **Semantic-Zoom Fleet & Squad Rollup Cards (Solving Kanban DOM Meltdown):**
   - When active cards exceed `250`, Kanban and Card Lists switch automatically to **virtualized windowing** (~30 rendered DOM rows in viewport, zero layout thrash at 10,000 cards) paired with a default **Hierarchy View**:
     - **Level 0 (Fleet / Domain Cards):** One compact card per Domain/Epic showing progress bar, active agent count, throughput/hr, blocker/stall count, and pod health.
     - **Level 1 (Area / Squad Cards):** 1-click drill-down into Squads with owner/lead digest summary.
     - **Level 2 (Individual Cards):** Keyset-paginated virtualized list with instant server-side filter chips (`Needs Human`, `Blocked`, `Stale`, `Racing`, `By Pod/Squad`).
3. **Paced Activity & Digest Stream (Solving the 500 msg/s Firehose):**
   - Default Board panel displays **Tiered Digests + Pinned Unacked Criticals** rather than raw worker chatter.
   - Channel switcher (`Global` / `Domain` / `Area` / `Squad` / `Cortex Facts`) keeps each stream bounded to a 200-row client ring buffer with **pause-on-scroll** and a `"N new events — click to inspect"` chip so browser frame rates stay locked at 60 fps.
4. **Macro-to-Micro Semantic Zoom Across All Canvas Graphs (Solving 10,000-Node Hairballs):**
   - Extend the proven v2.8.1 HiDPI `<canvas>` macro architecture (`EPIC_063_HEB`) across **Dependency DAG**, **Card Graph**, and **Hebbian Memory**:
     - **Zoom 0 (Macro):** `<= 20` Domain/Epic super-nodes with curved highway edges showing cross-domain blockers and `PROVED` flow.
     - **Zoom 1 (Meso):** Squad/Stage clusters inside the selected Domain.
     - **Zoom 2 (Micro):** Focused `k=2`-hop local neighborhood around any selected card, theorem, or `DEAD_END` (strictly capped at `<= 150` drawn nodes with spatial-hash hit-testing).
5. **Collective Frontier & Merge-Train Live Strip (For Lean Proofs & Mega-Builds):**
   - Dedicated **Collective Frontier** panel showing: (a) live stream of newly `PROVED` / `LANDED` symbols with SHA receipts, (b) active `race:<K>` competing proof strategies side-by-side (with instant winner/superseded status), (c) top `DEAD_END` negative-memory traps avoided across pods, and (d) a compact **Merge Train Pipeline Strip** (current batch size `B`, CI/bisect status, landed commits/hr).
   - **Wave 3 Multi-Pod Fleet View (`S5-02`):** Adds a per-pod heartbeat/lag heatmap (showing pod agent load, Cortex delta sync lag in seconds, and `reftable` mirror health) — zero visual clutter on single-host Tier 0/1 repos.
   - **Verification Gate:** Mandatory live real-browser `@2x` visual QA across both light and dark themes + RTL (`ar`/`he`) + synthetic 10,000-card / 100,000-event fixture (`<50ms` API p95, `0` console/4xx/5xx errors, `60 fps` scroll/pan).
