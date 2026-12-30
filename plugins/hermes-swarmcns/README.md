# SwarmCNS™ Plugin for Nous Research Hermes Agent

Connect Nous Research Hermes Agent to **SwarmCNS** via the out-of-repo Global Trusted CLI (`~/.cns/bin/cns mcp serve --profile cos`).

## Prerequisites

Install the Global Trusted SwarmCNS CLI once before enabling the plugin:

```sh
python3 /path/to/cns/scripts/install_global.py
~/.cns/bin/cns --version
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

## Python Entrypoint

```python
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("cns_hermes", Path("plugins/hermes-swarmcns/__init__.py"))
cns_hermes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cns_hermes)
cfg = cns_hermes.get_mcp_server_config(profile="cos")
```

See [hermes-plugin-catalog-swarmcns.yaml](../../examples/integrations/hermes-plugin-catalog-swarmcns.yaml) for the catalog submission template.
