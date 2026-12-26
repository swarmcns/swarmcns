# SwarmCNS™ + Herdr Integration Guide

Run **Claude Code**, **Codex**, **OpenCode**, or any terminal coding agent inside [Herdr](https://herdr.dev) panes backed by **SwarmCNS** — adding deterministic worktree races, tamper-evident verification receipts, privacy-filtered DAG exports, and live telemetry without fragile coupling to Herdr internal APIs.

## 1. Prerequisites

Install the Global Trusted SwarmCNS CLI once, then initialize SwarmCNS inside your repository:

```sh
# 1. Install ~/.cns/bin/cns (one-time)
python3 /path/to/swarmcns/scripts/install_global.py

# 2. Initialize SwarmCNS in your project
cd /path/to/your-repo
~/.cns/bin/cns init
```

## 2. Install the Thin Apache-2.0 Herdr Plugin

The companion plugin in [plugins/herdr-swarmcns/](../../plugins/herdr-swarmcns/) exposes five Herdr workspace/pane actions backed solely by the standard `cns` CLI:

```sh
# Install into ~/.config/herdr/plugins/swarmcns.cns/
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr

# Verify byte-for-byte parity and script executable bits
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr --check
```

Pass `--prefix /custom/dir` to install into a custom directory, or `--upgrade` to refresh an existing install.

## 3. Recommended Herdr Split-Pane Layout

Keep one lightweight status pane next to your coding-agent panes:

1. **Top/side cockpit pane:** Run `cns top` (or trigger `plugin.swarmcns.cns.top`) to monitor active workers, card claims, alerts, and FinOps usage.
2. **Board tail pane:** Run `cns board tail` (or trigger `plugin.swarmcns.cns.board-tail`) to watch cross-session handoffs across agent panes.
3. **Agent panes:** Run Claude Code, Codex, or OpenCode as normal inside isolated worktree slots.

### Optional Keybindings

```toml
[[keybindings]]
key = "prefix+t"
action = "plugin.swarmcns.cns.top"

[[keybindings]]
key = "prefix+s"
action = "plugin.swarmcns.cns.status"

[[keybindings]]
key = "prefix+r"
action = "plugin.swarmcns.cns.race-compare"

[[keybindings]]
key = "prefix+b"
action = "plugin.swarmcns.cns.board-tail"

[[keybindings]]
key = "prefix+d"
action = "plugin.swarmcns.cns.dashboard"
```

## 4. Best-of-N Worktree Races Across Herdr Panes

Spawn competing worktree slots with disjoint localhost port ranges, run a different agent or strategy in each Herdr pane, and compare/land strictly by verified SHA-256 receipts:

```sh
# 1. Create 3 isolated worktree slots for card S1-02
cns worktree race --card S1-02 --slots 3 --labels fast,safe,minimal

# 2. Point one Herdr pane at each spawned worktree path and run your chosen agent

# 3. Compare slots deterministically against the immutable fork commit
cns worktree compare <race_id>

# 4. Land the winning verified commit atomically (preserving loser branches)
cns worktree land <race_id> --winner 2 --expected-sha <head_sha> --archive-losers
```

Each slot receives its own non-overlapping `CNS_WORKTREE_PORT_BASE` and `CNS_WORKTREE_PORT_SPAN`, so dev servers started in parallel Herdr panes never collide on localhost.

## 5. Export a Live `herdr-dagr` Run Graph

Export SwarmCNS epics, cards, `depends_on` edges, and gate join nodes to `herdr-dagr` Schema v3 JSON:

```sh
# Default: strictly excludes private/local_private epics and cards (PRIV-06)
cns export --format herdr-dagr --out /tmp/swarmcns-run.json

# Filter to a single epic
cns export --format herdr-dagr --epic EPIC_001_DEM --out /tmp/epic-run.json
```

Evidence tiers map directly from SwarmCNS verification state—never promoting an unverified claim to `verified`:

| SwarmCNS State | `herdr-dagr` Tier | Attempt State |
| :--- | :--- | :--- |
| Valid SHA-256 `cns verify` receipt (`PASS`, exit `0`) | `verified` | `done` |
| `done` without valid SHA-256 receipt | `reported` | `settled_unverified` |
| `in_progress` | `heuristic` | `working` |
| `todo` / `blocked` / unverified | `asserted` | `queued` |

Private epics and cards are excluded by default. Even when `--include-private` is explicitly supplied, the exporter refuses to write private data into any Git-tracked, staged, or unignored path inside a repository.

## 6. Connect MCP Tools in Agent Panes

Use the standard least-privilege MCP config generator for whichever agent runs inside each Herdr pane:

```sh
# Claude Code pane (read-only observer)
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile readonly --client claude

# Codex pane (Chief of Staff triage)
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile cos --client codex

# OpenCode pane (full worker)
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile full --client opencode
```

See [examples/integrations/README.md](README.md) for client-specific setup details.
