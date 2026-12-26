# SwarmCNS for Herdr

A thin, **Apache-2.0** companion plugin that exposes common [SwarmCNS™](https://swarmcns.ai) views inside [Herdr](https://herdr.dev) workspaces and panes.

Every action calls the standard `cns` CLI directly with zero coupling to internal Herdr agent-control APIs, so plugin actions remain portable across Herdr upgrades and also work in plain terminals.

## Prerequisites

Install the Global Trusted SwarmCNS CLI once:

```sh
python3 /path/to/swarmcns/scripts/install_global.py
~/.cns/bin/cns --version
```

The plugin resolves `cns` in order: `CNS_BIN` (if set and executable), `cns` on `PATH`, then `~/.cns/bin/cns`. If none is found, it exits with a clear installation hint.

## Install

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

## Example Keybindings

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

## License

Licensed under **Apache-2.0** (SwarmCNS Edge). See [LICENSE](LICENSE).

For the full multi-pane workflow—including `cns worktree race`, MCP setup, and `herdr-dagr` JSON exports—see [herdr-with-swarmcns.md](../../examples/integrations/herdr-with-swarmcns.md).
