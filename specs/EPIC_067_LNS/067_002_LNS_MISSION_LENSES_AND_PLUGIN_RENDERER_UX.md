# `067_002_LNS` — Built-In Mission Lenses, Dashboard View Plugin Renderer & Visual QA

## 1. Mission Lenses UX (Dashboard Tab & Auto-Activation)

Add a first-class **Mission** view mode in the SwarmCNS Dashboard (`framework/site_assets/index.html`, `app.js`, `styles.css`) that surfaces automatically whenever a repo enables `lean`, `theory`, `experiments`, emits `.cns-board/frontier/*.jsonl`, or loads a Dashboard View Plugin — while keeping Epics/Kanban/Board intact and linked by click-through.

### 1.1 Universal Live Frontier Strip (Top of Mission View)
- Displays the 5 universal problem-solving KPIs: **Solved** · **Testing / Racing** · **Stuck (Gap Ledger)** · **Backtracked (`DEAD_END`)** · **Attempt Honesty (`passed / total`)**.
- Renders **Track Frontier Sparklines**: one objective scalar per active track (`% proved`, `best metric`, `resolved questions`) + inline SVG sparkline + last new best attribution + click-through to the winning receipt/post.

### 1.2 Built-In Lens #1: Lean Proof & Verification Tree (`lean-proof`)
- **Macro View — Import-Depth Scrubber (`leaves → Main`):** Square-root-scaled column histogram from `depth 0` leaves to `max_depth` main theorem, stacked by `solved (⛓)` / `testing` / `ready` / `stuck` / `not loaded`, with keyboard (`ArrowLeft`/`ArrowRight`/`Home`/`End`) and pointer scrubbing. Scales cleanly from 20 to 175,000+ modules.
- **Meso/Micro View — Interactive Proof-Search & Dependency Tree (HiDPI 2D Canvas):** Blueprint-style color-coded node tree showing solved lemmas, active parallel races (`race:<K>`), ready subgoals, red/amber backtracked `DEAD_END` branches, and Gap Ledger bottlenecks.
- **Click-Through Inspector Drawer:** Shows Lean declaration signature, plain-English summary (with optional dual independent readings), `Imports` / `Used by`, epistemic stamp (`⛓` / `✓` / `≈` / `claim`), competing attempts, Negative Memory failure notes, and one-click **Promote Gap to Card** (when `--writable`).

### 1.3 Built-In Lens #2: Experiments & Optimization Trajectory (`experiments-search`)
- **Frontier Climb Chart (SVG/Canvas):** Plots best-so-far metric progression over wave/step time with kept baseline markers.
- **Branching Search Tree:** Visualizes parent→candidate mutation branches colored by `keep`, `beam_keep`, `discard`, and `backtracked` with hover/click diff of metric delta, hardware platform, and failure note.

### 1.4 Built-In Lens #3: Dialectical Reasoning & Strategy Tree (`reasoning-dialectic`)
- **Hypothesis & Argument Graph:** Renders `Open Questions → Options/Hypotheses → Supporting Evidence (supports) vs. Refutations (refutes / contradicts) → Superseded Pivots (supersedes) → Chosen Decision/Strategy (DEC-*)` directly from `modules/theory/relations.py` and `/cns-panel` rounds.
- **Tactile Epistemic Reasoning Feed:** Card-style research feed filterable by reasoning act (`question`, `finding`, `lemma`, `refutation`, `synthesis`, `stuck`, `plan`, `answer`), sortable by `newest` / `most cited`, showing `Cites` backlinks, typed reply stances (`supports` / `disputes`), and epistemic stamps (`⛓` / `✓` / `≈` / `claim`).

## 2. Third-Party Custom Dashboard View Plugins (`extension_tabs` Renderer)

`framework/cns_extensions.py` (`register_dashboard_tabs()`, `register_dashboard_routes()`) and `framework/cns_site.py` (`snap_meta["extension_tabs"]`, `/api/ext/`) already collect and sanitize plugin tabs on the backend. This spec wires rendering into `framework/site_assets/app.js` with two strict, formally verified security tiers:

### Tier 1 — Declarative JSON Lens (`kind: "declarative"`, Default, Zero-XSS)
- A trusted plugin (or a repo's declarative `cns/lens.yaml`) declares a tab and serves structured JSON from `/api/ext/<plugin>/...` (or `/api/lens/<id>`) composed of SwarmCNS's hardened built-in visual primitives:
  - `kpi_strip`, `frontier_sparkline`, `depth_histogram`, `solution_tree`, `trajectory_plot`, `epistemic_feed`, `gap_ledger`, `key_value_table`.
- Rendered strictly through DOM creation APIs (zero `innerHTML` sinks, zero untrusted scripts), automatically inheriting 14-language chrome, Light/Dark themes, RTL layout, and `ViewerContext` privacy filtering.

### Tier 2 — Sandboxed Custom Visualizer (`kind: "sandboxed_iframe"`, Opt-In for Bespoke Graphics)
- For bespoke domain canvases (3-D proof graphs, mathematical plots, molecular/circuit/game views), an explicitly allowlisted installed plugin (trusted via local `~/.cns` policy — **never** untrusted in-repo JS) may serve a local static bundle under `/api/ext/<plugin>/asset/<file>` with strict CSP (`default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'`).
- Mounted in `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` (**no `allow-same-origin`**, **no `allow-top-navigation`**, **no `allow-forms`**), receiving strictly read-only, `PRIV-06`-filtered state snapshots over typed `postMessage` (`cns.lens.state.v1`).

### Formal Verification Gate (`LensPluginGateMatrix.lean`, `#101`)
- Formalize the finite-domain plugin view gate (`in_repo_origin`, `plugin_allowlisted`, `render_kind`, `sandbox_strict`, `csp_strict`, `viewer_scope_ok`, `writable_requested`) in Lean 4 (`0 sorry`, `0 axiom`) proving: (a) in-repo JS plugins are always denied, (b) `sandboxed_iframe` requires allowlist + strict sandbox + strict CSP + read-only data channel, and (c) `PRIV-06` scope isolation cannot be bypassed by any plugin tab.

## 3. SwarmCNS Hub Read-Only Embed Parity & Mandatory Visual QA

- **Hub Parity:** Define a static JSON export schema (`cns frontier export --format hub-lens`) so `swarmcns/swarmcns-hub` (`hub.swarmcns.ai`) can render Tier-1 Declarative JSON Lenses (Lean Proof Depth/Tree, AutoResearch Frontier, Dialectical Feed) on public swarm pages with zero custom backend code per swarm.
- **Visual QA Gate (Mandatory Before Closeout):** Verify all 4 built-in Mission Lenses + 1 Declarative Plugin + 1 Sandboxed Iframe Plugin in a live headless/real browser across Desktop (`1440×900`), Mobile (`390×844`), Light & Dark themes, and RTL (`ar` / `he`) with `0` console/4xx/5xx errors, visually inspecting screenshots and preserving them in an interactive showcase deck.
- **i18n Gate:** Add native translations for every new UI key across all 14+ locales in `framework/site_assets/i18n/`, passing `scripts/check_cns_invariants.py` and `tests/test_i18n_v110.py`.
