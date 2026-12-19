---
id: EPIC_055_SUB
title: "Storage-Agnostic Multi-Backend CNS Substrate SPI"
status: complete
scope: "Unify Git Markdown, companion Git repos, local SQLite, cloud DBs, and entry-point plugins behind one zero-overhead Storage, Lease, Recall, Privacy, and Validation SPI"
supersedes: []
superseded_by: []
corrects: []
tracked_by: ["_cns/STATE.md"]
open_items: ["execution state: see _cns/STATE.md and the cards in _cns/work/ (open work is not restated here)"]
created: "2026-12-18"
---

# Storage-Agnostic Multi-Backend CNS Substrate SPI — Charter

<!-- Front matter above is the SwarmCNS front-matter contract: `epic.py validate` checks it. status: active | complete | superseded | investigation-record. Keep `tracked_by` pointing at `_cns/STATE.md` (or card ids) while the epic has open work, so the work-tracking map never reports it as a dropped ball. Execution progress lives in the cards, not in `open_items`. -->

## Goal and north star

Unify heterogeneous storage backends—default Git Markdown (`git_plain`), mounted companion Git repos (`companion_git`), local zero-dependency SQLite (`sqlite_local`), relational/cloud databases, and third-party Python entry-point plugins—behind one coherent, zero-overhead Storage, Lease, Recall, Privacy, and Validation SPI powering SwarmCNS CLI, GraphRAG/Hebbian recall, Dashboard, MCP server, and MetaSwarm control plane.

## Scope and non-goals

- In scope: `ArtifactStoreProvider`, `LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, `RecallShardProvider`, `PrivacyGateProvider`, `ValidateProvider`, canonical `ObjRef`/`ScopeId`/`ViewerContext`, 3 zero-dep Core reference adapters (`git_plain`, `companion_git`, `sqlite_local`), `"swarmcns.plugins"` dual-group entry-point discovery, incremental 7-hub migration + persistence-sink/lock-ordering AST ratchets, backend-agnostic `cns resolve <source_id>` freshness verification (`S3-05`, promoted from `INB-20261218-001`), tri-state validation & touched-scope decidability, scope-isolated `.cns-board/`/MetaSwarm routing, 5 new Lean 4 `decide` modules, and 1 new TLA+ model (`CnsMultiMountLeaseFencing.tla`).
- Not in scope: Third-party database drivers in Core (`pyproject.toml` stays `PyYAML`-only), proprietary encryption products or key-management systems, distributed cross-store 2PC across mounts, or a big-bang rewrite of all 76 peripheral modules.
- Interface with other epics: Builds cleanly on `EPIC_044_RGC` (`cns_extensions.py`), `EPIC_049_HEB` (Hebbian GraphRAG), and `EPIC_054_SHD` (`PRIV-06`/privacy hardening). Strictly isolated from and independent of any out-of-band feature branches.

## Standing rules

1. **Zero overhead on `git_plain`:** Default repos with no `storage.mounts` and no enabled plugins MUST execute zero extra `sqlite3` imports, zero `entry_points()` scans on built-in CLI commands, and zero extra lockfiles.
2. **100% neutral general-purpose SPI:** Keep every contract, adapter, doc, and test vendor-neutral with zero third-party runtime dependencies beyond `PyYAML`.
3. **Fail-closed 3-state reads & noninterference:** Never coerce `Locked` or `Redacted` to `""`; never leak hidden-scope existence, cardinality, BM25 IDF, backlinks, Hebbian weights, or board payloads.
4. **Local-first trust & monotonic hardening:** Resolve trust and privacy pins strictly from local `~/.cns` and `repo_root` before importing plugins; plugins may only tighten core checks.
5. **Single-authoritative-mount-per-epic & non-nested locks:** Enforce lexicographic `mount_id` ordering and literal `scope=` AST checks (`scripts/check_cns_invariants.py`).

## Specs

- `055_000_SUB` ([055_000_SUB_MASTER_ORCHESTRATION.md](../055_000_SUB_MASTER_ORCHESTRATION.md)) — Master Orchestration & Substrate SPI Architecture (`§1`–`§16`).

## Where things live

Each kind of information has one home: decisions in `DECISIONS.md`, work in `work/<ID>.md` cards, stages, gates and fixed times in `PLAN.md`, live state in `STATE.md`, history in `LOG/`, the index and dependency graph in `generated/`. Experimental and in-progress work stays in this epic's cards and `evidence/`; papers, public repos and anything else public receive only finished results, never epic ids, card ids or process notes (follow the project disclosure policy). See `README.md` in this folder.
