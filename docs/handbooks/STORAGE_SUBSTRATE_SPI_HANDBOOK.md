# Storage-Agnostic Substrate SPI Handbook

Unify default plain Git Markdown (`git_plain`), mounted external Git repositories (`companion_git`), zero-dependency local SQLite (`sqlite_local`), and third-party Python entry-point plugins (`swarmcns.plugins`) behind one coherent, zero-overhead Storage, Lease, Recall, Privacy, and Validation Service Provider Interface (SPI). Written for both solo builders who want zero extra overhead and platform teams operating multi-mount or non-Git repositories.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

By default, SwarmCNS™ stores project epics, cards, decisions, and work logs as plain Git-versioned Markdown and YAML files. That default (`git_plain`) stays fast, auditable, and zero-dependency — running with zero extra database imports and zero plugin scans on routine CLI commands such as `status`, `ready`, and `claim`.

As teams grow, they often need to span more than one storage boundary: mounting a separate companion Git repository, storing structured non-Git state in local SQLite, connecting a relational or cloud database plugin, or enforcing strict multi-scope access separation across recall, board events, and verification gates. The **Storage-Agnostic Substrate SPI** lets one SwarmCNS CLI, Dashboard, MCP server, recall engine, and MetaSwarm control plane operate seamlessly across all of those backends without forking core modules.

Key guarantees built into the substrate:

- **Zero overhead on default `git_plain`:** Repositories without extra mounts or storage plugins hit an `O(1)` fast path with zero `sqlite3` imports, zero `entry_points()` scans, and zero extra lockfiles.
- **Typed fail-closed 3-state reads:** Every artifact read returns a typed union (`Readable`, `Redacted`, or `Locked`) — never silent empty-string coercion that could corrupt parsing or drop decisions.
- **Per-scope noninterference:** Full-text recall indexes, BM25 IDF statistics, backlinks, Hebbian reinforcement, caches, ETags, board events, and escalations are strictly isolated per `ScopeId`.
- **Single-authoritative-mount epics & non-nested locking:** Each epic lives on one authoritative mount (avoiding fragile cross-store two-phase commits). Multi-mount sweeps acquire locks strictly in canonical lexicographic `mount_id` order.
- **Local-first trust anchor & monotonic hardening:** Trust and repository privacy pins resolve solely from local `~/.cns` and local repository configuration before any plugin is imported. Plugins may only tighten security, privacy, and validation denials — never weaken core invariants.
- **Pure-stdlib core:** Core SwarmCNS keeps `PyYAML` as its sole runtime dependency with zero product-specific storage or crypto bindings.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Team / Role | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Solo developer** | Everyday coding on one Git repository | Runs on `git_plain` with zero configuration, zero SQLite startup cost, and full backwards compatibility. |
| **Multi-repo engineering team** | Epics reference specs or shared libraries inside a second external Git repository | Mounts the external repo via `companion_git` with stripped Git env vars so primary-repo refs never bleed across boundaries. |
| **Embedded / non-Git workbench** | Tracking tasks, snapshots, and multi-agent leases without a Git worktree | Uses the zero-dependency `sqlite_local` 3-DB WAL adapter (`state.sqlite`, `leases.sqlite`, `board.sqlite`) with server-clock TTL fencing. |
| **Regulated / multi-client agency** | One SwarmCNS control plane serving isolated client scopes (`mount:client_a`, `mount:client_b`) | Per-scope recall shards prevent BM25 score perturbation and Hebbian cross-bleed; incomparable scope queries fail closed with `deny_cross_scope_incomparable`. |
| **Platform / security engineer** | Custom database, encrypted blob store, or enterprise policy backend | Ships a Python package exposing `swarmcns.plugins` entry points (`EXTENSION_API_VERSION = "1.1"`) with `OpaqueShardStore` persistence and monotonic-hardening privacy/validate gates. |
| **Downstream release reviewer** | Received an exported `source_id` stamp inside a PR comment, digest, or brief | Runs `cns resolve <source_id>` (or MCP `cns_resolve_source_id`) to get a deterministic freshness verdict (`current`, `stale`, `superseded`, `locked`, or `unknown`) without leaking hidden scopes. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine a platform team running SwarmCNS on a primary public repository (`default` on `git_plain`) while mounting a private companion repository (`partner-specs` on `companion_git`) and a non-Git local SQLite workbench (`scratch-db` on `sqlite_local`).

1. **Scoped reads & recall:** A reviewer with visibility limited to `public` queries `cns recall "rate limit" --scopes public`. SwarmCNS opens only the `public` SQLite recall shard — locked partner and client shards are never opened, so their documents cannot skew BM25 rankings, `epic_index` counts, or Hebbian weights.
2. **Scoped validation with Boundary Closure:** CI runs `cns validate --strict --scopes public`. Because the touched public cards depend only on public specs and files, the Boundary Closure does not cross into any locked scope, returning a sound exit code `0` (`PASS`). If a touched public card adds a `depends_on` link pointing into a locked mount, validation exits `3` (`INCOMPLETE`) with coarse `"boundary_crossed_scope"` metadata — never leaking the locked card ID or artifact count. Any visible failure still exits `1` (`FAIL`), because precedence is strictly `2 > 1 > 3 > 0`.
3. **Freshness check on an exported stamp:** A teammate pastes `app-repo@a1b2c3d:brief/EPIC_001_DEM` (or a non-Git stamp like `scratch-db@rev-12:card/S2-01`) into chat. Running `cns resolve` checks the owning mount's `ChangeSetProvider` and returns `current` or `stale` with a count-only delta. If the caller lacks clearance for that stamp's scope, `cns resolve` returns a fail-closed `locked` / `unknown` response that matches a nonexistent artifact so it cannot act as an existence oracle.
4. **Scope-preserving verification & escalation:** When a private card finishes, Skeptic QA dispatches only to a verifier whose clearance includes the card's `scope_id` (and satisfies `writer_model != verifier_model`). If an escalation targets an uncleared parent agent, SwarmCNS either bypasses directly to the nearest cleared ancestor / root human inbox or forwards a metadata-only `RedactedEscalation` with zero plaintext card titles or reasons.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Keep the Zero-Overhead Default (`git_plain`)

You need no extra configuration for standard single-repo Git workflows. Confirm your default repository health and run routine commands as usual:

```sh
# Confirm repository health with zero extra storage imports
cns doctor --no-epics

# Check ready work on the default git_plain mount
cns ready --epic examples/EPIC_001_DEM
```

### Step 2: Check Freshness of Exported `source_id` Stamps

Every repo-exiting export (`check-pr`, `brief`, `recall`, `digest`, `replay`, `site export-public`) embeds a `source_id` stamp in `<repo_id>@<rev>:<artifact_kind>[/<artifact_ref>]` format. Resolve it from the CLI or MCP anytime:

```sh
# Resolve a stamp in human-readable format
cns resolve example-project@a1b2c3d:replay/EPIC_001_DEM

# Resolve a stamp as structured JSON against a specific mount and scope filter
cns resolve example-project@rev-4:card/S1-01 --mount default --scopes public --json
```

### Step 3: Run Scoped Recall, Search, and Tri-State Validation

Use `--scopes` to explicitly narrow visibility (it intersects with caller clearance and never widens it). On CI gates, exit code `3` indicates `INCOMPLETE` when touched dependencies cross a locked scope:

```sh
# Run recall strictly within visible scopes
cns recall "storage" --scopes public,repo_private --limit 8

# Run fast indexed card search constrained to the public scope
cns find --scopes public --since 7d --json

# Run strict validation with structured JSON verdict and coverage metadata
cns validate --strict --epic examples/EPIC_001_DEM --scopes public --json

# Explicitly allow incomplete scopes in a partial-clearance CI job (still fails on 1 or 2)
cns validate --strict --epic examples/EPIC_001_DEM --scopes public --allow-incomplete-scopes --json
```

### Step 4: Configure Companion Git or Local SQLite Mounts

Declare additional mounts under `storage.mounts` in your repository configuration (`cns/cns_repo_config.yaml`). Each mount carries a validated `mount_id`, a backend identifier (`git_plain`, `companion_git`, `sqlite_local`, or a trusted plugin backend), and its default `scope_id`.

```yaml
storage:
  default_mount: default
  mounts:
    default:
      backend: git_plain
      scope_id: public
    partner:
      backend: companion_git
      path: ../partner-repo
      scope_id: mount:partner
    workbench:
      backend: sqlite_local
      scope_id: local_private
```

### Step 5: Register a Custom Storage Plugin (`swarmcns.plugins`)

External Python packages extend SwarmCNS without modifying core files by declaring entry points in the canonical `swarmcns.plugins` group (legacy `cns_extensions` is still dual-discovered with `swarmcns.plugins` taking precedence) and advertising `EXTENSION_API_VERSION = "1.1"`:

```toml
[project.entry-points."swarmcns.plugins"]
my_backend = "my_pkg.swarmcns_plugin:register"
```

After installing the package in an external environment (never inside the target repo), verify local trust and run a strict preflight:

```sh
# Verify the repository before enabling plugins
cns verify-repo --strict

# Run preflight coherence check with explicit scope filtering
cns preflight --scopes public --json

# Run the built-in $0 4-silo substrate isolation Sim-Lab scenario standalone (1/1)
cns sim-lab --suite multi_silo --json
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Core Storage Identifiers & Typed 3-State Reads (`framework/cns_storage.py`)

| Type / Concept | Contract & Validation |
| :--- | :--- |
| **`ObjRef`** | Frozen URI dataclass `cns://<backend>/<mount>/<logical_key>`. `backend` and `mount` match `^[a-z0-9][a-z0-9._-]{0,63}$`. `logical_key` rejects `..`, `\`, `\x00`, whitespace, leading `/`, and symlink escapes. |
| **`Path <-> ObjRef` Shim** | `StoreRegistry.to_ref()` maps `_cns/` and legacy `_eos/` paths to `cns://git_plain/default/<norm_rel_key>`. `StoreRegistry.to_local_path()` returns a confined `Path` only when `capabilities().posix_path_backed` is `True`; non-POSIX backends return `None`. |
| **`ScopeId` & `ScopeLattice`** | Canonical ASCII `^[a-z0-9][a-z0-9._:-]{0,63}$`. Unknown values fail closed to `local_private`. Partial order: `public < repo_private < local_private`; `mount:<id>`, `tenant:<id>`, and `stream:<id>` are incomparable unless explicitly ordered locally. |
| **`ViewerContext`** | Frozen `(viewer_id, visible: frozenset[ScopeId], is_static_export, multi_user, viewer_clearance_hash)`. `is_static_export=True` always clamps `visible` to `frozenset({"public"})`. |
| **3-State `ReadResult`** | Union of `Readable`, `Redacted`, and `Locked`. Unwrapping non-readable values via `unwrap_readable()` raises `ArtifactLockedError` or `ArtifactRedactedError`. Silent `""` coercion is forbidden. |
| **Zero-Deletion Contract** | `ArtifactStoreProvider` intentionally omits generic `delete()`/`unlink()`. Only `transition_bucket` (archive/trash) and human-gated `purge_trashed_only()` are exposed. |
| **Single-Mount Epics** | `validate_single_authoritative_mount_per_epic()` guarantees an epic's authoritative cards, decisions, state, `claim_epoch`, and snapshots reside on one mount. Cross-mount links are read-only `ObjRef` references. |

### 5.2 Built-In Reference Adapters

| Backend | Module | POSIX Paths | Worktrees | Key Guarantees |
| :--- | :--- | :---: | :---: | :--- |
| **`git_plain`** | `framework/cns_storage_git.py` | Yes | Yes | Default zero-overhead singleton fast path (`GitPlainStore`). Content-hashed CAS token `mtime_ns:size:sha256[:16]`. Zero `sqlite3` imports and zero `entry_points()` scans on routine CLI commands. |
| **`companion_git`** | `framework/cns_storage_companion_git.py` | Yes | Yes | Mounts an external Git repo (`CompanionGitStore`) keyed by `realpath(--git-common-dir)`. Rejects overlapping primary-repo roots and escaping symlinks. Strips `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_INDEX_FILE` from subprocess invocations. |
| **`sqlite_local`** | `framework/cns_storage_sqlite.py` | No | No | Pure stdlib `sqlite3` non-Git adapter (`SqliteLocalStore`). Splits mount storage into three `0o600` + `O_NOFOLLOW` WAL databases (`state.sqlite`, `leases.sqlite`, `board.sqlite`) with `enable_load_extension(False)`, `busy_timeout=5000`, and bounded jittered retry. Uses universal `CAST(strftime('%s', 'now') AS INTEGER)` (Python 3.10+ compatible) for server-clock TTL leases, immutable `pre_claim_snapshots`, and monotonic `rev-<n>` revision ledger. |

### 5.3 Leases, Snapshots, ChangeSets & `refs/cns/*` (`framework/cns_storage_leases.py`)

- **`LeaseProvider`:** Separates short-lived critical-section mutexes (`acquire_mutex`, enforced by the upgraded `check_lock_ordering()` AST ratchet with literal `scope=` and non-nested same-kind checks) from long-lived fenced TTL leases (`acquire`, `renew`, `release`, `inspect`, human-only `revoke`, and fail-closed `fence_check`).
- **Multi-Mount Ordering:** Repo-wide multi-mount sweeps acquire locks strictly in canonical lexicographic `mount_id` order via `acquire_multi_mount_mutexes()`.
- **`LockKind` Recovery:** `doctor --fix-stale-locks` dispatches strictly by `LockKind`: `os_lockfile` follows the `O_NOFOLLOW` + inode + `>= 120s` stale-lock gate; `ttl_lease` is never unlinked or stolen and requires human-only `revoke(reason=...)`.
- **2-Phase `claim_intent`:** Acquires the lease before mutating `claim_epoch`, with compensating rollback if worktree spawn or presence registration fails.
- **`SnapshotProvider` & `ChangeSetProvider`:** Abstract rewind snapshots (`pre_claim_snapshots` on non-Git mounts; `refs/cns/pre-claim/...` with legacy `refs/eos/*` dual-read on Git mounts) and PR/diff checks (`owns_refs`, `head_revision`, `Owned Refs SHA-256`, `is_ancestor`).
- **Workspace Capability Honesty:** Non-Git mounts declare `supports_worktrees=False`. Discovery returns `[]`, and explicit `--worktree auto` fails closed with `UnsupportedCapabilityError`.
- **Ref Migration:** Lease, pre-claim, and pre-decision Git refs write `refs/cns/*` and dual-read legacy `refs/eos/*`.

### 5.4 Plugin Discovery & Monotonic Hardening (`framework/cns_extensions.py`)

- **`EXTENSION_API_VERSION = "1.3"`** (backwards-compatible with `"1.0"`, `"1.1"`, and `"1.2"`, retaining major-version `1` compatibility, and adding DMZ `register_inbound_webhook_handlers` via `framework/cns_inbound_hooks.py`).
- **Dual entry-point discovery:** Canonical `"swarmcns.plugins"` plus legacy `"cns_extensions"`, deduplicated by `(package_name, name)` with `"swarmcns.plugins"` winning.
- **Substrate SPI hooks** in `VALID_EXTENSION_HOOKS`:
  - `register_storage_backends`
  - `register_lease_providers`
  - `register_recall_shard_providers`
  - `register_privacy_gate_providers`
  - `register_validate_providers`
  - `register_projection_sinks` (API `v1.2`)
  - `relocation_hooks` (API `v1.2`)
- **Local-first trust anchor:** `evaluate_extension_trust()` and `verify_repo_privacy_pin()` resolve strictly from local `~/.cns` and local `repo_root` configuration before importing or instantiating any plugin. In-repo plugins, unallowlisted plugins under `public` posture, and `HUMAN_ONLY_ESCAPE_TOOLS` registrations are always rejected.

### 5.5 Per-Scope `RecallShardProvider` & `OpaqueShardStore` (`framework/cns_recall_shards.py`)

Shared SQLite FTS5 tables compute global `bm25()` IDF and document-length averages across every row, so adding or editing a document in a hidden scope leaks statistical signal to `public` queries. `RecallShardProvider` eliminates that side channel by maintaining one strictly isolated SQLite shard per `ScopeId`:

- **Disk mode:** `.cns-local/recall_shards/<scope_hash>.sqlite` (`0o600` + `O_NOFOLLOW`), opened only for scopes present in `viewer.visible` and unlocked.
- **Fusion & `epic_index`:** Queries fuse visible shards using scope-invariant Reciprocal Rank Fusion (`1 / (DEFAULT_RRF_K + rank_in_shard_s)`) with deterministic tie-breaking `(-score, -updated_epoch, doc_id)`. `epic_index` aggregates card counts strictly across visible shards.
- **Ephemeral `:memory:` & `OpaqueShardStore`:** When a backend sets `allow_plaintext_disk_index=False`, shards run strictly in `:memory:` and persist opaque bytes via backend-supplied `save_shard_bytes()` / `load_shard_bytes()` (zero crypto libraries in core). Python 3.11+ uses native `sqlite3.Connection.serialize()` / `deserialize()`; Python 3.10 falls back to a `gzip`-compressed canonical row bundle with lazy FTS5 population.
- **Cross-silo `PRIV-06` lattice & Hebbian noninterference:** Edge `(u@s_u -> v@s_v)` lives only inside `s_u`'s shard and requires `s_v <= s_u`. Joint queries or follow-ups spanning incomparable scopes return `deny_cross_scope_incomparable` with zero writes. Cross-shard exposure consumption writes a tombstone strictly in `target_scope` without mutating lower shards.
- **Viewer-keyed caches & ETags:** `streams.py` caches and Dashboard `snapshot_hash` / `/api/board` / `/api/snapshot.json` ETags incorporate `viewer_clearance_hash`, emitting `Vary: Authorization, X-CNS-Scopes` and refusing `304 Not Modified` across distinct clearances.

### 5.6 Exported `source_id` Resolution (`framework/cns_source_resolve.py`)

| Verdict | Meaning | Data Returned |
| :--- | :--- | :--- |
| **`current`** | Zero changes to the artifact/scope between `<rev>` and `head_revision` | Stamp metadata, current revision, scope status |
| **`stale`** | Artifact/scope changed since `<rev>` | Current `<rev>` plus count-only visible delta (zero raw diff leak) |
| **`superseded`** | Artifact/card was moved, archived, or superseded by a newer card or `DEC-*` | Freshness verdict and replacement pointer within visible scope |
| **`locked` / `unknown`** | Artifact is outside `ViewerContext` or does not exist | Identical fail-closed response (prevents hidden-scope existence oracle) |

Non-Git mounts emit colon-free `rev-<n>` revision tokens instead of bare `nogit` so `<repo_id>@<rev>:<artifact_kind>[/<artifact_ref>]` never collides with the `:` delimiter.

### 5.7 Tri-State Validation, Boundary Closure & Exit Codes (`framework/cns_storage_governance.py`)

| Command | Exit `0` | Exit `1` | Exit `2` | Exit `3` |
| :--- | :--- | :--- | :--- | :--- |
| **`cns validate --strict`** | `PASS` | `FAIL` | `ERROR` (usage/config/pin) | `INCOMPLETE` (Boundary Closure crossed locked scope) |
| **`cns check-pr --strict`** | `PASS` | `FAIL` | `ERROR` (usage/config/pin) | `INCOMPLETE` (Boundary Closure crossed locked scope) |
| **`cns preflight`** | `PASS` | — | `POLICY_BLOCK` (preserved compat) | `INCOMPLETE` (Boundary Closure crossed locked scope) |

Precedence is strictly **`2 > 1 > 3 > 0`**: a visible `FAIL` is never downgraded to `INCOMPLETE`. `Coverage.locked_skipped_artifacts` defaults to `None` to eliminate hidden cardinality side channels (pass `--include-locked-artifact-count` only for explicit local admin/debug inspection). When untouched locked scopes do not intersect the touched targets' transitive `depends_on` / `moved_to` / `spec` / `owns_refs` / `reads_paths` / `protected_paths` boundary, validation returns a sound `PASS` (`0`).

*(Note: `cns_plan_gate.py` keeps its existing exit codes `3 = awaiting human`, `4 = awaiting approval`, `5 = governance blocked` unchanged.)*

### 5.8 Scope-Isolated Board, Verifier & Escalation

- **Board, Sentinels & Follow-Ons:** `public` remains on `.cns-board/events.jsonl` for zero-overhead compatibility. Non-public scopes write to isolated per-scope logs (`scopes/<scope_hash>/events.jsonl` or `board.sqlite` partitioned by `scope_id`). All reads and `watch_board` require `ViewerContext`.
- **Clearance-Matched `@verifier`:** `skeptic_audit()` and `route_control_event()` require both `card.scope_id in verifier.clearance` and `writer_model != verifier_model`, failing closed with `blocked_no_cleared_verifier` when no cleared verifier exists.
- **Scope-Preserving Escalation:** Escalations carry `source_scope: ScopeId`. If the parent lacks clearance, SwarmCNS either bypasses directly to the nearest cleared ancestor / `root_human` inbox or delivers a metadata-only `RedactedEscalation` (`escalation_id`, `scope_id`, `opaque_ref`, `action_class`) with zero plaintext `reason`, `details`, `card_id`, or `epic`.

### 5.9 CLI Flags, MCP Tool & Formal Proofs

| Surface | Details |
| :--- | :--- |
| **`cns resolve <source_id>`** | Flags: `--mount`, `--scopes`, `--repo`, `--json`. Offline read-only freshness resolver. |
| **Tri-state flags (`validate`, `check-pr`, `preflight`)** | `--scopes <s1,s2>`, `--allow-incomplete-scopes`, `--include-locked-artifact-count`. |
| **Scope filter flags (`recall`, `find`)** | `--scopes <s1,s2>` (intersects with clearance; never widens). |
| **MCP tool `cns_resolve_source_id`** | Read-only offline tool (`openWorldHint: false`) included in `readonly`, `owner_readonly`, `cos`, and `full` profiles (`90` total MCP tools: `47/47/2/14/20/88/90`, `85` offline / `5` outbound). |
| **Per-token HTTP MCP scopes** | `.cns-local/mcp_http_tokens.json` supports `allowed_scopes` (fail-closed default `["public"]`), bound into `McpHttpSessionStore` (`403 session_forbidden` if scopes narrow mid-session). |
| **Formal Verification (`+5` Lean 4, `+1` TLA+)** | `SpiPluginMonotonicGateMatrix.lean` (`256` states), `MultiScopeVisibilityMatrix.lean` (`160` states), `MultiMountLeaseGateMatrix.lean` (`256` states), `TriStateValidationGateMatrix.lean` (`256` states), `ScopeMatchedDispatchMatrix.lean` (`192` states), and `CnsMultiMountLeaseFencing.tla` (`Fixed` PASS + `Buggy` FAIL). |

### 5.10 Secondary Module Parity Matrix & `non_git_mount` Guidance (`v2.6.0`)

All **19 secondary card- and epic-touching modules** route reads, writes, leases, snapshots, and change-set operations through the Substrate SPI (`_LEGACY_RAW_IO_DEBT = 0` and `_LEGACY_ATOMIC_DEBT = 0` across all 19 modules in `scripts/check_cns_invariants.py`), maintaining full parity across `git_plain`, `companion_git`, and `sqlite_local` (with zero `git` subprocess calls on `sqlite_local` and zero `sqlite3` imports / `entry_points()` scans on default `git_plain`):

| Group | Modules (`19` total) | SPI Providers Used | `non_git_mount` Behavior |
| :--- | :--- | :--- | :--- |
| **Workflow & Intake (`6`)** | `intake` (`cns_intake.py`), `routing` (`cns_routing.py`), `bulk` (`cns_bulk.py`), `review` (`cns_review.py`), `human-wait` (`cns_human_wait.py`), `triggers` (`cns_triggers.py`) | `ArtifactStoreProvider`, `LeaseProvider`, `ViewerContext` | Full parity on `sqlite_local`; fail-closed 3-state reads (`Locked`/`Redacted` never coerced to `""`). |
| **Templates, Hygiene & Digests (`5`)** | `blueprints` (`cns_blueprints.py`), `hygiene` (`cns_hygiene.py`), `gc` (`cns_gc.py`), `housekeep` (`cns_housekeep.py`), `digest` (`cns_digest.py`) | `ArtifactStoreProvider`, `LeaseProvider`, `ViewerContext` | Full parity on `sqlite_local`; zero-deletion GC/housekeeping and `0o600` local-private strategy digest confinement preserved. |
| **Outer-Loop, Rollback & Repo Utilities (`8`)** | `rollback` (`cns_rollback.py`), `chain` (`cns_chain.py`), `bakeoff` (`cns_bakeoff.py`), `autopilot` (`cns_autopilot_kernel.py`), `reflex` (`cns_reflex.py`), `cross-repo` (`cns_cross_repo.py`), `init` (`cns_init.py`), `publish-audit` (`cns_publish_audit.py`) | `ArtifactStoreProvider`, `LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, `ViewerContext` | See explicit `non_git_mount` rules below. |

**Explicitly out-of-scope (inherently OS/network/legacy-research utilities):** Local OS services, containers, and IDE scanners (`cns_service.py`, `cns_sandbox.py`, `cns_device.py`, `cns_top.py`, `cns_finops.py`, `cns_finops_parsers.py`, `cns_clients.py`, `cns_trust.py`, `cns_skills.py`, `cns_rules_lint.py`, `cns_deps.py`), outbound network bridges (`cns_webhooks.py`, `cns_openapi.py`, `cns_email_cos.py`, `cns_remote_transport.py`, `cns_llm_router.py`, `cns_community.py`, `cns_upstream.py`, `cns_acp.py`), and legacy file-native research tools (`knowledge.py`, `audit_state.py`, `claim_store.py`, `paper_trail.py`).

#### Practical `non_git_mount` Fail-Closed Guidance

When a mount runs on a non-Git backend such as `sqlite_local`, operations requiring Git internals never crash with raw `git` subprocess errors — they either use backend-native SPI providers or return explicit `non_git_mount` capability status:

- **`cns chain` worktree spawn:** Non-Git mounts declare `supports_worktrees = False`. Background chain steps that require isolated Git worktrees report explicit `non_git_mount` status and fail closed rather than spawning broken worktrees.
- **`cns audit-public` Plane-2 Git history:** Planes operating on store artifacts run normally via `ArtifactStoreProvider`. Plane-2 Git history scanning reports explicit `non_git_mount` capability status (and strict audits flag the skipped Git history plane rather than passing silently).
- **`cns rollback` snapshots & revisions:** Uses `SnapshotProvider` (`pre_claim_snapshots` on `sqlite_local`) and `ChangeSetProvider` (`rev-<n>` tokens) for revision rollback without invoking `git`.
- **Zero-overhead & zero-subprocess invariants:** Running routine commands on default `git_plain` executes zero `sqlite3` imports and zero `entry_points()` scans. Running migrated secondary workflows on `sqlite_local` executes zero `git` subprocess calls.

### 5.11 Safe Authoritative Mount Relocation & Materialized Projection Sink SPI (API `1.2`)

#### Safe Authoritative Mount Relocation (`framework/cns_storage_relocate.py`)

Relocate an authoritative epic or stream cleanly across `git_plain`, `companion_git`, `sqlite_local`, and any `swarmcns.plugins` `ArtifactStoreProvider` while enforcing strict `validate_single_authoritative_mount_per_epic()` granularity (never splitting one epic across two writable mounts).

```sh
# Dry-run first (zero mutations; verifies single-mount ownership, leases, and manifest hash)
cns storage relocate EPIC_001_DEM --to-mount workbench --dry-run --json

# Apply 4-phase cutover (non-destructive; leaves source read-only with relocated_to tombstone)
cns storage relocate EPIC_001_DEM --to-mount workbench --apply --json

# Optional reversible archive via transition_bucket (never deletes source files)
cns storage relocate EPIC_001_DEM --to-mount workbench --apply --archive-source --json
```

The fail-closed 4-phase state machine mirrors `MountRelocationGateMatrix.lean` (`#106`, `256` states, `0 sorry` / `0 axiom`):

| Phase | Behavior & Fail-Closed Guarantee |
| :--- | :--- |
| **1. `QUIESCE`** | Acquires canonical lexicographic mount mutexes via `acquire_multi_mount_mutexes()`, fails closed (`deny_active_lease`) if any active claim or TTL lease exists on source, and writes `.relocating_to.json` marking source read-only. |
| **2. `COPY_AND_VERIFY`** | Streams all cards, decisions, logs, blobs, and snapshots through `ArtifactStoreProvider` / `SnapshotProvider` to the target mount, verifies 100% object-count and SHA-256 manifest parity, and aborts leaving source intact on any mismatch (`deny_parity_mismatch`). |
| **3. `ATOMIC_CUTOVER`** | Updates `storage.mounts.<target_mount>.epics` in `cns/cns_repo_config.yaml` atomically via CAS and writes a tracked `relocated_to.json` tombstone on the old mount. |
| **4. `POST_CUTOVER`** | Performs zero autonomous deletions (source remains read-only by default, or moves reversibly via `transition_bucket` when `--archive-source` is requested), emits exact manual cleanup steps, and invokes registered `relocation_hooks`. |

#### Neutral Read-Only Materialized Projection Sink SPI (`ProjectionSinkProvider`)

External read-only views (search indexes, analytics replicas, dashboards) register via `register_projection_sinks` (`EXTENSION_API_VERSION = "1.3"`, backwards-compatible with `"1.0"`–`"1.2"`):

- **Strict single-SoT read-only:** Projection sinks declare `read_only=True` and `authoritative_writes=False`, and cannot expose write methods (`write_cas`, `append_record`, `write_blob`, `transition_bucket`, `purge_trashed_only`, `delete`, `unlink`). Split-brain dual-writes are rejected.
- **`ScopeLattice` & `allow_plaintext_disk_index=False` enforcement:** Records are refused if outside the sink's `allowed_scopes` partial order (`deny_scope_lattice`). When a source mount sets `allow_plaintext_disk_index=False`, plaintext projection is refused (`deny_plaintext_projection_disallowed`) unless an explicit non-content metadata allowlist (excluding `title`, `body`, `content`, `description`, `notes`, `reason`, `payload`, `meta`, `owns_paths`, etc.) is declared and validated.
- **Zero Tier-0 overhead:** `framework/cns_scale.py` skips importing `cns_extensions` and `sqlite3` completely when no projection sink is configured or loaded.

### 5.12 Troubleshooting & Operational Limits

- **No cross-store 2PC:** An epic cannot span two authoritative writable mounts. Split cross-repo work into linked epics using read-only `ObjRef` / `depends_on_repo:` references.
- **No dynamic `scope=` lock arguments:** Custom plugins or core code calling `acquire_mutex()` must pass a literal `scope="..."` constant; CI's AST ratchet rejects dynamic scope strings and nested same-kind `epic_lock` blocks.
- **`sqlite_local` clock boundary:** `sqlite_local` evaluates lease expiry using SQLite's local wall-clock (`authoritative_clock = "local_monotonic"`), protected by a clock-skew margin. Multi-machine shared DB leases should use a true remote database plugin with `"db_server"` clock semantics.
- **In-memory recall on Python 3.10:** Python 3.10 lacks `sqlite3.Connection.serialize()` / `deserialize()`, so opaque `:memory:` recall shards use the `gzip`-compressed row bundle with lazy FTS5 build (structured `cns find` stays fast without building FTS5 shadow tables).

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Architecture](../ARCHITECTURE.md) — Core storage ownership, locking, and SPI boundaries
- [Platform Architecture Map](../PLATFORM_ARCHITECTURE_MAP.md) — Complete module and subsystem inventory
- [CLI Reference](../CLI_REFERENCE.md) — Full CLI flag and MCP profile tables
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md) — `90` MCP tools, profiles, and HTTP MCP `allowed_scopes`
- [Autonomous Project Lifecycle Handbook](AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) — Autopilot v2, escalation routing, and Policy Studio
- [Security Model](../../SECURITY.md) — Threat model, `PRIV-06` lattice, and trust boundaries
- [Verification](../VERIFICATION.md) — `100` Lean 4 modules (`834` public / `1,028` total theorems) and `18` TLA+ models (`38` TLC configs incl. `IndInv`)

[↑ Back to Top](#table-of-contents)
