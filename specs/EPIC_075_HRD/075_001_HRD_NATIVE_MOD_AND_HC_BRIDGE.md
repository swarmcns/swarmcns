# 075_001_HRD — Native Herdr v2 Mod, Cockpit Layout, Link Handler & HC Protocol Bridge

## 1. Upstream Protocol & API Grounding

All interfaces in this specification are grounded directly in upstream `herdrdev/herdr-app` (`defaults/AGENTS.md`, `defaults/herdr.d.ts`, `herdrdev/herdr-layout-examples/board`) and `herdrdev/herdr-core` (`crates/herdr-core/src/resume/protocol.rs`, `docs/commands.md`, `docs/templates.md`) plus `yigitkonur/awesome-herdr` (`AGENTS.md` §§3, 7, `scripts/era.py`).

### 1.1 `herdr-app` Mod Contract (`mods/swarmcns/`)

- **Runtime:** GPUI-Kit native GPU UI (`import { View, div, svg, image } from "gpui-kit"`, `import { h_flex, v_flex } from "gpui-base"`, `import { ... } from "herdr"`). Zero DOM/HTML/CSS/Node APIs/`setTimeout`.
- **Check Safety (`herdr-app check`):** `init(props, cx)` MUST check `if (checking()) return;` before spawning `exec`, `hc`, `watchFolder`, or timers so `herdr-app check mods/swarmcns` passes cleanly with zero warnings or side effects.
- **Lifecycle & Battery Hygiene:**
  - Never retain `cx` across callbacks.
  - Check `window()?.visible` inside periodic timer callbacks; pause polling when hidden and resume cleanly in `render()` when visible again.
  - Keep active `FolderWatch` handles from `watchFolder(dir)` and call `.cancel()` in `async close(cx)` (bounded within 250 ms) and when switching active workspace directories.
  - Use `theme()` semantic colors (`surface`, `chrome`, `background`, `raised`, `hover`, `selected`, `border`, `foreground`, `muted`, `dim`, `accent`, `accent_foreground`, `solid`, `solid_foreground`, `working`, `blocked`, `done`, `idle`) so every view adapts natively to light and dark themes.
- **`mod.json`:**
  - `"place": "right"`, `"size": 340`, `"title": "SwarmCNS"`, `"focusable": true`
  - `"palette"`: Command-palette entries (`SwarmCNS: Open Inspector`, `SwarmCNS: Toggle Cockpit Panel`, `SwarmCNS: Refresh Workspace`, `SwarmCNS: Show Worktree Races`, `SwarmCNS: Show Board Feed`)
  - `"link_handlers"`:
    1. `{"kind": "url", "pattern": "^cns\\+repo://"}`
    2. `{"kind": "file", "pattern": "(?:^|/)specs/EPIC_[^/]+/_(?:cns|eos)/work/[^/]+\\.md$"}`
    3. `{"kind": "file", "pattern": "(?:^|/)\\.cns-board/[^/]+\\.jsonl$"}`
- **`link.js` (`export async function handleLink(click)`):**
  - Parses `cns+repo://<repo_id>/<artifact>` URIs, SwarmCNS card paths (`specs/EPIC_*/_cns/work/<CARD>.md`), and `.cns-board/*.jsonl` paths.
  - Opens the `swarmcns` inspector overlay (`openOverlay({ mod: "swarmcns", kind: "window", key: "swarmcns-inspector", width: 520, height: 420, props: { role: "overlay", target } })`) and returns `"handled"`; returns `"pass"` for non-matching links.
- **`main.js` Multi-Role View (`props().role`):**
  - `"panel"` (default): Docked or floating live SwarmCNS cockpit with 4 switchable tabs:
    1. **Epics & Cards:** Active epics, card progress counts, ready/in-progress/blocked cards parsed standalone from local `_cns/` (or `_eos/`) via `readTextFile()` + `hc(["ls", "--json"])`, with click-to-inspect overlay and click-to-focus owning `hc` terminal!
    2. **Worktree Races:** Active/recent races read from `.cns-local/worktree_races/` (and `cns worktree` / git worktrees), displaying disjoint localhost port ranges (`CNS_WORKTREE_PORT_BASE`–`END`), receipt verification badges (`verified`/`stale`/`not_run`/`failed`), and 1-click actions (jump to slot space/terminal, open compare terminal via `hc run`).
    3. **Board Feed:** Live `.cns-board/messages.jsonl` stream (with `watchFolder` instant refresh), priority/kind badges (`directive`, `handoff`, `blocker`, `answer`), and 1-click **Relay to Focused Terminal** (`hc(["send", targetTerminal, ...])`).
    4. **Herdr Fleet:** Live correlation of `agents()`, `spaces()`, and `terminals()` with `cns.*` `hc` labels (`cns.epic`, `cns.card`, `cns.race`, `cns.port_base`) and `owns_paths` leases; updates `setAgentOrder(...)` and supports 1-click `agent.focus`, `terminal.peek`, and `hc label` tagging.
  - `"header"`: Compact top cockpit bar for `layouts/swarmcns.json` (`window_drag: true`) showing active space, epic progress pill, race/board alert counts, and Refresh/Overlay controls.
  - `"pane"`: Pane header mod for `layouts/swarmcns.json` showing program icon, git branch, OSC 7501 status dot, matched `cns.card` label, and disjoint localhost port pill.
  - `"overlay"`: Window/dialog inspector opened from Command Palette or `link.js` showing full card front matter (privacy-filtered via `PRIV-06`), `cns+repo://` parsed target, or `.cns-board/` message excerpt, with quick focus/copy/close actions.
- **Standalone Utility (`data.js`):**
  - Parses `_cns/EPIC.md`, `_cns/STATE.md`, `_cns/work/*.md`, `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` in pure JS (with zero Node APIs, using Herdr's `readTextFile`, `exec`, and `hc`) AND enforces `PRIV-06` fail-closed filtering (skipping `visibility: private` / `local_private: true` cards from public summaries and never leaking private content into shared overlay/relay payloads).
  - Works inside Herdr v2 immediately with ZERO dependency on `cns` CLI being installed, and enriches automatically when `cns` is available!

### 1.2 `layouts/swarmcns.json`, `keys.json` & `RECIPE.md`

- **`layouts/swarmcns.json`:** Complete Herdr v2 desktop layout using Herdr's shipped `spaces`, `agents`, `tabs` mods alongside `swarmcns` (`role: "header"`, `role: "pane"`, and resizable right-hand `swarmcns` cockpit block `size: { px: 340 }`), `"link_handlers": ["swarmcns"]`, `"preview": "mods/swarmcns/preview.svg"`, and declarative `options` (`panel_position`, `compact_cards`, `show_ports`).
- **`keys.json`:** Non-colliding `global` (`alt-shift-c` toggle panel, `alt-shift-s` open overlay) and `mod:swarmcns` (`1`..`4` tab switch, `r` refresh) bindings (strictly avoiding plain `ctrl+c/d/l/r/w/a/e/u/k/z/[`).
- **`RECIPE.md`:** Follows the exact 6-section format specified in `herdr-app/defaults/AGENTS.md` (`# SwarmCNS Cockpit`, `What you see`, `How it behaves`, `Built from`, `Watch out`, `Done when`) so any agent can reproduce or adapt it from scratch.

### 1.3 `herdr-core` (`hc`) Protocol Bridge (`scripts/hc-cns-bridge.py`)

Pure Python 3 stdlib (zero third-party packages) CLI implementing native `herdr-core` protocols and orchestration:

1. **Exact `OSC 7577` Authenticated Resume (`osc7577-emit` / `osc7577-clear`):**
   - Grounded verbatim in `herdrdev/herdr-core/crates/herdr-core/src/resume/protocol.rs`:
     - Token source: `OSC7577_TOKEN` env var (fail-closed no-op with informative stderr or explicit non-zero `--strict` when unset).
     - Canonical unpadded/standard base64 UTF-8 encoding (`base64.b64encode`) rejecting control characters (`ord(c) < 0x20 or ord(c) == 0x7f` / unicode control).
     - `argv[0]` validation: absolute path OR bare executable name without leading `-` or path separators; max 64 args; `cwd` must be absolute when provided.
     - Body format:
       - Set: `pid=<pid>:time=<unix_epoch>:argv=<b64_0>,<b64_1>,...[:cwd=<b64_cwd>]`
       - Clear: `pid=<pid>:time=<unix_epoch>:clear=1`
     - MAC: `hashlib.sha256(f"{body}:{token}".encode("utf-8")).hexdigest()` (lowercase 64-hex).
     - Frame: `\x1b]7577;{body}:mac={mac}\x1b\\`, enforcing total frame length `<= 8192` bytes!
   - Also provides `osc7577-verify` subcommand implementing the exact `protocol.rs` authenticator (`±60s` clock skew check, constant-time `hmac.compare_digest`, duplicate key rejection) for self-testing!
2. **Exact `OSC 7501` Program Status (`osc7501-status`):**
   - Encodes `\x1b]7501;state=<idle|working|done|blocked|error|clear>[:id=<id>][:kind=<permission|question|auth>][:progress=<0..100>][:app=<name>][:title=<b64>][:msg=<b64>]\x1b\\` so SwarmCNS runners, verifiers, and watchers show native status dots & inbox alerts in `herdr-app` and Herdr mobile apps.
3. **Herdr Core `hc` Orchestration (`spawn-worker`, `launch-race`, `relay-board`, `sync-labels`, `snapshot`):**
   - **`spawn-worker`**: Launches a persistent `hc run --bg --keep --name <slug> --cwd <worktree> --label cns.epic=<E> --label cns.card=<C> [--label cns.port_base=<P>] [--label cns.parent=$HC_TERMINAL_ID] [--label herdr.space=<S>] [--label herdr.tab=<T>] -- <cmd...>` terminal (supporting `--dry-run` and `--hc-bin` for offline testing).
   - **`launch-race`**: Reads a SwarmCNS worktree race manifest (`.cns-local/worktree_races/<race_id>.json`) and launches one labeled `hc` terminal per candidate slot with its disjoint `CNS_WORKTREE_PORT_BASE` / `CNS_WORKTREE_PORT_SPAN`, `cns.race=<race_id>`, `cns.slot=<label>`, and parent `$HC_TERMINAL_ID` callback instruction (`hc send $HC_TERMINAL_ID`).
   - **`relay-board`**: Reads unread/matching `.cns-board/messages.jsonl` entries (applying `PRIV-06` filtering by default) and delivers concise structured notices to labeled `hc` terminals via `hc send <target> <msg>` (skipping `blocked` terminals unless `--force` is passed, matching `herdr-core` safety).
   - **`sync-labels`**: Correlates live `hc ls --json` terminals by `cwd` against active Git worktrees, SwarmCNS claims, and race port manifests, applying `hc label <addr> cns.epic=... cns.card=... cns.port_base=...`.
   - **`snapshot`**: Produces a single deterministic JSON payload (`--repo <path>`) combining standalone `_cns/` epics/cards, `.cns-board/messages.jsonl` tail, `.cns-local/worktree_races/` manifests (strictly `PRIV-06` filtered unless `--include-private` for local loopback display), and live `hc ls --json` terminal correlation.

### 1.4 `hc` Agent Templates (`templates/`) & Standalone V2 Installer (`scripts/install-herdr-v2.sh`)

- **`templates/cns-worker.md`** & **`templates/cns-verifier.md`**: Valid `~/.config/herdr-core/templates/*.md` files with YAML front matter (`description`, `command`, `ready`) teaching `hc`-spawned workers and read-only verifiers to claim cards, honor `owns_paths`, emit `OSC 7501` status, verify via `cns verify`, and report back to parent `$HC_TERMINAL_ID` via `hc send`.
- **`scripts/install-herdr-v2.sh`**: Standalone zero-dependency POSIX installer copying:
  - `mods/swarmcns/` -> `$HERDR_APP_HOME/mods/swarmcns/` (default `~/.config/herdr-app`)
  - `layouts/swarmcns.json` -> `$HERDR_APP_HOME/layouts/swarmcns.json`
  - `templates/cns-{worker,verifier}.md` -> `$HERDR_CORE_HOME/templates/` (default `~/.config/herdr-core`)
  - Safe non-destructive behavior: refuses to overwrite existing user files without `--upgrade`, supports `--dry-run`, `--check`, `--app-home`, `--core-home`, and `--skip-templates`.
- **`scripts/install_plugin.py`**: Preserve `VALID_TARGETS` count (`10`) and `--target herdr` install dir (`~/.config/herdr/plugins/swarmcns.cns/`), while extending the executable-bit check on `target == "herdr"` to cover both `.sh` and `.py` scripts under `scripts/`.
