# 064_000_WTR — Master Orchestration: `v2.9.0` Best-of-N Worktree Race Mode, Merge Safety, Port Isolation & Herdr Ecosystem Pack

**Epic:** `EPIC_064_WTR`  
**Target Release:** `SwarmCNS™ v2.9.0` (Minor release on top of `v2.8.1`)  
**Child Specification:** [064_001_WTR_WORKTREE_RACE_MERGE_SAFETY_AND_HERDR.md](064_001_WTR_WORKTREE_RACE_MERGE_SAFETY_AND_HERDR.md)  
**Live Execution State:** `_cns/STATE.md`, `_cns/work/`, `_cns/generated/LEDGER.md`, `_cns/generated/DAG.md`

---

## 1. Objective & Scope

`v2.9.0` upgrades SwarmCNS's isolated Git worktree execution and merge-safety engine with five cohesive, zero-dependency capabilities — plus a thin, protocol-resilient `Apache-2.0` Herdr terminal plugin and `herdr-dagr` JSON export adapter:

1. **Deterministic Per-Slot Localhost Port Isolation, Read-Only Verifier Worktrees & Discard Backup Refs (`S1-01`):**
   - Non-overlapping localhost port blocks (`CNS_WORKTREE_PORT_BASE` / `CNS_WORKTREE_PORT_SPAN`) allocated automatically on `cns worktree spawn` so parallel agents running dev servers, Playwright, or browser QA never collide on `localhost:3000`.
   - Optional OS read-only checkout hardening (`--read-only`: `0555` directories, `0444` non-executable files preserving executable bits, cleanly reversible on remove/gc) for read-only `@verifier` worktrees.
   - Automatic pre-discard safety snapshots (`refs/cns-backups/<ts>-<slot>`) capturing dirty tracked + untracked files via temporary Git index before any destructive worktree discard/prune, plus dry-run-by-default `cns worktree backups` inspection/pruning.
2. **Best-of-N Competing Worktree Race, Ranked Compare & Atomic Verified Land (`S1-02`):**
   - `cns worktree race` fans out N competing attempts for a single card/prompt from a recorded `fork_sha` with isolated branches, disjoint port blocks, optional CoW seeding, and a crash-safe `0o600` `.cns-local/worktree_races/<race_id>.json` manifest.
   - `cns worktree compare` evaluates each slot against `fork_sha` (never a moving base tip), ranks slots deterministically by cryptographic `cns verify` receipt status (`verified > not_run > stale > failed`), commit presence, cleanliness, and pairwise file overlap, and supports `--diff <a> <b>`.
   - `cns worktree land` pins `--expected-sha` and `--expected-base`, enforces the Lean 4 `#89` land gate (`WorktreeRaceLandGateMatrix.lean`), performs a `--no-ff` merge inside a detached plugin-owned merge worktree, advances the target ref via atomic 3-arg `git update-ref` compare-and-swap (never dirtying the user's checkout when target isn't checked out), and optionally archives finished losers while **preserving all loser branches**.
3. **`outside_conflict` Merge-Resolution Audit (`S1-03`):**
   - `cns merge-audit` analyzes two-parent merge commits using `git merge-tree --write-tree` (Git `>= 2.38`, fail-closed clean diagnostic on older Git) to flag every path/hunk modified *outside* Git's automatic merge conflicts — exposing silent scope creep during conflict resolution, with optional wiring into `cns check-pr --audit-merges` and PR Proof `Merge Confidence`.
4. **Thin `Apache-2.0` Herdr Plugin, `herdr-dagr` JSON Export Adapter & Integration Pack (`S1-04`):**
   - Zero-protocol-fragility `Apache-2.0` plugin (`plugins/herdr-swarmcns/`) exposing Herdr split-pane actions (`top`, `status`, `race-compare`, `board-tail`, `dashboard`) backed strictly by the standard `cns` CLI (immune to Herdr internal socket/agent API churn), ready for standalone companion mirroring (`herdr-plugin` topic on GitHub).
   - `PRIV-06`-safe `cns export --format herdr-dagr` JSON adapter mapping SwarmCNS verification receipts onto `herdr-dagr` evidence tiers (`verified`, `reported`, `heuristic`, `asserted`).
   - Turnkey guide `examples/integrations/herdr-with-swarmcns.md` and `scripts/install_plugin.py --target herdr`.
5. **MCP/Dashboard Surfaces, 14-Locale i18n, Assistant Knowledge, 50th Handbook & `v2.9.0` Sync (`S2-01`):**
   - Read-only MCP tools (`cns_worktree_race_status`, `cns_merge_audit`) in `full`/`read` profiles while keeping `core=20` unchanged; Dashboard Worktree Races / Port Ranges / Merge Audit surfaces localized across all 14 locales (RTL-safe for `ar`/`he`); 50th operational handbook (`docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md`); Assistant Knowledge, CLI Reference, FAQ, 14 `docs/i18n/` front doors, and all `v2.9.0` version manifests synced.
6. **Formal Verification, Cross-Model Cold `@verifier` & `v2.9.0` Release Gate (`S3-01`):**
   - Lean 4 `#88` (`WorktreeSafetyGateMatrix.lean`) and `#89` (`WorktreeRaceLandGateMatrix.lean`) compiled with `0 sorry`, TLA+ / AST ratchets / full pytest suite / Gate 5B live upgrade & browser QA, Cold Cross-Model `@verifier` PASS (`0 P0 / 0 P1 / 0 P2`), and Release Playbook Gates 0–6.

---

## 2. Wave & DAG Architecture

| Wave | Cards | Parallelism | Disjoint Ownership |
| :--- | :--- | :--- | :--- |
| **Wave 1 (Foundation & Core)** | `S1-01` → `S1-02`; `S1-03` & `S1-04` in parallel | Up to 3 parallel `workspace: "share"` workers (`S1-01`, `S1-03`, `S1-04`), then `S1-02` after `S1-01` | `S1-01`: `cns_worktree.py`, `cns_config.py`, Lean `#88`; `S1-03`: `cns_merge_audit.py`, `cns_proof.py`; `S1-04`: `plugins/herdr-swarmcns/**`, `cns_dagr_export.py`, `install_plugin.py`, `examples/integrations/`; `S1-02`: `cns_worktree_race.py`, Lean `#89` (shared `epic.py` CLI wiring integrated cleanly per wave) |
| **Wave 2 (Surfaces, i18n & Docs)** | `S2-01` (depends on `S1-01`, `S1-02`, `S1-03`, `S1-04`) | 1 worker + `@verifier` | `cns_mcp.py`, `cns_site.py`, `site_assets/**`, `CNS_ASSISTANT_KNOWLEDGE.md`, `cns_control.py`, `cns_version.py`, `docs/**`, `README.md`, `QUICKSTART.md`, `CHANGELOG.md`, `pyproject.toml`, manifests |
| **Wave 3 (Hardening, Cold QA & Release)** | `S3-01` (depends on `S2-01`) | Coordinator + Cold Cross-Model `@verifier` | Full pytest, Lean 4 (`89` modules, `0 sorry`), TLA+, `check_cns_invariants.py`, Gate 5B live upgrade & browser QA, Release Playbook Gates 0–6 (`v2.9.0`) |

---

## 3. Standing Invariants & Non-Negotiables

1. **Zero external runtime dependencies:** All new Python modules remain pure stdlib (`subprocess`, `json`, `os`, `stat`, `hashlib`, `pathlib`, `tempfile`); Herdr plugin scripts remain pure POSIX/bash calling `cns`.
2. **Fail-closed safety & zero data loss:**
   - Never run `git worktree remove --force` on dirty worktrees without first recording a verified `refs/cns-backups/*` snapshot (or explicit refusal).
   - `cns worktree land` NEVER silently deletes loser branches and NEVER advances a target ref without exact `expected_sha` + `expected_base` atomic 3-arg `git update-ref` compare-and-swap.
   - `cns export --format herdr-dagr` strictly enforces `PRIV-06` (default excludes private/local_private streams and paths).
3. **Zero raw-IO debt & cache isolation:** Respect `scripts/check_cns_invariants.py` (no new raw-IO debt in migrated SPI modules; every Dashboard API cache key includes `viewer_clearance_hash`).
4. **License boundary:** `plugins/herdr-swarmcns/` carries `Apache-2.0` (`SwarmCNS Edge`, matching `plugins/LICENSE`); core Python modules under `framework/` carry `FSL-1.1-Apache-2.0`.
5. **External actions boundary:** Creating/pushing any brand-new companion GitHub repo (`swarmcns/herdr-swarmcns`) or posting external community PRs/announcements happens only after explicit Project Owner approval (never autonomously).
6. **Release Playbook Gate 0–6:** Do not push or tag `v2.9.0` until Gates 0–5 (including Gate 5B live upgrade + browser QA and Cold Cross-Model `@verifier` `0 P0/P1/P2`) pass on the final HEAD.
