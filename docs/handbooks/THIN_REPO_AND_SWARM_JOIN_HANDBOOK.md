# Thin-Repo Default, Auto `refs/cns/*` Sync & Consent-First `cns join` Handbook

A plain-English and technical guide to **SwarmCNS™'s Repo-as-Carrier workflow**: adopting a Git repository with a tiny `<80`-line declarative footprint (zero vendored Python), automatically coordinating locks and messages across laptops and cloud clones via hidden `refs/cns/*` Git refs, and joining any active swarm safely with consent-first `cns join`. Built for both newcomers setting up their first shared repo and security-minded engineers auditing every boundary.

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Real-World Use Cases](#2-real-world-use-cases)
3. [Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Previously, initializing SwarmCNS inside a repository copied the Python framework into `cns/`. That works great for air-gapped environments, yet it adds noise to pull requests and makes upgrades a per-repository chore.

With the **Thin-Repo default** (`runtime: cli`), bare `cns init` writes **only four small, declarative files** (under 80 lines total, strictly Apache-2.0 / user-owned, with zero `.py` files and no `CNS_MANIFEST.json`). Your repository carries the contract; your installed `swarmcns` package executes it.

Crucially, **Thin Repos keep 100% of SwarmCNS capabilities**. Every repo still runs the Dashboard (`cns ui`), Hebbian Memory (`cns recall`), MCP server (`cns mcp`), PR Proofs (`cns check-pr`), Autopilot, Teams, Panels, FinOps, Storage SPI, and all 8 built-in optional modules from the installed CLI.

Three pillars work together:

- **Thin-Repo Declarative Footprint (`runtime: cli`):** Four clean files under Git (`cns/cns_repo_config.yaml`, `AGENTS.md`, `.gitignore`, and `specs/CNS_HOME.md`), leaving your code repository spotless.
- **Automatic Cross-Machine `refs/cns/*` Sync:** Enabled automatically on Thin Repos (`sync.auto_refs: true`), syncing locks, file-ownership collisions, presence, and board messages over hidden Git refs with zero daemons or external databases — and degrading cleanly to read-only visibility on forks.
- **Consent-First, Zero-Diff `cns join`:** Teammates or agents run one command after `git clone` to inspect active locks, ready cards, and fenced peer messages **without modifying tracked files**, publishing presence only after explicit consent.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role or Team | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Open-Source Maintainer** | Adding SwarmCNS to a public repo without shipping vendored Python | Commits only four declarative files (`<80` lines, Apache-2.0 / user-owned) while contributors use their own installed `cns` CLI. |
| **Two-Laptop Solo Developer** | Switching between a desktop and laptop on the same branch | `sync.auto_refs: true` automatically syncs active card locks and recent board messages over hidden `refs/cns/*` refs with zero manual push commands. |
| **Multi-Machine Engineering Team** | Two engineers claim overlapping files on different machines | Cross-card `owns_paths` collision refusal catches the overlap immediately and prints the exact `cns board post` command to negotiate. |
| **Outside Contributor on a Fork** | Cloning a repo with read-only upstream permissions | Fork push denial returns HTTP 403 / permission denied with zero retries, caches `remote_writable: false`, keeps live read-only visibility of locks and messages, and never crashes local work. |
| **Air-Gapped / Regulated Team** | Strict offline builds that cannot install packages from PyPI | Opt into `--vendor` (or `scripts/install.py`) to keep a self-contained vendored runtime inside `cns/`. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine three developers sharing one repository backed by a single Git remote (`origin`).

1. **Developer A initializes the repo (Thin-Repo default):** Developer A runs `cns init` and commits the four small declarative files. No Python framework code appears in `git diff`. Next, Developer A creates an epic and claims card `S1-01` owning `src/auth.py`, posting a quick note on the swarm board. SwarmCNS automatically publishes the lease and message to `refs/cns/leases/*` and `refs/cns/board`.
2. **Developer B joins from a second laptop (zero-diff `cns join`):** After `git clone`, Developer B runs `cns join`. Before running any Git subprocess, SwarmCNS verifies the repository with pure Python, checks `min_cns_version`, fetches live `refs/cns/*` refs safely, and displays Developer A's active lock on `src/auth.py`, ready cards, and recent fenced peer messages. `git status --porcelain` stays completely clean.
3. **Overlap is caught before wasted work:** If Developer B tries to claim `S1-02` also owning `src/auth.py`, the pre-check refuses the claim, cites Developer A's winning lease, and prints a ready-to-run `cns board post` command. Once Developer A finishes and releases `S1-01`, Developer B claims and completes `S1-02`.
4. **Developer C works from a read-only fork:** Developer C runs `cns join` and receives live visibility into locks and messages. When Developer C attempts a local action against the push-denied remote, SwarmCNS catches the permission rejection immediately without retrying, records `remote_writable: false` locally, and lets Developer C keep working offline.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Install the Global SwarmCNS CLI

Install SwarmCNS once per workstation so any Thin Repo can execute immediately without vendoring Python.

```sh
# Install globally from PyPI
pip install swarmcns
```

Upgrade later with one command (no per-repo Python diffs required):

```sh
# Upgrade the installed SwarmCNS CLI
pip install -U swarmcns
```

### Step 2: Initialize a Thin Repo (Default)

Run bare `cns init` inside any Git repository. Preview first with `--dry-run` if you want to inspect the exact four files before writing them.

```sh
# Preview the Thin-Repo footprint without changing disk
cns init --dry-run

# Create the 4 declarative Thin-Repo files (runtime: cli, sync.auto_refs: true)
cns init
```

Optional flags let you tailor the first commit:

```sh
# Include the 4-card starter onboarding epic (specs/EPIC_000_CNS/)
cns init --with-starter

# Keep refs/cns/* sync disabled for strictly local-only work
cns init --no-auto-sync

# Patch rule snippets for all supported AI clients even if not yet present
cns init --all-clients

# Explicit privacy posture on creation
cns init --posture public

# Configure repository purpose presets (coding, lean, research, ops, or all) or run interactively
cns init --purpose coding,lean,research
cns init --wizard
cns init --scaffold-action-policy
```

### Step 3: Join an Existing SwarmCNS Repo Safely

When cloning a repo that already uses SwarmCNS, run `cns join` first. It never writes tracked files and asks before publishing presence.

```sh
# Inspect live locks, active teammates, ready cards, and recent messages read-only
cns join --read-only

# Join interactively (prompts before publishing your presence)
cns join

# Join non-interactively and consent to publishing presence
cns join --agent laptop-2 --yes

# Volunteer subscription cap & workspace isolation probe before joining
cns join --share 25 --check-lane

# Join with a team invite token (routes cleanly to cns team join)
cns join --invite "cns-invite://v1/..."
```

### Step 4: Follow Live Messages With `cns board tail`

Pull the latest remote board refs (when `sync.auto_refs: true`) and read recent fenced peer messages in one command.

```sh
# Pull remote refs/cns/* updates and show the 15 most recent messages
cns board tail

# Filter for messages addressed to your handle (or @all)
cns board tail --for laptop-2 --limit 20

# Read local board history without contacting the Git remote
cns board tail --no-sync
```

### Step 5: Opt In to Vendored Mode (`--vendor`) When Air-Gapped

For offline build systems or regulated environments that require a self-contained copy of SwarmCNS inside the repository, pass `--vendor` explicitly.

```sh
# Scaffold a vendored Python runtime under cns/ (includes starter epic by default)
cns init --vendor

# Or use the classic installer directly
python3 /path/to/swarmcns/scripts/install.py --destination /path/to/repo --with-starter
```

`scripts/install.py --upgrade` automatically detects Thin Repos and refuses loudly rather than silently vendoring Python files into them. Upgrade Thin Repos via `pip install -U swarmcns` instead.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Thin-Repo Declarative Footprint (`<80` Lines, Zero `.py`)

Bare `cns init` writes strictly four Apache-2.0 / user-owned files (~41–65 lines total, zero `.py` files, zero `CNS_MANIFEST.json`):

| File | Purpose | Notes |
| :--- | :--- | :--- |
| `cns/cns_repo_config.yaml` | Repo configuration | Sets `runtime: cli`, quoted `min_cns_version: "2.8.0"`, `tool_path: cns`, `adoption.profile`, `sync`, and `privacy.repo_posture`. |
| `AGENTS.md` | Consent-first agent rules | Reversible `<!-- cns:start --> ... <!-- cns:end -->` block forbidding silent `swarmcns` installation or silent `cns join`. Existing IDE rule files are patched only when already present unless `--all-clients` is passed. |
| `.gitignore` | Ephemeral & private ignores | Adds minimal entries: `.cns-board/`, `.cns-local/`, `.cns-site/`, `.cns-chat/`, `**/.cns.lock`, and `internal/private/`. |
| `specs/CNS_HOME.md` | Short project handoff | Clean entry point for humans and agents. Starter epic `specs/EPIC_000_CNS/` is opt-in via `--with-starter` (default `false` for Thin Repo, `true` for `--vendor`). |

**Full Capability Parity:** Thin Repos resolve all 8 built-in optional modules (`theory`, `lean`, `experiments`, `releases`, `ops`, `github_bridge`, `trackers`, `autopilot`) through the installed `swarmcns` package (`swarmcns_pkg/_modules/`). Separating **Runtime Location** (`runtime: cli` vs. `vendored`) from **Profile** (`--profile light | full`) preserves Dashboard, Recall, MCP, PR Proofs, Autopilot, Teams, Panels, FinOps, and Storage SPI in every mode.

### 5.2 Repo-Scoped Config, `min_cns_version` Skew Guard & Import Isolation

- **Context-Local Repo Binding (`framework/cns_config.py`):** `bind_repo_root()` (`ContextVar`) and mtime-cached repo-scoped `load_config(repo_root=...)` ensure all 8 modules, `strict_path_locks`, worktrees, preflight, FinOps, and Storage SPI always read `<target>/cns/cns_repo_config.yaml` rather than a global singleton.
- **Version Skew Guard (`min_cns_version`):** `parse_semver_tuple()` normalizes `(major, minor, patch)` tuples and compares prereleases cleanly. `check_min_cns_version(repo_root, mutating=...)` fails closed on mutating commands and warns (never bricks) on read-only commands (`status`, `ready`, `join`, `doctor`), printing a runtime-accurate upgrade command (`pip install -U swarmcns`, `uvx swarmcns@latest`, `~/.cns` reinstall, or `scripts/install.py --upgrade`).
- **Launcher Import Isolation:** Both `swarmcns_pkg/__init__.py` and `scripts/install_global.py` walk ancestor directories of `cwd`, `--repo`, and `git-common-dir`, scrubbing repo paths (`<anc>`, `<anc>/cns`, `<anc>/eos`, `<anc>/modules`) from `sys.path` and `PYTHONPATH` before executing.

### 5.3 Automatic Cross-Machine `refs/cns/*` Sync Configuration

Add or customize the `sync:` block in `cns/cns_repo_config.yaml`:

```yaml
runtime: cli
min_cns_version: "2.8.0"
tool_path: cns
adoption:
  profile: light
sync:
  auto_refs: true
  remote: origin
  timeout_seconds: 8
  read_only_fallback: true
privacy:
  repo_posture: private_may_publish
```

| Key | Default (if omitted) | Thin-Repo `cns init` | Behavior |
| :--- | :--- | :--- | :--- |
| `sync.auto_refs` | `false` | `true` | Keeps legacy and offline repos 100% local unless explicitly enabled. A zero-subprocess `.git/config` check skips sync in `<1ms` when no remote exists. |
| `sync.remote` | `origin` | `origin` | Git remote name used for hidden carrier refs. |
| `sync.timeout_seconds` | `8` | `8` | Hard network timeout per Git fetch/push call. |
| `sync.read_only_fallback` | `true` | `true` | Lets push-denied forks keep read-only visibility and continue local work without crashing. |
| `leases.remote_enabled` | `false` | `false` | Strictly boolean opt-in for explicit remote CAS lease commands. |

**Canonical Namespaces & Explicit Dual-Read:**

- Canonical refs: `refs/cns/leases/*`, `refs/cns/board`, `refs/cns/users/*`, and `refs/cns/control`.
- Explicit per-namespace dual-read for legacy `refs/eos/*` refs.
- Board sync **never** uses wildcard `+refs/cns/*` refspecs, preventing accidental cross-namespace lease pruning.

**Batched Scale Sync & Cross-Card `owns_paths` Collision Refusal:**

- `list_remote_leases_batched()` issues a single `git ls-remote <remote> refs/cns/leases/* refs/eos/leases/*`, incrementally fetches only changed OIDs into rooted `refs/cns/_cache/leases/*` (avoiding `FETCH_HEAD` races and premature GC), and reads payloads via `git cat-file --batch` with a `64 KiB` size cap.
- Sanitized public-safe `owns_paths` (`<=64` entries, `<=256` chars) travel inside `lease.json`.
- Claim executes three steps: (1) batched pre-check (`check_remote_path_overlaps()`), (2) atomic CAS push (`--force-with-lease`, up to 3 jittered retries on `CasConflictError` only), and (3) lightweight post-acquire `ls-remote` re-check using deterministic tie-breaker `(acquired_at_epoch, epic_id, card_id, lease_id)` where the loser immediately CAS-releases and raises `LeaseConflictError` citing the winner and exact `cns board post` negotiation command.
- **Clock-Skew Grace (TLA+ Verified):** `DEFAULT_SKEW_GRACE_SECONDS = 60` prevents fast-clock premature lease theft, formally verified by `InvNoPrematureSkewSteal` in `formal/tla/CnsRemoteCasLease.tla`.

**Fork Read-Only Degradation & Failed-Release Queue:**

- HTTP 403, `permission denied`, `protected`, and `hook declined` classify as `RemoteLeasePermissionError` with **zero retries**, cache `remote_writable: false` in `0o600` `.cns-board/sync_state.json` (sanitized URLs only), preserve live read-only visibility, and let local work continue.
- Failed releases enqueue into `.cns-board/pending_lease_ops.jsonl` with a visible stderr warning (never swallowed silently) and enforce explicit holder matching (blocking empty `--agent` impersonation).

### 5.4 Security, `PRIV-06` Isolation & Anti-Injection Boundaries

| Boundary | Guarantee | Enforcement |
| :--- | :--- | :--- |
| **`PRIV-06` / `PRIV-08` Ref-Sync Filter** | `local_private` cards (and `repo_private` under `public` / `private_may_publish`), private `owns_paths`, `#1 Inbox` notices, and raw credentials never push to `refs/cns/*`. Unsigned board commits default to `<handle>@cns.local`. | `evaluate_ref_sync_privacy_gate` (144 states, Lean 4 `RefSyncPrivacyGateMatrix.lean`) + `cns_publish_audit.py` ref/blob scans. |
| **Thin-Repo Zero-Execution Boundary** | Declarative `cns/` without `CNS_MANIFEST.json` returns `clean_unvendored` (`ok: True`, `0` warnings). Any symlink, executable file under `runtime: cli`, unknown executable, or `.py` file without `CNS_MANIFEST.json` fails closed as `critical`. | `cns_trust.verify_repo_security()`, launchers honoring `runtime: cli` / `CNS_TRUSTED_RUNTIME=1`, never executing PR-planted `cns/epic.py`. |
| **Untrusted Remote Content Fencing** | Remote-decoded records stamp `remote_ingested: True`, downgrade unsigned `human_owner` / `directive` messages unless verified Leader, and never receive `local_self` trust even in solo mode. | `cns_board.py`, `cns_security.compute_trust_tier()`, ANSI/bidi/`</untrusted_` sanitization in `cns_join.py`, Antigravity hook, and OpenCode plugin. |
| **Consent-First Rules Lint (`RL-11`)** | Flags silent package-install, auto-exec, or piped remote shell directives in repo rule files (`L1_host_safety`). | `cns check-rules --strict` (`RL-01..RL-11`). |

### 5.5 `cns join` Execution Order & CLI Flags

`framework/cns_join.py` is governed by `evaluate_cns_join_consent_gate` (64 states, Lean 4 `JoinConsentGateMatrix.lean`) and executes in strict fail-closed order:

1. Route `--invite` or invite tokens (`cns-invite://` / `eos-invite://`) cleanly to `cns team join`.
2. Refuse uninitialized repositories loudly with 1-line `cns init` guidance (never writing tracked files).
3. Run pure-Python `cns_trust.verify_repo_security(root)` **before** any Git subprocess.
4. Check `min_cns_version` (warn on read-only).
5. Verify `git check-ignore` and symlink safety on `.cns-board/` and `.cns-local/` (falling back to `~/.cns/repos/<sha>/` or in-memory read-only if unignored so `git status --porcelain` stays provably zero-diff).
6. Fetch live `refs/cns/leases/*`, `refs/cns/board`, and `refs/cns/users/*` with `-c core.hooksPath=/dev/null -c core.fsmonitor=false` and `<8s` timeout.
7. Publish presence **only** with explicit consent (`--yes` or TTY approval), writable remote, and `PRIV-06` gate approval.
8. Print active teammates, locked files, ready cards, recent fenced messages, exact next commands (`claim`, `board post`, `board tail`, `ui`), and optional `[y/N]` IDE setup guidance (`--setup-ide`).

| `cns join` Flag | Description |
| :--- | :--- |
| `--agent <handle>` | Agent or user handle for presence (or invite token routed to `cns team join`). |
| `--invite <token>` | Explicit `cns-invite://v1/...` token routed to `cns team join`. |
| `--remote <name>` | Override Git remote name (default: `sync.remote` or `origin`). |
| `--timeout <sec>` | Override network timeout in seconds (default: `sync.timeout_seconds` or `8`). |
| `--yes`, `-y` | Consent to publishing your presence to the swarm board. |
| `--read-only` | Fetch and display live state strictly read-only without publishing presence. |
| `--setup-ide` | Offer optional local MCP/hook setup guidance. |
| `--no-prompt` | Never prompt interactively. |
| `--limit <N>` | Maximum recent messages to display (default: `8`). |
| `--repo <path>` | Target repository root (defaults to owning repo or cwd). |
| `--json` | Emit structured JSON output. |

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Installation & Upgrade Guide](../INSTALLATION.md)
- [CLI Reference](../CLI_REFERENCE.md)
- [Multi-User Metaswarm Admin Handbook](MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)
- [Quality Gates, Remote Leases & Fork Mode Handbook](QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- [Rules Deep Dive & Conflict Linter Handbook](RULES_AND_CONFLICT_LINTER_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Security Model](../../SECURITY.md)
- [FAQ](../FAQ.md)

[↑ Back to Top](#table-of-contents)
