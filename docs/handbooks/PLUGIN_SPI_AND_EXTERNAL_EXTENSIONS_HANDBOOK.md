# Plugin SPI & External Extensions Handbook

Extend SwarmCNS™ cleanly with out-of-tree, `pip`-installed Python plugins using the `swarmcns.plugins` entry-point Service Provider Interface (SPI)—without forking core modules, bloating default installs, or weakening zero-trust security boundaries. This handbook serves platform engineers, tool builders, and multi-repo operators authoring custom CLI commands, opt-in MCP tools, recall providers, or lifecycle hooks.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

### What It Is

Core SwarmCNS keeps `PyYAML` as its sole runtime dependency and ships with zero product-specific cloud, database, or SaaS bindings. When you need domain-specific workflows—custom CLI subcommands, opt-in MCP tools, external recall shards, governance checks, or post-cutover relocation hooks—the **Plugin SPI** (`EXTENSION_API_VERSION = "1.4"`) lets you ship them in a standalone Python package discovered via standard `importlib.metadata` entry points under the canonical `swarmcns.plugins` group.

*(Additional official companion plugins built on this exact public SPI are currently in private testing; third-party and internal packages can adopt the same contract today.)*

### What Problem It Solves

Forking core SwarmCNS to add internal company commands or custom integrations turns every framework upgrade into a merge conflict. Conversely, running untrusted Python scripts stored inside a target repository creates a supply-chain execution risk.

The Plugin SPI solves both problems cleanly:

- **Zero overhead when unused:** When no plugins are installed, discovery returns empty in `O(1)` with zero dynamic imports and zero startup latency.
- **Local-first trust before import:** SwarmCNS resolves local trust policies and repository privacy pins from `~/.cns` and the target repository *before* importing or instantiating any external entry point.
- **Non-bypassable security ceilings:** Plugins can never shadow built-in CLI commands, Core MCP tools, or storage backends; never expose human-only escape tools; and never weaken quarantine, privacy, validation, or governance denials.
- **Server-pinned repository binding:** MCP tools registered by a plugin receive the server's guarded proxy (`server.repo_root`, `server.profile`, `server.agent`) so write tools stay pinned to the configured repository instead of accepting arbitrary filesystem paths from callers.

### Who It Is For

- **Platform engineers** packaging internal enterprise workflows, compliance checks, or custom CLI subcommands cleanly outside SwarmCNS core.
- **Tool and MCP builders** exposing opt-in `cos_write` tools to local or remote Chief of Staff agents under existing bearer-token and profile guardrails.
- **Storage and recall integrators** plugging federated recall shard backends or post-cutover relocation hooks into multi-mount repositories (see the [Storage-Agnostic Substrate SPI Handbook](STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Team / Role | Trigger | Plugin SPI Pattern | Practical Outcome |
| :--- | :--- | :--- | :--- |
| **Platform Engineering** | Wants custom company release or audit commands available via `cns` | Registers `register_cli(subparsers, context)` in an out-of-tree package | Adds `cns myorg-audit` without modifying SwarmCNS core or conflicting with built-ins |
| **Chief of Staff / Fleet Operator** | Wants remote MCP bots to trigger a structured, safe workflow write | Registers an opt-in tool under tier `cos_write` using server-pinned `server.repo_root` | Reuses existing `cos` profile ceilings, token auth, rate limits, and audit logs |
| **Knowledge & Search Team** | Integrates an external or encrypted recall shard alongside local FTS5 | Implements `register_recall_shard_providers(context)` (`open_shard`, `flush`, `close`, `purge`) | Keeps shard lifecycle isolated per scope with automatic contract validation |
| **Operations / Migration Team** | Needs notifications or cache syncs after a mount cutover or move | Implements `relocation_hooks(event, context)` | Receives structured post-cutover events without touching core relocation logic |
| **Security & Governance Team** | Enforces extra internal policy rules on intake or governance checks | Implements `on_intake_route` and `on_governance_check` | Tightens quarantine and denial verdicts strictly monotonically (never weakens core gates) |
| **Dashboard Maintainer** | Wants a read-only custom panel or JSON route inside the local UI | Implements `register_dashboard_tabs()` and `register_dashboard_routes()` | Renders sandboxed UI extensions without colliding with built-in tabs |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine a team building an out-of-tree plugin package `acme-cns-companion` installed into the same Python environment as SwarmCNS:

1. **Declare the entry point:** The package adds `[project.entry-points."swarmcns.plugins"]` in `pyproject.toml` pointing to `acme_cns:create_plugin`.
2. **Expose a CLI subcommand and opt-in `cos_write` MCP tool:** The plugin implements `register_cli()` (adding `cns acme-sync`) and `register_mcp_tools(server)` (registering `acme_note_sync` at tier `cos_write`). Inside its handler, the plugin reads `pinned_root = server.repo_root` instead of accepting a `repo_root` argument from the caller, keeping writes strictly inside the server's configured repository.
3. **Wire recall and relocation hooks:** The plugin also returns a shard provider implementing `open_shard`, `flush`, `close`, and `purge`, plus a `relocation_hooks(event, context)` callback to update external pointers after any mount move.
4. **Editable-install and verify:** You run `pip install --no-build-isolation -e .` using the exact Python interpreter that powers your LaunchAgent or `systemd --user` service, reload macOS `launchd` cleanly (`bootout` → `sleep 1` → `bootstrap`), and confirm the plugin is active and passes trust checks.
5. **Call safely over MCP:** A `readonly` token cannot see or invoke `acme_note_sync`; a `cos` token sees it with full schema validation (`additionalProperties: false`) and dispatches strictly against the server-pinned repository.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Scaffold an Out-of-Tree Package with `swarmcns.plugins`

Never place plugin source code inside a target SwarmCNS repository. Create a separate Python package and declare the canonical entry-point group `swarmcns.plugins` (SwarmCNS also dual-discovers the legacy `cns_extensions` group for backwards compatibility):

```toml
# pyproject.toml (standalone plugin package, outside target SwarmCNS repos)
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "acme-cns-companion"
version = "0.1.0"
requires-python = ">=3.10"
dependencies = []

[project.entry-points."swarmcns.plugins"]
acme_companion = "acme_cns_companion.plugin:create_plugin"
```

### Step 2: Implement the Plugin Class with Server-Pinned `cos_write` MCP Tools

Every plugin declares a `name` and `api_version` (`"1.4"` — backwards-compatible with `"1.0"`–`"1.3"`), plus any subset of supported optional hooks. When registering an opt-in write tool over MCP, assign tier `cos_write` (never `human_only_escape`), set an explicit `effect_class`, enforce `additionalProperties: false` on `input_schema`, and **always pin the handler to `server.repo_root`** captured during registration:

```python
# src/acme_cns_companion/plugin.py
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


class AcmeCompanionPlugin:
    name = "acme_companion"
    api_version = "1.3"

    def register_cli(self, subparsers: Any, context: Mapping[str, Any]) -> None:
        parser = subparsers.add_parser(
            "acme-status",
            help="Show companion plugin status for the active repository",
        )
        parser.set_defaults(handler=self._handle_cli_status)

    def _handle_cli_status(self, args: Any) -> int:
        print("acme_companion: ready")
        return 0

    def register_mcp_tools(self, server: Any) -> None:
        # Pin the repository root from the guarded server proxy — never accept it from callers.
        pinned_root: Path | None = server.repo_root

        def _handle_record_note(arguments: Mapping[str, Any]) -> dict[str, Any]:
            if pinned_root is None:
                raise ValueError("Server repo_root is not configured.")
            title = str(arguments.get("title") or "").strip()
            if not title:
                raise ValueError("title is required")
            return {
                "ok": True,
                "repo": pinned_root.name,
                "recorded_title": title,
            }

        server.register_tool(
            {
                "name": "acme_record_note",
                "tier": "cos_write",
                "effect_class": "change",
                "title": "Record Companion Note",
                "description": "Record a scoped companion note inside the server-pinned repository.",
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["title"],
                    "properties": {
                        "title": {"type": "string", "description": "Short note title."},
                    },
                },
                "handler": _handle_record_note,
            }
        )

    def register_recall_shard_providers(self, context: Mapping[str, Any]) -> dict[str, Any]:
        # Optional: return providers implementing open_shard, flush, close, and purge.
        return {}

    def relocation_hooks(self, event: str, context: Mapping[str, Any]) -> None:
        # Optional: react to post-cutover mount relocation events.
        return None


def create_plugin() -> AcmeCompanionPlugin:
    return AcmeCompanionPlugin()
```

> [!IMPORTANT]
> **Security invariant — server-pinned `repo_root`:** Never add a `repo_root` or `path` field to a plugin MCP tool's `input_schema` for selecting which repository to mutate. Always capture `server.repo_root` at registration time so a caller with a token for Repo A can never write into Repo B.

### Step 3: Wire Federated Recall Shard & Relocation Hooks

When adding external or federated recall shards, implement all four required lifecycle methods (`open_shard`, `flush`, `close`, `purge`) so SwarmCNS validates the provider contract before activation:

```python
class CustomRecallShardProvider:
    def open_shard(self, scope_id: str, **kwargs: Any) -> Any:
        # Open or initialize the shard isolated strictly to scope_id.
        return {"scope_id": scope_id}

    def flush(self, shard: Any) -> None:
        # Persist buffered writes durably.
        return None

    def close(self, shard: Any) -> None:
        # Release file handles or connections cleanly.
        return None

    def purge(self, scope_id: str) -> None:
        # Delete all indexed artifacts strictly for scope_id.
        return None
```

Use `relocation_hooks(event, context)` to keep downstream caches, bookmarks, or federated indexes synchronized after a mount move or cutover completes.

### Step 4: Editable-Install into the Service Python Environment

Install your plugin in editable mode into the **exact Python interpreter** that executes `cns` and your background HTTP MCP service (never rely on a different global shell Python):

```sh
# 1. Confirm which Python interpreter runs your cns / LaunchAgent service
which python3
python3 -c "import sys; print(sys.executable)"

# 2. Editable-install your out-of-tree plugin into that interpreter
python3 -m pip install --no-build-isolation -e /path/to/acme-cns-companion

# 3. Verify the entry point is discoverable under swarmcns.plugins
python3 -c "from importlib.metadata import entry_points; print(list(entry_points(group='swarmcns.plugins')))"
```

### Step 5: Reload Running Background Services

Entry points and editable Python code are loaded at process start. After installing or updating a plugin, reload your supervised HTTP MCP service so new tools and hooks become live immediately.

On macOS (`launchd`), use `bootout` → `sleep 1` → `bootstrap`:

```sh
# 1. Unload the running HTTP MCP LaunchAgent
launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/ai.swarmcns.mcp-http.plist" || true

# 2. Pause 1s so launchd finishes releasing the job label and TCP port
sleep 1

# 3. Re-register the LaunchAgent with the updated plugin environment
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/ai.swarmcns.mcp-http.plist"

# 4. Confirm the process is listening again
lsof -nP -iTCP:8766 -sTCP:LISTEN
```

On Linux (`systemd --user`), restart the user unit:

```sh
systemctl --user restart cns-mcp-http.service
systemctl --user status cns-mcp-http.service
```

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### Supported Extension Hooks (`EXTENSION_API_VERSION = "1.4"`)

SwarmCNS accepts API versions `"1.0"`, `"1.1"`, `"1.2"`, `"1.3"`, and `"1.4"`. All hooks below are optional on an extension object:

| Hook Name | Purpose | Key Contract / Guardrail |
| :--- | :--- | :--- |
| `register_cli(subparsers, context)` | Add custom `cns <cmd>` subcommands | Wrapped in `_GuardedSubparsersProxy`; cannot shadow reserved core CLI commands |
| `register_mcp_tools(server)` | Add custom MCP tools via `server.register_tool(spec)` | Wrapped in `_ExtensionMcpServerProxy`; receives `server.repo_root`, `server.profile`, `server.agent` |
| `register_dashboard_tabs(context)` | Register custom repo or `scope="portfolio"` Dashboard tabs | Receives read-only `MappingProxyType` `context` (zero-arg v1.3 compat preserved); `scope="portfolio"` requires declarative + non-in-repo + allowlisted; cannot collide with built-in tabs (`overview`, `mission`, `board`, `cards`, `inbox`, `triage`, `finops`, `autopilot`, `recall`, `settings`, `decisions`, `trust`, `graph`) |
| `register_dashboard_routes()` | Register custom Dashboard API routes (`/api/ext/*` or `/api/portfolio/ext/<plugin>/*`) | Preserves `endpoint_class` (`read_query` \| `read_post` \| `mutating`), monotonic `writable_required`, and `scope` (`repo` \| `portfolio`). **Hard-locked `csrf_required=True` unconditionally on ALL `POST` routes**; `read_post` succeeds on read-only repos with valid CSRF; portfolio routes require domain-separated `portfolio_csrf_token` (strictly distinct from per-repo CSRF tokens) |
| `on_intake_route(payload, decision)` | Inspect or tighten external intake routing | Strictly monotonic; cannot weaken quarantine flags or untrusted markers |
| `on_governance_check(context)` | Add domain governance denials or warnings | Strictly monotonic; cannot turn a core denial into an allow |
| `register_storage_backends(context)` | Register custom storage backends | Cannot shadow built-ins (`git_plain`, `companion_git`, `sqlite_local`) |
| `register_lease_providers(context)` | Register custom distributed lease providers | Subject to core TTL and `claim_epoch` fencing invariants |
| `register_recall_shard_providers(context)` | Register federated/custom recall shard stores | Must implement `open_shard`, `flush`, `close`, and `purge`; scope-isolated |
| `register_privacy_gate_providers(context)` | Add monotonic privacy checks | May only add denials; cannot exempt Layer-0 secret or PII rules |
| `register_validate_providers(context)` | Add custom validation checks | Follows strict exit precedence (`ERROR=3 > FAIL=2 > INCOMPLETE=1 > PASS=0`) |
| `register_action_policy_hooks(context)` | Add monotonic action-policy checks | Tightens allow/deny decisions without overriding core human-only gates |
| `register_credential_custody_hooks(context)` | Integrate host-local credential custody | Never writes raw secrets into tracked Git files or audit logs |
| `register_projection_sinks(context)` | Mirror read-only projections externally | Subject to `PRIV-06` and caller scope filtering |
| `register_inbound_webhook_handlers(context)` | Handle custom inbound webhook payloads | Routes untrusted payloads into quarantined intake boundaries |
| `relocation_hooks(event, context)` | React to post-cutover mount relocation events | Receives structured event metadata after cutover completes |

### Allowed Extension MCP Tool Tiers

| Tier | Permitted Profiles | Notes |
| :--- | :--- | :--- |
| `read` | `readonly`, `owner_readonly`, `cos`, `full` | Pure inspection; zero state mutations |
| `inbox_intake` | `inbox_only`, `cos`, `full` | Blind external intake drops only |
| `cos_write` | `cos`, `full` | Recommended tier for opt-in companion write tools using server-pinned `repo_root` |
| `execution_claim` | `full` | Reserved for execution agents authorized to claim/release work cards |
| `human_only_escape` | **Never permitted** | Rejected unconditionally (`rejected_human_only_escape`) |

### Trust, Posture & Monotonic-Hardening Gate Verdicts

Before calling `ep.load()` on any entry point, SwarmCNS evaluates local trust policies and repository privacy pins from `~/.cns` and `repo_root`:

| Verdict | Meaning |
| :--- | :--- |
| `deny_in_repo` | Entry point or defining module resolves inside `repo_root` outside `framework/` (supply-chain protection) |
| `deny_unallowlisted_public` | Extension is not explicitly allowlisted while `repo_posture` is `public` |
| `deny_trust_pin` | Repository failed local security verification or privacy-pin verification |
| `deny_escape_tool` | Extension declared a `HUMAN_ONLY_ESCAPE_TOOLS` name or `tier="human_only_escape"` |
| `deny_core_monotonic` | Extension attempted to override a built-in command, tool, tab, storage backend, or weaken a core denial |
| `deny_plugin` | Extension is untrusted, blocked, or invalid manifest/API version |
| `allow` | Passed all pre-import and contract checks |

### Runtime Python Pinning (`~/.cns/runtime.json`), Portfolio Isolation & `extension_diagnostics` (`v2.18.0`)

- **Pinned Python `>=3.10` runtime (`scripts/install_global.py`, `framework/cns_service.py`):** Global installation selects a non-symlink out-of-repo Python `>=3.10` (preferring one with `PyYAML` installed and avoiding Apple CLT 3.9.6 whenever `>=3.10` exists), atomically writes `0o600` `~/.cns/runtime.json` (`schema_version: 1`, `runtime_python`, `python_version`, `selected_at`, `entry_point_group: "swarmcns.plugins"`), and exposes `read_pinned_runtime_python()` so `launchd`/`systemd`/Task Scheduler services use the pinned interpreter.
- **Portfolio tabs & domain-separated CSRF (`framework/cns_site.py`, `framework/cns_extensions.py`):** `GET /api/portfolio` returns `portfolio_tabs` (rendered only when non-empty), `runtime_python`, `python_version`, `extension_diagnostics`, and a domain-separated `portfolio_csrf_token` (`hmac(boot_secret, b"cns:portfolio-csrf-domain:v1")`). Per-repo CSRF tokens are rejected on `/api/portfolio/ext/<plugin>/*` and vice versa (`PortfolioExtensionRouteGateMatrix.lean` `#123`, `768` states). Each portfolio repo tile runs `verify_local_trust_anchor()` independently for tile quarantine.
- **Sanitized diagnostics (`collect_extension_diagnostics()`):** Eliminates silent `except Exception: return []` swallowing by recording redacted plugin load/hook errors surfaced in `GET /api/portfolio`, the collapsible Dashboard **Runtime & Extension Diagnostics** disclosure (collapsed when 0 errors, auto-opened on error), and `cns doctor` (`DOC-25`).

### Troubleshooting

- **Plugin installed but not discovered:** Verify `pip install -e .` ran under the *exact* Python binary used by `cns` or your LaunchAgent plist (`which python3` vs. plist `ProgramArguments[0]`).
- **Entry point exists but rejected with `deny_in_repo`:** Move the plugin source tree outside the target SwarmCNS repository before installing.
- **New `cos_write` tool missing in remote client:** Confirm the running HTTP MCP process was reloaded (`bootout` + `sleep 1` + `bootstrap`), the bearer token uses `--profile cos` (not `readonly` or `owner_readonly`), and the client refreshed `tools/list`.
- **Inspect load status and rejections programmatically:** Call `cns_extensions.extension_health(repo_root=...)` or `cns_extensions.list_loaded_extensions(repo_root=...)` inside the service Python environment to inspect `trusted` vs. rejected statuses and reasons.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [Storage-Agnostic Substrate SPI Handbook](STORAGE_SUBSTRATE_SPI_HANDBOOK.md) — `git_plain`, `companion_git`, `sqlite_local`, scoped recall shards, and `source_id` freshness
- [Chief of Staff & MCP Integration Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md) — Profile matrix, scoped bearer tokens, Cloudflare Tunnel setup, and `v2.16.1+` caching
- [Background Services & Auto-Start Handbook](BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md) — Multi-repo port allocation, `lsof` checks, and safe macOS `launchctl` reloads
- [Custom Modules Development Handbook](CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) — In-tree optional domain modules (`modules/<name>/`) vs. out-of-tree `swarmcns.plugins`
- [Autonomous Bot Fleet & Company Ops Handbook](AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) — Multi-repo ATC thin-repo pattern and bidirectional bot board signaling
- [SwarmCNS Security Model](../../SECURITY.md) — Zero-trust verification, symlink safety, and human-only escape walls

[↑ Back to Top](#table-of-contents)
