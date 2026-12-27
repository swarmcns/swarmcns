# Agno AgentOS Adapter for SwarmCNS

Connects a nested **Agno `AgentOS` team** to SwarmCNS using least-privilege `stdio` MCP (`core` for the builder, `readonly` for the auditor) and the loopback-first A2A bridge (`cns a2a serve` at `http://127.0.0.1:8768`).

## Highlights

- **Distinct `Writer != Auditor` handles:** Rejects identical builder and auditor handles before building the team.
- **MCP + A2A dual bridge:** Parses `structuredContent` from MCP tools and generates JSON-RPC 2.0 `tasks/send` envelopes against `/.well-known/agent.json` and `/a2a`.
- **Policy-safe interrupts:** Pauses cleanly on MCP `needs_human` and A2A `input-required` (preserving `approval_request_id` and `decision_id`) without bypassing `cns/action_policy.yaml`.
- **Zero core dependencies:** Helper functions and `--dry-run` / `--self-test` run with Python stdlib only.

## Offline Verification

```sh
python3 examples/integrations/agent-frameworks/agno/swarmcns_agno_team.py --self-test
```

```sh
python3 examples/integrations/agent-frameworks/agno/swarmcns_agno_team.py --repo /path/to/your-repo --dry-run
```

## Optional Runtime Setup

Install Agno only in your external worker environment:

```sh
pip install agno mcp
```

Start the loopback A2A bridge and export a bearer token via environment variable (never hardcode secrets):

```sh
~/.cns/bin/cns a2a serve --repo /path/to/your-repo --profile readonly --host 127.0.0.1 --port 8768
```

```sh
export CNS_A2A_TOKEN="<token-from-cns-a2a-token-issue>"
```
