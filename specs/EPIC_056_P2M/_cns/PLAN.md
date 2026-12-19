# Storage Substrate SPI Wave 2: Secondary Module Parity Migration — Plan

Stages, gates and fixed times only. Work items are cards in `work/`; refer to them by id and keep their detail out of this file. Sequencing is dependency order (`depends_on` on the cards) unless a fixed time below says otherwise.

## Stages

- **S1 — Workflow, Intake, Blueprint & Hygiene Parity:** Migrate intake/routing/bulk/review/human-wait/triggers (`S1-01`) and blueprints/hygiene/gc/housekeep/digest (`S1-02`) in parallel onto `ArtifactStoreProvider` + `LeaseProvider` + `ViewerContext`.
- **S2 — Outer-Loop Parity, AST Ratchet Burn-Down & Cross-Epic Bug Hunt:** Migrate rollback/chains/bakeoff/autopilot/reflex/cross-repo/init/publish-audit (`S2-01`), burn `_LEGACY_RAW_IO_DEBT` to `0` for all 19 modules and ship full `sqlite_local`/`companion_git` parity tests (`S2-02`), and run a hardcore cross-seam bug, gap, failure-mode & whole-app integration hunt across BOTH `EPIC_055_SUB` and `EPIC_056_P2M` with full remediation (`S2-03`, `D-20261218-02`).
- **S3 — Docs/Assistant Sync & Cold Verification Gate:** Sync `README.md` (+ `docs/i18n/README.*.md`), `STORAGE_SUBSTRATE_SPI_HANDBOOK.md`, core docs/FAQ/`llms.txt`, `$0` Assistant, and `CNS_HOME.md` (`D-20261218-01`), then pass full pytest, AST invariants, and Cold Cross-Model `@verifier` (`S3-01`).

## Gates

| Gate | Meaning (exit condition) | Cards |
|---|---|---|
| **G1-WORKFLOW-PARITY** | Intake, routing, bulk, review, human-wait, triggers, blueprints, hygiene, gc, housekeep, and digest pass across `git_plain`, `companion_git`, and `sqlite_local`. | `S1-01`, `S1-02` |
| **G2-OUTERLOOP-PARITY** | Rollback, chains, bakeoff, autopilot, reflex, cross-repo, init, and publish-audit pass across backends, `_LEGACY_RAW_IO_DEBT` burns to `0` for all 19 modules, and the cross-epic `EPIC_055_SUB` + `EPIC_056_P2M` bug/gap/integration hunt closes with `0` open P0/P1/P2 findings. | `S2-01`, `S2-02`, `S2-03` |
| **G3-PARITY-VERIFY** | Docs/handbook/README/i18n/assistant/`CNS_HOME.md` synced, full `pytest` + `check_cns_invariants.py` + zero-overhead gate green, Cold Cross-Model `@verifier` signs off `0 P0/P1/P2 PASS`. | `S3-01` |

## Streams (optional)

<!-- Use when the epic's work splits into parallel streams: one row per stream, matching the `stream:` field on its cards (`epic.py ready --stream`). Entry and exit are conditions or gates, never dates; sequencing is the cards' `depends_on`. Delete this section if the epic has no streams. -->

| Stream | Scope (cards or stages) | Entry | Exit |
|---|---|---|---|

## Fixed times (the only times in this plan)

<!-- External deadlines and fixed commitments (submission windows, review dates, public-release dates Project Owner has approved). `epic.py state` lists the upcoming dated rows in STATE.md; put the date in the Time column ("Mon Oct 12, 09:30 ET" or "2026-10-12"). Mark a row finished by writing **Done** in its Time cell (it then drops out of the generated "Next fixed times" list) and keep it for the record. Fixed times for this epic are rows here, not prose elsewhere. -->

| Item | Time | Rule |
|---|---|---|
