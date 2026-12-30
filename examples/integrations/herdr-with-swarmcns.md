# SwarmCNS™ + Herdr Integration Guide

Run **Claude Code**, **Codex**, **OpenCode**, or any terminal coding agent inside **Herdr v2** (`herdr-app` and `herdr-core` `hc`) backed by **SwarmCNS** — combining a native GPUI-Kit cockpit, terminal link inspector, `OSC 7501`/`OSC 7577` protocol bridge, agent templates, deterministic worktree races, tamper-evident verification receipts, and privacy-filtered DAG exports.

## 1. Install the Native Herdr v2 Integration (`herdr-app` + `herdr-core`)

The `Apache-2.0` bundle in [plugins/herdr-swarmcns/](../../plugins/herdr-swarmcns/) installs the native GPUI-Kit mod (`mods/swarmcns/`), desktop layout (`layouts/swarmcns.json`), and `herdr-core` templates (`templates/cns-worker.md`, `templates/cns-verifier.md`) with one non-destructive command:

```sh
sh plugins/herdr-swarmcns/scripts/install-herdr-v2.sh
```

Check parity or upgrade an existing install at any time:

```sh
sh plugins/herdr-swarmcns/scripts/install-herdr-v2.sh --check
```

```sh
sh plugins/herdr-swarmcns/scripts/install-herdr-v2.sh --upgrade
```

Validate the mod with `herdr-app` when installed:

```sh
herdr-app check plugins/herdr-swarmcns/mods/swarmcns
```

The mod parses `_cns/` (and legacy `_eos/`), `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` standalone with fail-closed `PRIV-06` filtering, so browsing epics, races, board messages, and fleet status works even without the `cns` CLI installed.

### Optional: Install the SwarmCNS CLI

Install `~/.cns/bin/cns` once to unlock `cns worktree race|compare|land`, `cns verify`, `cns merge-audit`, `cns export --format herdr-dagr`, and the classic TUI wrappers:

```sh
python3 /path/to/swarmcns/scripts/install_global.py
```

```sh
cd /path/to/your-repo
~/.cns/bin/cns init
```

## 2. Native Cockpit Layout, Link Inspector & Shortcuts

Open the **SwarmCNS Cockpit** layout (`layouts/swarmcns.json`) in `herdr-app` to get:

1. **Top draggable header bar:** Active space name, completed-card progress pill, active race count, board alert count, and quick Refresh / Inspector controls.
2. **Left sidebar:** Herdr's native `spaces` and `agents` views ordered deterministically by SwarmCNS via `setAgentOrder()`.
3. **Center tabbed panes:** Pane headers displaying each terminal's status dot, program name, git branch, matched `cns.card` label, and disjoint localhost port range.
4. **Right docked cockpit (340 px):** Four tabs — **Epics**, **Races**, **Board** (with one-click `hc send` relay), and **Fleet** (with `hc label` tagging).

Cmd/Ctrl-click any `cns+repo://` URI, `specs/EPIC_*/_cns/work/*.md` path, or `.cns-board/*.jsonl` log in a terminal to open the `PRIV-06`-filtered inspector overlay (`mods/swarmcns/link.js`).

| Scope | Shortcut (`keys.json`) | Action |
| :--- | :--- | :--- |
| Global | `alt-shift-c` | Toggle docked SwarmCNS cockpit panel |
| Global | `alt-shift-s` | Open SwarmCNS inspector overlay |
| Global | `alt-shift-w` | Show Worktree Races tab |
| Global | `alt-shift-b` | Show Board Feed tab |
| Panel | `1`–`4` | Switch Epics, Races, Board, or Fleet tab |
| Panel | `r` / `escape` | Refresh snapshot / close inspector overlay |

## 3. `herdr-core` (`hc`) Bridge, `OSC 7501` / `OSC 7577` & Templates

`plugins/herdr-swarmcns/scripts/hc-cns-bridge.py` is a pure-stdlib Python 3 bridge implementing native `herdr-core` protocols and orchestration:

```sh
# Spawn a persistent labeled worker tagged with cns.parent=$HC_TERMINAL_ID
sh plugins/herdr-swarmcns/scripts/cns-hc-spawn.sh --epic EPIC_001_DEM --card S1-01 --cwd /path/to/worktree -- sh
```

```sh
# Relay PRIV-06-filtered .cns-board messages to labeled terminals (skips blocked terminals)
sh plugins/herdr-swarmcns/scripts/cns-hc-relay.sh --since 10
```

```sh
# Emit OSC 7501 status dot / alert for herdr-app and mobile Herdr clients
python3 plugins/herdr-swarmcns/scripts/hc-cns-bridge.py osc7501-status --state working --app swarmcns --progress 40
```

```sh
# Emit or clear SHA-256 authenticated OSC 7577 resume frames (requires OSC7577_TOKEN)
sh plugins/herdr-swarmcns/scripts/cns-osc7577.sh emit --cwd "$(pwd)" -- cns top
```

```sh
# Sync cns.* labels across live hc ls --json terminals from Git worktrees and race manifests
python3 plugins/herdr-swarmcns/scripts/hc-cns-bridge.py sync-labels --repo .
```

The bundled templates (`templates/cns-worker.md` and `templates/cns-verifier.md`) instruct `hc`-spawned agents to respect `owns_paths`, use assigned localhost ports, emit `OSC 7501` progress updates, and report completion back to `$HC_TERMINAL_ID` via `hc send`.

## 4. Backwards-Compatible Herdr TUI Plugin (`herdr-plugin.toml`)

Classic Herdr TUI users can install the same bundle into `~/.config/herdr/plugins/swarmcns.cns/` (preserving `+x` on both `.sh` and `.py` scripts):

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr
```

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr --check
```

Pass `--prefix /custom/dir` to install into a custom directory, or `--upgrade` to refresh an existing install.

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

When `OSC7577_TOKEN` is set, `scripts/cns-top.sh` automatically emits an authenticated `OSC 7577` resume frame before launching `cns top`.

## 5. Best-of-N Worktree Races Across Herdr Terminals

Spawn competing worktree slots with disjoint localhost port ranges, launch one labeled `hc` terminal per slot, and compare/land strictly by verified SHA-256 receipts:

```sh
cns worktree race --card S1-02 --slots 3 --labels fast,safe,minimal
```

```sh
python3 plugins/herdr-swarmcns/scripts/hc-cns-bridge.py launch-race --repo . --race-id <race_id> -- sh
```

```sh
cns worktree compare <race_id>
```

```sh
cns worktree land <race_id> --winner 2 --expected-sha <head_sha> --archive-losers
```

Each slot receives its own non-overlapping `CNS_WORKTREE_PORT_BASE` and `CNS_WORKTREE_PORT_SPAN`, so dev servers started in parallel Herdr terminals never collide on localhost.

## 6. Export a Live `herdr-dagr` Run Graph

Export SwarmCNS epics, cards, `depends_on` edges, and gate join nodes to `herdr-dagr` Schema v3 JSON:

```sh
cns export --format herdr-dagr --out /tmp/swarmcns-run.json
```

```sh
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

## 7. Connect MCP Tools in Agent Panes

Use the standard least-privilege MCP config generator for whichever agent runs inside each Herdr terminal:

```sh
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile readonly --client claude
```

```sh
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile cos --client codex
```

```sh
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile full --client opencode
```

See [examples/integrations/README.md](README.md) for client-specific setup details.
