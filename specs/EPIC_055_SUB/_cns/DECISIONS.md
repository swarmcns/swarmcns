# Storage-Agnostic Multi-Backend CNS Substrate SPI — Decisions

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

## D-20261218-01 — Canonical ObjRef URI & Single-Authoritative-Mount-Per-Epic

- **date/time (ET):** 2026-12-18 13:10
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Standardize all 5 substrate SPIs on canonical URI `cns://<backend>/<mount>/<logical_key>` with `StoreRegistry.to_local_path(ref) -> Path | None` returning `None` for non-POSIX mounts. Enforce Single-Authoritative-Mount-Per-Epic (no cross-store 2PC), lexicographic `mount_id` ordering for multi-mount sweeps, 2-phase `claim_intent` + compensating rollback, and literal-`scope=` enforcement in `scripts/check_cns_invariants.py:check_lock_ordering()`.
- **verbatim:** none recorded
- **rationale:** Unifies addressing across Storage, Leases, ChangeSets, Recall, and Privacy without fabricating fake filesystem paths or introducing cross-mount deadlock/2PC fragility.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Round-2 Crucible cross-examination T1 (`055_000_SUB_MASTER_ORCHESTRATION.md §1, §5, §6`)

## D-20261218-02 — Three-Database WAL Split for sqlite_local & Python 3.10+ OpaqueShardStore Fallback

- **date/time (ET):** 2026-12-18 13:10
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Split `sqlite_local` into 3 WAL SQLite databases per mount (`state.sqlite`, `leases.sqlite`, `board.sqlite`, `0o600` + `O_NOFOLLOW`, `busy_timeout=5000`, bounded jittered retry) using DB server clock (`unixepoch('now')`) for TTL leases. Implement `:memory:`/`OpaqueShardStore` persistence with `sqlite3.Connection.serialize()`/`deserialize()` on Python 3.11+ and a `gzip`-compressed canonical row-bundle with lazy FTS5 build (never raw `iterdump()`) on Python 3.10.
- **verbatim:** none recorded
- **rationale:** Preserves POSIX lock-domain concurrency isolation for 20–50 parallel swarm agents while maintaining Python 3.10 compatibility (`pyproject.toml:12`) and avoiding FTS5 shadow-table corruption under `iterdump()`.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Round-2 Crucible cross-examination T2 (`055_000_SUB_MASTER_ORCHESTRATION.md §7, §10`)

## D-20261218-03 — Per-Scope FTS5/Hebbian Noninterference & Viewer-Keyed Caches

- **date/time (ET):** 2026-12-18 13:10
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Partition Recall FTS5, `epic_index`/`card_index`, `results_ledger` salience, `shard_edges`, and Hebbian reinforcement/exposures strictly per `ScopeId` shard with scope-invariant RRF fusion, downward-only `PRIV-06` lattice edge materialization, and `deny_cross_scope_incomparable` for joint queries spanning incomparable mounts. Key every `streams.py` and `cns_site.py` cache/ETag by `(repo_root, mount_id, backend_id, frozenset(visible), viewer_clearance_hash)` and enforce per-token `allowed_scopes` in `cns_mcp_http.py`.
- **verbatim:** none recorded
- **rationale:** Eliminates shared-FTS5 BM25 IDF/avgdl side-channels, cross-mount Hebbian traversal leakage, and cross-viewer cache/ETag poisoning.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Round-2 Crucible cross-examination T3 (`055_000_SUB_MASTER_ORCHESTRATION.md §9–§12`)

## D-20261218-04 — Local-First Plugin Trust Anchor, Dual Entry-Point Groups & Zero-Overhead Startup Fix

- **date/time (ET):** 2026-12-18 13:10
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Bump `EXTENSION_API_VERSION = "1.1"`, dual-discover `"swarmcns.plugins"` (canonical) + `"cns_extensions"` (fallback), add 5 substrate SPI hooks wrapped with monotonic-hardening guards, and resolve `evaluate_extension_trust()` + `verify_repo_privacy_pin()` strictly from local `~/.cns` and `repo_root` before importing plugins. Fix live `epic.build_parser()` startup leaks (`cns_housekeep.py:17` top-level `sqlite3` and `epic.py:22414-22425` unconditional `entry_points()` scan) in Stage 1.
- **verbatim:** none recorded
- **rationale:** Prevents plugin trust-bootstrap circularity and guarantees literal zero `sqlite3`/`entry_points` overhead on default `git_plain` repositories.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Round-2 Crucible cross-examination T4 (`055_000_SUB_MASTER_ORCHESTRATION.md §2, §3, §4`)

## D-20261218-05 — Tri-State Validation Precedence, Boundary Closure & LockKind Stale-Lock Dispatch

- **date/time (ET):** 2026-12-18 13:10
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Adopt tri-state exit codes (`0=PASS | 1=FAIL | 2=ERROR | 3=INCOMPLETE`) with strict precedence `2 > 1 > 3 > 0` for `validate --strict` and `check-pr --strict` (keeping `cns_plan_gate.py:70-75` untouched), Boundary Closure touched-scope decidability for `preflight`/`check-pr`, `refs/cns/*` write + `refs/eos/*` dual-read for leases/pre-claim/pre-decision refs, and `LockKind` dispatch (`os_lockfile` vs `ttl_lease`) in `doctor --fix-stale-locks`.
- **verbatim:** none recorded
- **rationale:** Allows contributors without clearance to untouched silos to pass sound validation when Boundary Closure is disjoint, prevents visible failures from masking as incomplete, and protects active TTL leases from OS lockfile cleanup.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **source:** Round-2 Crucible cross-examination T3 & T5 (`055_000_SUB_MASTER_ORCHESTRATION.md §5, §13, §14`)

## D-20261218-06 — Cold Verifier Hardening Amendments & source_id Freshness Resolver Promotion

- **date/time (ET):** 2026-12-18 13:30
- **by:** Orchestrator (EPIC_055_SUB Crucible)
- **decision:** Amend `D-20261218-01`..`D-20261218-04` per Cold Cross-Model `@verifier` Round 1 (`0 P0 / 3 P1 / 3 P2`): (1) remove unconditional `import cns_mcp` from `framework/epic.py:20913` (reading static `VALID_MCP_PROFILES`/`VALID_MCP_CLIENTS` from `cns_config.py`/`cns_clients.py` and passing optional `_argv` from `main()` `:22461` into `build_parser()` `:19920`); (2) include `caller_scope`, `scope(bm25_candidates)`, and `scope(superseded_redirects)` in Hebbian `least_upper_bound(...)` and record cross-shard consumed-exposure tombstones strictly in `target_scope` without mutating lower shards; (3) extend `check_lock_ordering()` (`scripts/check_cns_invariants.py:542`) to reject same-kind nested `epic_lock`/`acquire_mutex(..., scope="epic")` blocks (positional + keyword) while routing multi-mount sweeps through one centralized `acquire_multi_mount_mutexes()` helper; (4) use universal SQLite `CAST(strftime('%s', 'now') AS INTEGER)` in `leases.sqlite` and distinguish embedded host SQL wall-clock from remote `db_server` clocks; (5) register every new `framework/cns_*.py` module incrementally in `docs/PLATFORM_ARCHITECTURE_MAP.md` (`check_v1100_release_doc_and_formal_guards`) and standardize canonical `CnsMcpServer` (retaining `EosMcpServer = CnsMcpServer` alias); and (6) promote `INB-20261218-001` into `S3-05` (`055_000_SUB §16`) to ship backend-agnostic `cns resolve <source_id>` + `cns_resolve_source_id` MCP freshness resolution per Project Owner approval.
- **verbatim:** roll this into the release if its a good idea
- **rationale:** Closes 3 real P1 and 3 real P2 gaps caught by cold cross-model verification and integrates Project Owner-approved `source_id` freshness resolution cleanly onto `ObjRef` + `ChangeSetProvider` + `ViewerContext`.
- **supersedes:** []
- **amends:** [D-20261218-01, D-20261218-02, D-20261218-03, D-20261218-04]
- **standing:** false
- **source:** Cold Cross-Model `@verifier` Round-1 audit (#15) & Project Owner approval on `INB-20261218-001` (`055_000_SUB_MASTER_ORCHESTRATION.md §1–§16`)

## D-20261218-07 — Project Owner Ratification of EPIC_055_SUB Architecture & 5 Crucible Decisions

- **date/time (ET):** 2026-12-18 15:25
- **by:** Project Owner
- **decision:** Ratify `D-20261218-01` through `D-20261218-06` and lock all 5 Crucible architectural tradeoffs as standing rulings for `EPIC_055_SUB`: (1) keep `cns preflight` (`cns_preflight.py:199`) hard blockers at `2=POLICY_BLOCK` + add `3=INCOMPLETE` (plus JSON `"verdict"`/`"coverage"`), while `validate --strict` and `check-pr --strict` use `0=PASS | 1=FAIL | 2=ERROR | 3=INCOMPLETE`; (2) cut over `refs/cns/leases/*`, `refs/cns/pre-claim/*`, and `refs/cns/pre-decision/*` writes immediately in `S2-01` with automatic `refs/eos/*` dual-read; (3) keep `Coverage.locked_skipped_artifacts = None` by default (zero existence/count side-channel; exact count only behind explicit local admin/debug opt-in); (4) keep `requires-python = ">=3.10"` (`pyproject.toml:12`) with Python 3.11+ `sqlite3.Connection.serialize()`/`deserialize()` fast path and Python 3.10 `gzip`-compressed canonical row-bundle + lazy FTS5 build fallback in `S3-02`; and (5) hold local commits on `main` (`push_policy: no_push`) until explicit push or release gate.
- **verbatim:** decisions approved
- **rationale:** Preserves 100% backwards compatibility for `preflight` callers and Python 3.10 users, eliminates locked-silo cardinality side-channels, completes canonical `refs/cns/*` alignment cleanly, and honors `no_push` discipline.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Chat approval 2026-12-18 15:25 ET (`055_000_SUB_MASTER_ORCHESTRATION.md §1–§16`)
