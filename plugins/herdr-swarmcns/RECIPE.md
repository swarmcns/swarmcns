# SwarmCNS Cockpit

## What you see

A desktop multi-agent cockpit built for SwarmCNS workspaces in Herdr v2 (Apache-2.0). Along the top sits a compact draggable header bar with the active space name, completed-card progress pill, active race badge, alert count, and quick Refresh and Inspector buttons. On the left, Herdr's native `spaces` and `agents` views track repositories and running coding agents.

In the center, tabbed terminal panes carry a SwarmCNS pane header showing each terminal's status dot, program name, git branch, matched card ID, and disjoint localhost port range (for example `:4100-4109`). On the right, a resizable 340 px SwarmCNS panel offers four switchable tabs: **Epics** (progress bars and clickable cards), **Races** (candidate slots, verification states, and Compare launcher), **Board** (live messages with one-click terminal relay), and **Fleet** (correlated terminals, owned paths, and card tagging). Clicking any `cns+repo://` URI, card Markdown path, or `.cns-board/*.jsonl` link inside a terminal opens the inspector overlay.

## How it behaves

- **Standalone by default:** Reads `_cns/` (and legacy `_eos/`) epics, cards, `.cns-board/messages.jsonl`, and `.cns-local/worktree_races/*.json` directly via Herdr's `readTextFile`, `exec`, and `hc` APIs with no requirement that the `cns` CLI be installed.
- **Privacy-filtered:** Applies fail-closed `PRIV-06` filtering so `private` and `local_private` epics, cards, messages, and races are withheld from shared views, overlays, and terminal relays.
- **Live & battery-friendly:** Uses `watchFolder` for instant refreshes on `specs/`, `.cns-board/`, and `.cns-local/worktree_races/`, pauses polling when `window()?.visible` is false, resumes cleanly when visible again, and cancels all watch handles in `close()`.
- **Check-safe & theme-aware:** Returns immediately in `init()` when `checking()` is true so `herdr-app check` executes with zero side effects, and pulls every color from `theme()` so both light and dark themes render cleanly.
- **Terminal actions:** Focuses bound terminals with `hc focus`, relays sanitized board notices with `hc send`, tags terminals via `hc label`, launches race comparisons via `hc run`, and publishes deterministic fleet ordering via `setAgentOrder()`.
- **Keyboard shortcuts:** Uses non-colliding `alt-shift-c` (toggle panel), `alt-shift-s` (open inspector), `alt-shift-w` (races tab), `alt-shift-b` (board tab), and inside the panel `1`–`4` (tabs), `r` (refresh), and `escape` (close overlay).

## Built from

- `mods/swarmcns/mod.json` — manifest, right-dock placement, palette actions, and terminal `link_handlers`.
- `mods/swarmcns/main.js` — multi-role GPUI-Kit `View` (`panel`, `header`, `pane`, `overlay`).
- `mods/swarmcns/data.js` — standalone parsers, `PRIV-06` filter, secret redactor, URI/path parsers, and live fleet correlator.
- `mods/swarmcns/ui.js` — reusable theme-driven GPUI-Kit components and tab/role renderers.
- `mods/swarmcns/link.js` — `handleLink(click)` terminal interceptor opening the inspector overlay.
- `mods/swarmcns/icon.svg` and `mods/swarmcns/preview.svg` — vector icon and layout preview thumbnail.
- `layouts/swarmcns.json` — full Herdr v2 cockpit layout combining `spaces`, `agents`, `tabs`, and `swarmcns`.
- `keys.json` — non-colliding global and `mod:swarmcns` keybindings.

## Watch out

- Never use DOM APIs, HTML/CSS strings, Node built-ins, or timer globals inside the mod; everything runs inside Herdr's native GPUI-Kit runtime.
- Keep `if (checking()) return;` at the top of `init()` before invoking `exec`, `hc`, or `watchFolder`.
- Never retain `cx` across async callbacks, and always cancel `FolderWatch` handles in `close()`.
- Do not bind plain shell control keys (`ctrl+c`, `ctrl+d`, `ctrl+l`, `ctrl+r`, `ctrl+w`, `ctrl+a`, `ctrl+e`, `ctrl+u`, `ctrl+k`, `ctrl+z`, `ctrl+[`).
- Keep private or `local_private` entries filtered by default so confidential work never leaks into shared overlays or terminal relays.

## Done when

- `node --check` passes for `main.js`, `data.js`, `ui.js`, and `link.js` with zero DOM/Node/timer usage.
- `mod.json`, `layouts/swarmcns.json`, and `keys.json` parse cleanly as valid JSON.
- `icon.svg` and `preview.svg` parse cleanly as well-formed SVG XML.
- All four `props().role` modes (`panel`, `header`, `pane`, `overlay`) render cleanly and `handleLink()` returns `"handled"` for `cns+repo://`, card paths, and `.cns-board/*.jsonl` while returning `"pass"` for unrelated links in an offline mocked smoke test.
