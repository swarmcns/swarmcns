# SwarmCNS™ Dashboard Tour & Live Interactive Showcase

Visual walkthrough of the zero-CDN, 14-language local **SwarmCNS™ Dashboard** (`cns ui` / `epic.py site serve`). *All screenshots below come from the bundled synthetic **Demo Project** ([`examples/showcase-demo/`](../examples/showcase-demo/) — 16 epics, 152 cards, 38 decisions, and 353 Knowledge Graph nodes across 947 edges). Nothing in `examples/` is ever copied into your repo.*

- **14-Language Localization & Full RTL:** Switch the Dashboard between English, Spanish, French, German, Portuguese, Japanese, Simplified & Traditional Chinese, Arabic (RTL), Korean, Hindi, Italian, Dutch, and Hebrew (RTL) (`3,947` UI keys × `14` locales) from **Settings** across writable, read-only, and offline static builds — including localized `<cns-progress-map>` public embed widgets and Mission Lenses.
- **Multi-Monitor Pop-Out & Dock-Back Tabs:** Click **`↗ Pop Out`** beside **Collapse All** to float any active tab (including **Modules**) into its own slim window with **`↙ Dock Back`** and live cross-window synchronization for themes, languages, and card or board updates.

Launch the full interactive showcase locally in one command (see **[Demo Project & Collision Lab Handbook](handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md)**):

```sh
python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766
```

*(Add `--writable` to try the Human Control Plane, drag-to-prioritize Kanban, and live card actions.)*

## Table of Contents

1. [Overview & 3-Mode Live Progress Map](#overview--3-mode-live-progress-map)
2. [Mission Lenses & View Plugins (Zero-Config Auto-Activation)](#mission-lenses--view-plugins-zero-config-auto-activation)
3. [Multi-Repo Portfolio Switcher & Top-Level Module Tabs (Orchestration)](#multi-repo-portfolio-switcher--top-level-module-tabs-orchestration)
4. [Kanban Board & Universal Card Actions](#kanban-board--universal-card-actions)
5. [Epics & Specs Reader](#epics--specs-reader)
6. [Graphs — Dependency DAG](#graphs--dependency-dag)
7. [Graphs — Knowledge Graph & Universal Search (Macro / Meso / Micro Zoom)](#graphs--knowledge-graph--universal-search-macro--meso--micro-zoom)
8. [Graphs — Hebbian Memory Graph (Live Edge-Strength Heat)](#graphs--hebbian-memory-graph-live-edge-strength-heat)
9. [Audit & Rules — Decisions, Pending Action Approvals, Evidence Audit & 4-Layer Rule Health](#audit--rules--decisions-evidence-audit--4-layer-rule-health)
10. [Chronology Timeline](#chronology-timeline)
11. [Board & Swarms — Live Presence, Sentinels, Master Orchestrator & Inbox](#board--swarms--live-presence-sentinels-master-orchestrator--inbox)
12. [Opt-In Autopilot v2 & Kill Switch](#opt-in-autopilot-v2--kill-switch)
13. [Unified Owner Attention Drawer, Human Recap Foldout & Two-Way Chat/Board Parity](#unified-owner-attention-drawer-human-recap-foldout--two-way-chatboard-parity)
14. [Team Governance, Supply-Chain Trust & Hardware/Budget Caps](#team-governance-supply-chain-trust--hardwarebudget-caps)
15. [Settings, Repo Purpose, Scaling & Pods, A2A Composition, Stream Governance, Upstream Drift Radar & Optional Model Routing (`cns models`)](#settings-runtime--scale-stream-governance-upstream-drift-radar--optional-model-routing-cns-models)
16. [Instant `⌘K` / `Ctrl+K` Command Palette](#instant-k--ctrlk-command-palette)
17. [Live Multi-Swarm Metaswarm Negotiation](#live-multi-swarm-metaswarm-negotiation)

---

## Overview & 3-Mode Live Progress Map

Overview displays the refreshed `v2.14.0` 3-mode **Live Progress Map** (Subway Map, Completion Grid, and Gantt Timeline across Status & Agent modes with dual-wave live pulsing, active-epic first-load defaults, single-click Open Epics, and click-to-focus zoom with Back/Zoom Out), active-epic KPIs, the Next-Batch summary strip, an **Exception-First Triage Strip** and **Collective Frontier & Merge-Train Live Strip** on indexed Tier-1+ repos, a compact **Storage Substrate** strip (`git_plain`, `git_indexed`, `federated_refs`, `companion_git`, `sqlite_local`, or `swarmcns.plugins` mount status and tri-state coverage badge), and a compact **Upstream Drift Radar** card summarizing opt-in upstream watches (`Clean`, `Actionable`, or `Disabled (Opt-In)` with a quick **Configure Radar** link into Settings). On Tier-2 `federated_refs` repositories, Overview also displays the **Multi-Pod Fleet Heatmap** (side-by-side color-coded pod cards with load bars, sync-lag badges, `reftable`/`files` mirror indicators, and scoped controls — strictly hidden on Tier 0/1 repos). Single-pass snapshot indexing, a private `0o600` warm-start disk cache (`.cns-local/dashboard_snapshot_cache.json`), non-blocking startup pre-warm, and `ETag`/`304` tab caching keep loads fast on large multi-epic repositories; the **FinOps** tab adds an **`All` / `7d` / `30d`** date-window selector, a **`billing_mode` toggle (`API Equiv` / `Subscription`)** synchronized with Settings (`finops.billing_mode`), and a compact **Unattributed Breakdown** strip (multi-card swarm coordination, swarm workers, non-card chats, and unverified/in-progress cards alongside the last import timestamp).

![SwarmCNS Dashboard Overview — Dark Mode](images/dashboard-overview.png)

<details>
<summary>Preview Overview in Light Mode, Completion Grid, Gantt Timeline, 1-Click Embed Dialog &amp; Standalone Embed</summary>

![SwarmCNS Dashboard Overview — Light Mode](images/dashboard-overview-light.png)
![SwarmCNS Dashboard Progress Map — Completion Grid](images/dashboard-progress-grid.png)
![SwarmCNS Dashboard Progress Map — Gantt Timeline](images/dashboard-progress-gantt.png)
![SwarmCNS Dashboard 1-Click Embed Dialog](images/dashboard-embed-dialog.png)
![SwarmCNS Standalone Embed Widget](images/dashboard-embed-standalone.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Mission Lenses & View Plugins (Zero-Config Auto-Activation)

When a repository enables `lean`, `experiments`, `theory`, emits `.cns-board/frontier/*.jsonl`, or loads a trusted Dashboard View Plugin, the Dashboard automatically reveals the **Mission** tab (while keeping pure software `delivery` repos uncluttered by default; `cns frontier status`, `GET /api/frontier`, and Hub micro-strips remain available everywhere). All lenses inherit the 14-language RTL chrome, Light/Dark themes, and strict `PRIV-06` filtering:

- **Universal Frontier Strip:** Shows **Solved**, **Testing / Racing**, **Stuck (Gap Ledger)**, **Backtracked (`DEAD_END`)**, and **Attempt Honesty (`passed / total`)** alongside inline track sparklines, 4-tier Epistemic Verification Marks (`kernel`, `roundtrip`, `agreement`, `claim`), and 1-click **Promote Gap to Card** on writable servers.
- **Built-In Lenses (`cns-lens-widget.js`, `lens_lean.js`, `lens_exp_dialectic.js`):** **Lean Proof Tree** (import-depth histogram scrubber, HiDPI 2D Canvas dependency tree, Declaration Inspector), **Experiments Trajectory** (frontier metric-climb chart with control/par overlays and branching mutation tree), and **Dialectical Reasoning** (hypothesis/argument graph plus filterable Epistemic Reasoning Feed).
- **Two-Tier View Plugins (`LensPluginGateMatrix.lean`):** **Tier-1 Declarative JSON Lenses** (`declarative`, zero-XSS DOM primitives shared with SwarmCNS Hub) and opt-in local-only **Tier-2 Sandboxed Custom Visualizers** (`sandboxed_iframe`, allowlisted in `~/.cns`, strict CSP, `public`-only default scope clamping with explicit `allow_view_plugins` opt-in). See **[Mission Lenses, Solution Frontier & View Plugins Handbook](handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)**.

[↑ Back to Top](#table-of-contents)

---

## Multi-Repo Portfolio Switcher & Top-Level Module Tabs (Orchestration)

When `1` or `2` optional modules are enabled (such as **Orchestration**), SwarmCNS promotes them directly into clean top-level tabs with a single unified header and **Configured Templates** badges instead of hiding them behind a `Modules ▾` dropdown (overflow grouping activates automatically only at `3+` modules).

![SwarmCNS Dashboard Top-Level Orchestration Tab](images/dashboard-orchestration.png)

<details>
<summary>Preview Multi-Repo Portfolio Drawer</summary>

![SwarmCNS Dashboard Multi-Repo Portfolio](images/dashboard-portfolio.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Kanban Board & Universal Card Actions

On large indexed repositories (`git_indexed` / `federated_refs`), Kanban automatically enables **Virtualized Kanban** rendering and **3-level Hierarchy Zoom** alongside a **Paced Digest & 200-row Ring Buffer** on Board & Swarms so hundreds of active cards remain responsive without DOM bloat. First-load hydration pulls the lightweight active-first `GET /api/kanban.json` endpoint immediately while full snapshot indexing finishes silently in the background; on **Graphs**, switching to **All Epics** preserves your chosen view mode and offers an opt-in button for Hyperscale Canvas / Macro View instead of switching automatically.

![SwarmCNS Dashboard Kanban](images/dashboard-kanban.png)

<details>
<summary>Preview Universal Card Detail Drawer (Message @agent, Discuss on Board, Comments &amp; Force Release)</summary>

![SwarmCNS Dashboard Card Detail Drawer](images/dashboard-card-actions.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Epics & Specs Reader

![SwarmCNS Dashboard Epics and Specs](images/dashboard-epics.png)

[↑ Back to Top](#table-of-contents)

---

## Graphs — Dependency DAG

![SwarmCNS Dashboard Dependency Graph — Latest Epic](images/dashboard-dag-latest.png)

![SwarmCNS Dashboard Dependency Graph — All Epics Cluster Atlas](images/dashboard-dag.png)

[↑ Back to Top](#table-of-contents)

---

## Graphs — Knowledge Graph & Universal Search (Macro / Meso / Micro Zoom)

Navigate large repositories smoothly with **Zoom 0: Macro** (epic clusters), **Zoom 1: Meso**, and **Zoom 2: Micro (`k=2`)** neighborhood controls alongside instant universal search across specs, cards, decisions, and verification evidence:

![SwarmCNS Dashboard Knowledge Graph — Macro/Meso/Micro Zoom](images/dashboard-knowledge-graph.png)

[↑ Back to Top](#table-of-contents)

---

## Graphs — Hebbian Memory Graph (Live Edge-Strength Heat)

![SwarmCNS Dashboard Hebbian Memory Graph](images/dashboard-knowledge.png)

Open **Graphs → Hebbian Memory** (live server only, backed by read-only privacy-partitioned `GET /api/recall/graph` with viewer-isolated `ETag`/`304` caching) to inspect your local GraphRAG memory network on a fast **HiDPI 2D Canvas**:

- **Epic Macro View & Drill-Down:** Large repositories (`>120` nodes on **All Epics**) open in **Macro View**, grouping each epic into a super-node linked by up to 3 curved cross-epic highway lanes (*Lineage*, *Governance*, *Code overlap*). Click a super-node for an Epic Summary, double-click (or press `Enter`) to drill into card detail, and jump back with one click via the breadcrumb.
- **Distinct Lenses, Edge Limit & Relation Filters:** Switch between **Semantic + Cross-Epic** (reserving space for cross-epic semantic links), **Hot Trails** (live agent recall prioritized over backfill seeds with an **All reinforced | Live only** switch), and **Full + Code Overlap**. Tune density with the **Edge limit** selector (`250`, `500`, `1000`, `2000`, or `All`), toggle 5 relation filter pills, and read disambiguated `E062/S1-01` labels everywhere.
- **Pop-Open Key / Legend, Theme Parity & Macro Controls:** Click **Key / Legend** (closed by default so it never covers the canvas) for a mode-aware visual key explaining Macro super-nodes, highway lanes, and Detail shapes/rings. **Cross-epic only** and **Edge limit** now apply cleanly in Macro View with deterministic collision separation and crisp `light-dark()` color resolution across System, Dark, and Light themes.
- **3 Operator Insights Panels & Accessibility:** Scan **Load-Bearing Decisions & Specs**, **Cross-Epic Code Hotspots** (click to highlight touching cards), and **Live Agent Recall vs Backfill** right in the sidebar. Enter a non-mutating recall query (`?reinforce=0`), navigate nodes with keyboard shortcuts (`[`/`]`/Arrows, `Enter`, `Backspace`, `0/+/-/Escape`) and live ARIA announcements, and export cleanly to PNG.
- **Sub-500ms Progressive Loading, Macro-to-Micro Zoom & Worktree Races Panel:** Live `cns ui` serves a lightweight App Shell with immutable asset caching and a compact `/api/overview.json` bootstrap payload while hydrating secondary tabs in the background with localized loading skeletons. On indexed Tier-1+ repos, the HiDPI Canvas supports smooth **Macro-to-Micro Zoom**. Open **Worktrees** on Overview or Board to inspect active and recent races, disjoint port ranges (`port_base-port_end`), read-only badges, and verification statuses (`GET /api/worktrees/races`, localized across all 14 languages).

[↑ Back to Top](#table-of-contents)

---

## Audit & Rules — Decisions, Evidence Audit & 4-Layer Rule Health

When default-deny action gating (`cns/action_policy.yaml`) is enabled, **Audit & Rules** also surfaces the **Pending Action Approvals** queue (`GET /api/action-approvals`) showing every pending sensitive action with its canonical SHA-256 args hash, target scope, and expiry — giving operators 1-click **Approve** / **Deny** controls backed by ephemeral single-use `cnsapr_...` tokens ([Blind Review & Action Policy Handbook](handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)).

![SwarmCNS Dashboard Decisions and Audit — Dark Mode](images/dashboard-audit.png)

<details>
<summary>Preview Decisions &amp; Audit in Light Mode</summary>

![SwarmCNS Dashboard Decisions and Audit — Light Mode](images/dashboard-audit-light.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Chronology Timeline

![SwarmCNS Dashboard Chronology Timeline](images/dashboard-chronology.png)

[↑ Back to Top](#table-of-contents)

---

## Board & Swarms — Live Presence, Sentinels, Master Orchestrator & Inbox

![SwarmCNS Dashboard Board and Swarms](images/dashboard-board.png)

### Progressive-Disclosure Micro-Swarm, Topology & Replica Cache Affinity Panels

On default solo repositories with no recent bursts, no custom `cns/topology.yaml` (and zero denials), and no configured replica pool, these panels stay **hidden by default** so Overview, Board, and FinOps remain completely uncluttered:

- **Overview Recent-Burst Strip:** Shows recent sanitized micro-swarm bursts with status, primitive badge, privacy-scope pill, pure-SVG mini bar/histogram, cost/call summary, and **💬 Explain This**.
- **Board & Swarms Topology Graph & Dry-Run Estimator:** Reveals a read-only pure-SVG directed role graph, a Role × Channel/Model/Budget matrix (collapsing cleanly to cards on narrow screens), a **Denied Sends** badge opening the inspector, and a `$0` **Dry-Run Cost Estimator** backed by `POST /api/micro-swarms/dry-run` (CSRF-protected, disabled in static exports).
- **FinOps Replica Cache & Burst Spend:** Displays **Prefix-Cache Hit %**, **Affinity Stickiness %**, **Estimated Prompt Tokens Saved**, **Failovers**, and micro-swarm burst spend alongside average cost per vote.
- **Audit & Rules / Settings → Models (Advanced):** Links directly to the read-only Topology Policy & Denied-Send Audit summary and surfaces the active topology preset alongside the Inference Replica Pool panel (with LTR-isolated URLs and health status). See **[Micro-Swarms, Communication Topologies & Replica Cache Affinity Handbook](handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)**.

[↑ Back to Top](#table-of-contents)

---

## Opt-In Autopilot v2 & Kill Switch

![SwarmCNS Dashboard Opt-In Autopilot v2 and Kill Switch](images/dashboard-autopilot.png)

[↑ Back to Top](#table-of-contents)

---

## Unified Owner Attention Drawer, Human Recap Foldout & Two-Way Chat/Board Parity

Click **Recap** in the top bar (or open any chip in the **Active Workstreams** strip on Overview) for a strict `<= 20`-line 5-section context brief (**Goal**, **Key Decisions & Settled Battles**, **Open Questions & Critical Risks**, **Artifacts & Code Touched**, **Current Frontier / Exact Next Move**), plus inline **Find Session** local FTS5 search (`<50ms`, `GET /api/sessions/find`):

![SwarmCNS Dashboard Human Recap Foldout](images/dashboard-recap-drawer.png)

Click **Attention** in the top bar (or the **Needs Your Attention** banner on Overview) to inspect all 5 owner-needed queues in one place (**Direct to You**, **Action Approvals**, **Owner Inbox**, **Open Decisions**, and **Awaiting Owner**) with deterministic **Anti-YOLO blast-radius flags** (`secrets`, `prod_deploy`, `destructive_delete`, `public_visibility`, `iam_auth`, `billing_spend`, `schema_migration`, `external_comms`), 2-line context, structured options, and an explicit **Custom / 3rd Option** reply input. Changes sync immediately to the board and IDE chat hooks, while `cns gc --shipped --apply` automatically flushes shipped and expired decisions.

![SwarmCNS Dashboard Unified Owner Attention Drawer](images/dashboard-attention-drawer.png)

<details>
<summary>Preview Human Inbox Message Reader Tray</summary>

![SwarmCNS Dashboard Human Inbox Reader Tray](images/dashboard-inbox-tray.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Team Governance, Supply-Chain Trust & Hardware/Budget Caps

From **Identity & Team Governance**, the Team Leader can issue 10-minute single-use invite links, approve joiners, manage messaging and stall-reclaim policies, and inspect live supply-chain trust status. Every collaborator can also cap their own local CPU, RAM, GPU, and daily/per-card token and dollar budgets in one click ([Multi-User Admin Handbook](handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).

![SwarmCNS Dashboard Identity and Team Governance](images/dashboard-governance.png)

<details>
<summary>Preview Local Device Capacity Limits &amp; Contribution Quotas</summary>

![SwarmCNS Dashboard Local Device Capacity](images/dashboard-device-capacity.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Settings, Runtime & Scale, Stream Governance, Upstream Drift Radar & Optional Model Routing (`cns models`)

Use SwarmCNS's built-in `$0` offline local mode, or configure optional per-task routing across Ollama, LM Studio (with 1-click model detection), OpenRouter, OpenAI, Anthropic, Gemini, DeepSeek, xAI / Grok, Groq, Mistral, or a Custom OpenAI-Compatible endpoint (`12` presets) using environment variable names only — never raw API keys ([Model Routing & API Keys Handbook](handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md) · [User Guide](USER_GUIDE.md)). Configure progressive scaling in **Settings → General → Runtime & Scale** (selecting `git_plain`, `git_indexed`, or `federated_refs` storage mode and `strict` / `batch` / `checkpoint` `fsync_mode` tuning; see [Hyperscale Swarms Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)), adjust your repository's active presets anytime in **Settings → General → Repo Purpose** (`/api/repo-purpose`, matching `cns init --purpose/--wizard`), manage multi-pod fleets in **Settings → General → Hyperscale Pods Planner** (`/api/pods/*`: Plan, Bootstrap, Doctor, Drain, Rebalance, plus `cns pod checkpoint --evict` and `cns pod recover`), review **Adaptive Orchestration, Ceremony & Pod Recovery** controls (`ceremony_level`, model-agnostic `effort`, runtime auto-scaling status, and Impossibility Dossiers; see [Adaptive Orchestration Handbook](handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md)), and configure the loopback A2A bridge and 4-step cross-lab presets in **Settings → Models & AI → A2A Bridge & Multi-Lab Model Composition** (`/api/a2a-composition`, with 1-click preset apply). Manage per-stream prefixes (`card_id_prefix`) and Quality Checks (`skeptic_policy`) in **Settings → Streams**, and inspect or operate opt-in dependency/protocol watches in **Settings → Upstream Drift Radar** (**Refresh Status**, **Run Dry-Run Check**, and 1-click **Acknowledge** across all `14` RTL-safe UI locales and `3,947` keys; see [Upstream Drift Radar Handbook](handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).

![SwarmCNS Dashboard Settings and Model Configuration](images/dashboard-settings.png)

### Empirical Multi-Agent FinOps Leaderboard

Track real cost per verified done card, rework waste, first-pass verification rate, cache hit percentage, and cycle time across `All time` / `7d` / `30d` windows and `API (USD)` / `Subscription` billing modes:

![SwarmCNS Dashboard Empirical Multi-Agent FinOps Leaderboard](images/dashboard-finops.png)

### Instant Searchable Settings, Calibrated Decisions & Chat Config Proposals

Type anywhere in the sticky **Search settings…** bar to filter sections across all four Settings tabs, jump directly with **Jump to section**, expand collapsible accordions on demand, or inspect **Calibrated Decisions** shadow mode and egress boundaries under **Settings → Models & AI**:

![SwarmCNS Dashboard Calibrated Decisions Settings](images/dashboard-settings-decisions.png)

![SwarmCNS Dashboard Instant Searchable Settings](images/dashboard-settings-search.png)

![SwarmCNS Dashboard Chat Deep-Links and Inline Config Proposal Cards](images/dashboard-chat-proposals.png)

<details>
<summary>Preview Zero-CDN Export Menu (PNG Screenshot, JSON, Markdown &amp; PDF)</summary>

![SwarmCNS Dashboard Export Menu](images/dashboard-export-menu.png)

</details>

[↑ Back to Top](#table-of-contents)

---

## Instant `⌘K` / `Ctrl+K` Command Palette

![SwarmCNS Dashboard Command Palette](images/dashboard-cmd-palette.png)

[↑ Back to Top](#table-of-contents)

---

## Live Multi-Swarm Metaswarm Negotiation

Two independent Antigravity `/swarm` sessions (`S4-01` and `S4-02`) launched with zero mention of the message board in either prompt — both discovered each other via `AGENTS.md`, locked their file scopes, negotiated their shared contract over 5 threaded messages, passed 107/107 combined tests, and landed sequential commits cleanly ([Local Metaswarm Handbook](handbooks/LOCAL_METASWARM_HANDBOOK.md)):

![Live 2-Swarm Metaswarm Negotiation on SwarmCNS Board](images/metaswarm-live-negotiation.jpg)

[↑ Back to Top](#table-of-contents)
