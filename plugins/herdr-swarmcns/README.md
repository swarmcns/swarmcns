# SwarmCNS for Herdr

A thin, **Apache-2.0** companion plugin and agent skill that pairs [SwarmCNS™](https://swarmcns.ai) Git-native worktree coordination with **Herdr v2** (`herdr-core` `hc` and `herdr-app`) as well as **Herdr TUI** (`herdr-plugin.toml`).

Every script calls the standard `cns` CLI directly with zero coupling to unstable internal APIs, so every action works inside persistent `herdr-core` (`hc`) terminals, `herdr-app` desktop workspaces, Herdr TUI panes, and plain shells.

## Prerequisites

Install SwarmCNS once via PyPI or the Global Trusted CLI:

```sh
pip install -U swarmcns
cns --version
```

Or from a local `swarmcns` checkout:

```sh
python3 /path/to/swarmcns/scripts/install_global.py
~/.cns/bin/cns --version
```

The wrapper scripts resolve `cns` in order: `CNS_BIN` (if set and executable), `cns` on `PATH`, then `~/.cns/bin/cns`. If none is found, they exit `127` with a clear installation hint.

## Using with Herdr v2 (`herdr-core` `hc` & `herdr-app`)

Run any SwarmCNS view or coordination command inside a persistent `herdr-core` (`hc`) terminal or `herdr-app` workspace pane:

```sh
# Open the live SwarmCNS terminal cockpit in a persistent hc terminal
hc run --keep -- sh scripts/cns-top.sh

# Tail cross-agent board directives in a background hc worker pane
hc run --bg -- sh scripts/cns-board-tail.sh

# Compare a Best-of-N worktree race (or list active worktrees & disjoint port ranges)
hc run -- sh scripts/cns-race-compare.sh

# Start the strictly loopback local Dashboard (http://127.0.0.1:8765/)
hc run --bg -- sh scripts/cns-dashboard.sh --no-open
```

For coding agents running inside `herdr-core` (`hc`) and `herdr-app` tabs (Claude Code, Codex, Antigravity, OpenCode, Pi), point your agent at [SKILL.md](SKILL.md) to enforce `owns_paths` collision locks, deterministic per-slot localhost port ranges (`4100` / span `10`), read-only verifier worktrees (`cns worktree spawn --read-only`), Best-of-N worktree racing (`cns worktree race|compare|land`), offline merge-resolution audits (`cns merge-audit`), and `PRIV-06`-safe `herdr-dagr` DAG exports (`cns export --format herdr-dagr`).

## Using with Herdr TUI (`herdr-plugin.toml`)

Install into Herdr's user plugin directory (`~/.config/herdr/plugins/swarmcns.cns/`):

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr
```

Verify installed parity and executable bits at any time:

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr --check
```

Pass `--prefix /custom/dir` to install elsewhere, or `--upgrade` to refresh an existing install.

## Actions

| Action ID | Script | Behavior |
| :--- | :--- | :--- |
| `plugin.swarmcns.cns.top` | `scripts/cns-top.sh` | Opens `cns top` live terminal cockpit in the workspace |
| `plugin.swarmcns.cns.status` | `scripts/cns-status.sh` | Runs `cns status` for the active repository |
| `plugin.swarmcns.cns.race-compare` | `scripts/cns-race-compare.sh` | Runs `cns worktree compare <race_id>` (or lists worktrees when no race ID is supplied) |
| `plugin.swarmcns.cns.board-tail` | `scripts/cns-board-tail.sh` | Tails the latest messages with `cns board tail` |
| `plugin.swarmcns.cns.dashboard` | `scripts/cns-dashboard.sh` | Starts the local read-only Dashboard with `cns site serve` |

## Example Keybindings (Herdr TUI)

Add any of these bindings to your Herdr configuration:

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

## Documentation & License

- **Full multi-pane workflow & `herdr-dagr` guide:** [herdr-with-swarmcns.md](https://github.com/swarmcns/swarmcns/blob/main/examples/integrations/herdr-with-swarmcns.md)
- **Worktree Race Mode, Merge Audit & Herdr Handbook:** [WORKTREE_RACE_AND_HERDR_HANDBOOK.md](https://github.com/swarmcns/swarmcns/blob/main/docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **License:** Licensed under **Apache-2.0** (SwarmCNS Edge). See [LICENSE](LICENSE).
