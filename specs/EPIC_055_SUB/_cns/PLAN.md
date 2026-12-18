# Storage-Agnostic Multi-Backend CNS Substrate SPI — Plan

Stages, gates and fixed times only. Work items are cards in `work/`; refer to them by id and keep their detail out of this file. Sequencing is dependency order (`depends_on` on the cards) unless a fixed time below says otherwise.

## Stages

- **S1 — SPI Core, Zero-Overhead `git_plain`, Plugin Discovery & AST/Formal Core:** Define `ObjRef`/`ScopeId`/`ViewerContext`/3-state `ReadResult`/`ArtifactStoreProvider`/`StoreRegistry`, ship zero-overhead `git_plain` + fix startup `sqlite3`/`entry_points` leaks, add `"swarmcns.plugins"` dual-group discovery, and lock persistence-sink + literal-`scope=` AST ratchets + 2 core Lean 4 matrices (`S1-01`..`S1-04`).
- **S2 — Concurrency/Lease SPI, `companion_git`, `sqlite_local` & Core Hub Wave 1:** Ship `LeaseProvider`/`SnapshotProvider`/`ChangeSetProvider` + `refs/cns/*` dual-read + `LockKind` dispatch, `companion_git` + single-mount/lexicographic/`claim_intent`, `sqlite_local` 3-DB WAL reference adapter, Hub Wave 1 migration, and `CnsMultiMountLeaseFencing.tla` + `MultiMountLeaseGateMatrix.lean` (`S2-01`..`S2-04`).
- **S3 — `RecallShardProvider`, Multi-Scope GraphRAG/Hebbian, Viewer-Keyed Caches & `source_id` Freshness:** Replace binary `exclude_private` with `ViewerContext`, build per-scope FTS5 shards + `:memory:`/`OpaqueShardStore` (Py 3.11+ `serialize/deserialize` + Py 3.10 gzip row-bundle), wire cross-silo ingest/lattice edges/per-scope Hebbian, enforce viewer-keyed caches/ETags + per-token MCP HTTP `allowed_scopes`, and ship backend-agnostic `cns resolve <source_id>` freshness resolution (`S3-01`..`S3-05`).
- **S4 — `PrivacyGateProvider`/`ValidateProvider`, Board/MetaSwarm Isolation & Full E2E Gate:** Ship monotonic `PrivacyGateProvider`/`ValidateProvider` with tri-state `0/1/2/3` + `Coverage` + Boundary Closure touched-scope decidability (`TriStateValidationGateMatrix.lean`), scope-isolated `.cns-board/` + clearance-matched `@verifier` + scope-preserving `route_escalation` (`ScopeMatchedDispatchMatrix.lean`), and 14-locale UI/docs sync + 50-agent multi-backend chaos E2E (`S4-01`..`S4-03`).

## Gates

| Gate | Meaning (exit condition) | Cards |
|---|---|---|
| **G1-SPI-CORE** | Core SPI protocols, zero-overhead `git_plain` subprocess gate (`0` `sqlite3`/`entry_points`), `"swarmcns.plugins"` discovery, AST ratchets, and 2 Lean 4 matrices pass green. | `S1-01`, `S1-02`, `S1-03`, `S1-04` |
| **G2-LEASES-ADAPTERS** | `LeaseProvider`/`SnapshotProvider`/`ChangeSetProvider`, `companion_git`, `sqlite_local` (3-DB WAL), Hub Wave 1, `CnsMultiMountLeaseFencing.tla` (Fixed PASS / Buggy FAIL), and `MultiMountLeaseGateMatrix.lean` pass green. | `S2-01`, `S2-02`, `S2-03`, `S2-04` |
| **G3-RECALL-ISOLATION** | Per-scope FTS5 shards, BM25/Hebbian noninterference, `:memory:`/`OpaqueShardStore` (Py 3.10+3.11), cross-silo ingest, viewer-keyed caches/ETags, per-token MCP HTTP scopes, and `cns resolve <source_id>` freshness resolution pass green. | `S3-01`, `S3-02`, `S3-03`, `S3-04`, `S3-05` |
| **G4-GOV-E2E** | Tri-state `validate`/`preflight`/`check-pr`, scope-isolated `.cns-board/`/MetaSwarm, 2 final Lean 4 matrices (`83` total), 14-locale UI/docs sync, 50-agent chaos sim, and Cold Cross-Model `@verifier` (`0 P0/P1/P2`) pass green. | `S4-01`, `S4-02`, `S4-03` |

## Streams (optional)

<!-- Use when the epic's work splits into parallel streams: one row per stream, matching the `stream:` field on its cards (`epic.py ready --stream`). Entry and exit are conditions or gates, never dates; sequencing is the cards' `depends_on`. Delete this section if the epic has no streams. -->

| Stream | Scope (cards or stages) | Entry | Exit |
|---|---|---|---|

## Fixed times (the only times in this plan)

<!-- External deadlines and fixed commitments (submission windows, review dates, public-release dates Project Owner has approved). `epic.py state` lists the upcoming dated rows in STATE.md; put the date in the Time column ("Mon Oct 12, 09:30 ET" or "2026-10-12"). Mark a row finished by writing **Done** in its Time cell (it then drops out of the generated "Next fixed times" list) and keep it for the record. Fixed times for this epic are rows here, not prose elsewhere. -->

| Item | Time | Rule |
|---|---|---|
