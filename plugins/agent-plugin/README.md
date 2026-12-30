# SwarmCNS™ — Portable Agent Plugin (v1.0.0)

Configuration-only **Agent Plugins v1.0.0** package for **[SwarmCNS](https://github.com/swarmcns/swarmcns)** — compatible with **Nous Research Hermes Agent** and any Agent Plugins v1.0.0 harness.

Provides:
- **Stdio MCP Server (`mcp.json`):** Launches the user's locally installed `cns` CLI (`cns mcp serve --profile cos` — 92 Chief of Staff tools; `core` 20 tools, `primitives` 7 tools, `readonly` 50 tools, `owner_readonly` 50 tools, `cloud_worker` 14 tools, `inbox_only` 2 intake tools, and `full` 95 tools are also supported).
- **Workflow Skill (`skills/cns-workflow/SKILL.md`):** On-demand execution protocol for SwarmCNS state rehydration, atomic work-card claims, `cns verify` receipts, conversation forking safety, live board directives, and strict pre-push checks.
- **17-Command `/cns` Skill Pack (`18` skills via `skills/cns*/SKILL.md`):** Portable skills for `/cns`, `/cns-status`, `/cns-next`, `/cns-card`, `/cns-bug`, `/cns-ship`, `/cns-rewind`, `/cns-top`, `/cns-plan`, `/cns-crucible`, `/cns-panel`, `/cns-flow`, `/cns-design`, `/cns-audit`, `/cns-harden`, `/cns-govern`, and `/cns-autopilot` (plus `cns-workflow`).

## Prerequisites

Install the `cns` CLI on your `PATH` once before enabling this plugin:

```bash
# Option A: Install from PyPI (recommended — puts `cns` and `cns-mcp` directly on PATH)
pip install swarmcns
cns --version

# Option B: Global Trusted CLI from a local SwarmCNS checkout
python3 /path/to/cns/scripts/install_global.py
export PATH="$HOME/.cns/bin:$PATH"
cns --version
```

## MCP Profiles

| Profile | Tools | Capabilities |
| :--- | :---: | :--- |
| **`core`** *(cns-mcp default)* | 20 | Compact default coding & swarm surface (`8` read, `2` intake, `8` CoS write, `2` claim/release) |
| **`primitives`** | 7 | Low-ceremony `C0` frontier-lead surface (`cns_claim`, `cns_release`, `cns_frontier_status`, `cns_recall_related`, `cns_check_pr_proof`, `cns_request_human_permission`, `cns_usage_record`) |
| **`readonly`** | 50 | Read-only portfolio, epic, card, board, frontier status, preflight coherence, chain status, follow-on ledger, strategy digest, upstream drift radar status, source_id freshness resolution, topology status, micro-swarm status, worktree race status, merge audit, ambient, OpenAPI spec, recall, worktree, FinOps, autopilot, housekeep plan, reflex, skills, mandates, decisions, personas, teams, workflows, and doctor inspection |
| **`owner_readonly`** | 50 | Owner read-only surface (same 50 read-only inspection tools plus owner-authorized private-stream read access) |
| **`cloud_worker`** | 14 | Least-privilege Mode B HTTP MCP profile for remote cloud coding VMs (`10` read + `4` gitignored coordination/telemetry writes; zero host worktree mutators) |
| **`inbox_only`** | 2 | Blind intake drop & creator-scoped reply closure (`cns_intake_add`, `cns_intake_resolve`; zero read or execution access) |
| **`cos`** *(default)* | 92 | Chief of Staff triage, intake, carding, board steering, frontier status, preflight coherence, source_id freshness resolution, topology status, micro-swarm status, worktree race status, merge audit, follow-on ledger triage, ambient conflict arbitration, governed OpenAPI calls, rewind, worktree GC, opt-in self-housekeeping, kill-switch, mandates, decisions, archive/trash, email CoS, and verification |
| **`full`** | 95 | Full local operator surface (includes ActionPolicy-gated micro-swarm runs; human-only constitutional security escapes remain excluded) |

## Disclosure (Hermes Catalog Rule 13)

- **Configuration-only package:** Contains `plugin.json`, `mcp.json`, `README.md`, `skills/cns-workflow/SKILL.md`, `skills/cns-govern/SKILL.md`, and the 17 `/cns*` skill directories (`18` skills total under `skills/cns*/SKILL.md`) — zero bundled Python runtime code, zero pip dependencies installed by the plugin, zero background daemons, and zero self-updaters.
- **Local executable invocation:** When enabled, the host harness starts the user's locally installed `cns` binary over stdio (`cns mcp serve --profile cos`) to read and manage SwarmCNS Markdown state (`_cns/` / `_eos/`, `.cns-board/`, `.cns-local/`) inside local Git repositories.
- **Zero network / zero telemetry / zero credential harvesting:** SwarmCNS performs zero outbound network requests, sends zero telemetry, and requires no API keys or OAuth credentials. All human-only security escapes remain blocked from MCP.

## Links

- **Repository:** https://github.com/swarmcns/swarmcns
- **Quick Start:** https://github.com/swarmcns/swarmcns/blob/main/QUICKSTART.md
- **Security Model:** https://github.com/swarmcns/swarmcns/blob/main/SECURITY.md
- **License:** Apache-2.0 (see [plugins/LICENSE](../LICENSE))
