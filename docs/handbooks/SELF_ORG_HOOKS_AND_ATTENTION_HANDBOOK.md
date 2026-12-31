# Multi-Repo Self-Organization, Modular Rules, Hooks & Unified Attention Handbook

This handbook covers four cohesive operational capabilities introduced in **SwarmCNS™ `v2.19.0`**: neutral multi-repo self-organization and pre-action routing, the universal `cns session title` adapter, upgrade-safe repo-local rules with declarative lifecycle hooks, and the Unified Owner Attention Hub paired with instant searchable Settings and safe chat navigation. It is written for both solo builders managing a few repositories and operators coordinating multi-IDE fleets across laptops.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

As developers run SwarmCNS across more repositories and IDE windows, four everyday friction points appear: cross-repo collisions, stale session titles, repo-local rules overwritten during upgrades, and scattered human attention items across Dashboard tabs.

SwarmCNS `v2.19.0` solves all four with **zero overhead on solo single-repo setups**:

- **Neutral Multi-Repo Self-Organization (`framework/cns_selforg.py`):** Automatically registers active repositories into a private `0o600` local registry (`~/.cns/portfolio.yaml`), checks sibling repositories read-only under `PRIV-06` metadata-only posture safety, guards shared runtime upgrades with an OS file lock, supports pluggable disjoint fleet coordinators, and returns deterministic pre-action collision verdicts before touching files.
- **Universal `cns session title` Adapter (`framework/cns_session.py`):** Updates the live session title across 13 IDE and CLI clients using strictly sanitized escape sequences and loopback-only RPC validation, and always writes `session_title` into local `.cns-board/presence.json` so peers and the Dashboard stay in sync.
- **Modular Rules & Declarative Hooks (`framework/cns_hooks.py`):** Lets teams drop custom rules inside `.cns/rules/*.md` that survive `--upgrade` and `doctor --fix` untouched, and bind six typed lifecycle events (`on_card_done`, `on_epic_complete`, `on_tag_created`, `on_board_handoff`, `on_intake_drop`, `on_verify_fail`) in `cns/cns_hooks.yaml` behind a fail-closed safety gate.
- **Unified Owner Attention Hub & Searchable Settings (`framework/cns_attention.py`, `framework/cns_nav_registry.py`):** Consolidates all five human-needed categories into one CLI command, one read-only MCP tool (`cns_attention_summary`, keeping `core=20` frozen), `PreInvocation` chat lines, and one Dashboard drawer — alongside an instant `<30ms` lazy-loaded Settings modal with cross-tab search, section jumping, and safe 4-segment chat deep-links.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role / Scenario | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Solo builder with 1 repo** | Default `cns init` / `cns checkpoint` | Mode 0 (`solo`) applies with zero coordinator overhead and zero extra daemons. |
| **Multi-repo developer running 2+ IDEs** | Agent starts work while a sibling swarm is active or verifying | `cns ambient route-check` returns `PROPOSE_BUNDLE_TO_ACTIVE`, `CHAIN_SENTINEL_BEHIND`, or `ROUTE_CROSS_REPO` before any file is edited. |
| **Shared CLI binary upgrade** | Operator runs `scripts/install_global.py --upgrade` during active edits | `SharedRuntimeLock` refuses the upgrade fail-closed (`ERR_SHARED_RUNTIME_BUSY`) until sibling sessions finish or `--force` is passed explicitly. |
| **Team maintaining custom repo guidelines** | Repo keeps project rules in `.cns/rules/*.md` and upgrades SwarmCNS | `install.py --upgrade` and `cns doctor --fix` preserve every `.cns/rules/*.md` file and `cns/cns_hooks.yaml` intact. |
| **Owner supervising 80+ epics** | Needs to find unread mentions, approvals, or a buried setting fast | Topbar **Attention** opens one drawer for all 5 categories; **Settings** opens immediately with sticky cross-tab search and Jump-to-section. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose you have two repositories registered on one workstation (`app-api` and `web-ui`), and an active swarm is finishing verification in `app-api`.

1. You open a fresh coding chat in `web-ui` and ask it to update a contract shared with `app-api`.
2. Before editing anything, the agent runs `cns ambient route-check --target-slug app-api --json`. Because `app-api` is active in a verifying stage, the verdict is `CHAIN_SENTINEL_BEHIND` (`touch_files_allowed: false`).
3. The agent leaves `web-ui` and `app-api` files untouched, files a tracked intake card, arms a `$0` `cns board watch` behind `app-api`, and sets a clear live title via `cns session title "web-ui - Contract follow-on"`.
4. When `app-api` finishes its card, `on_card_done` runs your repo's validated `cns/cns_hooks.yaml` entry through `evaluate_declarative_hook_gate()` (checking kill-switch, read-only flags, trust, re-entry depth, `PRIV-06`, and `ActionPolicy`).
5. Meanwhile, any resulting decision, approval, or unread `@owner` mention appears identically in `cns attention`, `cns_attention_summary` MCP, IDE `PreInvocation` reminders, and the Dashboard's Unified Attention Drawer.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Inspect Multi-Repo Presence & Pre-Action Routing

No setup is required for Mode 1 cooperative peer discovery — `cns init`, `cns checkpoint`, and `cns site serve` automatically upsert your repository into `0o600` `~/.cns/portfolio.yaml` (set `CNS_NO_PORTFOLIO_REGISTER=1` to opt out).

```sh
# 1. Inspect read-only PRIV-06-safe peer presence across registered repositories
cns portfolio presence --json

# 2. Check deterministic pre-action collision / scope-extension routing before editing
cns ambient route-check --target-slug my-repo --stage verifying --json

# 3. Remove a repository from the local registry when retiring it
cns portfolio forget my-old-repo
```

To register an optional fleet coordinator over disjoint repository scopes:

```sh
# Register a coordinator owning strictly disjoint repo slugs
cns portfolio coordinator register --id local-coord --scopes app-api web-ui --ttl 3600

# Inspect active coordinator leases
cns portfolio coordinator status --json

# Unregister cleanly when stopping
cns portfolio coordinator unregister --id local-coord
```

### Step 2: Set or Refresh Live Session Titles

Use `cns session title` to keep IDE tabs, terminal panes, and `.cns-board/presence.json` synchronized:

```sh
# Auto-detect the active IDE/CLI client and update its session title
cns session title "APP - EPIC 012: Auth token cleanup" --json

# Refresh title dynamically after an EXECUTE_HERE scope expansion
cns session title "APP - EPIC 012-013: Auth & billing" --scope-expand --no-prefix
```

### Step 3: Add Upgrade-Safe Repo-Local Rules & Declarative Hooks

Place project-specific guidance under `.cns/rules/` as plain Markdown files (optional YAML front-matter: `scope`, `applies_to`, `visibility`, `trigger`, `alwaysApply`). Lint and verify them anytime:

```sh
# Verify AGENTS.md plus modular .cns/rules/*.md files (RL-01..RL-09)
cns check-rules --strict

# Audit rules and hooks health alongside repository doctor checks
cns doctor --no-global --strict
```

Create `cns/cns_hooks.yaml` (or `.cns/hooks.yaml` fallback) to bind lifecycle events cleanly:

```yaml
hooks:
  - id: notify-card-done
    event: on_card_done
    kind: reflex
    enabled: true
  - id: local-build-summary
    event: on_epic_complete
    kind: local_script
    script: scripts/post_epic_summary.py
    timeout_seconds: 10
```

Validate and dry-run hooks before enabling live execution:

```sh
# List configured hooks and validate schema, containment, and event names
cns hooks list --json
cns hooks validate --json

# Preview execution safely (dry-run by default)
cns hooks test --event on_card_done --dry-run --json

# Execute explicitly when ready
cns hooks run --event on_card_done --payload '{"card_id":"S1-01"}'
```

### Step 4: Supervise Unified Owner Attention & Dashboard Navigation

Consolidate and clear owner attention items directly from the CLI, MCP, or Dashboard:

```sh
# View all 5 live Owner Attention categories in one summary
cns attention --json

# Acknowledge or resolve an item from the terminal (syncs with Dashboard)
cns attention --ack OI-20261231-001 --note "Reviewed in chat"
cns attention --resolve MSG-20261231-001 --category direct_mentions
```

Inside the Dashboard, click the topbar **Attention** badge to open the Unified Attention Drawer (which jumps directly to the first non-empty category and keeps a persistent focus highlight until dismissed). Press **Settings** to open the cached modal instantly (`<30ms`), type into **Search settings...** to match across all four sub-tabs (`General`, `Privacy`, `Streams`, `Models & AI`), or use **Jump to section** to expand and focus any collapsed accordion card.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Four-Mode Neutral Self-Organization (`framework/cns_selforg.py`)

| Mode | Condition | Behavior |
| :--- | :--- | :--- |
| **Mode 0 — Solo** | `<= 1` repo in `~/.cns/portfolio.yaml`, no coordinator | Zero overhead; no peer scan or coordination lock contention. |
| **Mode 1 — Cooperative Peer** | `> 1` repos, no live coordinator | Auto-registration (`0o600` `~/.cns/portfolio.yaml`), read-only `PRIV-06`-safe presence scan, `fcntl.flock` `SharedRuntimeLock` (`~/.cns/shared_runtime.lock`), posture-safe peer handoffs. |
| **Mode 2 — Pluggable Fleet Coordinator** | Disjoint coordinator scopes registered in `0o600` `~/.cns/fleet_owners.json` | Single coordinator governs each claimed repo slug (supports multiple disjoint coordinators side-by-side). |
| **Mode 3 — Conflict Fail-Closed** | Two live (non-expired, live-PID) coordinators overlap on scope (incl. `*`) | Fails closed with `ERR_DUPLICATE_COORDINATOR_CONFLICT` even under `--force`. |

Formal guarantees:
- `evaluate_selforg_coordinator_gate()` is exported live to `formal/lean/CnsFormal/SelfOrgCoordinatorGateMatrix.lean` (`#124`, 32 states, 8 theorems, `0 sorry`, `0 axiom`).
- `evaluate_pre_action_route_verdict()` is exported live to `formal/lean/CnsFormal/PreActionRouteVerdictMatrix.lean` (`#125`, 16 states, 6 theorems, `0 sorry`, `0 axiom`) returning `EXECUTE_HERE`, `PROPOSE_BUNDLE_TO_ACTIVE`, `CHAIN_SENTINEL_BEHIND`, or `ROUTE_CROSS_REPO`.
- `SharedRuntimeLock` mutual exclusion is verified by `formal/tla/CnsSharedRuntimeLock.tla` (`#27`, paired `_Fixed.cfg` / `_Buggy.cfg`).

### 5.2 Universal Session Title Capabilities (`framework/cns_session.py`, `framework/cns_clients.py`)

| Client Group | Transport / Mechanism | Security Guard |
| :--- | :--- | :--- |
| **Antigravity** | Loopback `ConversationService/UpdateConversation` RPC | Strictly `127.0.0.1` / `::1` / `localhost` (`<= 2.0s` timeout, zero redirects/proxies). |
| **OpenCode** | Loopback `PATCH /session/<id>` | Loopback-only validation + safe session ID check. |
| **Herdr** | `hc label` (`shell=False`) and/or `OSC 7501` | Sanitized title, terminal ID validation, base64 payload. |
| **Claude Code, Codex, Gemini CLI, Hermes** | Sanitized `OSC 0` / `OSC 2` terminal title (when TTY available) | Strips C0/C1/DEL, ESC, BEL, CR/LF, BiDi overrides, and Unicode tags. |
| **Cursor, Windsurf, Zed, Cline, Roo Code, VS Code** | Graceful `presence_only` no-op | Updates `.cns-board/presence.json` (`session_title`, `session_title_client`, `session_title_updated_at`, `session_title_scope_expanded`). |

### 5.3 Declarative Hook Gate & Events (`framework/cns_hooks.py`)

- **Six typed lifecycle events:** `on_card_done`, `on_epic_complete`, `on_board_handoff`, `on_intake_drop`, and `on_verify_fail` dispatch automatically from SwarmCNS CLI/board/intake commands; `on_tag_created` is dispatched explicitly via Git post-tag hooks, release pipelines, or `cns hooks run --event on_tag_created --payload '{"tag":"v2.19.0"}'`.
- **Three target kinds:**
  - `local_script`: `shell=False`, repo-root contained (rejects `..` and symlink escapes), sanitized minimal environment, JSON payload on `stdin`, bounded timeout `[0.5, 60.0]s`, `CNS_HOOK_DEPTH` re-entry limit (`max_depth = 1`).
  - `reflex`: delegates to `cns_reflex.reflex_tick`.
  - `webhook`: delegates to `cns_webhooks.dispatch_event` with recursive secret/PII redaction and `PRIV-06` private-payload denial.
- **Modular rules security:** `.cns/rules/**/*.md` discovery enforces strict repo-root symlink containment, rejects symlinked `.cns`/`.cns/rules` directories and files `> 512 KiB`, flags untrusted/`multi_user` repositories read-only, and reports lint issues under `RL-09` (`cns check-rules`).
- **Formal guarantees:** `evaluate_declarative_hook_gate()` fails closed in priority order (`deny_kill_switch > deny_forced_readonly > deny_untrusted_repo > deny_depth_limit > deny_unknown_event > deny_unknown_target_kind > deny_priv06_violation > deny_action_policy`), exported to `formal/lean/CnsFormal/DeclarativeHookGateMatrix.lean` (`#126`, 512 states, 10 theorems) and `formal/tla/CnsDeclarativeHookGate.tla` (`#28`, paired `_Fixed.cfg` / `_Buggy.cfg`).

### 5.4 Owner Attention Hub, Nav Registry & Chat Config Actions (`framework/cns_attention.py`, `framework/cns_nav_registry.py`)

- **Five Attention Hub categories:** `owner_inbox`, `direct_mentions`, `decisions`, `action_approvals`, and `awaiting_owner`, all filtered strictly by `PRIV-06` / `ViewerContext`.
- **MCP surface:** Read-only `cns_attention_summary` is added to `readonly`, `owner_readonly`, `cos`, and `full` (`96` total tools: `51/51/2/7/14/20/93/96`, keeping `core=20`, `primitives=7`, `cloud_worker=14`, and `inbox_only=2` frozen).
- **HTTP API endpoints:** `GET /api/attention` (viewer-scoped + 5s stat-keyed cache), `POST /api/attention/resolve` (CSRF + writable), `GET /api/nav-registry`, and `POST /api/chat/apply-setting` (CSRF + writable + allowlist + `ActionPolicy` + `PRIV-06`).
- **4-segment canonical deep-link codec:** `[[CNS_NAV:tab:subtab:section:query]]` emitted by both the `$0` offline assistant and LLM chat with streaming tail holdback, unified `navigateCnsTarget()` routing, and `active_tab`/`active_subtab`/`active_section` context passed to `POST /api/chat`.
- **Safe config action gating:** `evaluate_chat_nav_action_gate()` separates safe UI preferences (`SAFE_UI_PREF_ACTIONS`, applied with Undo toast) from repo-config changes (`CONFIRM_REPO_CONFIG_ACTIONS`, requiring Before/After diff confirmation), exported to `formal/lean/CnsFormal/ChatNavActionGateMatrix.lean` (`#127`, 128 states, 9 theorems).
- **Sentinels & GC hygiene:** `cns gc --shipped --apply` archives/clears `READY` sentinels for completed epics and shipped tags, reconciles stale `PENDING` auto-sentinels for completed or all-deferred epics (preserving `origin: explicit`), flushes acked/completed `OWNER_INBOX` entries non-destructively to `OWNER_INBOX_ARCHIVE.md`, flushes shipped-epic/shipped-version and expired (`>48h`) unlinked auto-harvested chat `FO-*` decisions via `flush_shipped_followon_decisions()`, and clears stale completed-epic presence bindings.
- **Two-Way Chat ↔ Board Decision Parity (`v2.19.1`):** The Owner Attention Drawer supports inline **Reply**, **Drop**, and **Discuss in Chat** directly on open decisions (`resolve_owner_attention_item()` resolves real `FO-*` records via `cns_followon.resolve_followon(..., post_to_board=True)`), while `PreInvocation` (`cns_board_poll.py`) surfaces active non-expired `[CNS OWNER DECISIONS]` directly inside IDE chat.
- **Stale Version Pin Cleanup (`v2.19.1`):** Starter `AGENTS.md` templates remain version-agnostic; run `cns doctor --fix-stale-versions` to clean stale `v2.x` pins reported by `DOC-02` in one step.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Local Metaswarm Handbook](LOCAL_METASWARM_HANDBOOK.md)
- [Rules Deep Dive & Conflict Linter Handbook](RULES_AND_CONFLICT_LINTER_HANDBOOK.md)
- [Webhooks & Automation Bridges Handbook](WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md)
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [Architecture](../ARCHITECTURE.md) · [Platform Architecture Map](../PLATFORM_ARCHITECTURE_MAP.md) · [CLI Reference](../CLI_REFERENCE.md) · [Changelog](../../CHANGELOG.md)

[↑ Back to Top](#table-of-contents)
