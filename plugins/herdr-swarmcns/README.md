# SwarmCNS for Herdr

A native **Apache-2.0** Herdr v2 cockpit, `herdr-core` (`hc`) protocol bridge, agent templates, and backwards-compatible Herdr TUI plugin that bring [SwarmCNS™](https://swarmcns.ai) worktree coordination directly into your desktop terminal workspace.

The `herdr-app` mod reads `_cns/` (and legacy `_eos/`), `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` standalone with fail-closed `PRIV-06` privacy filtering — no `cns` CLI required to browse state. When the `cns` CLI and `hc` are available, it enriches live panes with race comparisons, board relays, authenticated resume frames, and card verification receipts.

## What's Included

| Component | Path | What It Gives You |
| :--- | :--- | :--- |
| **Native `herdr-app` mod** | `mods/swarmcns/` | GPUI-Kit cockpit with **Epics**, **Races**, **Board**, and **Fleet** tabs, draggable header bar, pane badges, and inspector overlay |
| **Cockpit layout & keys** | `layouts/swarmcns.json`, `keys.json`, `RECIPE.md` | Complete desktop layout with `spaces`, `agents`, `tabs`, right-hand cockpit dock, and non-colliding `alt-shift-*` shortcuts |
| **Terminal link handler** | `mods/swarmcns/link.js` | Intercepts Cmd/Ctrl-clicks on `cns+repo://` URIs, card Markdown paths, and `.cns-board/*.jsonl` logs into the inspector overlay |
| **`herdr-core` (`hc`) bridge** | `scripts/hc-cns-bridge.py` | Pure-stdlib Python 3 bridge for `OSC 7577` authenticated resume, `OSC 7501` status updates, `hc run`, `hc send`, and `hc label` |
| **Agent templates** | `templates/cns-worker.md`, `templates/cns-verifier.md` | Ready-to-use `herdr-core` templates teaching workers and read-only verifiers to claim cards, respect ports, and report to `$HC_TERMINAL_ID` |
| **V2 installer** | `scripts/install-herdr-v2.sh` | Non-destructive POSIX installer for `~/.config/herdr-app` and `~/.config/herdr-core/templates/` |
| **Herdr TUI compatibility** | `herdr-plugin.toml`, `scripts/cns-*.sh` | Five classic Herdr TUI actions (`top`, `status`, `race-compare`, `board-tail`, `dashboard`) preserved for `herdr-plugin.toml` users |

## Quick Install (Herdr v2)

Install the native `herdr-app` mod, cockpit layout, and `herdr-core` agent templates in one command:

```sh
sh scripts/install-herdr-v2.sh
```

Preview without touching disk, verify byte-for-byte parity, or refresh an existing install:

```sh
sh scripts/install-herdr-v2.sh --dry-run
```

```sh
sh scripts/install-herdr-v2.sh --check
```

```sh
sh scripts/install-herdr-v2.sh --upgrade
```

Pass `--app-home <dir>` or `--core-home <dir>` to override default config paths, or `--skip-templates` to skip installing `herdr-core` templates. If you have `herdr-app` installed, validate the mod before opening the **SwarmCNS Cockpit** layout:

```sh
herdr-app check mods/swarmcns
```

## Native `herdr-app` Cockpit

The `mods/swarmcns/` mod uses native GPUI-Kit rendering (`gpui-kit`, `gpui-base`, `herdr`) with zero DOM, HTML, CSS, or Node APIs. It adapts to light and dark themes automatically, pauses polling when the window is hidden, skips side effects during `herdr-app check`, and cancels `FolderWatch` handles cleanly on close.

| View / Role | What It Shows |
| :--- | :--- |
| **Epics** tab | Active epics, progress counts, blocked indicators, and click-to-inspect cards or focus owning terminals |
| **Races** tab | Worktree race slots, disjoint localhost port ranges, receipt verification badges, and one-click Compare terminal launch |
| **Board** tab | Live `.cns-board/messages.jsonl` stream with priority badges and one-click `hc send` relay to a focused terminal |
| **Fleet** tab | Correlated `spaces()`, `agents()`, `panes()`, and `terminals()` with `cns.*` labels, `owns_paths`, `hc label` tagging, and `setAgentOrder()` |
| **Header / Pane / Overlay** | Draggable top summary bar, per-pane branch + status dot + card/port badge, and privacy-filtered inspector overlay |

Clicking any `cns+repo://...` URI, `specs/EPIC_*/_cns/work/*.md` path, or `.cns-board/*.jsonl` log inside a terminal opens the inspector overlay. Entries marked `private` or `local_private` are withheld by default (`PRIV-06`), and secret tokens are redacted from board previews and relays.

### Keyboard Shortcuts (`keys.json`)

| Scope | Key | Action |
| :--- | :--- | :--- |
| Global | `alt-shift-c` | Toggle the docked SwarmCNS cockpit panel |
| Global | `alt-shift-s` | Open the SwarmCNS inspector overlay |
| Global | `alt-shift-w` | Focus the Worktree Races tab |
| Global | `alt-shift-b` | Focus the Board Feed tab |
| Cockpit panel | `1` – `4` | Switch between Epics, Races, Board, and Fleet tabs |
| Cockpit panel | `r` | Refresh workspace snapshot |
| Cockpit panel | `escape` | Close the inspector overlay |

## Native `herdr-core` (`hc`) Protocol Bridge

`scripts/hc-cns-bridge.py` is a pure Python 3 standard-library bridge implementing `herdr-core` terminal protocols and multi-agent orchestration:

- **Authenticated Resume (`OSC 7577`):** Emits, clears, and verifies SHA-256 authenticated frames (`pid`, `time`, canonical base64 `argv`/`cwd`, trailing `mac`, `<= 8192` bytes, `±60s` clock window) using `OSC7577_TOKEN`. Wrapper `scripts/cns-osc7577.sh` exposes `emit`, `clear`, and `verify`; `scripts/cns-top.sh` emits a resume frame automatically when `OSC7577_TOKEN` is set.
- **Program Status (`OSC 7501`):** Emits `idle`, `working`, `done`, `blocked`, `error`, or `clear` frames with optional `id`, `kind`, `progress`, `app`, `title`, and `msg` so Herdr desktop and mobile clients show live dots and alerts.
- **Orchestration & Parent Tagging (`HC_TERMINAL_ID`):** Spawns persistent `hc run --bg --keep --label` workers with `cns.epic`, `cns.card`, `cns.port_base`, and `cns.parent=$HC_TERMINAL_ID`, launches labeled terminals for each worktree race slot, relays `PRIV-06`-filtered board notices via `hc send` (skipping `blocked` terminals unless `--force`), syncs `cns.*` labels by `cwd`, and outputs a unified JSON snapshot.

```sh
sh scripts/cns-hc-spawn.sh --epic EPIC_001_DEM --card S1-01 --cwd /path/to/worktree -- sh
```

```sh
sh scripts/cns-hc-relay.sh --since 10 --dry-run
```

```sh
sh scripts/cns-osc7577.sh emit --cwd /path/to/repo -- cns top
```

```sh
python3 scripts/hc-cns-bridge.py osc7501-status --state working --app swarmcns --progress 50
```

## Optional: SwarmCNS CLI

Standalone browsing inside `mods/swarmcns/` works with zero CLI install. To unlock `cns worktree race|compare|land`, `cns verify`, `cns merge-audit`, `cns export --format herdr-dagr`, and the TUI wrapper scripts, install SwarmCNS once:

```sh
pip install -U swarmcns
```

```sh
cns --version
```

The shell wrappers resolve `cns` in order: `CNS_BIN` (if set and executable), `cns` on `PATH`, then `~/.cns/bin/cns`. If none is found, they exit `127` with an install hint.

## Backwards-Compatible Herdr TUI (`herdr-plugin.toml`)

If you use the classic Herdr TUI instead of (or alongside) `herdr-app`, install the plugin bundle into `~/.config/herdr/plugins/swarmcns.cns/`:

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr
```

Verify installed file parity and executable bits on both `.sh` and `.py` scripts:

```sh
python3 /path/to/swarmcns/scripts/install_plugin.py --target herdr --check
```

Pass `--prefix /custom/dir` to install elsewhere, or `--upgrade` to refresh an existing install.

| Action ID | Script | Behavior |
| :--- | :--- | :--- |
| `plugin.swarmcns.cns.top` | `scripts/cns-top.sh` | Opens `cns top` (and emits `OSC 7577` resume frame when `OSC7577_TOKEN` is set) |
| `plugin.swarmcns.cns.status` | `scripts/cns-status.sh` | Runs `cns status` for the active repository |
| `plugin.swarmcns.cns.race-compare` | `scripts/cns-race-compare.sh` | Runs `cns worktree compare <race_id>` (or lists worktrees when omitted) |
| `plugin.swarmcns.cns.board-tail` | `scripts/cns-board-tail.sh` | Tails the latest messages with `cns board tail` |
| `plugin.swarmcns.cns.dashboard` | `scripts/cns-dashboard.sh` | Starts the loopback-only local Dashboard with `cns site serve` |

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

- **Agent skill for `hc` & `herdr-app`:** [SKILL.md](SKILL.md)
- **Cockpit layout recipe:** [RECIPE.md](RECIPE.md)
- **Multi-pane workflow & `herdr-dagr` guide:** [herdr-with-swarmcns.md](https://github.com/swarmcns/swarmcns/blob/main/examples/integrations/herdr-with-swarmcns.md)
- **Worktree Race Mode, Merge Audit & Herdr Handbook:** [WORKTREE_RACE_AND_HERDR_HANDBOOK.md](https://github.com/swarmcns/swarmcns/blob/main/docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **License:** Licensed under **Apache-2.0** (SwarmCNS Edge). See [LICENSE](LICENSE).
