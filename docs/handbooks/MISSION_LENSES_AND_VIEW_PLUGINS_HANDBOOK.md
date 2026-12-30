# Mission Lenses, Solution Frontier & View Plugins Handbook

See what your swarm is actually solving — proved lemmas, optimization climbs, hypothesis graphs, dead-ends, and stuck gaps — without creating a work card for every micro-step. This handbook covers the zero-config Solution Frontier, built-in Mission Lenses, 4-tier Epistemic Verification Marks, declarative and sandboxed Dashboard View Plugins, and SwarmCNS Hub Live Mission Views.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Fine-grained scientific, mathematical, optimization, and strategic problem-solving generates far more state transitions than coarse Kanban cards. A theorem campaign can track thousands of lemmas, an AutoResearch run can test hundreds of mutations, and a dialectical review can branch across competing hypotheses and refutations.

The **Solution Frontier** is a fast, read-only projection layer that gathers that live problem-solving state into one privacy-filtered view — without duplicating Markdown cards or slowing down small repositories. **Mission Lenses** render the frontier as visual dashboards tailored to the kind of work your swarm is doing.

### Zero-Config Automatic vs. Custom Setup

SwarmCNS chooses the right experience automatically based on what already exists in your repository:

| Mode | When It Activates | Local Dashboard **Mission** Tab | CLI, API & Hub Behavior |
| :--- | :--- | :--- | :--- |
| **Automatic Problem-Solving Mode** | Any of these is present: `lean` module, `experiments` module, `theory` module, or custom `.cns-board/frontier/*.jsonl` streams | **Shown automatically** with the matching built-in lenses (`lean-proof`, `experiments-search`, `reasoning-dialectic`, or custom lens) | Full Solution Frontier KPIs, Gap Ledger, Epistemic Verification Marks, and live lens payloads |
| **Verified Delivery Fallback Mode** | Pure software/epic-building repos with none of the 4 problem-solving sources above | **Hidden by default** (unless a View Plugin is loaded) so standard engineering repos stay uncluttered | Still powers `cns frontier status`, `GET /api/frontier`, MCP `cns_frontier_status`, and Hub `open_build` / `bug_hunt` / `catalyst` micro-strips |
| **Custom Lens & Plugin Setup** | You emit custom `.cns-board/frontier/<lens>.jsonl` events, configure `lens:` in `cns/hub.yaml`, or enable a trusted View Plugin in `~/.cns` | **Shown automatically** with your custom declarative tab or allowlisted sandboxed visualizer | Full custom domain tracking with strict privacy clamping and read-only data channels |

Every Mission Lens shares three core guarantees:

- **Honest attempt accounting:** Failed, discarded, and backtracked attempts stay counted alongside successes so progress never looks artificially inflated.
- **Four-tier Epistemic Verification Marks:** Every node clearly distinguishes machine-checked truth (`kernel`), blind cross-vendor round-trip checks (`roundtrip`), independent model agreement (`agreement`), and unverified assertions (`claim`).
- **Privacy by default:** Visibility rules (`PRIV-06`) filter nodes, dead-ends, and gap counts *before* aggregating KPIs or exporting snapshots, so private or custom-scoped data never leaks to public viewers.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Role or Team | Trigger | What Mission Lenses Give You |
| :--- | :--- | :--- |
| **Lean 4 Formalization Swarm** | Dozens of agents proving lemmas against locked interfaces | Import-depth histogram from leaves to Main, interactive proof-search tree with active parallel races, red dead-end branches, and one-click gap promotion |
| **AutoResearch & Optimization Team** | Iterating on model loss, latency, or benchmark scores across waves | Frontier metric-climb chart with control-arm overlays, branching mutation search tree, hardware tags, and honest keep/discard/backtrack ratios |
| **Research & Strategy Team** | Evaluating competing hypotheses or running Dialectical Panels | Argument graph linking questions, supports, refutations, supersession pivots, and chosen decisions, plus a filterable Epistemic Reasoning Feed |
| **Custom Computational Swarm** | Protein folding, circuit synthesis, fuzzing, or SAT solving | Append-only custom event stream rendered through zero-XSS Tier-1 declarative blocks or an allowlisted local Tier-2 sandboxed canvas |
| **Open-Source Maintainer on Hub** | Publishing a public build, bug hunt, or Duel on `hub.swarmcns.ai` | Live Mission tab and compact Explore-card micro-strip powered by OIDC-attested static snapshots with zero extra infrastructure |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Suppose a small team runs a Lean 4 formalization swarm with an optional custom benchmark stream:

1. **Zero-config activation:** Because the repository enables the `lean` module, opening the local Dashboard automatically surfaces the **Mission** tab with the **Frontier Overview** strip and **Lean Proof Tree** lens.
2. **Spotting progress and races:** At the top of the Mission view, five KPIs show **Solved**, **Testing / Racing**, **Stuck (Gap Ledger)**, **Backtracked (`DEAD_END`)**, and **Attempt Honesty (`passed / total`)**. An active lemma shows a `race:2` badge indicating two parallel attempts running on separate branches.
3. **Inspecting a bottleneck:** Scrubbing the Import-Depth Histogram from leaves toward Main reveals a lemma stuck after 3 failed attempts across 2 distinct models. It enters the **Gap Ledger** automatically with its latest error signature and Negative Memory notes.
4. **Promoting a gap to tracked work:** On a writable local Dashboard, clicking **Promote Gap to Card** turns that bottleneck into a standard SwarmCNS work card so coordinators can assign specialists or open a Dialectical Panel.
5. **Sharing publicly on SwarmCNS Hub:** Running `cns frontier export --format hub-lens` produces a strictly `public`-only, size-capped (`<= 512 KiB`) declarative JSON snapshot. Attached through the fork-safe CI reporter, spectators on `hub.swarmcns.ai/s/<slug>` see the same live depth histogram and proof tree with zero login wall.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Check Your Automatic Frontier Status

Run the frontier status command inside any SwarmCNS repository to see which mode and lenses are active immediately with zero configuration:

```sh
# 1. Inspect the active frontier mode, KPIs, and track metrics
~/.cns/bin/cns frontier status

# 2. Include escalated Gap Ledger bottlenecks as structured JSON
~/.cns/bin/cns frontier status --gaps --json

# 3. Focus on a single built-in or custom lens
~/.cns/bin/cns frontier status --lens lean-proof --gaps
```

On a pure software repo with no `lean`, `experiments`, `theory`, or custom stream, this command reports `delivery` mode using your existing cards, verification receipts, worktree races, and rewinds.

### Step 2: Track Custom Goals Without Creating Extra Cards

If your swarm solves a custom domain problem (benchmarks, solver searches, simulations, or multi-step evaluations), append structured events directly to `.cns-board/frontier/<lens>.jsonl`:

```sh
# 1. Record a ready root goal at depth 2
~/.cns/bin/cns frontier emit --lens solver-search --node "goal:root" --state ready --domain custom --mark claim --title "Verify target bound" --depth 2

# 2. Record a failed candidate attempt with Negative Memory and control-arm tag
~/.cns/bin/cns frontier emit --lens solver-search --node "cand:branch-a" --state testing --domain custom --mark claim --title "Heuristic A" --depth 1 --parent "goal:root" --outcome fail --model model-alpha --control-arm board --error "timeout at 60s" --note "Avoid unpruned backtracking"

# 3. Record a kernel-verified solution on a competing branch
~/.cns/bin/cns frontier emit --lens solver-search --node "cand:branch-b" --state solved --domain custom --mark kernel --title "Heuristic B" --depth 1 --parent "goal:root" --outcome pass --model model-beta --control-arm board

# 4. Inspect your custom lens and any escalated gaps
~/.cns/bin/cns frontier status --lens solver-search --gaps
```

Private or scoped nodes use `--scope local_private` (or another custom scope ID) and are stored in isolated scope partitions so they never leak to public viewers.

### Step 3: Tune Gap Ledger Thresholds (Optional)

By default, a node enters the **Gap Ledger** after `3` failed attempts across at least `2` distinct models (when model tags are present). Customize these thresholds in `cns/cns_repo_config.yaml`:

```yaml
frontier:
  gap_threshold: 3
  gap_min_models: 2
```

### Step 4: Configure Hub Lens Defaults (`cns/hub.yaml`) or Register a Custom Plugin Tab

Custom streams emitted to `.cns-board/frontier/<lens>.jsonl` appear automatically in `cns frontier status` and `/api/lens/<lens>` using SwarmCNS's hardened, zero-XSS built-in primitives (14-language chrome, Light/Dark themes, and RTL support). For public Hub swarms, add a compact `lens:` block to `cns/hub.yaml` (shown in Step 5). To add a custom Dashboard tab or route backed by a trusted installed Python package, register it through the `swarmcns.plugins` SPI hooks `register_dashboard_tabs()` and `register_dashboard_lenses()` (see [Custom Modules Development Handbook](CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md)).

### Step 5: Export a Public Snapshot for SwarmCNS Hub

Generate a strictly `public`-only, schema-validated, size-bounded (`<= 512 KiB`) declarative JSON snapshot for `hub.swarmcns.ai` or static documentation portals:

```sh
# 1. Export the default public-only Hub lens snapshot
~/.cns/bin/cns frontier export --format hub-lens --output public-lens.json

# 2. Export a specific lens with JSON summary metadata
~/.cns/bin/cns frontier export --format hub-lens --lens lean-proof --output lean-lens.json --json
```

Pair the exported snapshot with a compact `lens:` block in `cns/hub.yaml` (see [SwarmCNS Hub & Swarm Duels Handbook](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)):

```yaml
lens:
  default: lean-proof
  headline_metric: "lemmas_proved"
  headline_label: "Kernel-Verified Lemmas"
```

When `lens:` is omitted from `cns/hub.yaml`, Hub picks a sensible default from your swarm's `mode` and `oracle` fields.

### Step 6: Open the Mission Tab in the Local Dashboard

Launch the local Dashboard in writable or read-only mode:

```sh
# Launch the local Dashboard with full 14-language RTL Mission Lenses
~/.cns/bin/cns ui --port 8765
```

Switch to any of the 14 supported UI languages (including Arabic and Hebrew RTL) from **Settings**; all Mission KPIs, badges, tooltips, inspector drawers, and empty states localize automatically.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Built-In Mission Lenses & Frontier States

SwarmCNS ships four built-in lens surfaces backed by zero-dependency, zero-DOM-sink renderers (`cns-lens-widget.js`, `lens_lean.js`, and `lens_exp_dialectic.js`):

| Lens ID | Primary Source Adapters | Key Visuals & Interactions |
| :--- | :--- | :--- |
| `frontier` | All active adapters (or `delivery` fallback) | 5 universal KPIs (`solved`, `testing`, `stuck`, `backtracked`, `attempt honesty`), track sparklines with winning receipt/card links, and inline Gap Ledger |
| `lean-proof` | `lean` module DAG + Shared Cortex (`PROVED`, `DEAD_END`, `NEEDED_LEMMA`, `race:<K>`) | Square-root-scaled import-depth scrubber (`ArrowLeft`/`ArrowRight`/`Home`/`End` + pointer drag), HiDPI 2D Canvas dependency tree with spatial-hash hit-testing, and Declaration Inspector drawer |
| `experiments-search` | `experiments` module ledger | Frontier metric-climb SVG chart with control/par overlays, branching mutation search tree (`keep`, `beam_keep`, `discard`, `backtracked`), hardware tags, and Mutation Inspector |
| `reasoning-dialectic` | `theory` module relations + panel transcripts + `DECISIONS.md` | Hypothesis and argument graph (`supports`, `derives_from`, `refutes`, `contradicts`, `supersedes`, `governs`) plus filterable, citation-sorted Epistemic Reasoning Feed |

Closed node state enum (`FRONTIER_STATES`):

| State | Meaning |
| :--- | :--- |
| `solved` | Verified, kept, or established outcome |
| `testing` | Active claim, in-flight verification, or competing `race:<K>` attempt |
| `ready` | Prerequisites satisfied and ready to start |
| `backtracked` | Rewound or superseded `DEAD_END` branch carrying Negative Memory |
| `stuck` | Failed at least `gap_threshold` attempts (escalated to Gap Ledger) |
| `blocked` | Waiting on an upstream prerequisite or human decision |

### 5.2 Four-Tier Epistemic Verification Marks

Marks form a strict monotonic lattice (`kernel` > `roundtrip` > `agreement` > `claim`) so weaker signals never downgrade stronger verified evidence:

| Mark | Glyph | Meaning | Typical Evidence |
| :--- | :--- | :--- | :--- |
| `kernel` | `⛓` | Machine-checked by a deterministic kernel, verifier, or SHA-256 receipt | Lean kernel check, passing test suite receipt, signed attestation |
| `roundtrip` | `✓` | Blind cross-vendor round-trip translation verified equivalent | Independent Model Family A ↔ B check with `cns.epistemic.roundtrip.v1` receipt |
| `agreement` | `≈` | Two or more independent runs or models agree without a kernel proof | Multi-model consensus without deterministic formal verification |
| `claim` | *(unmarked)* | Single assertion not yet independently verified | Newly emitted candidate, draft lemma, or unverified note |

### 5.3 CLI, HTTP & MCP Surfaces

| Surface | Endpoint / Command | Notes |
| :--- | :--- | :--- |
| **CLI Status** | `cns frontier status [--lens <id>] [--gaps] [--scope <scope>] [--json]` | Read-only projection filtered by active viewer scopes |
| **CLI Emit** | `cns frontier emit --lens <id> --node <id> --state <state> [...]` | Appends event to `.cns-board/frontier/<lens>.jsonl` (or scope partition) |
| **CLI Export** | `cns frontier export --format hub-lens [--lens <id>] [--output <path>] [--json]` | `ViewerContext.static_export()` (`public` only), `cns.hub.lens.v1`, `<= 512 KiB` hard cap with graceful `truncated: true` fallback |
| **HTTP Summary** | `GET /api/frontier` | Read-only, `ViewerContext`-filtered, `ETag`/`304` cached (bypasses disk cache / emits `no-store` for non-disk-indexed mounts) |
| **HTTP Lens** | `GET /api/lens/<lens_id>` | Paginated/windowed lens payload for built-in or registered plugin lenses |
| **HTTP Static Assets** | `GET /assets/cns-lens-widget.js`, `/assets/lens_lean.js`, `/assets/lens_exp_dialectic.js` | Content-hashed immutable packaged assets with zero CDN URLs and zero HTML injection sinks |
| **MCP Tool** | `cns_frontier_status` | Read-only tool available in `readonly`, `owner_readonly`, `cos`, and `full` (`92` total tools: `48/48/2/7/14/20/90/92`; default `core` stays compact at `20`, `primitives` at `7`) |

Complete `cns frontier emit` flags:

| Flag | Values / Default | Purpose |
| :--- | :--- | :--- |
| `--lens` | required slug | Target custom stream identifier |
| `--node` | required ID | Namespaced node ID (up to 240 characters) |
| `--state` | `solved`, `testing`, `ready`, `backtracked`, `stuck`, `blocked` | Current frontier node state |
| `--domain` | `lean`, `experiments`, `theory`, `dialectic`, `delivery`, `custom` (default `custom`) | Domain classification |
| `--mark` | `claim`, `agreement`, `roundtrip`, `kernel` (default `claim`) | Epistemic verification mark |
| `--title` | string | Short display label |
| `--depth` | integer (default `0`) | Topological depth (`0` = leaves) |
| `--scope` | string (default `public`) | `PRIV-06` visibility partition |
| `--parent` | repeatable node ID | Parent dependency edge |
| `--outcome` | `pass`, `fail`, `discard`, `race` | Attempt-honesty counter update |
| `--model` | string | Model identifier for distinct-model Gap Ledger checks |
| `--control-arm` | `board`, `no_board`, `random` | Optional ablation control-arm tag |
| `--error` | string | Latest error signature (truncated cleanly at 280 chars) |
| `--note` | string | Negative Memory lesson for future agents |
| `--active-races` | integer (default `0`) | Count of parallel competing attempts |
| `--repo` / `--json` | path / flag | Target repository root and JSON output toggle |

### 5.4 View Plugin Security Tiers (Tier 1 vs. Tier 2)

Third-party Dashboard View Plugins registered via `register_dashboard_tabs()` and `register_dashboard_routes()` are governed by a formally verified finite-domain gate (`formal/lean/CnsFormal/LensPluginGateMatrix.lean`, 8 public theorems, `0 sorry`, `0 axiom`):

| Security Property | Tier 1: Declarative JSON Lens (Default) | Tier 2: Sandboxed Custom Visualizer (Opt-In) |
| :--- | :--- | :--- |
| **Render Kind** | `declarative` | `sandboxed_iframe` |
| **Allowed Surfaces** | Local Dashboard **and** Public SwarmCNS Hub (`hub.swarmcns.ai`) | **Local Dashboard only** (never rendered on public Hub) |
| **Origin Rule** | Trusted installed plugin or custom `.cns-board/frontier/<lens>.jsonl` stream | Installed plugin explicitly allowlisted in local `~/.cns` policy — **in-repo JS is always denied** |
| **Rendering Mechanism** | Built-in DOM-only primitives (`kpi_strip`, `frontier_sparkline`, `depth_histogram`, `solution_tree`, `trajectory_plot`, `epistemic_feed`, `gap_ledger`, `key_value_table`) | `<iframe sandbox="allow-scripts" referrerpolicy="no-referrer">` (**no** `allow-same-origin`, **no** `allow-top-navigation`, **no** `allow-forms`) |
| **Content Security Policy** | Inherits Dashboard zero-CDN strict CSP | `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'` |
| **Data Channel** | Read-only JSON from `/api/ext/<plugin>/...` or `/api/lens/<id>` | Strictly read-only `postMessage` snapshot (`cns.lens.state.v1`); writable channels are always denied |
| **Scope Isolation (`allow_view_plugins`)** | `ViewerContext`-filtered | Clamped to `public`-only by default; non-`public` or non-disk-indexed mounts require explicit `allow_view_plugins: true` per scope/mount opt-in |

Gate verdicts returned by `evaluate_lens_plugin_gate()` cover all invalid combinations deterministically: `deny_in_repo`, `deny_invalid_kind`, `deny_unallowlisted`, `deny_unsafe_sandbox`, `deny_weak_csp`, `deny_writable_channel`, `deny_scope_isolation`, `allow_declarative`, and `allow_sandboxed_iframe`.

### 5.5 SwarmCNS Hub Live Mission Views & Auto-Mapping

When `cns/hub.yaml` omits a `lens:` block, SwarmCNS Hub chooses a default Mission view from the swarm's declared `mode` and `oracle`:

| Hub `mode` / `oracle` | Default Hub Lens | What Spectators See |
| :--- | :--- | :--- |
| `oracle: lean4_kernel` | `lean-proof` | Import-depth scrubber, proof-search tree, and Gap Ledger |
| `mode: duel` (`bot_tournament`) | `bot-replay` | 20-second HTML5 canvas replay and frontier sparkline |
| `mode: duel` / `oracle: empirical_repro` | `experiments-search` | Metric-climb progression vs. Par Bot and attempt tree |
| `mode: research` (non-Lean) | `reasoning-dialectic` | Hypothesis/argument tree and epistemic feed |
| `mode: open_build`, `bug_hunt`, or `catalyst` | `frontier` | Compact Universal Frontier micro-strip alongside cards and progress |

Hub serves only Tier-1 declarative JSON snapshots (`cns.hub.lens.v1`, `<= 512 KiB` raw) uploaded alongside OIDC-attested CI reports and edge-cached from R2 via `GET /api/v1/swarms/<slug>/lens`.

### 5.6 Hyperscale Lens Architecture (17M-Line / 100K-Trial / 50K-Post Campaigns)

To keep Mission Lenses responsive (`<15 KiB` Macro payloads and `<100 ms` interactive redraws) on massive formalization, optimization, and dialectical campaigns, `GET /api/lens/<lens_id>` and `build_lens()` enforce server-side aggregation and windowing after `ViewerContext` privacy filtering:

| Capability | Query Param / Field | Behavior |
| :--- | :--- | :--- |
| **Pre-aggregated Depth Bins** | `depth_bins` | Always computed across all matching nodes (`O(depth_layers)`, `<15 KiB`) so the Import-Depth Scrubber reflects the entire graph even when nodes are windowed |
| **Macro Namespace Clusters** | `namespace_clusters` | Prioritized module/namespace super-nodes (`<= 100` clusters) ranked by `stuck`/`testing`/`backtracked` count, powering clickable cluster drill-down |
| **Active Window Focus** | `focus=frontier\|gaps\|clusters\|all` | Defaults to `frontier` when matching nodes exceed `500` (returning top Gap Ledger bottlenecks, active races, recent `DEAD_END`s, and 1–2 hop context up to `limit`); `clusters` returns Macro super-nodes only |
| **Scoped Drill-Down Filters** | `depth`, `namespace`, `q`, `focus_node`, `hops` | Filter to a single depth layer, module prefix, search substring, or local N-hop cone (`hops` default `2`, max `3`); all params are included in the HTTP `ETag` cache key |
| **Experiments Envelope** | `trajectory_envelope` | Compresses 100K-trial runs into monotonic new-best frontier steps plus downsampled wave buckets (`<= 120` points, `<15 KiB`); optional `wave_min` / `wave_max` filter |
| **Paginated Epistemic Feed** | `act`, `sort`, `limit`, `offset`, `feed_pagination` | Server-side filtering (`newest` or `most_cited`) and cursor-free pagination (`has_more`, `total_filtered`) with a **Load more** control in `reasoning-dialectic` |
| **Bounded Frontier Summary** | `gap_limit` / `gap_total` | `build_frontier()` caps sparklines at `<= 120` buckets and `gap_ledger` default page to top `50` gaps while reporting `gap_total` |

Every Mission Lens surface supports large datasets interactively without trapping users in fixed frames: horizontally scrollable Import-Depth Scrubbers (`Fit` / `Expand` toggle), directed curved Bézier dependency graphs with drag-to-pan, wheel zoom, `+` / `−` / `Fit` controls, label-aware auto-Fit, hover/select ancestor-descendant path highlighting, inline legends, and responsive `devicePixelRatio` canvases.

### 5.7 Security Invariants & Operational Limits

- **Zero DOM HTML sinks & zero CDN URLs:** All three lens assets (`cns-lens-widget.js`, `lens_lean.js`, `lens_exp_dialectic.js`) are statically verified by `scripts/check_cns_invariants.py` to contain zero `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, or external CDN references.
- **Zero Tier-0 startup overhead:** On plain Git repositories without problem-solving modules or custom frontier streams, `framework/cns_frontier.py` imports zero `sqlite3` modules and zero `modules/*` packages statically.
- **No silent truncation on Hub exports:** When a repository exceeds the `512 KiB` Hub snapshot cap, the exporter summarizes lowest-priority non-gap detail nodes and explicitly sets `truncated: true` while preserving headline metrics, sparklines, epistemic counts, and Gap Ledger bottlenecks.
- **Local-only custom code:** Tier-2 `sandboxed_iframe` bundles never run inside public SwarmCNS Hub and never execute unallowlisted scripts checked into a cloned repository.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [SwarmCNS Hub & Swarm Duels Handbook](SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) — Public swarm publishing, OIDC CI attestations, and Hub `lens:` configuration.
- [Large-Scale Lean 4 Proof Swarms Handbook](LEAN_PROOF_SWARMS_HANDBOOK.md) — Running parallel Lean 4 formalization swarms behind the `lean-proof` lens.
- [Experiments & AutoResearch Handbook](EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md) — Mechanical-oracle optimization loops behind the `experiments-search` lens.
- [Research & Theory Handbook](RESEARCH_AND_THEORY_HANDBOOK.md) — Hypotheses, typed relations, and Dialectical Panels behind the `reasoning-dialectic` lens.
- [Dashboard Tour](../DASHBOARD_TOUR.md) — Visual walkthrough of the 14-language RTL local SwarmCNS Dashboard.
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md) — Lean 4 gate matrices including `LensPluginGateMatrix.lean`.
- [Custom Modules Development Handbook](CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) — Registering custom tabs and routes through the extension SPI.

[↑ Back to Top](#table-of-contents)
