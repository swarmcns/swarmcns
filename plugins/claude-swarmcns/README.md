# SwarmCNS™ — Claude Code Plugin

**SwarmCNS** is a Git-native add-on that helps agents coordinate with zero collisions, zero clobbering, and no dropped balls. It also enables "Metaswarm" coordination between separate concurrent agents running in different chats and even different IDEs — all using Git as the transport layer with no servers needed and no platform lock-in.

## Prerequisites

Install the `cns` CLI once locally before enabling the MCP server:

```bash
# Option A: Install from PyPI (puts `cns` and `cns-mcp` on PATH)
pip install swarmcns
cns --version

# Option B: Global Trusted CLI from a local SwarmCNS checkout
python3 /path/to/cns/scripts/install_global.py
export PATH="$HOME/.cns/bin:$PATH"
cns --version
```

## Included Components & Optional Local MCP Server

- **Skills (`skills/`):** On-demand guides for SwarmCNS state rehydration, atomic work-card claims, `cns verify` receipts, conversation forking safety, live board directives, and strict pre-push checks (`install_plugin.py --target claude` installs `skills/` only without duplicate `commands/` shadowed by skills).
- **Optional Local Stdio MCP Server:** Claude Code users who want local MCP tools (`readonly` default for safe repo-scoped inspection; `primitives` / `core` / `cos` / `full` when explicit profiles or write access are needed) can register the server in `.mcp.json`, `~/.claude.json`, or via `claude mcp add` (not `settings.json` `mcpServers`):

```bash
claude mcp add swarmcns -- ~/.cns/bin/cns mcp serve --repo /path/to/project --profile readonly
```

When creating `CLAUDE.md` in a repo that has `AGENTS.md`, always place `@AGENTS.md` on line 1 so Claude Code does not shadow shared repository rules.

## Security & Privacy

100% local execution against local Git repositories over stdio. Zero network calls, zero telemetry, zero API keys, and zero OAuth credentials. Human-only security escapes remain excluded from MCP.

- **Repository:** https://github.com/swarmcns/swarmcns
- **Documentation:** https://github.com/swarmcns/swarmcns/tree/main/docs
- **License:** Apache-2.0 (see [plugins/LICENSE](../LICENSE))
