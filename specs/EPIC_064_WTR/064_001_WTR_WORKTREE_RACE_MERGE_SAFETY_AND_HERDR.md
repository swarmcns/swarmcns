# 064_001_WTR — Worktree Race Mode, Merge Safety, Port Isolation & Herdr Ecosystem Pack

**Epic:** `EPIC_064_WTR` (`v2.9.0`)  
**Master Orchestration:** [064_000_WTR_MASTER_ORCHESTRATION.md](064_000_WTR_MASTER_ORCHESTRATION.md)

---

## 1. Per-Slot Port Allocation, Read-Only Verifier Mode & Discard Backup Refs (`S1-01`)

### 1.1 Deterministic Per-Slot Localhost Port Ranges (`framework/cns_worktree.py`, `framework/cns_config.py`)
- Add optional repo configuration under `worktrees:` in `cns_repo_config.yaml` (with safe defaults and `git config cns.portStart` / `cns.portSpan` fallback override):
  - `port_start: 4100` (must be in `[1024, 65535]`)
  - `port_span: 10` (must be in `[1, 1000]`)
- On `spawn_worktree()` / `spawn_chain_worktree()`:
  - Compute the lowest non-overlapping `[port_base, port_base + port_span - 1]` range not currently assigned to any active lineage entry in `.cns-local/worktree_lineage.json` (falling back to slot-index math when `slot_index` is explicitly supplied).
  - Fail closed if the computed end port exceeds `65535` or `port_start < 1024`.
  - Persist `port_base`, `port_span`, and `read_only` in the lineage record and return them in JSON output (`CNS_WORKTREE_PORT_BASE`, `CNS_WORKTREE_PORT_SPAN`, `CNS_WORKTREE_PORT_END`).
  - Optionally export `CNS_WORKTREE_PORT_BASE` and `CNS_WORKTREE_PORT_SPAN` into spawned worktree metadata / helper `.cns-worktree-env` (excluded via `.git/info/exclude`, never tracked).

### 1.2 OS Read-Only Mode-Hardened Verifier Worktrees (`--read-only`)
- Add opt-in `read_only: bool = False` to `spawn_worktree()` and CLI `cns worktree spawn --read-only`:
  - After checkout (and optional CoW seed), chmod worktree directories to `0o555` and non-executable regular files to `0o444` (preserving `0o555` on already-executable files; never mutating `.git` metadata outside the worktree working tree or following symlinks outside the worktree root).
  - Provide `unlock_read_only_worktree(path)` called automatically before `gc_worktrees()` / worktree archive / removal so cleanup never fails with `EACCES`.
  - Record `read_only: true` in lineage and surface it in `cns worktree list` / `--json`.

### 1.3 Automatic Discard Safety Snapshots (`refs/cns-backups/*`)
- Add `snapshot_dirty_worktree(repo_root, wt_path, label)` using a temporary `GIT_INDEX_FILE` (`git read-tree HEAD`, `git add -A`, `git write-tree`, `git commit-tree`, `git update-ref refs/cns-backups/<utc-ts>-<safe-label> <commit>`) capturing both tracked changes and untracked non-ignored files without mutating the worktree's real Git index.
- Before any dirty worktree discard/removal in `gc_worktrees()` or explicit discard flow:
  - Refuse removal unless either the worktree is clean OR a verified `refs/cns-backups/*` snapshot commit was written first (verified via `git rev-parse --verify`).
- Add CLI `cns worktree backups [--prune --confirm]` (dry-run by default; refuses pruning snapshots belonging to an active race/worktree unless `--confirm` is explicitly passed after listing).

### 1.4 Lean 4 Module `#88` (`formal/lean/CnsFormal/WorktreeSafetyGateMatrix.lean`)
- Formalize the pure deterministic `evaluate_worktree_safety_gate(...)` decision matrix covering:
  - Port range bounds (`1024 <= base`, `base + span - 1 <= 65535`, no active-slot overlap),
  - Read-only checkout permission discipline (`read_only` -> write operations refused; symlink escape refused),
  - Discard snapshot precondition (`dirty` without verified backup ref -> refused; active-run backup prune -> refused).
- Mirror the exact decision function in Python (`framework/cns_worktree.py`) with exhaustive unit tests verifying 100% parity with the Lean 4 truth table (`0 sorry`).

---

## 2. Best-of-N Worktree Race, Ranked Compare & Atomic Verified Land (`S1-02`)

### 2.1 Race Manifest & Isolation (`framework/cns_worktree_race.py`)
- Store race manifests in `0o600` `.cns-local/worktree_races/<race_id>.json` (strictly `.gitignored`, atomic write + `fcntl`/`msvcrt` lock, repo-scoped).
- Schema fields: `race_id`, `repo_root`, `epic`, `card_id`, `base_ref`, `fork_sha`, `created_at`, `status` (`active | landed | aborted`), `slots[]` (`slot`, `label`, `branch`, `worktree_path`, `port_base`, `port_span`, `status`: `running | landed | skipped | archived | failed`, `landed_sha`, `archived_at`).
- Branch naming: `cns/race/<race_id>/<slot>-<safe-label>` forked strictly from `fork_sha`.

### 2.2 CLI Commands (`framework/epic.py` → `cns worktree race | compare | land | race-abort`)
- **`cns worktree race --card <ID> [--epic <E>] --slots <N> [--labels a,b,c] [--base <ref>] [--cow-seed] [--read-only-verifier] [--json]`:**
  - Enforces soft cap `N <= 8` (configurable `worktrees.max_race_slots`), validates clean/valid `base_ref`, records immutable `fork_sha`, spawns N worktrees with disjoint port blocks via `S1-01`, and emits the manifest summary.
- **`cns worktree compare <race_id> [--diff <a> <b>] [--json]`:**
  - Read-only evaluation of every slot strictly against `fork_sha` (never the moving base tip):
    - `head_sha`, `commits_ahead`, `files_changed`, `insertions`, `deletions`, `dirty_count`,
    - **Verification receipt binding:** inspects SwarmCNS verification receipts (`epic.py verify` / `.cns-local/verify_receipts.jsonl`) bound to the slot's exact clean `head_sha`: `verified` | `stale` (receipt for older SHA) | `failed` | `not_run`.
    - **Pairwise overlap:** files modified by both slot `a` and slot `b` relative to `fork_sha`.
  - **Deterministic ranking order (no arbitrary heuristic scores):**
    1. `verify_state` (`verified > not_run > stale > failed`),
    2. `has_commits` (`commits_ahead > 0`),
    3. `is_clean` (`dirty_count == 0`),
    4. `slot` number ascending.
  - `--diff <a> <b>` outputs the unified `git diff <slot_a_sha> <slot_b_sha>`.
- **`cns worktree land <race_id> --winner <slot> --expected-sha <sha> [--expected-base <sha>] [--allow-unverified] [--archive-losers] [--json]`:**
  - Evaluates Lean 4 `#89` (`WorktreeRaceLandGateMatrix.lean`):
    - Refuses if winner worktree is dirty, if winner `HEAD != expected_sha`, if base ref drifted (`current_base != expected_base` when supplied, or `!= fork_sha` if `--expected-base` omitted without `--allow-base-advance`), or if `verify_state != verified` unless `--allow-unverified` is explicitly set.
  - **Detached merge-tree atomic CAS merge:**
    - When `base_ref` is not checked out in any worktree: creates a temporary plugin-owned detached worktree at `current_base`, runs `git merge --no-ff <expected_sha>`, verifies merge succeeded cleanly, advances `base_ref` via atomic 3-arg `git update-ref refs/heads/<base> <merge_sha> <current_base>`, and removes the temporary detached merge worktree.
    - When `base_ref` IS checked out in the primary checkout: refuses unless primary checkout is verified clean (`git status --porcelain == ""`) and `--allow-checked-out-merge` is passed, then performs `--no-ff` merge with rollback on failure.
  - **Conflict handling:** On merge conflict, leaves conflict metadata cleanly reported (never silently corrupting base ref; temporary detached worktree cleaned up cleanly on abort or preserved with path printed for manual resolution).
  - **Loser archival (`--archive-losers`):** Removes clean non-winner worktrees (creating `refs/cns-backups/*` first if any loser is dirty — never `--force` without snapshot) while **always preserving every loser branch**.

### 2.3 Lean 4 Module `#89` (`formal/lean/CnsFormal/WorktreeRaceLandGateMatrix.lean`)
- Formalize `evaluate_worktree_race_land_gate(...)` proving:
  - Dirty winner -> always refused,
  - SHA mismatch (`head != expected_sha`) -> always refused,
  - Base drift without explicit updated `expected_base` -> always refused,
  - Unverified winner without explicit `--allow-unverified` -> always refused,
  - Checked-out dirty target -> always refused,
  - Loser branches are never scheduled for deletion during land.

---

## 3. `outside_conflict` Merge-Resolution Audit (`S1-03`)

### 3.1 Pure-Stdlib Merge Audit Engine (`framework/cns_merge_audit.py`)
- `audit_merge_commit(repo_root, commit_sha="HEAD")`:
  - Verifies `commit_sha` has `>= 2` parents (`p1`, `p2`); returns clean `not_a_merge` structured status for single-parent commits.
  - Checks Git version (`>= 2.38` required for `git merge-tree --write-tree`); fails closed with explicit `git_version_unsupported` diagnostic on older Git.
  - Runs `git merge-tree --write-tree --name-only <p1> <p2>` (exit `0` = clean auto-merge tree `<auto_tree>`; exit `1` = conflicted auto-merge tree `<auto_tree>` + conflicted path list).
  - Computes `changed_vs_auto = git diff --name-only <auto_tree> <commit_sha>` (for clean merges, ANY diff vs `<auto_tree>` is an evil-merge / outside-conflict edit; for conflicted merges, `outside_conflict_paths = sorted(set(changed_vs_auto) - set(conflicted_paths))`).
  - Also computes per-file diffstat and hunk summary for every `outside_conflict_paths` entry.
  - Returns structured result: `commit_sha`, `parents`, `had_conflicts`, `conflicted_paths`, `outside_conflict_paths`, `is_clean_resolution` (`len(outside_conflict_paths) == 0`), `diffstat`.
- `audit_merge_range(repo_root, rev_range)` scans all merge commits in `git rev-list --merges <rev_range>`.

### 3.2 CLI & PR Proof Integration (`framework/epic.py`, `framework/cns_proof.py`)
- CLI: `cns merge-audit [<commit_or_range>] [--strict] [--json]` (`--strict` exits non-zero when any `outside_conflict_paths` are found).
- Optional PR Proof integration: `cns check-pr --audit-merges` includes a concise **Merge Resolution Audit** row in the PR proof summary & `Merge Confidence` banner (clean vs. `N` outside-conflict files flagged for human review).

---

## 4. Thin `Apache-2.0` Herdr Plugin, `herdr-dagr` JSON Export & Integration Pack (`S1-04`)

### 4.1 Thin `Apache-2.0` Herdr Plugin (`plugins/herdr-swarmcns/`)
- Files (all licensed `Apache-2.0` under SwarmCNS Edge):
  - `plugins/herdr-swarmcns/LICENSE` (`Apache-2.0`)
  - `plugins/herdr-swarmcns/herdr-plugin.toml` (`id = "swarmcns.cns"`, `version = "2.9.0"`, `min_herdr_version = "0.7.4"`, `platforms = ["macos", "linux"]`)
  - `plugins/herdr-swarmcns/README.md` (clear third-party positioning: *"SwarmCNS for Herdr"*, 1-command install, keybinding snippets, zero Herdr internal protocol coupling)
  - `plugins/herdr-swarmcns/scripts/` (`cns-top.sh`, `cns-status.sh`, `cns-race-compare.sh`, `cns-board-tail.sh`, `cns-dashboard.sh`, `common.sh` — resolves `cns` / `~/.cns/bin/cns` cleanly, fails loudly with install hint if missing, never uses Herdr's unstable internal `agent start`/`agent prompt` APIs).
- Update `scripts/install_plugin.py` to support `--target herdr` (copies/links `plugins/herdr-swarmcns/` into user's target prefix cleanly, with `--check` parity).

### 4.2 `PRIV-06`-Safe `herdr-dagr` JSON Export Adapter (`framework/cns_dagr_export.py`)
- CLI: `cns export --format herdr-dagr [--epic <E>] [--out <path>] [--include-private] [--json]`
- Pure-stdlib exporter producing valid `herdr-dagr` DAG run JSON:
  - Nodes: epics as foldable project rows + cards as task/attempt rows with `depends_on` edges, `status`, `owner`, `stage`, and `gate` join nodes.
  - Evidence tier mapping:
    - Valid SHA-256 `cns verify` receipt -> `verified`
    - `done` without receipt -> `reported`
    - `in_progress` -> `heuristic`
    - `todo` / `blocked` / unverified -> `asserted`
  - **Fail-closed `PRIV-06` boundary:** Excludes `local_private` / `private` epics, cards, and paths by default (`include_private=False`), and refuses writing private data into any tracked Git path even if `--include-private` is passed.

### 4.3 Herdr Integration Guide (`examples/integrations/herdr-with-swarmcns.md`)
- Practical guide for Herdr users: running Claude Code / Codex / OpenCode panes inside Herdr backed by SwarmCNS (`cns init`, `cns top` in a Herdr split pane, `cns worktree race` across Herdr panes, `cns export --format herdr-dagr`, and MCP configuration). Update `examples/integrations/README.md`.

---

## 5. MCP/Dashboard Surfaces, 14-Locale i18n, 50th Handbook & `v2.9.0` Sync (`S2-01`)

- **MCP (`framework/cns_mcp.py`):** Add read-only `cns_worktree_race_status` and `cns_merge_audit` (`full` + `read` profiles; keep `core=20` profile completely unchanged!).
- **Dashboard (`framework/cns_site.py`, `framework/site_assets/app.js`, `styles.css`, `i18n/*.json`):**
  - Read-only `GET /api/worktrees/races` endpoint with viewer-isolated cache (`viewer_clearance_hash` in key!) returning active/recent races, port ranges, and verification statuses.
  - Compact **Worktree Races & Ports** section in Dashboard Overview/Worktrees panel with zero hardcoded English — native translations across all **14 locales** (`en, es, fr, de, pt, ja, zh, zh-TW, ar, ko, hi, it, nl, he`) and RTL safety (`ar`, `he`), passing `tests/test_i18n_v110.py` and `scripts/check_cns_invariants.py`.
- **Docs, Handbook #50 & `v2.9.0` Version Sync:**
  - Add 50th handbook: `docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md` (linked in `docs/handbooks/README.md`).
  - Sync `framework/cns_version.py` (`2.9.0`), `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py`, `docs/CLI_REFERENCE.md`, `docs/DASHBOARD_TOUR.md`, `docs/INSTALLATION.md`, `docs/FAQ.md`, `docs/VERIFICATION.md`, `CHANGELOG.md`, `README.md`, `QUICKSTART.md`, `specs/CNS_HOME.md`, `pyproject.toml`, and all 14 `docs/i18n/` front doors + version manifests.

---

## 6. Verification, Cold Cross-Model QA & `v2.9.0` Release (`S3-01`)

- Lean 4: `89` modules (`#88` + `#89`), `0 sorry`, `0 axiom`.
- TLA+: all existing models green (`28/28` TLC).
- Static invariants: `python3 scripts/check_cns_invariants.py` PASS (`0` raw-IO debt, `0` unkeyed caches, `0` legacy brand tokens, `14`-locale i18n parity).
- Full pytest suite + real-git E2E tests for `race` / `compare` / `land` / `merge-audit` / `read-only` / `backups` / `herdr-dagr` export / `herdr-plugin.toml` manifest validation.
- Gate 5B live local upgrade + real-browser Dashboard QA (`0` console/4xx/5xx errors).
- Cold Cross-Model `@verifier` PASS (`0 P0 / 0 P1 / 0 P2`) on final HEAD.
- Release Playbook Gates 0–6 (`v2.9.0` tag, push, green CI, GitHub Release, PyPI, MCP Registry, Discussion `#8`, local `~/.cns` upgrade, post-release `cns gc --shipped --apply`).
