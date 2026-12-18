---
id: 055_000_SUB
epic: EPIC_055_SUB
title: "Storage-Agnostic Multi-Backend CNS Substrate SPI — Master Orchestration"
status: planned
created: "2026-12-18"
work_sections:
  - "§1"
  - "§2"
  - "§3"
  - "§4"
  - "§5"
  - "§6"
  - "§7"
  - "§8"
  - "§9"
  - "§10"
  - "§11"
  - "§12"
  - "§13"
  - "§14"
  - "§15"
  - "§16"
---

# 055_000_SUB — Storage-Agnostic Multi-Backend CNS Substrate SPI

> **1-Sentence Theme:** Unifies heterogeneous storage backends—default Git Markdown (`git_plain`), mounted companion Git repos (`companion_git`), local zero-dependency SQLite (`sqlite_local`), relational/cloud databases, and third-party Python entry-point plugins—behind one coherent, zero-overhead Storage, Lease, Recall, Privacy, and Validation Service Provider Interface (SPI).

---

## Executive Summary & Non-Negotiable Invariants

SwarmCNS™ currently stores project state in plain Git-versioned Markdown/YAML files coordinated through POSIX `flock` and a binary `public`/`private` SQLite recall index. Teams operating across mounted companion repositories, local structured stores, relational/cloud databases, or custom storage plugins need a single SwarmCNS CLI, GraphRAG/Hebbian recall engine, Dashboard, MCP server, and MetaSwarm control plane without forking core modules.

This architecture was stress-tested through a two-round Adversarial Crucible grounded in live `framework/`, `scripts/`, `formal/`, and `pyproject.toml` code. Every implementation card in `EPIC_055_SUB` MUST uphold six non-negotiable invariants:

1. **Zero Overhead on Default `git_plain`:** When a repository uses only the default `git_plain` backend (no `storage.mounts` and no enabled storage plugins), SwarmCNS executes zero extra stdlib/third-party imports (specifically zero `sqlite3` imports and zero `importlib.metadata.entry_points()` scans on routine CLI commands like `status`, `claim`, and `ready`), zero extra locks or lockfiles, and preserves 100% backwards-compatible exit codes and JSON schemas.
2. **100% Neutral General-Purpose Substrate SPI:** Core SwarmCNS defines pure-stdlib interfaces, capability flags, and opaque persistence hooks with zero third-party dependencies (`PyYAML` remains the sole runtime dependency in `pyproject.toml:42-44`) and zero product-specific storage/encryption bindings.
3. **Typed Fail-Closed 3-State Reads & Multi-Scope Noninterference:** Every artifact read returns a typed 3-state union (`Readable | Redacted | Locked`)—never silent `""` coercion. Recall FTS5 indexes, BM25 IDF statistics, backlinks, Hebbian reinforcement, caches, ETags, and board events are strictly partitioned per `ScopeId` with mathematical noninterference across invisible scopes.
4. **No Big-Bang 60-Module Rewrite:** Migrate the 7 core IO hubs (`epic.py`, `streams.py`, `cns_recall.py`, `cns_mcp.py`, `cns_site.py`, `cns_privacy.py`, `cns_doctor.py` — 77,860 LOC / 1,048 `Path` IO calls) cleanly in 4 phased stages while the 76 peripheral modules continue operating through a zero-cost `git_plain` compatibility facade under a monotonic CI AST ratchet.
5. **Single-Authoritative-Mount-Per-Epic & Non-Nested Locking:** An epic's authoritative cards, `DECISIONS.md`, `STATE.md`, `claim_epoch`, and snapshots reside on ONE mount (no fragile cross-store 2PC). Cross-mount references use read-only `ObjRef` links; repo-wide multi-mount sweeps acquire locks strictly in canonical lexicographic `mount_id` order under an upgraded `check_lock_ordering()` AST ratchet.
6. **Local-First Trust Anchor & Monotonic Hardening:** `evaluate_extension_trust()` (`framework/cns_extensions.py:521-709`) and `verify_repo_privacy_pin()` (`framework/cns_privacy.py:2295`) ALWAYS resolve strictly from local `~/.cns` and local `repo_root` configuration before any external storage/privacy/validation plugin is imported. Plugins may only tighten security, privacy, and validation denials—never weaken Core invariants.

---

## Architecture Overview

```mermaid
flowchart TB
    subgraph Surfaces["Unified SwarmCNS Control Plane"]
        CLI["CLI (framework/epic.py)"]
        MCP["MCP stdio & HTTP (cns_mcp.py / cns_mcp_http.py)"]
        DASH["14-Locale Dashboard (cns_site.py / streams.py)"]
        META["MetaSwarm & Board (cns_orchestrator.py / cns_board.py)"]
    end

    subgraph SPI["Substrate SPI Core (Zero-Overhead git_plain Fast Path)"]
        REG["StoreRegistry + ViewerContext(visible: frozenset[ScopeId])"]
        ASP["ArtifactStoreProvider (Readable | Redacted | Locked, ObjRef, CAS)"]
        LP["LeaseProvider + SnapshotProvider + ChangeSetProvider"]
        RSP["RecallShardProvider (Per-Scope FTS5 / :memory: / OpaqueShardStore)"]
        PGP["PrivacyGateProvider + ValidateProvider (0|1|2|3 + Coverage)"]
    end

    subgraph Adapters["Zero-Dep Core Adapters & Trusted Entry-Point Plugins"]
        GP["git_plain (Default, 0 overhead)"]
        CG["companion_git (Mounted external Git repo)"]
        SL["sqlite_local (3-DB WAL: state/leases/board)"]
        EXT["External Plugins (swarmcns.plugins / cns_extensions)"]
    end

    CLI & MCP & DASH & META --> REG
    REG --> ASP & LP & RSP & PGP
    ASP & LP & RSP & PGP --> GP & CG & SL & EXT
```

---

## Crucible Round-2 Cross-Examination Resolutions

| Tension | Root Seam (`path:line`) | Converged Resolution |
| :--- | :--- | :--- |
| **T1 — Canonical `ObjRef` & Multi-Mount Claims** | `epic.py:2173-2189`, `epic.py:7916,8914-9020`, `cns_ambient.py:351-356,515`, `scripts/check_cns_invariants.py:474-555` | One canonical URI `cns://<backend>/<mount>/<logical_key>` across all 5 SPIs. Enforce **Single-Authoritative-Mount-Per-Epic**, sequential or centralized lexicographic `acquire_multi_mount_mutexes()` ordering for multi-mount sweeps, 2-phase `claim_intent` + compensating rollback, and literal-`scope=` + same-kind `epic_lock` nesting enforcement in `check_lock_ordering()`. |
| **T2 — `sqlite_local` 50-Agent Contention & Py 3.10 `:memory:` SLA** | `cns_recall.py:878-895`, `cns_recall.py:6588`, `pyproject.toml:12` (`>=3.10`) | Split `sqlite_local` into 3 WAL DBs per mount (`state.sqlite`, `leases.sqlite`, `board.sqlite`, `busy_timeout=5000` + bounded jittered retry) matching POSIX lock-domain sharding, using universal `CAST(strftime('%s', 'now') AS INTEGER)` in SQLite. For `:memory:`/`OpaqueShardStore`: use `sqlite3.Connection.serialize()`/`deserialize()` on Python 3.11+, and a `gzip`-compressed canonical row-bundle with lazy FTS5 build (never raw `iterdump()`, which breaks FTS5 shadow tables) on Python 3.10. |
| **T3 — Exit Code `3`, `preflight` Exit `2`, Cardinality & Incomparable Hebbian** | `cns_plan_gate.py:70-75`, `cns_preflight.py:199`, `cns_proof.py:5206-5210`, `cns_recall.py:363-393,4943-5249,6923-6965` | Scope `EXIT_INCOMPLETE = 3` strictly to read-evaluation gates (`validate`, `preflight`, `check-pr`) with precedence `2 > 1 > 3 > 0` and JSON `"verdict"` + `"coverage"`. Default `Coverage.locked_skipped_artifacts = None` (zero cardinality side-channel). `epic_index` counts only visible-scope cards. Joint queries/follow-ups spanning incomparable mounts return `deny_cross_scope_incomparable` (including `caller_scope`), and cross-shard exposure consumption tombstones strictly in `target_scope`. *(Open owner decision: keep `preflight` hard blocks at `2` vs unify to `1`.)* |
| **T4 — Plugin Hooks, Trust Bootstrap & Startup Import Leaks** | `cns_extensions.py:74-86,521-709`, `epic.py:19920,20913,22395-22425,22461`, `cns_housekeep.py:17`, `cns_mcp.py:38-213,10446`, `cns_privacy.py:2295` | `EXTENSION_API_VERSION = "1.1"`, dual-discover `"swarmcns.plugins"` (canonical) + `"cns_extensions"` (fallback), add 5 SPI hooks with monotonic-hardening wrappers. Trust anchor resolves solely from local `~/.cns` + local `repo_root` before importing plugins. Fix all 3 live `build_parser()` startup leaks (`epic.py:20913` unconditional `import cns_mcp`, `cns_housekeep.py:17` top-level `sqlite3`, and `epic.py:22414-22425` unconditional `entry_points()` scan via optional `_argv` param). |
| **T5 — `refs/cns/*` Dual-Read & Stale-Lock `LockKind`** | `cns_remote_leases.py:52`, `cns_rewind.py:88`, `cns_worktree.py:100`, `cns_doctor.py:2508` | Migrate `refs/eos/leases`, `refs/eos/pre-claim`, and `refs/eos/pre-decision` to write `refs/cns/*` + dual-read `refs/eos/*` (preserving `cns_board.py:76-78` multi-user sync compat). Dispatch `doctor --fix-stale-locks` strictly by `LockKind` (`os_lockfile` vs `ttl_lease`): never unlink or steal active TTL leases. |

---

## Stage 1 — SPI Core, Default `git_plain`, Plugin Discovery & AST/Formal Core (`G1-SPI-CORE`)

### §1 — Core Storage SPI: `ObjRef`, `ScopeId`, `ViewerContext`, 3-State `ReadResult` & `StoreRegistry` (`S1-01`)

#### Architecture & Contracts (`framework/cns_storage.py`)
1. **Canonical `ObjRef` URI (`cns://<backend>/<mount>/<logical_key>`):**
   - Frozen dataclass `ObjRef(backend: str, mount: str, logical_key: str)`:
     - `backend` and `mount` match `^[a-z0-9][a-z0-9._-]{0,63}$` (default local repo: `backend="git_plain"`, `mount="default"`).
     - `logical_key` matches normalized POSIX/entity key `^[A-Za-z0-9._/-]+$`, rejecting `..`, `\`, `\x00`, whitespace, leading `/`, and symlink traversal. Supports both repo-relative file keys (`specs/EPIC_001/_cns/work/S1-01.md`) and entity keys (`cards/S1-01`, `rows/<table>/<pk>`).
   - **Bidirectional `Path <-> ObjRef` Shim (`StoreRegistry`):**
     - `StoreRegistry.to_ref(path_or_uri, *, repo_root) -> ObjRef` maps `_cns/...` and legacy `_eos/...` (`framework/cns_config.py:99-174`, `framework/epic.py:2145-2189`) to `cns://git_plain/default/<norm_rel_key>`, preserving `_eos` dual-read on existing artifacts and canonical `_cns` on new writes.
     - `StoreRegistry.to_local_path(ref) -> Path | None` returns a confined `Path` **strictly** when `provider.capabilities().posix_path_backed is True` (`git_plain`, `companion_git`). For non-POSIX backends (`sqlite_local`, cloud DBs), it returns `None` and **never** fabricates `/tmp` or fake filesystem paths.
2. **Typed 3-State Reads (`ReadResult`):**
   - `ReadResult = Readable | Redacted | Locked`:
     - `Readable(ref: ObjRef, content: bytes | str, meta: ArtifactMeta, version_token: str, content_hash: str, scope_id: ScopeId, encoding: str = "utf-8", legacy_path: Path | None = None)`
     - `Redacted(ref: ObjRef, scope_id: ScopeId, summary_meta: Mapping[str, Any], reason: str)`
     - `Locked(ref: ObjRef, scope_id: ScopeId, reason: str, unlock_hint: str | None = None)`
   - **Why `""` coercion is forbidden:** Coercing `Locked`/`Redacted` to `""` silently corrupts `epic.parse_card()` (`framework/epic.py:2438-2449`, producing fake `"no YAML front matter"` parse errors across `load_cards()` `:2452-2463`, `cns_mcp.py:2048,5821`, `cns_site.py:1139,3203,6053`), silently drops `load_decisions()` (`epic.py:2547-2551`), poisons `streams._safe_read_text()` (`streams.py:777-796`), and corrupts `cns_card_lifecycle.py:403-418` and `cns_recall.py:1577,1840,1997`.
   - `Card` gains `ref: ObjRef`, `path: Path | None`, and `read_state: Literal["readable", "redacted", "locked"]`. Callers must exhaustively match `ReadResult` or invoke `unwrap_readable(res)` which raises fail-closed `ArtifactLockedError` / `ArtifactRedactedError`.
3. **Multi-Scope `ScopeId` & `ViewerContext`:**
   - `ScopeId`: validated canonical ASCII `^[a-z0-9][a-z0-9._:-]{0,63}$` (`"public"`, `"repo_private"`, `"local_private"`, `"mount:<id>"`, `"tenant:<id>"`, `"stream:<id>"`); unknown values fail closed to `"local_private"`.
   - `ViewerContext`: frozen `(viewer_id: str, visible: frozenset[ScopeId], is_static_export: bool, multi_user: bool, viewer_clearance_hash: str)` where `viewer_clearance_hash = sha256("|".join(sorted(visible)) + f"|static={int(is_static_export)}").hexdigest()[:16]`.
4. **`ArtifactStoreProvider` Protocol & `StoreCapabilities`:**
   - `StoreCapabilities(backend_id, posix_path_backed, supports_cas, supports_append_log, supports_blobs, supports_worktrees, supports_git_history, supports_locking, allow_plaintext_disk_index, max_artifact_bytes)`.
   - Methods: `capabilities()`, `read(ref, *, viewer, max_bytes=None) -> ReadResult`, `stat(ref, *, viewer)`, `list_refs(prefix, *, viewer, recursive=True) -> list[ArtifactEntry]`, `write_cas(ref, content, *, expected_version, scope_id, mode=None, actor="") -> WriteResult` (replacing `_atomic.py:127-176`; raises `VersionConflictError` on CAS mismatch; explicit `CREATE_IF_ABSENT` vs `UNCONDITIONAL` sentinels), `append_record(ref, entry, *, idempotency_key=None, scope_id) -> AppendResult` (covering `DECISIONS.md` at `epic.py:16489-16530`, `## History` at `epic.py:6318-6348`, `.cns-board/events.jsonl` at `cns_board.py:1182-1224`, `messages.jsonl` at `cns_board.py:743,1466`), `transition_bucket(src_ref, dst_ref, updated_content, *, expected_src_version, scope_id)` (atomic archive/trash move replacing `cns_card_lifecycle.py:420-450`), `read_blob()` / `write_blob()`.
   - **Zero-Deletion Invariant:** No generic `delete()`/`unlink()` method exists on `ArtifactStoreProvider`; only `transition_bucket` -> `trash` and human-gated `purge_trashed_only()` enforced through `evaluate_card_archive_trash_gate()` (`framework/cns_card_lifecycle.py:122`).

   - **Incremental Module Registration (`scripts/check_cns_invariants.py:5483-5488`):** Every card introducing a new `framework/cns_*.py` module (`S1-01`, `S1-02`, `S2-01`, `S2-02`, `S2-03`, `S3-02`, `S3-05`, `S4-01`) registers that module in `docs/PLATFORM_ARCHITECTURE_MAP.md` in the same card so `check_v1100_release_doc_and_formal_guards` remains green at every stage gate.

---

### §2 — Default `git_plain` Reference Adapter & Zero-Overhead CLI Startup Fix (`S1-02`)

#### `GitPlainStore` (`framework/cns_storage_git.py`)
- Wraps `framework/_atomic.py`, `cns_config.resolve_epic_meta_dir()` (`_cns/` + `_eos/` dual-read), and `_confined_card_path()` (`framework/epic.py:328`).
- Computes content-hashed CAS tokens `version_token = f"{mtime_ns}:{size}:{sha256[:16]}"` so coarse filesystem mtime granularity never masks concurrent edits.
- Fast-path singleton in `StoreRegistry.for_repo(repo_root)`: when `repo_cfg.get("storage")` has no mounts/non-default backends and no storage plugins are active, returns `GitPlainStore(repo_root)` in `O(1)` with **zero** `sqlite3` imports, **zero** `entry_points()` scans, and **zero** extra locks or syscalls.

#### Fixing Pre-Existing Zero-Overhead Startup Leaks
Live inspection confirmed **three** unconditional startup leaks inside `epic.build_parser()` (`framework/epic.py:19920, 20913, 22395-22425, 22461`):
1. `framework/epic.py:20913` unconditionally executes `import cns_mcp as _eos_mcp_cli` (`11,358` LOC) solely to read `VALID_MCP_PROFILES` (`:20927, 20936`) and `VALID_MCP_CLIENTS` (`:20945`)—pulling in 32 sibling modules (`cns_mcp.py:38-213`, including `cns_housekeep` `:158` and `cns_extensions` `:208` -> `importlib.metadata`) and eagerly building all 86 `TOOL_REGISTRY` schemas (`cns_mcp.py:10446`) on every `status`/`ready`/`claim` call. **Fix:** Move static `VALID_MCP_PROFILES` / `VALID_MCP_CLIENTS` constants into `cns_config.py` / `cns_clients.py` and lazy-import `cns_mcp` strictly when `args.cmd == "mcp"` executes.
2. `framework/epic.py:22396` unconditionally executes `import cns_housekeep`, which runs top-level `import sqlite3` (`framework/cns_housekeep.py:17`) on every CLI invocation (`status`, `claim`, `ready`). **Fix:** Move `import sqlite3` inside the DB-reading function (`cns_housekeep.py:501-530`) and audit `cns_finops_parsers.py` to confirm zero startup `sqlite3` leaks.
3. `framework/epic.py:22414-22425` unconditionally imports `cns_extensions` (top-level `import importlib.metadata` at `framework/cns_extensions.py:32`) and calls `has_installed_extensions()` -> `importlib.metadata.entry_points()` (`:385-432`). **Fix:** Add optional `_argv: list[str] | None = None` to `build_parser()` (`epic.py:19920`, passed from `main()` at `:22461`) and skip `cns_extensions` import + `entry_points()` scan whenever `_argv` targets a known built-in subcommand (without `--help`/`-h`), `_PROGRAMMATIC_EXTENSIONS` is empty, and local repo config declares neither `storage.mounts`/`storage.backends` nor `extensions.enabled: true`—keeping existing tests calling `build_parser()` with `_argv is None` (`tests/test_extensions_and_core_mcp_v21.py:587`) 100% compatible.

---

### §3 — Plugin Entry-Point Discovery & Local-First Trust Anchor (`S1-03`)

- Upgrade `framework/cns_extensions.py`:
  - Bump `EXTENSION_API_VERSION = "1.1"` (`:74`, retaining `EXTENSION_API_MAJOR = 1` backwards compatibility at `:363-374`).
  - Dual-discover canonical entry-point group `"swarmcns.plugins"` alongside legacy `"cns_extensions"` (`:76`), deduplicating by `(package_name, name)` with `"swarmcns.plugins"` winning.
  - Extend `VALID_EXTENSION_HOOKS` (`:79-86`) with 5 substrate SPI hooks:
    - `register_storage_backends`
    - `register_lease_providers`
    - `register_recall_shard_providers`
    - `register_privacy_gate_providers`
    - `register_validate_providers`
  - **Local-First Trust Bootstrap:** `evaluate_extension_trust()` (`:521-709` — rejecting in-repo origins `:500`, enforcing `public` posture allowlists `:662-681`, multi-user sandbox `:629-652`, and `verify_repo_security` `:683-702`) and `verify_repo_privacy_pin()` (`framework/cns_privacy.py:2295`) MUST resolve exclusively from local `~/.cns` and local `repo_root` configuration **before** importing or instantiating any external storage/privacy/validation plugin.
  - **Monotonic-Hardening Wrappers:** Mirror `run_intake_route_hooks()` (`:1406-1497`) and `run_governance_check_hooks()` (`:1500-1570`) so `PrivacyGateProvider` and `ValidateProvider` plugins execute post-core and can strictly tighten scope classification, redaction, or denial—never weaken Core denials or `_LAYER0_NON_EXCEPTABLE_RULES` (`cns_privacy.py:149-166`).

---

### §4 — Persistence-Sink & Lock-Ordering AST Ratchets, Zero-Overhead CI Gate & Core Lean 4 Proofs (`S1-04`)

#### Measured Live IO Footprint (Baseline for Incremental Migration)
| Tier | Modules | LOC | `Path` IO | `_atomic` | `sqlite3.connect` | `os` IO | `shutil` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **7 Core Hubs** (`epic.py`, `cns_site.py`, `cns_doctor.py`, `streams.py`, `cns_recall.py`, `cns_privacy.py`, `cns_mcp.py`) | 7 | 77,860 | 1,048 | 74 | 4 | 23 | 3 |
| **Config/Core Support** (`cns_config.py`, `_atomic.py`, `cns_extensions.py`) | 3 | 9,325 | 91 | 1 | 0 | 0 | 0 |
| **76 Peripheral Modules** (top: `cns_board.py` 162, `cns_init.py` 113, `cns_autopilot_kernel.py` 103, `cns_trust.py` 89, `cns_worktree.py` 73) | 76 | 171,987 | 2,318 | 145 | 2 | 57 | 17 |

#### New CI AST Ratchets (`scripts/check_cns_invariants.py`)
1. **`check_storage_spi_persistence_ratchet()`:**
   - Flags raw file IO (`open`, `Path.read_text/write_text/read_bytes/write_bytes/open/unlink/rmdir`, `os.open/replace/rename/unlink/remove`, `shutil.rmtree/move/copy*`) and direct `_atomic.atomic_write_*` calls outside `_atomic.py`, `cns_storage_git.py`, `cns_config.py` (pre-store bootstrap), and a monotonic `_LEGACY_RAW_IO_DEBT: dict[str, int]` / `_LEGACY_ATOMIC_DEBT: dict[str, int]` ceiling table (CI fails if any unmigrated file's count increases or any new file bypasses `ArtifactStoreProvider`).
   - Flags `sqlite3.connect` outside approved shard/store/telemetry modules (`cns_storage_sqlite.py`, `cns_recall.py`, `cns_recall_shards.py`, `cns_housekeep.py:503`, `cns_finops_parsers.py:3640`) and bans top-level `import sqlite3` in CLI-startup modules (`epic.py`, `cns_housekeep.py`).
   - Flags unkeyed cache dicts in `streams.py:240-244` and `cns_site.py:6804-6807` if indexed purely by `str(path)` or `"lite"`/`"full"` without viewer/scope + mount keys.
2. **Upgraded `check_lock_ordering()` (`scripts/check_cns_invariants.py:474-555`):**
   - Inspects `acquire_mutex(..., scope="<literal>")` (both positional and keyword `scope` arguments) alongside `epic_lock`/`board_lock`/`chain_lock`/`followon_lock`/`worktree_lineage_lock`/`_repo_claim_lock`/`_guard_lock`.
   - **Fails CI on any non-literal/dynamic `scope` argument** (`not isinstance(node, ast.Constant)`) AND closes the same-kind blind spot at `:542` (`prev != lk`) by rejecting all nested `epic_lock` / `acquire_mutex(..., scope="epic")` `with`-blocks. Multi-mount sweeps must either lock sequentially per mount or call one centralized `ExitStack` helper `acquire_multi_mount_mutexes(sorted_mounts, ...)` that asserts strict monotonic lexicographic `mount_id` ordering at runtime.
3. **Zero-Overhead Subprocess CI Gate (`tests/test_storage_spi_zero_overhead.py`):**
   - Verifies `"sqlite3" not in sys.modules` and monkeypatched `importlib.metadata.entry_points` call count `== 0` when running `epic.py status`, `ready`, and `claim` against `examples/EPIC_001_DEM`.
4. **Stage-1 Lean 4 `decide` Matrices (`0 sorry`, `0 axiom`, extending `78 -> 80` modules; registered in `formal/lean/CnsFormal.lean` & `scripts/export_cns_tables_to_lean.py`):**
   - `formal/lean/CnsFormal/SpiPluginMonotonicGateMatrix.lean` (`2^8 = 256` states): proves plugins cannot weaken core deny verdicts, in-repo plugins are always rejected, unallowlisted plugins under `public` posture are rejected, and `HUMAN_ONLY_ESCAPE_TOOLS` can never be registered.
   - `formal/lean/CnsFormal/MultiScopeVisibilityMatrix.lean` (`160` states: `ScopeTier × ViewerClearance × TargetScope × Op(read|bm25|hebbian|cross_ref|export) × bridgeGrant`): proves invisible scopes are never readable, zero cross-scope Hebbian bleed (`deny_cross_scope_incomparable`), and strict downward `PRIV-06` lattice admissibility.

---

## Stage 2 — Concurrency/Lease SPI, `companion_git`, `sqlite_local` & Core Hub Wave 1 (`G2-LEASES-ADAPTERS`)

### §5 — `LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, `LockKind` & `refs/cns/*` Alignment (`S2-01`)

#### `LeaseProvider` Protocol (`framework/cns_storage_leases.py`)
- `capabilities() -> LeaseCapabilities(supports_fencing_tokens, supports_ttl, supports_remote_cas, authoritative_clock: Literal["local_monotonic", "db_server", "none"], lock_granularity: Literal["file", "ref", "row", "global_db"])`
- **Short-lived critical-section mutexes:** `acquire_mutex(mount_id, scope: Literal["epic", "board", "chain", "followon", "worktree_lineage", "guard", "repo_claim"], *, key, shared=False) -> ContextManager[MutexHandle]`. On `git_plain`, delegates directly to zero-overhead POSIX `flock` (`epic.py:1567`, `cns_board.py:795`).
- **Long-lived fenced leases:** `acquire(resource, *, holder, ttl_s, expected_epoch=None, expected_token=None)`, `renew(resource, *, holder, fencing_token, ttl_s)`, `release(resource, *, holder, fencing_token)`, `inspect(resource)`, `revoke(resource, *, actor, actor_kind, reason)` (human-only; bumps `fencing_token = prev + 1`, sets `status="revoked"`), and `fence_check(resource, *, holder, fencing_token, claim_epoch=None) -> FenceVerdict` (fail-closed).

#### Non-Git Generalizations of Git-Coupled Subsystems
| Subsystem | Live Git Coupling (`path:line`) | SPI Abstraction & Non-Git Behavior |
| :--- | :--- | :--- |
| **Worktrees** (`cns_worktree.py`) | `resolve_git_common_dir` (`:269`), `discover_worktrees` (`:1100`), `spawn_worktree` (`:2000`), `verify_branch_merged` (`:2377`), `epic.py:7980` | `WorkspaceCapabilities(supports_worktrees, supports_branches, supports_signed_commits)`. Non-Git mounts return `supports_worktrees=False`: discovery returns `[]`; explicit `--worktree auto` / `spawn_worktree` fails closed with `UnsupportedCapabilityError` (never silently falls back). |
| **Rewind / Undo** (`cns_rewind.py`) | `PRE_CLAIM_REF_PREFIX` (`:88`), `stamp_pre_claim_ref` (`:394`), `reset_worktree_to_pre_claim` (`:1303`), `compute_secret_safe_diffstat` (`:611`), `cns_diff.py:465-511` | **`SnapshotProvider`:** `stamp_pre_claim`, `resolve_snapshot`, `diff_since_snapshot`, `restore_snapshot`. Git backends keep `refs/cns/pre-claim/...` + `0o600` manifest; DB/FS backends store immutable `pre_claim_snapshots(card_uid, claim_epoch, state_blob_json, content_sha256)` rows, compute count-only field diffstats, restore atomically, and preserve `0o600` secret-safe Negative Memory (`cns_rewind.py:1037-1050`). |
| **PR Proof & Diff** (`cns_proof.py`, `cns_diff.py`) | `collect_git_diff_paths` (`:675`), `_collect_git_diff_line_count` (`:747`), `compute_owned_files_sha256` (`:1224`), `_check_git_head_drift` (`:1370`), `_resolve_approved_base_commit` (`:4131-4242`) | **`ChangeSetProvider`:** `is_available`, `resolve_base_revision`, `changed_refs -> list[ObjRef]`, `diff_line_count`, `read_blob`, `is_ancestor`, `compute_owned_digest`, `load_base_policy`. Generalizes `owns_paths` -> `owns_refs`, `Git HEAD` -> `head_revision`, `Owned Files SHA-256` -> `Owned Refs SHA-256`. Git silos run unchanged `git` plumbing; DB silos compute canonical SHA-256 over owned rows at `head_revision` and verify monotonic ancestry via the revision ledger. |
| **Ambient, Guard & MetaSwarm** (`cns_ambient.py`, `cns_guard.py`, `cns_orchestrator.py`) | `cns_ambient.py:351-356,515`, `cns_guard.py:2002`, `cns_orchestrator.py:2592,3230,3633` | Overlap matching (`paths_overlap`) scopes strictly within equal `(backend, mount_id)` so identical relative keys on separate mounts never false-collide. `adjudicate_conflict` calls `ChangeSetProvider.blast_radius()` when no Git worktree exists; DB/FS mounts enforce pre-mutation `fence_check` + `owns_refs` hooks in place of Git `pre-commit`. |

#### `refs/cns/*` Dual-Read & `LockKind` Stale-Lock Recovery
- Migrate `LEASE_REF_PREFIX` (`framework/cns_remote_leases.py:52`), `PRE_CLAIM_REF_PREFIX` (`framework/cns_rewind.py:88`), and `PRE_DECISION_REF_PREFIX` (`framework/cns_worktree.py:100`) to write `refs/cns/*` and dual-read legacy `refs/eos/*` (leaving `cns_board.py:76-78` `refs/eos/board|users|control` dual-read compatibility explicitly preserved).
- Partition `doctor --fix-stale-locks` (`framework/cns_doctor.py:2508`) strictly by `LockKind`: `os_lockfile` runs existing `evaluate_stale_lock_gate()` (`O_NOFOLLOW` + inode + `>=120s`, `CnsStaleLockRace.tla`), while `ttl_lease` (SQLite/DB/remote Git CAS) is **never** unlinked or stolen—active leases require human-only `LeaseProvider.revoke(reason=...)` (`cns_remote_leases.py:1293`).

---

### §6 — `companion_git` Reference Adapter, Single-Mount Epics & 2-Phase `claim_intent` (`S2-02`)

- Implement `framework/cns_storage_companion_git.py` (`cns://companion_git/<mount_id>/<logical_key>`):
  - Mounts an external Git repository at a configured local path, keyed by `realpath(--git-common-dir)` (`cns_worktree.py:269`).
  - Rejects mount paths overlapping `primary_repo_root` (unless explicitly disjoint) and blocks symlinks escaping mount boundaries.
  - Invokes `git -C <mount_root>` with stripped `GIT_DIR` / `GIT_WORK_TREE` / `GIT_INDEX_FILE` env vars so primary-repo dirty state or refs never bleed into mounted repos.
- Enforce **Single-Authoritative-Mount-Per-Epic** (cards, `DECISIONS.md`, `STATE.md`, `claim_epoch`, and snapshots belong to one mount; cross-mount links use `ObjRef`/`depends_on_repo:`).
- Enforce canonical **lexicographic `mount_id` acquisition order** for multi-mount repo sweeps (locking sequentially per mount or via the centralized `ExitStack` helper `acquire_multi_mount_mutexes(sorted_mounts, ...)` with runtime monotonic `mount_id` assertion), and wrap `claim_card` (`framework/epic.py:7916`, post-write spawn/presence tail `:8914-9020`) with a 2-phase `claim_intent` (acquiring `LeaseProvider` TTL lease before mutating `claim_epoch`, with compensating rollback via `_rollback_claimed_card` at `epic.py:7628` if worktree spawn or presence fails).

---

### §7 — `sqlite_local` Zero-Dependency Reference Adapter (`S2-03`)

- Implement `framework/cns_storage_sqlite.py` using pure Python stdlib `sqlite3` (`posix_path_backed=False`, `supports_worktrees=False`) to prove the full non-Git SPI end-to-end with zero third-party packages.
- **3-DB WAL Split per Mount** (under `.cns-local/mounts/<mount_id>/`, mode `0o600` + `O_NOFOLLOW` symlink checks on `.sqlite`, `-wal`, and `-shm` matching `cns_recall.py:878-895`):
  1. `state.sqlite`: `artifacts(mount_id, logical_key, scope_id, bucket, content BLOB, content_hash, version_seq INTEGER, version_token, meta_json, updated_at, PRIMARY KEY(mount_id, logical_key))`, `append_log(..., seq INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key, UNIQUE(mount_id, logical_key, idempotency_key))`, `blobs(...)`, `pre_claim_snapshots(...)`, `revision_ledger(...)`.
  2. `leases.sqlite`: `cns_leases(mount_id, resource_id, scope_id, holder, fencing_token INTEGER, claim_epoch INTEGER, lease_ttl_s INTEGER, expires_at_epoch INTEGER, status, updated_at, PRIMARY KEY(mount_id, resource_id))` using atomic CAS updates evaluated strictly against SQLite's universal `CAST(strftime('%s', 'now') AS INTEGER)` (compatible with SQLite `< 3.38` on Python 3.10, never trusting caller-supplied timestamps; distinguishing embedded local SQL wall-clock + `MaxClockSkew` margin in `LeaseCapabilities.authoritative_clock = "local_monotonic"` from true remote `"db_server"` clocks such as Postgres `EXTRACT(EPOCH FROM NOW())`).
  3. `board.sqlite`: `board_events(...)`, `board_messages(...)`, `sentinels(...)`, `followons(...)` partitioned by `scope_id`.
- Connection hardening: `conn.enable_load_extension(False)`, `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;`, short transactions (zero subprocesses/external IO held inside `BEGIN IMMEDIATE`), and bounded jittered retry (`<= 4` attempts, `25–150ms`) so 20–50 concurrent swarm agents sustain high throughput without `SQLITE_BUSY` storms.

---

### §8 — Core Hub Wave 1 Migration & Formal Multi-Mount Lease/Lock Verification (`S2-04`)

- **Hub Wave 1 Migration:** Route read/write/lifecycle paths in `framework/epic.py` (`parse_card`, `load_cards`, `load_decisions`, card/decision/history writes), `framework/streams.py` (`_safe_read_text`, `_load_cards_cached`, `_load_decisions_cached`, `_build_spec_doc_cached`), `framework/cns_card_lifecycle.py` (`transition_bucket`), and `framework/cns_doctor.py` through `ArtifactStoreProvider` + `LeaseProvider` while shrinking `_LEGACY_RAW_IO_DEBT` in `scripts/check_cns_invariants.py`.
- **Formal Verification Targets (`13 -> 14` TLA+ models; `80 -> 81` Lean 4 modules):**
  - **TLA+:** `formal/tla/CnsMultiMountLeaseFencing.tla` (`Models: framework/cns_storage_leases.py`, `Mounts={"M1","M2"}`, `Workers={"w1","w2"}`, `MaxEpoch=3`, `MaxClockSkew=1`, `AllowBuggyRace`) with `CnsMultiMountLeaseFencing_Fixed.cfg` (PASS) and `CnsMultiMountLeaseFencing_Buggy.cfg` (expected invariant failure). Invariants: `InvNoCrossMountDeadlock`, `InvSingleActiveFencedWriter`, `InvNoSplitBrainClaimIntent`, `InvNoClockSkewEarlySteal`.
  - **Lean 4:** `formal/lean/CnsFormal/MultiMountLeaseGateMatrix.lean` (`2^8 = 256` states -> `LeaseGateDecision`, `decide`, `0 sorry`): proves revoked/stale `fencing_token`, expired TTL, non-human revoke attempts, and out-of-order cross-mount lock acquisitions are always denied.

---

## Stage 3 — `RecallShardProvider`, Multi-Scope GraphRAG/Hebbian & Viewer-Keyed Caches (`G3-RECALL-ISOLATION`)

### §9 — Replace Binary `exclude_private` with Multi-Scope `ScopeId` & `ViewerContext` (`S3-01`)

- Replace hardcoded binary `exclude_private: bool` / `is_private: 0|1` / `include_private` across all audited seams:
  - `framework/cns_recall.py` (`evaluate_recall_visibility_gate` `:301-317`, `query_recall` `:3994-4927`, `confirm_hebbian_followup` `:4943-5249`, `_card_filter_sql` `:6510`, `search_cards_index` `:6588`, `get_today_activity` `:6746`, `list_epics_index` `:6889`, and `_load_results_ledger_entries_safe` / `_compute_doc_salience` `:3269-3401` so `results_ledger` salience is scope-partitioned rather than binary `entry.get("is_private")` at `:3343`).
  - `framework/streams.py` (`:30, 1455, 1501, 2534, 4518, 4666`), `framework/cns_site.py` (`:1667, 1939, 2346, 2736, 6773`, plus per-request `?exclude_private=1` route query filters at `:9167, 9191, 9217, 9753`), `framework/cns_mcp.py` (`:762-784, 1673-1730, 2510-2546`), `framework/cns_replay.py` (`:35, 865, 906`), `framework/cns_backlog.py` (`:1045, 1301, 1332, 1650-1680`), and callers `cns_housekeep.py:562` + `epic.py:25217,25226,25265`.
- **Strict Backwards-Compatibility Bridge:**
  - `is_static_export=True` ALWAYS clamps to `visible = frozenset({"public"})`.
  - `exclude_private=True` maps deterministically to `visible = frozenset({"public"})` (preserving `cns_recall.py:1500` parity where `repo_private` is excluded).
  - `exclude_private=False` on solo local CLI with no extra mounts maps to `frozenset({"public", "repo_private", "local_private"})`. Explicit `--scopes s1,s2` intersects with caller clearance (never widens).

---

### §10 — `RecallShardProvider` Per-Scope FTS5 Shards, BM25 Noninterference & `:memory:` / `OpaqueShardStore` (`S3-02`)

- **Why Shared FTS5 Leaks:** SQLite FTS5 `bm25()` computes `IDF(t)` and `dl / avgdl` over global index statistics (`N`, `df(t)`, `avgdl`)—not filtered by `WHERE scope_id IN (...)`. Adding or editing a document in a hidden scope perturbs exact BM25 scores and `max_pos_bm25` normalization (`cns_recall.py:4276,4356`) for `public` queries.
- **Per-Scope Shard Architecture (`RecallShardProvider`):**
  - Maintain one strictly isolated SQLite shard per `ScopeId` (`.cns-local/recall_shards/<scope_hash>.sqlite` `0o600` + `O_NOFOLLOW`, OR `:memory:`, OR opaque shard blob) containing ONLY artifacts with `doc.scope_id == scope_id` (`docs`, `doc_meta`, `fts_docs`, `doc_chunks`, `doc_vectors`, `card_index`, `epic_index`, `card_fts`, `shard_edges`, `edge_reinforcement`, `recall_recent_exposures`, `shard_meta`).
  - Query only `visible_shards = [s for s in sorted(viewer.visible) if provider.is_unlocked(s)]`; locked/unlisted scopes are **never opened**.
  - Fuse per-shard rankings via **scope-invariant RRF** (`1 / (DEFAULT_RRF_K + rank_in_shard_s)` with deterministic tie-break `(-score, -updated_epoch, doc_id)`), guaranteeing bit-for-bit noninterference with respect to any mutation in `s' not in visible`.
  - `epic_index` (`cns_recall.py:5555, 6923-6965`) inside shard `s` counts ONLY cards with `scope_id == s`; cross-scope epic totals sum strictly over `visible` shards at query time (zero hidden-card count side-channel).
- **Ephemeral `:memory:` & `OpaqueShardStore` Persistence (Python 3.10+ Compatible):**
  - Protocol: `open_shard(scope_id, *, mode: Literal["disk", "memory", "opaque"])`, `flush(scope_id)`, `close(scope_id)`, `purge(scope_id)`.
  - When a backend sets `capabilities().allow_plaintext_disk_index == False`, shards open strictly in `:memory:` and persist via backend-supplied `OpaqueShardStore.save_shard_bytes()` / `load_shard_bytes()` (zero crypto libraries in Core):
    - **Python 3.11+ fast path (`hasattr(conn, "deserialize")`):** native `conn.serialize()` / `conn.deserialize()` (`<5ms` binary restore including FTS5 shadow tables).
    - **Python 3.10 fallback (`pyproject.toml:12`):** `gzip`-compressed canonical row-bundle restoring `docs`/`card_index`/`epic_index`/`shard_edges` directly (avoiding `iterdump()` FTS5 shadow-table collisions) and populating `card_fts`/`fts_docs` lazily **only** when a full-text `query` is non-empty so structured `cns find` stays `<100ms`, paired with optional warm `cns-mcp` residency.

---

### §11 — Cross-Silo Content-Hash Ingest, `PRIV-06` Lattice Edges & Per-Scope Hebbian Noninterference (`S3-03`)

- **Incremental Cross-Silo Ingest:** Replace POSIX-only `_compute_corpus_stat_signature()` (`cns_recall.py:2554`) with `ArtifactStoreProvider.list_refs(prefix, viewer=viewer)` delta comparison on `(ref, content_hash, version_token)`. Any deleted artifact, newly `Locked` artifact, or revoked scope is immediately tombstoned/evicted across all shard tables (and `purge(scope_id)` wipes revoked scopes).
- **Cross-Silo Edges & Backlink Non-Exposure (`PRIV-06` Lattice):**
  - Define partial order `(ScopeId, <=)`: `"public" < "repo_private" < "local_private"`, with `"mount:<id>"` / `"tenant:<id>"` incomparable unless explicitly ordered in local policy.
  - Edge `(u@s_u --rel--> v@s_v)` is materialized **only inside `s_u`'s shard** and is admissible only when `s_v <= s_u`. Lower or incomparable scope `s_v` NEVER materializes reverse edges (`cns_recall.py:3431-3434, 3814, 4521-4528`), and `_build_owns_paths_edges_bucketed()` (`:1612`) namespaces buckets by `(backend, mount)` so identical relative paths on separate mounts never create false cross-silo edges.
- **Per-Scope Hebbian Noninterference (`EPIC_049_HEB` Generalization):**
  - Partition `edge_reinforcement` and `recall_recent_exposures` (`cns_recall.py:773-809, 4700-4743, 4943-5249`) strictly inside each `ScopeId` shard.
  - Compute `target_scope = least_upper_bound(caller_scope, scope(src), scope(dst), scope(target), scope(bm25_candidates), scope(superseded_redirects), scope(touched_anchors))` (preserving `caller_is_private` noninterference at `cns_recall.py:4953, 5177` when `touched_anchors` is empty during `confirm_hebbian_followup()` and covering pre-truncation `query_recall()` candidates at `:4701-4708`).
  - If `target_scope` exists, is in `visible`, and is writable, write reinforcement strictly inside `target_scope`'s shard. When a follow-up confirms an exposure originally recorded in a lower shard (`target_scope > exposure_shard_scope`), record a single-use consumed-exposure tombstone strictly inside `target_scope`'s shard **without** executing `DELETE` on `exposure_shard_scope` (`cns_recall.py:5226`), preserving both single-use deduplication (`:4963`) and lower-shard immutability. If a query, follow-up, or bridge spans **incomparable** scopes (e.g., `mount:client_a` + `mount:client_b`), return `deny_cross_scope_incomparable` (zero writes to any shard), matching `MultiScopeVisibilityMatrix.lean`.

---

### §12 — Viewer-Keyed Caches, Dashboard ETags & Per-Token MCP HTTP Scope Enforcement (`S3-04`)

- **Fix Process-Global Cache & ETag Poisoning:**
  - Re-key `streams.py:240-244` (`_TEXT_CACHE`, `_SPEC_CACHE`, `_CARD_CACHE`, `_DECISIONS_CACHE`, `_EPIC_INGEST_CACHE`) and `snapshot_hash` (`streams.py:4381-4402`) by `(str(repo_root), mount_id, backend_id, frozenset(visible), viewer_clearance_hash)` + `version_token`.
  - Re-key `cns_site.py` `_RepoContext.cache` (`:6804-6807, 7094-7185`) by `(mode, viewer_clearance_hash)` and include `viewer_clearance_hash` in `/api/board` `sem_board_key` (`:8637-8658`) and existing `_etag_matches`/`_send_304` routes (`:8557` `/api/i18n/*`, `:8581-8585` `/api/snapshot.json`, `:8659-8663` `/api/board`), emitting `Vary: Authorization, X-CNS-Scopes` on all scope-filtered JSON/HTML responses and refusing `304 Not Modified` across distinct `viewer_clearance_hash`.
- **Per-Token `cns_mcp_http.py` `allowed_scopes` (`:351-624, 819-965`):**
  - Extend `0o600` `.cns-local/mcp_http_tokens.json` token records with `allowed_scopes: list[ScopeId]` (fail-closed default `["public"]` when absent).
  - Bind `allowed_scopes: frozenset[ScopeId]` into `McpHttpSessionStore` (`:819-899`), returning `403 session_forbidden` if token scopes narrow mid-session.
  - Pass `allowed_scopes` into canonical `CnsMcpServer` (retaining `EosMcpServer = CnsMcpServer` compatibility alias at `framework/cns_mcp.py:10471`): effective clearance is strictly the intersection `token_allowed_scopes & profile_ceiling & multi_user_ceiling & requested_scopes` (never escalates).

---

### §16 — Resolve Exported `source_id` Stamps for Freshness (`S3-05`, Promoted from `INB-20261218-001`)

- **Problem:** `format_source_id()` (`framework/cns_config.py:7303-7375`) stamps `<repo_id>@<short_sha>:<artifact_kind>[/<artifact_ref>]` across 6 repo-exiting export surfaces (`check-pr`, `brief`, `recall`, `digest`, `replay`, `site export-public`) and falls back to `nogit` outside Git (`:7355`), but downstream teams currently have no built-in CLI or MCP resolver to verify whether an exported stamp is still current.
- **Backend-Agnostic Freshness Resolution (`framework/cns_source_resolve.py`):**
  - Extend `format_source_id()` (`framework/cns_config.py:7303-7375`) to keep `<repo_id>@<short_sha>:<artifact>` unchanged on Git mounts and accept colon-free non-Git revision tokens (`rev-<n>`) from `ChangeSetProvider` on `sqlite_local` / DB mounts instead of bare `nogit` (avoiding any collision with the `<rev>:<artifact_kind>` delimiter).
  - Add **`cns resolve <source_id> [--json]`** CLI subcommand (`framework/epic.py`, lazy-importing `cns_source_resolve` strictly when `args.cmd == "resolve"`—never inside `build_parser()`) and offline read-only MCP tool **`cns_resolve_source_id`** (`openWorldHint: false`, honoring `ViewerContext` and per-token `allowed_scopes` in `CnsMcpServer`).
  - Synchronize MCP tool counts (`86 -> 87`: `44/44/2/20/85/87`, `82` offline / `5` outbound, `core=20` unchanged) across `server.json`, plugin manifests (`plugins/agent-plugin/`, `plugins/antigravity-swarmcns/`, `plugins/hermes-swarmcns/`), and the 12 MCP tool-count test files.
  - Resolve `<repo_id>@<rev>:<artifact_kind>[/<artifact_ref>]` through `StoreRegistry`, `ArtifactStoreProvider`, and `ChangeSetProvider` (`is_ancestor`, `changed_refs`, `compute_owned_digest`), returning a deterministic fail-closed freshness verdict:
    - `current` — underlying artifact/scope has zero mutations between `<rev>` and current `head_revision`.
    - `stale` — underlying artifact/scope changed since `<rev>` (returns current `<rev>` + count-only delta; zero raw diff leaks).
    - `superseded` — artifact/card was moved, archived, or superseded by a newer card or `DEC-*`.
    - `locked` / `unknown` — artifact/scope is outside `ViewerContext` or nonexistent (identical fail-closed response when caller lacks clearance so resolution never acts as a hidden-scope existence oracle).

---

## Stage 4 — `PrivacyGateProvider`/`ValidateProvider`, Board/MetaSwarm Isolation & Full E2E Gate (`G4-GOV-E2E`)

### §13 — `PrivacyGateProvider`, `ValidateProvider`, Tri-State Exit Codes & Touched-Scope Decidability (`S4-01`)

#### `PrivacyGateProvider` & `ValidateProvider` Protocols (`framework/cns_storage_governance.py`)
- **`PrivacyGateProvider`:** `classify_scope(ref_or_meta, policy) -> ScopeId`, `check_cross_scope_refs(source_scope, target_refs, lattice) -> list[CrossScopeFinding]`, `scrub_payload(payload, viewer_scopes, findings) -> Any`. Strictly monotonic-hardening over Core `cns_privacy.py` (`evaluate_card_privacy_gate` `:283`, `evaluate_visibility_exception_gate` `:313`, `_LAYER0_NON_EXCEPTABLE_RULES` `:149-166`).
- **Tri-State `ValidateProvider` Exit Codes & Precedence:**
  - Read-evaluation gates (`epic.py validate --strict`, `cns check-pr --strict`, `cns preflight`) emit structured JSON `"verdict": "PASS" | "FAIL" | "ERROR" | "INCOMPLETE"` + `"coverage": Coverage(...)`.
  - Exit codes on `validate --strict` and `check-pr --strict`: `0 = PASS | 1 = FAIL | 2 = usage/config/pin ERROR | 3 = INCOMPLETE`. Strict precedence: `2 > 1 > 3 > 0` (a visible `FAIL` NEVER downgrades to `3 = INCOMPLETE`). CI `if ! cns validate --strict` fails closed on `1`, `2`, and `3` unless an explicit policy flag (`--allow-incomplete-scopes`) is passed.
  - `cns_plan_gate.py:70-75` (`3 = EXIT_AWAITING_HUMAN`, `4 = EXIT_AWAITING_APPROVAL`, `5 = EXIT_GOVERNANCE_BLOCKED`) remains untouched; `EXIT_INCOMPLETE = 3` is scoped exclusively to validation/gate evaluators. *(Default for `cns_preflight.py:199`: preserve `2 = POLICY_BLOCK` for backwards compatibility and add `3 = INCOMPLETE`, subject to Project Owner ratification in Decision #1.)*
  - **`Coverage` Cardinality Non-Disclosure:** `Coverage(scanned_scopes, locked_skipped_scopes, scanned_artifacts, locked_skipped_artifacts: int | None, completeness_ratio)` defaults `locked_skipped_artifacts = None` (zero existence/count side-channel; exact integer emitted only under explicit local admin/debug opt-in).
- **Exact Touched-Scope Decidability (Boundary Closure $\text{Boundary}(T)$):**
  - Given cleared scopes $V$, locked scopes $L = \mathcal{S} \setminus V$, and touched targets $T$ (`selected_cards` + active peers in `cns_preflight.py:1139-1303`; `resolved_diff` + linked cards + `effective_protected_paths` in `cns_proof.py:4577-4622`), $\text{Boundary}(T)$ crosses into $L$ iff:
    1. Any target card/epic, `approved_base`, or privacy pin (`cns_privacy.py:2295`) is in $L$; OR
    2. Any transitive `depends_on` / `moved_to` / `spec` edge from $T$ exits $V$ into $L$; OR
    3. Any `owns_paths`/`owns_refs`/`reads_paths` of $T$ (or $p \in \text{resolved\_diff}$) overlaps a locked scope's prefix envelope, an active `in_progress` card in $L$, or `protected_paths`/`holdout_paths` (`cns_proof.py:422-424`) governed by $L$.
  - **Verdict:** Visible failure in $\text{Boundary}(T) \cap V \implies$ **`FAIL` (`1`)**; zero visible failures and $\text{Boundary}(T) \cap L = \emptyset \implies$ **Sound `PASS` (`0`)** even when untouched $L \neq \emptyset$; zero visible failures and $\text{Boundary}(T) \cap L \neq \emptyset \implies$ **`INCOMPLETE` (`3`)** emitting only coarse `"boundary_crossed_scope": "<scope_id>"` (never leaking opaque locked card IDs).
- **Lean 4 Target (`81 -> 82` modules):** `formal/lean/CnsFormal/TriStateValidationGateMatrix.lean` (`2^8 = 256` states -> `pass_0 | fail_1 | error_2 | incomplete_3`, `decide`, `0 sorry`).

---

### §14 — Scope-Isolated `.cns-board/`, Clearance-Matched `@verifier` & Scope-Preserving MetaSwarm Escalation (`S4-02`)

- **Close Lateral Board/Sentinel/Follow-On Leaks:**
  - Partition `cns_board.py:1170-1255` (`emit_card_event` / `read_board_events`), `cns_sentinel.py:195-215, 350-365, 594-732` (`sync_epic_auto_sentinel` / `list_sentinels`), and `cns_followon.py:1010, 1937-2022` so `"public"` stays on `.cns-board/events.jsonl` (zero-overhead compat) while non-public scopes write through `ArtifactStoreProvider` to per-scope isolated logs/sentinels (`scopes/<scope_hash>/events.jsonl` or `board.sqlite` partitioned by `scope_id`). Require `ViewerContext` on all board/sentinel/follow-on read and `watch_board` (`cns_board.py:7367-7383`) paths.
- **Clearance-Matched `@verifier` Dispatch:**
  - Extend `skeptic_audit()` (`cns_orchestrator.py:2971-3228`) and `route_control_event()` (`cns_control_loops.py:240-307, 1254-1453`) to require `card.scope_id in verifier.clearance` alongside cross-model `writer_model != verifier_model`. If no cleared verifier exists, fail closed (`blocked_no_cleared_verifier`) and escalate—never dispatch to an uncleared verifier.
- **Scope-Preserving `route_escalation()` (`cns_orchestrator.py:1231-1461`):**
  - Tag every escalation with `source_scope: ScopeId`. If `source_scope not in parent_clearance`, either (a) bypass directly to the nearest cleared ancestor or `source_scope`'s `root_human` inbox (mirroring `is_root_human_escape` at `:1327-1345`), or (b) forward only a metadata-only `RedactedEscalation(escalation_id, scope_id, opaque_ref, action_class)` with zero `reason`/`details`/`card_id`/`epic` plaintext so an uncleared parent agent (`:1379-1423`) can never read or `auto_decide` it.
- **Lean 4 Target (`82 -> 83` modules):** `formal/lean/CnsFormal/ScopeMatchedDispatchMatrix.lean` (`192` states: `TargetScopeTier × ActorKind × ActorCleared × IsRootHumanEscape × HasClearedParent × BypassEnabled`, `decide`, `0 sorry`).

---

### §15 — Assistant Knowledge, 14-Locale UI & Docs Sync, 50-Agent Chaos E2E & Release Readiness (`S4-03`)

- Update `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py` (`$0` Chat Assistant + `tests/test_cns_assistant.py`), `framework/cns_templates/README.md` (`# EOS operating guide` -> `# SwarmCNS operating guide`), `docs/ARCHITECTURE.md`, `docs/PLATFORM_ARCHITECTURE_MAP.md`, `SECURITY.md`, `docs/VERIFICATION.md`, `docs/CLI_REFERENCE.md`, `docs/FAQ.md`, `docs/INSTALLATION.md`, `docs/COMPARISON_MATRIX.md`, `docs/handbooks/README.md`, new Storage Substrate SPI Handbook (`docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md`) + affected MCP/Autopilot handbooks, `README.md` + `QUICKSTART.md` + `docs/i18n/README.*.md` + `docs/i18n/QUICKSTART.*.md`, `llms.txt` (syncing `87` MCP tools [`44/44/2/20/85/87`], `83` Lean 4 modules, and `14` TLA+ models), and 14-locale Dashboard UI (`framework/site_assets/i18n/locales.json`, `framework/site_assets/i18n/*.json`, `app.js`, `index.html`, `styles.css`, `tests/test_i18n_v110.py` + RTL `ar`/`he` safety) for Storage Mounts, Scope Clearance, `cns resolve`, and Tri-State Coverage indicators.
- Extend `examples/advanced-test-lab/scale_sim.py` with a 50-agent multi-backend chaos scenario (`git_plain` + `companion_git` + `sqlite_local` concurrent claims, rewinds, recall queries across incomparable scopes, `SIGKILL` lease-expiry recovery, and `SQLITE_BUSY` storm resilience: `0` double-claims, `0` cross-scope leaks, `0` corrupted artifacts).
- Complete Release Playbook Gates 1–4 (`python3 -m pytest -q`, `scripts/check_cns_invariants.py`, `lake build` for all `83` Lean 4 modules with `0 sorry`, TLC Fixed PASS + Buggy FAIL for all `14` TLA+ models, Cross-Seam Bug Hunt, and Cold Cross-Model Read-Only `@verifier` `0 P0 / 0 P1 / 0 P2 PASS`).

---

## Formal Verification Target Summary

| # | Artifact | Kind | States / Configs | Load-Bearing Property Proved |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `formal/lean/CnsFormal/SpiPluginMonotonicGateMatrix.lean` | Lean 4 (`decide`) | `256` states (`0 sorry`) | Plugins cannot weaken core deny; in-repo, unallowlisted-public, and escape-tool plugins always rejected. |
| 2 | `formal/lean/CnsFormal/MultiScopeVisibilityMatrix.lean` | Lean 4 (`decide`) | `160` states (`0 sorry`) | Invisible scopes never readable; zero cross-scope BM25/Hebbian bleed (`deny_cross_scope_incomparable`); downward `PRIV-06` lattice only. |
| 3 | `formal/lean/CnsFormal/MultiMountLeaseGateMatrix.lean` | Lean 4 (`decide`) | `256` states (`0 sorry`) | Stale/revoked `fencing_token`, expired TTL, non-human revoke, and out-of-order mount locks always denied. |
| 4 | `formal/lean/CnsFormal/TriStateValidationGateMatrix.lean` | Lean 4 (`decide`) | `256` states (`0 sorry`) | Precedence `2 > 1 > 3 > 0`; visible `FAIL` never downgraded to `INCOMPLETE`; disjoint locked silos allow sound `PASS`. |
| 5 | `formal/lean/CnsFormal/ScopeMatchedDispatchMatrix.lean` | Lean 4 (`decide`) | `192` states (`0 sorry`) | Uncleared verifier never dispatched; uncleared parent never sees raw escalation payload; `root_human` escape bypasses safely. |
| 6 | `formal/tla/CnsMultiMountLeaseFencing.tla` | TLA+ (`TLC`) | `Fixed.cfg` PASS + `Buggy.cfg` FAIL | `InvNoCrossMountDeadlock`, `InvSingleActiveFencedWriter`, `InvNoSplitBrainClaimIntent`, `InvNoClockSkewEarlySteal`. |
