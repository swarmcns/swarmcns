# Worktree Race Mode, Merge Safety & Herdr Ecosystem Handbook

A practical guide to running parallel best-of-N candidate worktrees with isolated localhost ports, verifying clean merge resolutions, safeguarding dirty worktrees before cleanup, and pairing SwarmCNS™ with Herdr terminal workspaces.

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Real-World Use Cases](#2-real-world-use-cases)
3. [Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

When several AI agents race to solve the same hard task on one laptop, three everyday hazards show up quickly: colliding dev-server ports, accidental edits hidden inside merge commits, and lost uncommitted work during cleanup. **Worktree Race Mode** and its companion safety guards remove those hazards with plain Git primitives and deterministic checks.

Every candidate slot starts from one immutable fork commit, receives its own non-overlapping localhost port range, and can be ranked read-only by verification receipt state before a single atomic compare-and-swap merge lands the winner. All non-winning branches stay preserved by default, and dirty worktrees are never removed without first writing a verified recovery snapshot under `refs/cns-backups/*`.

Teams running agents inside [Herdr](https://github.com/herdrdev/herdr) can install the **Apache-2.0 SwarmCNS for Herdr** integration for a native `herdr-app` GPUI-Kit cockpit (`Epics`, `Races`, `Board`, `Fleet`), desktop layout and link inspector, `herdr-core` (`hc`) `OSC 7501`/`OSC 7577` protocol bridge, agent templates, backwards-compatible Herdr TUI actions, and privacy-filtered `herdr-dagr` DAG exports.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role or Workflow | Trigger | Outcome |
| :--- | :--- | :--- |
| **Hard-bug bakeoff** | Two or three agents try different fixes for the same issue | Parallel isolated worktrees fork from one commit, run tests on disjoint ports, and rank deterministically before landing one winner |
| **Read-only verifier review** | An independent reviewer agent checks a candidate checkout | OS read-only permissions prevent accidental edits to source files while keeping cleanup automatic on unlock |
| **Evil-merge detection** | A PR contains a merge commit with manual edits | `cns merge-audit` flags any file touched outside automatic conflict regions before review sign-off |
| **Safe workspace cleanup** | A developer discards or prunes stale linked worktrees | Dirty trees refuse deletion unless a verified `refs/cns-backups/*` snapshot commit exists first |
| **Herdr v2 cockpit & `hc` bridge** | Engineers run Claude Code, Codex, or OpenCode side-by-side in `herdr-app` and `herdr-core` | Native GPUI-Kit tabs, pane badges, `cns+repo://` link inspector, `OSC 7501`/`7577` framing, and `hc` board relay run directly in the desktop workspace |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose card `S1-04` needs a tricky cache-invalidation fix. You start a two-slot race from `main` with clear labels:

```sh
# 1. Fork two isolated worktrees from main with disjoint port ranges
cns worktree race --card S1-04 --slots 2 --labels fast-path,epoch-tag --base main
```

Slot 1 receives ports `4100–4109` on its own branch, and Slot 2 receives ports `4110–4119`. Each agent runs its test server using the assigned `CNS_WORKTREE_PORT_BASE` value, commits its solution, and records a verification receipt bound to its clean commit SHA.

Once both candidates finish, compare them read-only against the shared fork commit:

```sh
# 2. Rank slots deterministically and inspect overlapping files
cns worktree compare <race_id>

# 3. Inspect the unified diff between both candidates
cns worktree compare <race_id> --diff fast-path epoch-tag
```

Slot 2 has a verified receipt on its exact HEAD SHA, so it ranks first. Land Slot 2 atomically via compare-and-swap ref update, audit any merge commits on the branch, and archive the losing worktree while preserving its branch:

```sh
# 4. Atomically merge the verified winner and snapshot/archive losing worktrees
cns worktree land <race_id> --winner 2 --expected-sha <winner_sha> --archive-losers

# 5. Verify no edits snuck outside automatic conflict regions
cns merge-audit --strict HEAD
```

In the local Dashboard (`cns ui`), open the **Worktrees** panel on Overview or Board to see active and recent races, port ranges, and live verification badges across all 14 supported languages.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Configure Optional Port Allocation Defaults

Worktree localhost port allocation is **lazy/opt-in** by default (lifting the `6,143`-slot ceiling for non-server agents), while `cns worktree race` slots always receive disjoint 10-port blocks automatically. Opt in per command with `--allocate-ports` (or explicit `--port-start`/`--port-span`/`--slot-index`), or enable repo-wide in `cns/cns_repo_config.yaml`:

```yaml
worktrees:
  allocate_ports: true
  port_start: 4100
  port_span: 10
```

```sh
# Opt into disjoint port allocation for a single spawned worktree
cns worktree spawn S1-04 --allocate-ports --port-start 5200 --port-span 20 --read-only
```

### Step 2: Run a Best-of-N Worktree Race

Start parallel slots, check their status from CLI, MCP, or the Dashboard, and abort safely if you change direction:

```sh
# Launch a 3-slot race with optional copy-on-write seeding
cns worktree race --card S1-04 --slots 3 --labels a,b,c --cow-seed

# Abort an active race while preserving every branch
cns worktree race-abort <race_id> --archive-worktrees
```

### Step 3: Manage Pre-Discard Backup Snapshots

Any dirty worktree removed through cleanup writes a verified recovery commit under `refs/cns-backups/*` first. List and prune snapshots dry-run by default:

```sh
# List saved recovery snapshots
cns worktree backups

# Preview pruning all but the newest 5 snapshots
cns worktree backups --prune --keep-latest 5

# Apply pruning explicitly after reviewing the preview
cns worktree backups --prune --keep-latest 5 --confirm
```

### Step 4: Audit Merge Commits & PRs

Check a single merge commit, scan a revision range, or attach merge auditing directly to a PR Proof check:

```sh
# Audit the latest commit (clean single-parent commits pass as not_a_merge)
cns merge-audit HEAD

# Scan every merge commit across a range and fail on outside-conflict edits
cns merge-audit --strict main~10..HEAD

# Include merge-resolution auditing inside PR Proof Gate
cns check-pr --audit-merges
```

### Step 5: Install SwarmCNS for Herdr v2 & Export `herdr-dagr` JSON

Install the native `herdr-app` GPUI-Kit mod (`mods/swarmcns/`), cockpit layout (`layouts/swarmcns.json`), and `herdr-core` agent templates (`templates/cns-{worker,verifier}.md`), then validate or verify parity:

```sh
# Install native Herdr v2 mod, cockpit layout, and hc agent templates
sh plugins/herdr-swarmcns/scripts/install-herdr-v2.sh

# Verify installed Herdr v2 files match the bundled source byte-for-byte
sh plugins/herdr-swarmcns/scripts/install-herdr-v2.sh --check

# Validate the GPUI-Kit mod with herdr-app (when installed)
herdr-app check plugins/herdr-swarmcns/mods/swarmcns
```

For classic Herdr TUI users, the backwards-compatible `herdr-plugin.toml` bundle installs into `~/.config/herdr/plugins/swarmcns.cns/` (preserving `+x` on both `.sh` and `.py` scripts):

```sh
# Install classic Herdr TUI actions + hc-cns-bridge.py
python3 scripts/install_plugin.py --target herdr

# Verify installed Herdr TUI bundle parity and executable bits
python3 scripts/install_plugin.py --target herdr --check
```

Export public epics and cards as privacy-filtered `herdr-dagr` JSON:

```sh
# Export public epics and cards as herdr-dagr JSON
cns export --format herdr-dagr --out herdr-dag.json
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Deterministic Safety Gates (Lean 4 Verified)

Two pure, finite decision matrices govern worktree safety and race landing:

- **Worktree safety gate (`WorktreeSafetyGateMatrix.lean`, `#88`):** Enforces valid port bounds (`1024 <= base`, `base + span - 1 <= 65535`, zero overlap across active slots), read-only permission discipline (writes and symlink escapes refused on verifier checkouts), and dirty-discard snapshot preconditions (dirty trees require a verified `refs/cns-backups/*` commit before removal).
- **Race landing gate (`WorktreeRaceLandGateMatrix.lean`, `#89`):** Refuses landing if the winner worktree is dirty, if HEAD differs from `--expected-sha`, if the base branch drifted without `--expected-base` or `--allow-base-advance`, if the winner lacks a fresh verification receipt without `--allow-unverified`, or if a checked-out target branch is dirty. Loser branches are never deleted during landing.

### 5.2 Deterministic Race Ranking Order

`cns worktree compare` never invents heuristic quality scores. Slots are anchored strictly to the immutable `fork_sha` and sorted by:

1. **Verification state:** `verified` > `not_run` > `stale` > `failed`.
2. **Commits ahead:** Slots with `commits_ahead > 0` rank ahead of empty slots.
3. **Clean working tree:** Zero dirty files and no active Git operation rank ahead of dirty trees.
4. **Slot index:** Ascending slot number breaks ties deterministically.

Pairwise file overlaps across slots are computed relative to `fork_sha` so reviewers spot conflicting approaches immediately.

### 5.3 CLI Command Reference

| Command | Purpose | Key Options |
| :--- | :--- | :--- |
| `cns worktree spawn <id>` | Create an isolated linked worktree with optional disjoint port allocation | `--allocate-ports`, `--read-only`, `--port-start`, `--port-span`, `--slot-index`, `--bind` |
| `cns worktree backups` | List or prune `refs/cns-backups/*` safety snapshots | `--prune`, `--keep-latest N`, `--confirm` |
| `cns worktree race` | Fork N parallel candidate worktrees from an immutable commit | `--card <id>`, `--slots N`, `--labels a,b`, `--base <ref>`, `--cow-seed`, `--read-only-verifier` |
| `cns worktree compare <race_id>` | Read-only comparison and deterministic ranking anchored to `fork_sha` | `--diff <a> <b>`, `--json` |
| `cns worktree land <race_id>` | Verify land gate and atomically merge winner via CAS `update-ref` | `--winner`, `--expected-sha`, `--expected-base`, `--allow-base-advance`, `--allow-unverified`, `--allow-checked-out-merge`, `--archive-losers` |
| `cns worktree race-abort <race_id>` | Abort an active race while preserving all branches | `--archive-worktrees`, `--json` |
| `cns merge-audit [target]` | Detect edits outside automatic conflict regions (`git >= 2.38`) | `--strict`, `--repo`, `--json` |
| `cns export --format herdr-dagr` | Export DAG runs with privacy filtering (`PRIV-06`) | `--epic <id>`, `--out <path>`, `--include-private`, `--json` |

### 5.4 Read-Only MCP Tools & Dashboard API

Both new tools are registered strictly in the `read` tier — available on `readonly`, `owner_readonly`, `cos`, and `full` profiles while keeping the compact `core` default profile at **20 tools** unchanged:

| Surface | Name | Behavior |
| :--- | :--- | :--- |
| **MCP Tool** | `cns_worktree_race_status` | Lists active/recent races with port ranges or compares a specific `race_id` (with optional `diff_a`/`diff_b`); enforces viewer clearance and `exclude_private` |
| **MCP Tool** | `cns_merge_audit` | Audits a merge commit or revision range offline for outside-conflict edits; redacts private file paths when restricted |
| **Dashboard API** | `GET /api/worktrees/races` | Viewer-isolated JSON feed of races, port ranges, and verification states cached by `viewer_clearance_hash` with `ETag`/`304` and cleared on `invalidate_cache()` |
| **Dashboard UI** | **Worktree Races & Ports** | Compact, RTL-safe table inside the Worktrees panel (Overview and Board) localized across all 14 languages |

### 5.5 Runtime Modules & Manifest Boundaries

- **`framework/cns_worktree_race.py`:** Pure-stdlib race manifest store (`0o600` under gitignored `.cns-local/worktree_races/`), `fork_sha`-anchored comparison, verification receipt binding, atomic CAS merge via detached worktree, and safe loser archival.
- **`framework/cns_merge_audit.py`:** Pure-stdlib merge auditor powered by `git merge-tree --write-tree --name-only`. Fails closed with `git_version_unsupported` when Git is older than `2.38`.
- **`framework/cns_dagr_export.py`:** Pure-stdlib `herdr-dagr` JSON adapter with evidence-tier mapping (`verified`, `reported`, `heuristic`, `asserted`). Excludes private epics and cards by default and refuses writing private data into tracked Git paths even when `--include-private` is passed.
- **`plugins/herdr-swarmcns/`:** Complete `Apache-2.0` Herdr v2 integration plus classic TUI compatibility (`min_herdr_version = "0.7.4"`, macOS and Linux):
  - **Native `herdr-app` mod (`mods/swarmcns/`):** GPUI-Kit multi-role view (`panel`, `header`, `pane`, `overlay`) with standalone `_cns/`/`_eos/`, `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` parsing, `PRIV-06` filtering, secret redaction, `checking()` guard, hidden-window pause/resume, `FolderWatch` cleanup, and `link.js` terminal link handler (`cns+repo://`, card paths, board logs).
  - **Layout, keys & recipe:** `layouts/swarmcns.json` (draggable header, `spaces`/`agents`/`tabs`, pane headers, right-docked 340 px cockpit, `link_handlers: ["swarmcns"]`), non-colliding `keys.json` (`alt-shift-*`), and 6-section `RECIPE.md`.
  - **Native `herdr-core` (`hc`) bridge (`scripts/hc-cns-bridge.py`):** Pure-stdlib Python 3 implementation of `OSC 7577` SHA-256 authenticated resume (`±60s` window, canonical base64 UTF-8, `<= 8192` bytes), `OSC 7501` status updates, `spawn-worker`, `launch-race`, `relay-board` (skipping `blocked` terminals unless `--force`), `sync-labels`, and `PRIV-06`-filtered `snapshot`.
  - **Agent templates & installer:** `templates/cns-worker.md`, `templates/cns-verifier.md`, and zero-dependency POSIX `scripts/install-herdr-v2.sh` (`--dry-run`, `--check`, `--upgrade`, `--skip-templates`).
  - **Classic Herdr TUI actions (`herdr-plugin.toml`):** Five shell wrappers (`top`, `status`, `race-compare`, `board-tail`, `dashboard`), with `cns-top.sh` emitting `OSC 7577` resume frames automatically when `OSC7577_TOKEN` is set.

### 5.6 Operational Limits

- `cns merge-audit` requires **Git 2.38 or newer** for `git merge-tree --write-tree`.
- OS read-only verifier permissions guard against accidental local writes by unprivileged processes; they are not a hostile-code kernel sandbox. Use `cns sandbox` for untrusted code execution.
- When the base branch is checked out in the primary working tree, `cns worktree land` refuses merging unless the checkout is clean and `--allow-checked-out-merge` is passed explicitly.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Worktree Interoperability & Card Rewind Handbook](WORKTREE_AND_REWIND_HANDBOOK.md)
- [PR Proof Packets & Trust Handbook](PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Herdr Integration Guide](../../examples/integrations/herdr-with-swarmcns.md)
- [CLI Reference](../CLI_REFERENCE.md)
- [Dashboard Tour](../DASHBOARD_TOUR.md)
- [Architecture](../ARCHITECTURE.md)
- [Platform Architecture Map](../PLATFORM_ARCHITECTURE_MAP.md)
- [Security](../../SECURITY.md)

[↑ Back to Top](#table-of-contents)
