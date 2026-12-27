# `067_001_LNS` — Unified Solution Frontier, Epistemic Verification Marks & Gap Ledger

## 1. Problem & Goal

Fine-grained scientific, mathematical, optimization, and strategic problem-solving generates orders of magnitude more logical state transitions than coarse work cards: thousands of Lean lemmas, hundreds of optimization trials, competing hypothesis branches, refutations, dead-ends, and retries. This spec defines the read-only projection layer and append-only event stream that makes that live problem-solving state queryable in `<100ms` without card bloat.

## 2. Solution Frontier Data Model (`framework/cns_frontier.py`)

### 2.1 Frontier Node Schema
Every node projected into the Solution Frontier carries:
- `node_id`: stable namespaced identifier (`lean:<module>.<decl>`, `exp:<run_id>`, `theory:<kind>/<epic>/<id>`, `cortex:<symbol>`, or custom plugin ID)
- `domain`: `lean | experiments | theory | dialectic | custom`
- `state`: closed enum:
  - `solved` (verified / kept / established)
  - `testing` (active claim, in-flight verification, or `race:<K>` competing attempt)
  - `ready` (prerequisites satisfied, unstarted)
  - `backtracked` (rewound or superseded `DEAD_END` with Negative Memory reason)
  - `stuck` (failed `>= N` independent attempts; promoted to **Gap Ledger**)
  - `blocked` (waiting on upstream prerequisite or `DEC-*` human decision)
- `epistemic_mark`: closed 4-tier lattice (`kernel` > `roundtrip` > `agreement` > `claim`):
  - `kernel` (`⛓`): machine-checked by deterministic kernel/test/SHA-256 receipt (e.g., Lean kernel / independent verifier quorum / `cns verify` receipt)
  - `roundtrip` (`✓`): blind cross-vendor round-trip verified (Model Family A formal↔natural translation checked back by blind Model Family B and proven equivalent by deterministic verifier)
  - `agreement` (`≈`): `>= 2` independent runs/models agree without machine-checkable kernel proof
  - `claim` *(unmarked)*: single assertion not yet independently verified
- `depth`: integer topological depth (`0` = leaves, `max_depth` = main goal / root conclusion)
- `parents` / `children` / `relations`: typed edges (`imports`, `depends_on`, `supports`, `refutes`, `contradicts`, `supersedes`, `retried_as`)
- `attempts`: `{total, passed, failed, discarded, active_races}` (attempt-honesty counters — failed and discarded runs are always counted)
- `scope_id`: `PRIV-06` visibility partition (`public` / `tracked` / `local_private` / custom silo)

### 2.2 Zero-Duplication Source Adapters
`framework/cns_frontier.py` projects automatically from existing repo state with zero new mandatory files:
1. **Lean Adapter:** Reads `modules/lean/lean_dag.py` (import levels, declaration graph, `sorry`/`admit` status, locked interfaces) + `EPIC_066_HSC` Shared Cortex (`PROVED`, `DEAD_END`, `NEEDED_LEMMA`, `race:<K>`).
2. **Experiments Adapter:** Reads `modules/experiments/experiments.py` ledger (wave, metric, baseline/candidate delta, `keep`/`beam_keep`/`discard`, lineage parent).
3. **Theory & Dialectic Adapter:** Reads `modules/theory/relations.py` (`supports`, `derives_from`, `refutes`, `contradicts`, `supersedes`, derived state) + `/cns-panel` round transcripts + `DECISIONS.md`.
4. **Optional Append-Only Custom Stream:** `.cns-board/frontier/<lens_id>.jsonl` (gitignored or tracked per `scope_id`) for custom computational/research swarms that emit fine-grained events without writing Markdown cards.
5. **Delivery Fallback Adapter (`domain: "delivery"`):** For pure software/epic-building repos where none of the 4 problem-solving sources above exist (`frontier_mode: "delivery"`, `auto_show_mission_tab: false`), projects existing `ViewerContext`-visible cards, SHA-256 `verify` receipts (`solved` + `kernel`), active worktree races (`testing`), rewinds (`backtracked`), and repeated failures (`stuck` → Gap Ledger). Local `cns ui` keeps the **Mission** tab hidden by default in `delivery` mode (unless a View Plugin is loaded), while CLI `cns frontier status`, `/api/frontier`, and Hub `open_build`/`bug_hunt`/`catalyst` micro-strips display real verified-delivery progress.

### 2.3 Automatic Gap Ledger & Control-Arm Telemetry
- **Gap Ledger:** Any node with `failed >= gap_threshold` (default `3`, configurable in `cns_repo_config.yaml`, `>= 2` distinct models when available) automatically enters the ranked **Gap Ledger** with its stuck goal state, last error signature, and Negative Memory trail — optionally promotable to a CNS work card with one click (`Promote Gap to Card`).
- **Attempt-Honesty & Control Arms:** Tracks total vs. rejected/discarded attempts alongside optional `control_arm` tags (`board`, `no_board`, `random`) so researchers can measure whether swarm memory/board context improves convergence.

## 3. HTTP, CLI & MCP Surfaces

- **HTTP (read-only, `ViewerContext`-filtered, `ETag`/`304` cached):**
  - `GET /api/frontier` — Universal Frontier summary (KPIs, unfakeable track metrics + sparkline series, Gap Ledger top items, active races, dead-ends).
  - `GET /api/lens/<lens_id>` — Paginated/windowed lens payload (`lean-proof`, `experiments-search`, `reasoning-dialectic`, or registered plugin lens).
- **CLI:** `cns frontier status [--lens <id>] [--gaps] [--json]` and `cns frontier emit --lens <id> --node <id> --state <state> ...`
- **MCP:** Read-only `cns_frontier_status` registered in `readonly`/`owner_readonly`/`cos`/`full` (keeping default `core=20` tool budget clean).

## 4. Acceptance Criteria

- Zero `sqlite3` or heavy imports when lenses are unused on Tier-0 `git_plain` repos.
- Strict `PRIV-06` tests proving `local_private` nodes, dead-ends, and gap entries never appear in `public` viewer responses or static exports.
- Deterministic unit tests covering all 4 adapters, 4-tier epistemic lattice monotonicity, Gap Ledger threshold promotion, and attempt-honesty accounting.
