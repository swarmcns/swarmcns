# Mission Lenses, Problem-Solving Visualizations, Dashboard View Plugins & Epistemic Marks (v2.13) — Decisions

Append-only. One entry per ruling, newest last: `## D-YYYYMMDD-NN — title`, then the seven fields below. Record a decision here before or with the chat reply that announces it. Never edit or remove an entry; to change one, append a new entry with `Supersedes: D-...` (`epic.py validate` checks this against git). The title names the decision (a date alone is not a title), and `decision` states it.

```markdown
## D-YYYYMMDD-NN — Short title that names the decision

- **date/time (ET):** YYYY-MM-DD HH:MM
- **by:** Project Owner | Orchestrator | <agent id>
- **decision:** What was decided, in full.
- **verbatim:** Project Owner's exact words, or `none recorded`.
- **rationale:** Why.
- **supersedes:** [] or D-YYYYMMDD-NN
- **amends:** [] or D-YYYYMMDD-NN (a partial correction; the earlier entry stays)
- **standing:** true when this is a freeze, an approved architecture, or a spending line that belongs under STANDING RULINGS OF PROJECT OWNER in STATE.md
- **reviewed_by_owner:** yes when Project Owner has explicitly accepted a delegated ruling that amends or supersedes a standing one
- **source:** Where it came from (chat time, spec section, evidence file).
```

Optional fields, written the same way: `amends`, `standing: true` (a freeze, an approved architecture, or a spending line) and `reviewed_by_owner: yes` (Project Owner has accepted a delegated change to a standing ruling). Before appending by hand, read the real last lines of the file and add after the final line; searching for the last `## D-` heading and inserting after its last matched field splits the previous entry and reads as an edit of a committed decision.

Open questions for a person are not entries here: put them on the card they block (`awaiting: owner` and a `question` line), where `STATE.md` shows them.

## D-20261227-01 — Pre-authorize companion swarmcns-hub implementation for EPIC_067_LNS/S3-03

- **date/time (ET):** 2026-12-27 02:14
- **by:** Project Owner
- **decision:** Project Owner pre-authorizes the `EPIC_067_LNS` (`S3-03`) swarm to edit, locally verify (`npm run lint:invariants`, `npm run typecheck`, `npm test`, `npm run db:migrate:local`, and live local preview visual QA), and create a clean verified local commit/branch inside the companion `swarmcns/swarmcns-hub` checkout implementing the Hub Mission Lens surface (`public/cns-lens-widget.js`, R2 OIDC lens snapshot ingest + `GET /api/v1/swarms/:slug/lens`, Explore `/` Frontier micro-strips, and `/s/<slug>` Live Mission primary tab under strict Tier-1 Declarative zero-DOM-sink CSP). Production Cloudflare Worker deploys (`wrangler deploy` / cloud MCP mutations) remain gated on explicit Project Owner confirmation after review.
- **verbatim:** "Yes, I do want to pre-authorize it."
- **rationale:** Enables the unattended sentinel-chained `EPIC_067_LNS -> EPIC_068_VER -> EPIC_069_A2A` swarm to deliver full Core + Hub Mission Lens parity in one pass while keeping production cloud deployment safely human-gated.
- **supersedes:** []
- **amends:** []
- **standing:** true
- **reviewed_by_owner:** yes
- **source:** Project Owner chat directive (2026-12-27 02:14 ET) and `067_003_LNS_HUB_MISSION_LENSES_AND_WIDGET_SYNC.md`.

## D-20261227-02 — Add lightweight delivery fallback adapter and frontier_mode for epic-building swarms

- **date/time (ET):** 2026-12-27 11:19
- **by:** Project Owner
- **decision:** Add a 5th read-only `delivery` fallback adapter and explicit `frontier_mode` (`problem_solving` vs. `delivery`) plus `auto_show_mission_tab` boolean in `framework/cns_frontier.py`. On pure epic-building repos (no `lean`/`theory`/`experiments`/custom frontier stream), project verified card delivery, active races, rewinds, and stuck items onto the frontier while setting `auto_show_mission_tab: false` so local `cns ui` stays uncluttered by default (no duplicate of Overview/Progress Map) while CLI, `/api/frontier`, and Hub `open_build`/`bug_hunt`/`catalyst` views show real verified-delivery telemetry instead of zero nodes.
- **verbatim:** "Yeah, add that, please. Steer it in."
- **rationale:** Prevents empty zero-node frontier strips on Hub engineering swarms (`open_build`, `bug_hunt`, `catalyst`) without adding unnecessary Mission-tab clutter to local plain-engineering dashboards.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **reviewed_by_owner:** yes
- **source:** Project Owner chat directive (2026-12-27 11:19 ET) and `067_001_LNS_SOLUTION_FRONTIER_AND_EPISTEMIC_PROTOCOL.md`.

## D-20261227-03 — Hyperscale Mission Lenses server-side aggregation, Macro clusters, and envelope windowing

- **date/time (ET):** 2026-12-27 11:59
- **by:** Project Owner
- **decision:** Upgrade all 4 Mission Lenses in `EPIC_067_LNS` for 17M-line Lean proof / 100K-trial / 50K-post hyperscale missions: add server-side `depth_bins` across all nodes, `namespace_clusters` (Macro module/namespace super-nodes), `focus=frontier|gaps|clusters|all` + `?depth=` / `?namespace=` / `?q=` / `?focus_node=<id>&hops=2` cone windowing in `framework/cns_frontier.py` and `GET /api/lens/<id>`, monotonic frontier envelope + downsampled wave buckets (`<= 120` points) for Experiments Trajectory, server-paginated Epistemic Reasoning Feed (`?limit=&offset=&act=&sort=&q=`), UI focus/cluster/search/Load-More controls in `lens_lean.js` and `lens_exp_dialectic.js`, and a synthetic 100K-node scale benchmark test.
- **verbatim:** "Yes, add that. Load that into the upgrade, please."
- **rationale:** Prevents payload blowup and unreadable 12K-node vertical stripes on massive mathematical/scientific campaigns (e.g., 17M-line Lean proofs) while keeping every view `<15 KiB` Macro / `<100 ms` interactive.
- **supersedes:** []
- **amends:** []
- **standing:** false
- **reviewed_by_owner:** yes
- **source:** Project Owner chat directive (2026-12-27 11:59 ET).
