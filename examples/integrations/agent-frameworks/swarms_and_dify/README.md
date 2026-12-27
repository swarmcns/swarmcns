# Swarms & Dify Starter Recipes for SwarmCNS

Thin MCP (`core` / `readonly`) and loopback A2A (`cns a2a serve`) integration recipes for **Swarms (`swarms.ai`)** and **Dify** custom tool nodes.

## Files

- [`swarmcns_swarms_recipe.py`](swarmcns_swarms_recipe.py) — Pure-stdlib Swarms workflow spec builder enforcing distinct `Writer != Auditor` handles, `structuredContent` parsing, `needs_human` / `input-required` halt detection, and `PRIV-06` `exclude_private=True`.
- [`dify_mcp_tool_node.json`](dify_mcp_tool_node.json) — Declarative Dify MCP + A2A node definition using `${CNS_REPO_PATH}` and `${CNS_A2A_TOKEN}` environment-variable placeholders (zero hardcoded secrets).

## Offline Verification

```sh
python3 examples/integrations/agent-frameworks/swarms_and_dify/swarmcns_swarms_recipe.py --self-test
```

```sh
python3 examples/integrations/agent-frameworks/swarms_and_dify/swarmcns_swarms_recipe.py --repo /path/to/your-repo --dry-run
```

## Optional Runtime Setup

Start the loopback A2A bridge and supply credentials via environment variables:

```sh
~/.cns/bin/cns a2a serve --repo /path/to/your-repo --profile readonly --host 127.0.0.1 --port 8768
```

```sh
export CNS_A2A_TOKEN="<token-from-cns-a2a-token-issue>"
```
