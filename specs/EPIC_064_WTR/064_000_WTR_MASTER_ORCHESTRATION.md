# 064_000_WTR — Master Orchestration: `v2.9.0` Worktree Race Mode, Merge Safety, Herdr Pack, Sub-500ms Dashboard & Hebbian UX

**Epic:** `EPIC_064_WTR`  
**Target Release:** `SwarmCNS™ v2.9.0` (Minor release on top of `v2.8.1`)  
**Child Specifications:**
- [064_001_WTR_WORKTREE_RACE_MERGE_SAFETY_AND_HERDR.md](064_001_WTR_WORKTREE_RACE_MERGE_SAFETY_AND_HERDR.md) — Worktree Race Mode, Port Isolation, Merge Safety & Herdr Ecosystem Pack (`S1-01`..`S1-04`)
- [064_002_WTR_DASHBOARD_PERF_AND_HEBBIAN_UX.md](064_002_WTR_DASHBOARD_PERF_AND_HEBBIAN_UX.md) — Sub-500ms Progressive Dashboard, Polling/FinOps Performance & Hebbian Canvas UX Polish (`S1-05`..`S1-07`)
**Live Execution State:** `_cns/STATE.md`, `_cns/work/`, `_cns/generated/LEDGER.md`, `_cns/generated/DAG.md`

---

## 1. Objective & Scope

`v2.9.0` combines two high-impact tracks into one cohesive minor release:

### Track A — Worktree Race Mode, Merge Safety, Port Isolation & Herdr Ecosystem Pack (`064_001_WTR`)
1. **Deterministic Per-Slot Localhost Port Isolation, Read-Only Verifier Worktrees & Discard Backup Refs (`S1-01`):**
   - Non-overlapping localhost port blocks (`CNS_WORKTREE_PORT_BASE` / `CNS_WORKTREE_PORT_SPAN`) allocated automatically on `cns worktree spawn` so parallel agents running dev servers, Playwright, or browser QA never collide on `localhost:3000`.
   - Optional OS read-only checkout hardening (`--read-only`: `0555` directories, `0444` non-executable files preserving executable bits, cleanly reversible on remove/gc) for read-only `@verifier` worktrees.
   - Automatic pre-discard safety snapshots (`refs/cns-backups/<ts>-<slot>`) capturing dirty tracked + untracked files via temporary Git index before any destructive worktree discard/prune, plus dry-run-by-default `cns worktree backups` inspection/pruning (Lean 4 `#88`).
2. **Best-of-N Competing Worktree Race, Ranked Compare & Atomic Verified Land (`S1-02`):**
   - `cns worktree race` fans out N competing attempts for a single card/prompt from a recorded `fork_sha` with isolated branches, disjoint port blocks, optional CoW seeding, and a crash-safe `0o600` `.cns-local/worktree_races/<race_id>.json` manifest.
   - `cns worktree compare` evaluates each slot against `fork_sha` (never a moving base tip), ranks slots deterministically by cryptographic `cns verify` receipt status (`verified > not_run > stale > failed`), commit presence, cleanliness, and pairwise file overlap, and supports `--diff <a> <b>`.
   - `cns worktree land` pins `--expected-sha` and `--expected-base`, enforces Lean 4 `#89` (`WorktreeRaceLandGateMatrix.lean`), performs a `--no-ff` merge inside a detached plugin-owned merge worktree, advances the target ref via atomic 3-arg `git update-ref` compare-and-swap, and optionally archives finished losers while **preserving all loser branches**.
3. **`outside_conflict` Merge-Resolution Audit (`S1-03`):**
   - `cns merge-audit` analyzes two-parent merge commits using `git merge-tree --write-tree` (Git `>= 2.38`, fail-closed clean diagnostic on older Git) to flag every path/hunk modified *outside* Git's automatic merge conflicts, with optional wiring into `cns check-pr --audit-merges` and PR Proof `Merge Confidence`.
4. **Thin `Apache-2.0` Herdr Plugin, `herdr-dagr` JSON Export Adapter & Integration Pack (`S1-04`):**
   - Zero-protocol-fragility `Apache-2.0` plugin (`plugins/herdr-swarmcns/`) exposing Herdr split-pane actions (`top`, `status`, `race-compare`, `board-tail`, `dashboard`) backed strictly by the standard `cns` CLI, plus `PRIV-06`-safe `cns export --format herdr-dagr`, `scripts/install_plugin.py --target herdr`, and `examples/integrations/herdr-with-swarmcns.md`.

### Track B — Sub-500ms Progressive Dashboard, Polling Performance & Hebbian Canvas UX Polish (`064_002_WTR`)
5. **Dashboard Polling & FinOps CPU Fix (`S1-05`):**
   - Replace `O(Events × Cards)` linear window scan in `cns_finops.py` with indexed/bisected lookup + mtime-cached `compute_finops_leaderboard()` / `usage_24h`; wrap `enrich_board_payload()` in `repo_scan_scope()`; add viewer-isolated `/api/board` cache (`< 50 ms` `304`); memoize completed-epic `proof_readiness` by epic mtime; use `allow_stale_when_busy=True` + async refresh on `/api/snapshot.json` polling.
6. **Hebbian Canvas Theme Resolution, Macro Controls, Pop-Open Legend & Collision Layout (`S1-06`):**
   - Resolve CSS `light-dark()` & nested `var()` tokens in `resolveThemeVarsMap()` before Canvas 2D and PNG/SVG export + redraw on theme/`prefers-color-scheme` changes (fixing black nodes/labels and green stroke bleed across System/Dark/Light); wire `Cross-epic only` & `Edge limit` into Macro View + align Macro KPIs; add non-obstructing pop-open mode-aware Key/Legend popover (closed by default); add Macro super-node circle-collision separation (`>= rA + rB + 26px`) & outer halo ring for isolated epics.
7. **Progressive Overview-First Dashboard Loading (`S1-07`):**
   - Live `cns ui` serves `< 100 ms` TTFB App Shell with content-hashed cacheable static assets (`/assets/app.js`, `/assets/styles.css`, `/assets/i18n/<lang>.json`) + `< 400 KB` Overview bootstrap tier (`< 500 ms` paint) + background & on-demand secondary-tab hydration with per-tab skeletons + startup cache pre-warm thread (keeping static `build_site()` / `export-public` single-file HTML 100% self-contained).

### Track C — Surfaces, 14-Locale i18n, Handbook #50 & Release (`S2-01`, `S3-01`)
8. **MCP/Dashboard Surfaces, 14-Locale i18n, Assistant Knowledge, 50th Handbook & `v2.9.0` Sync (`S2-01`):**
   - Read-only MCP tools (`cns_worktree_race_status`, `cns_merge_audit`) keeping `core=20` unchanged; Dashboard Worktree Races / Ports panel + complete 14-locale native i18n & RTL parity for Track A + Track B (`Legend`, Macro KPIs, Progressive skeletons, Worktree Races); 50th handbook (`docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md`); Assistant Knowledge, CLI Reference, FAQ, 14 `docs/i18n/` front doors, and all `v2.9.0` version manifests.
9. **Formal Verification, Gate 5B Live Chrome QA, Cold Cross-Model `@verifier` & `v2.9.0` Release Gate (`S3-01`):**
   - Lean 4 `#88` + `#89` (`89` modules, `0 sorry`), TLA+ `28/28`, `check_cns_invariants.py`, full pytest suite, Gate 5B live upgrade + real-browser Chrome QA (System/Dark/Light Hebbian screenshots, `< 500 ms` Overview paint, `< 100 ms` `/api/board` poll, HTML showcase deck), Cold Cross-Model `@verifier` PASS (`0 P0 / 0 P1 / 0 P2`), and Release Playbook Gates 0–6.

---

## 2. Wave & DAG Architecture (9 Cards — Zero File Collisions)

| Wave | Cards | Parallelism | Disjoint Ownership |
| :--- | :--- | :--- | :--- |
| **Wave 1A** | `S1-01`, `S1-03`, `S1-04`, `S1-05` | 4 parallel `workspace: "share"` workers | `S1-01`: `cns_worktree.py`, `cns_config.py`, Lean `#88`; `S1-03`: `cns_merge_audit.py`, `cns_proof.py`; `S1-04`: `plugins/herdr-swarmcns/**`, `cns_dagr_export.py`, `install_plugin.py`, `examples/integrations/`; `S1-05`: `cns_finops.py`, `cns_site.py` (perf caches + `/api/board`) |
| **Wave 1B** | `S1-02` (after `S1-01`), `S1-06` | 2 parallel `workspace: "share"` workers | `S1-02`: `cns_worktree_race.py`, `epic.py` (CLI wiring), Lean `#89`; `S1-06`: `site_assets/app.js`, `site_assets/styles.css`, Hebbian tests (`light-dark()`, Macro controls, pop-open Legend, collision layout) |
| **Wave 1C** | `S1-07` (after `S1-05`, `S1-06`) | 1 `workspace: "share"` worker | `cns_site.py`, `site_assets/index.html`, `site_assets/app.js`, `site_assets/styles.css` (progressive App Shell, Overview tier, background/on-demand tab hydration, startup pre-warm) |
| **Wave 2** | `S2-01` (after `S1-01`..`S1-07`) | 1 `workspace: "share"` worker | `cns_mcp.py`, `cns_site.py`, `site_assets/**` (Worktree Races UI + all 14-locale i18n keys), `CNS_ASSISTANT_KNOWLEDGE.md`, `cns_control.py`, `cns_version.py`, `docs/**`, `README.md`, `QUICKSTART.md`, `CHANGELOG.md`, `pyproject.toml` |
| **Wave 3** | `S3-01` (after `S2-01`) | Coordinator + Cold Cross-Model `@verifier` | Full pytest, Lean 4 (`89` modules, `0 sorry`), TLA+, `check_cns_invariants.py`, Gate 5B live upgrade & Chrome visual/perf QA + showcase deck, Release Playbook Gates 0–6 (`v2.9.0`) |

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
