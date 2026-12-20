---
id: 056_000_P2M
epic: EPIC_056_P2M
title: "Storage Substrate SPI Wave 2: Secondary Module Parity Migration — Master Orchestration"
status: complete
created: "2026-12-18"
work_sections:
  - "§1"
  - "§2"
  - "§3"
  - "§4"
  - "§5"
  - "§6"
---

# 056_000_P2M — Storage Substrate SPI Wave 2: Secondary Module Parity Migration

> **1-Sentence Theme:** Migrates the remaining 19 card- and epic-touching secondary modules onto the `EPIC_055_SUB` Substrate SPI (`ArtifactStoreProvider`, `LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, and `ViewerContext`) so non-POSIX backends (`sqlite_local`, relational/cloud DBs, and external plugins) reach 100% feature parity with zero legacy raw-IO bypasses.

## Scope & Prerequisites

- **Prerequisite:** `specs/EPIC_055_SUB` (`16/16` cards `done`) MUST complete before execution begins.
- **In Scope (19 secondary card/epic-touching modules):**
  1. Workflow & intake ops (`S1-01`): `cns_intake.py`, `cns_routing.py`, `cns_bulk.py`, `cns_review.py`, `cns_human_wait.py`, `cns_triggers.py`.
  2. Templates, hygiene & digests (`S1-02`): `cns_blueprints.py`, `cns_hygiene.py`, `cns_gc.py`, `cns_housekeep.py`, `cns_digest.py`.
  3. Outer-loop, rollback & repo utilities (`S2-01`): `cns_rollback.py`, `cns_chain.py`, `cns_bakeoff.py`, `cns_autopilot_kernel.py`, `cns_reflex.py`, `cns_cross_repo.py`, `cns_init.py`, `cns_publish_audit.py`.
- **Explicitly Out of Scope (inherently OS/network/standalone-file utilities):** Local OS services/containers/IDE scanners (`cns_service.py`, `cns_sandbox.py`, `cns_device.py`, `cns_top.py`, `cns_finops.py`, `cns_finops_parsers.py`, `cns_clients.py`, `cns_trust.py`, `cns_skills.py`, `cns_rules_lint.py`, `cns_deps.py`), outbound network bridges (`cns_webhooks.py`, `cns_openapi.py`, `cns_email_cos.py`, `cns_remote_transport.py`, `cns_llm_router.py`, `cns_community.py`, `cns_upstream.py`, `cns_acp.py`), and legacy file-native research tools (`knowledge.py`, `audit_state.py`, `claim_store.py`, `paper_trail.py`).
- **Standing Invariants:** Preserve 100% zero-overhead default `git_plain` behavior (`0` `sqlite3` imports / `0` `entry_points()` scans on routine CLI commands), fail-closed 3-state reads (`Readable | Redacted | Locked`), and strict `ViewerContext` multi-scope noninterference.

---

## §1 — Migrate Intake, Routing, Bulk, Review, Human-Wait & Trigger Modules (`S1-01`)

- Route card creation, reads, mutations, quarantine transitions, and lock acquisition in `framework/cns_intake.py`, `framework/cns_routing.py`, `framework/cns_bulk.py`, `framework/cns_review.py`, `framework/cns_human_wait.py`, and `framework/cns_triggers.py` through `ArtifactStoreProvider`, `LeaseProvider`, and `ViewerContext`.
- Ensure quarantined `#1 Inbox` drops (`cns_intake.py`) and multi-stream routing (`cns_routing.py`) preserve `PRIV-06` Ship-to-Notify `promoted_from` linkage and non-bypassable quarantine across `git_plain`, `companion_git`, and `sqlite_local`.
- Ensure `cns bulk`, `cns review`, `wait-human`/`resume-human`, and `wake_on:` trigger evaluation handle `Locked`/`Redacted` reads fail-closed (never coercing to `""` or leaking locked scope metadata).

---

## §2 — Migrate Blueprints, Hygiene, Shipped GC, Self-Housekeeping & Digests (`S1-02`)

- Route template/workflow/panel instantiation (`framework/cns_blueprints.py`), backlog hygiene (`framework/cns_hygiene.py`), shipped-card GC (`framework/cns_gc.py`), self-housekeeping (`framework/cns_housekeep.py`, preserving lazy `sqlite3` import inside DB functions), and weekly/strategy digests (`framework/cns_digest.py`) through `ArtifactStoreProvider`, `LeaseProvider`, and `ViewerContext`.
- Preserve `cns digest --strategy` fail-closed confinement (`0o600` local-private storage on `public`/`private_may_publish` repos) and zero-deletion invariants in `cns_gc.py` and `cns_housekeep.py` across non-POSIX mounts.

---

## §3 — Migrate Causal Rollback, Chains, Bakeoff, Autopilot, Reflexes, Cross-Repo, Init & Publish Audit (`S2-01`)

- Route card/decision/state/snapshot reads and writes in `framework/cns_rollback.py`, `framework/cns_chain.py`, `framework/cns_bakeoff.py`, `framework/cns_autopilot_kernel.py`, `framework/cns_reflex.py`, `framework/cns_cross_repo.py`, `framework/cns_init.py`, and `framework/cns_publish_audit.py` through `ArtifactStoreProvider`, `LeaseProvider`, `SnapshotProvider`, `ChangeSetProvider`, and `ViewerContext`.
- Ensure non-Git mounts fail closed cleanly on Git-only operations (e.g., `cns_chain.py` worktree spawn or `cns_publish_audit.py` Plane-2 Git history scan reports explicit `non_git_mount` capability status rather than crashing with `git` subprocess errors) while supporting full snapshot/revision rollback and cross-mount `ObjRef` links.

---

## §4 — Burn Down `_LEGACY_RAW_IO_DEBT` AST Ratchet & Multi-Backend Parity Suite (`S2-02`)

- Burn down `_LEGACY_RAW_IO_DEBT` and `_LEGACY_ATOMIC_DEBT` in `scripts/check_cns_invariants.py` to `0` for all 19 migrated secondary modules, leaving only documented inherently OS/network/legacy-research allowlist entries.
- Add `tests/test_storage_spi_wave2_parity.py` proving all 19 secondary workflows (`intake`, `routing`, `bulk`, `review`, `wait-human`, `triggers`, `blueprints`, `hygiene`, `gc`, `housekeep`, `digest`, `rollback`, `chain`, `bakeoff`, `autopilot`, `reflex`, `cross_repo`, `publish_audit`) execute cleanly across `git_plain`, `companion_git`, and `sqlite_local` (with zero `git` subprocesses on `sqlite_local` and strict `ViewerContext` isolation).

---

## §5 — Hardcore Cross-Epic Bug, Gap & Integration Hunt (`S2-03`, `D-20261218-02`)

- Execute a systematic inverted cross-seam bug, gap, failure-mode, and app-wide integration hunt across BOTH `EPIC_055_SUB` (Wave 1 SPI core, `git_plain`, `companion_git`, `sqlite_local`, plugins, recall shards, governance, board/sentinels/follow-ons, MCP, Dashboard) and `EPIC_056_P2M` (Wave 2 all 19 migrated secondary modules).
- Sweep CLI (`epic.py`), MCP server (`cns_mcp.py` / `cns_mcp_http.py`), Dashboard/Control (`cns_site.py` / `cns_control.py`), hooks, `init`/migration/rollback, `PRIV-*` & multi-scope isolation, lock/CAS/crash recovery, `non_git_mount` fail-closed behavior, zero-git-subprocess `sqlite_local`, and zero-overhead `git_plain`.
- Remediate every real P0/P1/P2 defect or gap with regression tests and verify green before advancing to `S3-01`.

---

## §6 — Docs/Assistant Sync, Full Verification & Cold Cross-Model `@verifier` Gate (`S3-01`, `D-20261218-01`)

- Refine the concise 2–3 line Storage-Agnostic Substrate SPI highlight in `README.md` (and `docs/i18n/README.*.md`), extend `docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md` with the 19-module parity & capability matrix and `non_git_mount` fail-closed guidance, and sync `docs/ARCHITECTURE.md`, `docs/PLATFORM_ARCHITECTURE_MAP.md`, `docs/FAQ.md`, `docs/VERIFICATION.md`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py` (+ `tests/test_cns_assistant.py`), `llms.txt`, and `specs/CNS_HOME.md`.
- Run full `python3 -m pytest -q`, `scripts/check_cns_invariants.py`, `epic.py validate --strict --fail-on-warnings`, `epic.py check-privacy --strict`, zero-overhead `git_plain` subprocess test, and a Cold Cross-Model Read-Only `@verifier` audit (`0 P0 / 0 P1 / 0 P2 PASS`).
