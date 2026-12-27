# `067_000_LNS` — Mission Lenses, Problem-Solving Visualizations, Dashboard View Plugins & Epistemic Marks (`v2.13.0`)

## 1. Executive Summary

SwarmCNS today leads with the **Coordination Plane** (Epics, Kanban, Cards, Worktrees). When an agent swarm runs a formal Lean 4 proof campaign, an AutoResearch optimization search, or a strategic/theoretical dialectical research program, operators do not want to inspect coarse work cards one by one — they want to watch the **live logical state of the solution attempt itself**: what is solved, what is being tested or raced, where the swarm is stuck, where it backtracked (`DEAD_END`), what failed, and what it is trying differently.

**`EPIC_067_LNS`** introduces a first-class **Problem-Solving Plane ("Mission Lenses")** alongside SwarmCNS's Coordination Plane, decouples fine-grained solution nodes from coarse work cards, ships **4 built-in zero-CDN Mission Lenses**, wires up the existing backend `register_dashboard_tabs()` / `extension_tabs` / `/api/ext/` plugin SPI in `framework/site_assets/app.js` with two strict security tiers (Declarative JSON Lens + Sandboxed Custom Visualizer), adds **4-tier Epistemic Verification Marks** (`kernel` · `roundtrip` · `agreement` · `claim`) plus an automatic **Gap Ledger**, and defines the read-only embed contract for SwarmCNS Hub (`hub.swarmcns.ai`).

## 2. Core Architectural Invariants

1. **Decouple Solution Nodes from Work Cards:** Cards (`_cns/work/*.md`) remain coarse ownership, budget, and verification-receipt units. Fine-grained logical objects (lemmas, hypotheses, experiment mutations, dead-ends, backtracks) stream through `framework/cns_frontier.py` without forcing one card per lemma or trial.
2. **Zero Tier-0 Overhead & Read-Only Default:** Plain-Git 1–20 agent repos incur zero extra startup cost or daemon requirements; Mission Lenses project lazily from existing module outputs (`modules/lean/lean_dag.py`, `modules/theory/relations.py`, `modules/experiments/experiments.py`, `cns_rewind.py`, and `EPIC_066_HSC` Shared Cortex).
3. **Zero-XSS & `PRIV-06` Noninterference:** All Frontier and Lens endpoints enforce `ViewerContext` scope filtering, viewer-isolated `ETag`/`304` caches, zero inline scripts, zero CDN assets, and a Lean 4 verified plugin trust matrix (`LensPluginGateMatrix.lean`, `#101`).
4. **14-Language RTL & Visual QA Gate:** Every Mission Lens UI label, legend, badge, and empty state uses the Dashboard `i18n` catalog across all 14+ locales (incl. `ar`/`he` RTL) and must pass real-browser visual QA (Desktop + Mobile + Light/Dark + RTL) with an interactive showcase capture before epic closeout.

## 3. Child Specifications

- **`067_001_LNS`** — [067_001_LNS_SOLUTION_FRONTIER_AND_EPISTEMIC_PROTOCOL.md](067_001_LNS_SOLUTION_FRONTIER_AND_EPISTEMIC_PROTOCOL.md): Unified Solution Frontier schema (`framework/cns_frontier.py`), 4-tier epistemic verification marks (`⛓` / `✓` / `≈` / `claim`), automatic Gap Ledger, attempt-honesty counters, optional control-arm telemetry, and `PRIV-06` API endpoints (`GET /api/frontier`, `GET /api/lens/<id>`).
- **`067_002_LNS`** — [067_002_LNS_MISSION_LENSES_AND_PLUGIN_RENDERER_UX.md](067_002_LNS_MISSION_LENSES_AND_PLUGIN_RENDERER_UX.md): The 4 built-in HiDPI Canvas/SVG Mission Lenses (`Frontier Strip`, `Lean Proof & Verification Tree`, `Experiments Search Trajectory`, `Dialectical Reasoning & Strategy Tree`), `app.js` `extension_tabs` plugin renderer (Tier 1 Declarative JSON Lens + Tier 2 Sandboxed `<iframe sandbox="allow-scripts">` Visualizer), Lean 4 `#101` `LensPluginGateMatrix.lean`, and mandatory visual QA.
- **`067_003_LNS`** — [067_003_LNS_HUB_MISSION_LENSES_AND_WIDGET_SYNC.md](067_003_LNS_HUB_MISSION_LENSES_AND_WIDGET_SYNC.md): SwarmCNS Hub (`hub.swarmcns.ai`) purpose-built Mission Views — shared zero-DOM-sink `cns-lens-widget.js`, `cns/hub.yaml` `lens:` auto-selection, OIDC-attested `<= 512 KiB` R2 lens snapshots via `actions/cns-hub-report/`, Explore `/` Frontier micro-strips, `/s/<slug>` Live Mission primary tab (strictly Tier-1 Declarative on public Hub), and cross-repo companion integration.

## 4. Sequencing & Execution Gates

- **Depends on:** `EPIC_066_HSC` Wave 2/3 Shared Cortex (`PROVED`, `DEAD_END`, `NEEDED_LEMMA`, `race:<K>`) schema stability.
- **Stage `S1` (Core Frontier & Epistemic Engine):** `S1-01` (Solution Frontier projection + Gap Ledger + Attempt Honesty), `S1-02` (4-tier epistemic marks + blind round-trip receipt contract + MCP read tool).
- **Stage `S2` (Shared Widget, Dashboard Plugin Renderer & Built-In Lenses):** `S2-01` (Shared `cns-lens-widget.js` + `app.js` `extension_tabs` Declarative JSON + Sandboxed Iframe renderer + `LensPluginGateMatrix.lean` `#101`), `S2-02` (Lean Proof & Verification Tree Lens in `lens_lean.js`: import-depth scrubber + interactive proof-search tree), `S2-03` (Experiments Trajectory & Dialectical Reasoning/Strategy Tree Lenses in `lens_exp_dialectic.js` + Epistemic Feed).
- **Stage `S3` (Localization, Visual QA, Hub Mission Views & Docs):** `S3-01` (14-locale RTL i18n sync + Handbook #53 `MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md` + `CNS_ASSISTANT_KNOWLEDGE.md`), `S3-02` (Real-browser visual QA across Desktop/Mobile/Light/Dark/RTL + `cns frontier export --format hub-lens` + `actions/cns-hub-report/` attachment), `S3-03` (Companion `swarmcns/swarmcns-hub` integration: mirrored `cns-lens-widget.js`, R2 lens snapshot ingest/route, Explore `/` micro-strips, `/s/<slug>` Live Mission primary tab & live Hub visual QA).
- **Stage `S4` (Release Gates):** `S4-01` (Cross-seam audit, cold cross-model `@verifier` `0 P0/P1/P2`, Release Playbook Gates 1–5).

_Live execution state lives exclusively in `_cns/STATE.md` and `_cns/work/*.md`._
