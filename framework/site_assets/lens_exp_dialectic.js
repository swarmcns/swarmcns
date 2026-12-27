/* SwarmCNS Built-In Mission Lenses: Experiments Trajectory & Dialectical Reasoning
 * File: framework/site_assets/lens_exp_dialectic.js
 *
 * Registers two zero-dependency, zero-DOM-sink Mission Lenses on window.CnsMissionLenses:
 *   1. experiments-search  — Frontier Metric-Climb chart + Branching Mutation Search Tree
 *   2. reasoning-dialectic — Interactive Hypothesis & Argument Graph + Epistemic Reasoning Feed
 *
 * Security & UI invariants:
 *   - DOM creation APIs only (textContent / createTextNode / createElement / createElementNS).
 *   - Zero external CDN/network URLs (only the SVG namespace URI).
 *   - Strict safeUrl() allowlist for links (relative paths, #, http:, https:).
 *   - RTL-safe CSS logical properties and Light/Dark CSS variable awareness.
 *   - All user-facing copy routed through t(key, vars) with mission.exp.* / mission.dialectic.* keys.
 */
(function (rootScope) {
  "use strict";

  var SVG_NS = "http://www.w3.org/2000/svg";
  var VERSION = "1.0.0";
  var EXP_LENS_ID = "experiments-search";
  var DIALECTIC_LENS_ID = "reasoning-dialectic";

  var REASONING_ACTS = Object.freeze([
    "question",
    "finding",
    "lemma",
    "refutation",
    "synthesis",
    "stuck",
    "plan",
    "answer"
  ]);

  var OUTCOME_ORDER = Object.freeze([
    "keep",
    "beam_keep",
    "discard",
    "backtracked"
  ]);

  var RELATION_TYPES = Object.freeze([
    "supports",
    "derives_from",
    "refutes",
    "contradicts",
    "supersedes",
    "governs"
  ]);

  var EPISTEMIC_STAMPS = Object.freeze({
    kernel: { glyph: "\u26D3", label: "kernel" },
    roundtrip: { glyph: "\u2713", label: "roundtrip" },
    agreement: { glyph: "\u2248", label: "agreement" },
    claim: { glyph: "claim", label: "claim" }
  });

  var OUTCOME_COLORS = Object.freeze({
    keep: "var(--ok, #16a34a)",
    beam_keep: "var(--claimed, #0284c7)",
    discard: "var(--text-muted, #64748b)",
    backtracked: "var(--danger, #dc2626)",
    testing: "var(--accent, #2563eb)",
    ready: "var(--claimed, #0ea5e9)",
    stuck: "var(--warn, #d97706)",
    blocked: "var(--text-muted, #64748b)",
    solved: "var(--ok, #16a34a)"
  });

  var REL_COLORS = Object.freeze({
    supports: "var(--ok, #16a34a)",
    derives_from: "var(--ok, #059669)",
    refutes: "var(--danger, #dc2626)",
    contradicts: "var(--warn, #d97706)",
    supersedes: "var(--purple, #7c3aed)",
    governs: "var(--claimed, #0284c7)"
  });

  var REL_DASH = Object.freeze({
    supports: "",
    derives_from: "4,3",
    refutes: "",
    contradicts: "6,3",
    supersedes: "",
    governs: "2,3"
  });

  var ARM_COLORS = Object.freeze({
    board: "var(--accent, #2563eb)",
    no_board: "var(--warn, #d97706)",
    random: "var(--text-muted, #64748b)"
  });

  var FALLBACK_I18N = Object.freeze({
    "mission.exp.tab_label": "Experiments Trajectory",
    "mission.exp.title": "Experiments & Optimization Trajectory",
    "mission.exp.subtitle": "Best-so-far frontier progression, mutation branches, hardware context, and honest attempt accounting.",
    "mission.exp.loading": "Loading experiments trajectory…",
    "mission.exp.load_error": "Unable to load experiments trajectory: {err}",
    "mission.exp.retry": "Retry",
    "mission.exp.empty": "No experiment runs or mutation nodes recorded yet.",
    "mission.exp.kpi_best": "Best Metric",
    "mission.exp.kpi_kept": "Kept / Beam",
    "mission.exp.kpi_discarded": "Discarded / Backtracked",
    "mission.exp.kpi_honesty": "Attempt Honesty",
    "mission.exp.dir_min": "lower is better",
    "mission.exp.dir_max": "higher is better",
    "mission.exp.chart_title": "Frontier Metric-Climb",
    "mission.exp.chart_empty": "No numeric metric points available to plot yet.",
    "mission.exp.chart_baseline": "Baseline",
    "mission.exp.chart_frontier": "Best-so-far",
    "mission.exp.chart_overlay_par": "Control / Par overlay",
    "mission.exp.chart_overlay_toggle": "Show control arms",
    "mission.exp.chart_axis_step": "Wave / Step",
    "mission.exp.tree_title": "Branching Mutation Search Tree",
    "mission.exp.tree_empty": "No mutation branches recorded yet.",
    "mission.exp.tree_hint": "Hover or select any mutation node to inspect metric delta, platform, attempts, and failure notes.",
    "mission.exp.filter_all": "All",
    "mission.exp.outcome_keep": "keep",
    "mission.exp.outcome_beam_keep": "beam_keep",
    "mission.exp.outcome_discard": "discard",
    "mission.exp.outcome_backtracked": "backtracked",
    "mission.exp.outcome_testing": "testing",
    "mission.exp.outcome_ready": "ready",
    "mission.exp.outcome_stuck": "stuck",
    "mission.exp.outcome_blocked": "blocked",
    "mission.exp.outcome_solved": "solved",
    "mission.exp.arm_board": "board",
    "mission.exp.arm_no_board": "no_board",
    "mission.exp.arm_random": "random",
    "mission.exp.wave_label": "Wave {wave}",
    "mission.exp.inspector_title": "Mutation Inspector",
    "mission.exp.inspector_empty": "Select a point on the chart or a branch node to inspect details.",
    "mission.exp.field_delta": "Delta",
    "mission.exp.field_baseline": "Baseline",
    "mission.exp.field_candidate": "Candidate",
    "mission.exp.field_platform": "Hardware",
    "mission.exp.field_attempts": "Attempts",
    "mission.exp.field_honesty": "{passed} passed / {total} total ({failed} failed, {discarded} discarded)",
    "mission.exp.field_models": "Models",
    "mission.exp.field_arm": "Control Arm",
    "mission.exp.field_failure": "Failure Note",
    "mission.exp.open_card": "Open Card",
    "mission.exp.open_run": "Open Run",
    "mission.exp.epistemic_label": "Epistemic",
    "mission.exp.zoom_in": "+",
    "mission.exp.zoom_out": "\u2212",
    "mission.exp.zoom_fit": "Fit",
    "mission.exp.envelope_note": "Envelope: {shown} buckets summarizing {total} total trials",
    "mission.dialectic.tab_label": "Dialectical Reasoning",
    "mission.dialectic.title": "Dialectical Reasoning & Strategy Tree",
    "mission.dialectic.subtitle": "Questions, competing hypotheses, supporting evidence vs. refutations, supersession pivots, decisions, and epistemic reasoning feed.",
    "mission.dialectic.loading": "Loading dialectical reasoning graph…",
    "mission.dialectic.load_error": "Unable to load dialectical reasoning graph: {err}",
    "mission.dialectic.retry": "Retry",
    "mission.dialectic.empty": "No reasoning nodes, decisions, or epistemic feed entries recorded yet.",
    "mission.dialectic.kpi_nodes": "Arguments",
    "mission.dialectic.kpi_links": "Relations",
    "mission.dialectic.kpi_questions": "Open Questions",
    "mission.dialectic.kpi_decisions": "Decisions",
    "mission.dialectic.kpi_contested": "Refuted / Contested",
    "mission.dialectic.graph_title": "Hypothesis & Argument Graph",
    "mission.dialectic.graph_empty": "No hypothesis or argument links recorded yet.",
    "mission.dialectic.graph_hint": "Select any node to highlight its supports, refutations, supersession chain, and linked cards or decisions.",
    "mission.dialectic.lane_questions": "Open Questions",
    "mission.dialectic.lane_hypotheses": "Options / Hypotheses",
    "mission.dialectic.lane_evidence": "Evidence & Claims",
    "mission.dialectic.lane_superseded": "Superseded Pivots",
    "mission.dialectic.lane_decisions": "Chosen DEC-*",
    "mission.dialectic.rel_all": "All relations",
    "mission.dialectic.rel_supports": "supports",
    "mission.dialectic.rel_derives_from": "derives_from",
    "mission.dialectic.rel_refutes": "refutes",
    "mission.dialectic.rel_contradicts": "contradicts",
    "mission.dialectic.rel_supersedes": "supersedes",
    "mission.dialectic.rel_governs": "governs",
    "mission.dialectic.inspector_title": "Argument Inspector",
    "mission.dialectic.inspector_empty": "Select a node in the argument graph to inspect relations and links.",
    "mission.dialectic.field_state": "State",
    "mission.dialectic.field_verdict": "Verdict",
    "mission.dialectic.field_outgoing": "Outgoing",
    "mission.dialectic.field_incoming": "Incoming",
    "mission.dialectic.field_none": "None",
    "mission.dialectic.open_card": "Open Card",
    "mission.dialectic.open_decision": "Open Decision",
    "mission.dialectic.open_link": "Open",
    "mission.dialectic.feed_title": "Epistemic Reasoning Feed",
    "mission.dialectic.feed_empty": "No reasoning entries match the active filter.",
    "mission.dialectic.feed_filter_all": "All",
    "mission.dialectic.feed_sort_label": "Sort",
    "mission.dialectic.feed_sort_newest": "Newest",
    "mission.dialectic.feed_sort_cited": "Most Cited",
    "mission.dialectic.feed_cites": "Cites",
    "mission.dialectic.feed_cited_by": "{count} cited by",
    "mission.dialectic.feed_replies": "Stances",
    "mission.dialectic.stance_supports": "supports",
    "mission.dialectic.stance_disputes": "disputes",
    "mission.dialectic.act_question": "question",
    "mission.dialectic.act_finding": "finding",
    "mission.dialectic.act_lemma": "lemma",
    "mission.dialectic.act_refutation": "refutation",
    "mission.dialectic.act_synthesis": "synthesis",
    "mission.dialectic.act_stuck": "stuck",
    "mission.dialectic.act_plan": "plan",
    "mission.dialectic.act_answer": "answer",
    "mission.dialectic.stamp_kernel": "kernel",
    "mission.dialectic.stamp_roundtrip": "roundtrip",
    "mission.dialectic.stamp_agreement": "agreement",
    "mission.dialectic.stamp_claim": "claim",
    "mission.dialectic.zoom_in": "+",
    "mission.dialectic.zoom_out": "\u2212",
    "mission.dialectic.zoom_fit": "Fit",
    "mission.dialectic.feed_load_more": "Load more ({remaining} remaining)",
    "mission.dialectic.feed_loading_more": "Loading more entries\u2026"
  });

  var STYLE_TEXT = [
    ".cns-ed-root{display:flex;flex-direction:column;gap:16px;color:var(--text-primary,#0f172a);font-family:inherit;font-size:13px;line-height:1.45;}",
    ".cns-ed-root[dir='rtl']{direction:rtl;}",
    ".cns-ed-header{display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;gap:8px;}",
    ".cns-ed-title{margin:0;font-size:16px;font-weight:700;color:var(--text-primary,#0f172a);}",
    ".cns-ed-subtitle{margin:0;font-size:12px;color:var(--text-secondary,#475569);}",
    ".cns-ed-section{background:var(--bg-surface,#ffffff);border:1px solid var(--border,#dce3ee);border-radius:var(--radius-md,10px);padding:14px;display:flex;flex-direction:column;gap:10px;min-width:0;}",
    ".cns-ed-section-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;}",
    ".cns-ed-section-title{margin:0;font-size:13.5px;font-weight:650;color:var(--text-primary,#0f172a);}",
    ".cns-ed-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;}",
    ".cns-ed-kpi{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;padding:10px 12px;display:flex;flex-direction:column;gap:2px;min-width:0;}",
    ".cns-ed-kpi-label{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:0.03em;color:var(--text-secondary,#475569);}",
    ".cns-ed-kpi-val{font-size:18px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--text-primary,#0f172a);}",
    ".cns-ed-kpi-sub{font-size:11px;color:var(--text-muted,#64748b);}",
    ".cns-ed-controls{display:flex;flex-wrap:wrap;align-items:center;gap:6px;}",
    ".cns-ed-chip{border:1px solid var(--border,#dce3ee);background:var(--bg-elevated,#f8fafc);color:var(--text-primary,#0f172a);border-radius:999px;padding:3px 10px;font-size:11.5px;font-weight:600;cursor:pointer;}",
    ".cns-ed-chip:hover,.cns-ed-chip:focus-visible{border-color:var(--accent,#2563eb);outline:none;}",
    ".cns-ed-chip[aria-pressed='true']{background:var(--accent,#2563eb);border-color:var(--accent,#2563eb);color:#ffffff;}",
    ".cns-ed-btn{border:1px solid var(--border-strong,#cbd5e1);background:var(--bg-surface,#ffffff);color:var(--text-primary,#0f172a);border-radius:6px;padding:4px 10px;font-size:11.5px;font-weight:600;cursor:pointer;}",
    ".cns-ed-btn:hover,.cns-ed-btn:focus-visible{border-color:var(--accent,#2563eb);outline:none;}",
    ".cns-ed-btn-primary{background:var(--accent-soft,#e8f0fe);border-color:var(--accent,#2563eb);color:var(--accent,#2563eb);}",
    ".cns-ed-link{color:var(--accent,#2563eb);text-decoration:none;font-size:12px;font-weight:600;}",
    ".cns-ed-link:hover{text-decoration:underline;}",
    ".cns-ed-empty{padding:12px 4px;font-size:12.5px;color:var(--text-secondary,#475569);}",
    ".cns-ed-error{padding:12px;border-radius:8px;border:1px solid var(--danger,#dc2626);background:color-mix(in srgb,var(--danger,#dc2626) 8%,transparent);color:var(--danger,#dc2626);display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;}",
    ".cns-ed-chart-svg{width:100%;height:240px;display:block;background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;}",
    ".cns-ed-chart-point{cursor:pointer;}",
    ".cns-ed-chart-point:focus{outline:none;}",
    ".cns-ed-legend{display:flex;flex-wrap:wrap;gap:12px;font-size:11.5px;color:var(--text-secondary,#475569);align-items:center;}",
    ".cns-ed-legend-item{display:inline-flex;align-items:center;gap:5px;}",
    ".cns-ed-dot{width:8px;height:8px;border-radius:50%;display:inline-block;flex-shrink:0;}",
    ".cns-ed-live-dot{position:relative;display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--accent,#2563eb);flex-shrink:0;vertical-align:middle;}",
    ".cns-ed-live-dot::after{content:'';position:absolute;inset:-3px;border-radius:50%;border:1.5px solid var(--accent,#2563eb);opacity:0;animation:cns-ed-live-pulse 1.8s ease-out infinite;}",
    ".cns-ed-node-card.is-live{border-color:color-mix(in srgb,var(--accent,#2563eb) 48%,var(--border,#dce3ee));}",
    ".cns-ed-live-title{display:flex;align-items:center;gap:6px;}",
    ".cns-ed-live-ring{fill:none;stroke:var(--accent,#2563eb);stroke-width:1.6;transform-box:fill-box;transform-origin:center;animation:cns-ed-live-ring 1.8s ease-out infinite;}",
    "@keyframes cns-ed-live-pulse{0%{transform:scale(0.6);opacity:0.85;}100%{transform:scale(1.85);opacity:0;}}",
    "@keyframes cns-ed-live-ring{0%{transform:scale(0.85);opacity:0.85;}100%{transform:scale(2.15);opacity:0;}}",
    "@media (prefers-reduced-motion:reduce){.cns-ed-live-dot::after,.cns-ed-live-ring{animation:none;opacity:0;}}",
    ".cns-ed-split{display:grid;grid-template-columns:minmax(0,2fr) minmax(250px,1fr);gap:12px;align-items:start;}",
    "@media (max-width:860px){.cns-ed-split{grid-template-columns:1fr;}}",
    ".cns-ed-tree-wrap{overflow-x:auto;scroll-behavior:smooth;padding:4px 0;}",
    ".cns-ed-tree-svg{width:100%;min-width:560px;height:280px;display:block;background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;transform-origin:top left;}",
    ".cns-ed-wave-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:10px;}",
    ".cns-ed-wave-col{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;padding:8px;display:flex;flex-direction:column;gap:7px;min-width:0;}",
    ".cns-ed-wave-hdr{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.03em;color:var(--text-secondary,#475569);padding-bottom:4px;border-bottom:1px solid var(--border,#dce3ee);}",
    ".cns-ed-node-card{width:100%;display:flex;flex-direction:column;align-items:flex-start;gap:4px;text-align:start;background:var(--bg-surface,#ffffff);border:1px solid var(--border,#dce3ee);border-inline-start:3px solid var(--border-strong,#cbd5e1);border-radius:7px;padding:8px 9px;color:inherit;cursor:pointer;font-size:12px;}",
    ".cns-ed-node-card:hover,.cns-ed-node-card:focus-visible{border-color:var(--accent,#2563eb);outline:none;}",
    ".cns-ed-node-card.is-selected{border-color:var(--accent,#2563eb);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent,#2563eb) 22%,transparent);}",
    ".cns-ed-node-card[data-outcome='keep']{border-inline-start-color:var(--ok,#16a34a);}",
    ".cns-ed-node-card[data-outcome='beam_keep']{border-inline-start-color:var(--claimed,#0284c7);}",
    ".cns-ed-node-card[data-outcome='discard']{border-inline-start-color:var(--text-muted,#64748b);}",
    ".cns-ed-node-card[data-outcome='backtracked']{border-inline-start-color:var(--danger,#dc2626);}",
    ".cns-ed-node-card[data-state='solved']{border-inline-start-color:var(--ok,#16a34a);}",
    ".cns-ed-node-card[data-state='testing']{border-inline-start-color:var(--accent,#2563eb);}",
    ".cns-ed-node-card[data-state='backtracked']{border-inline-start-color:var(--danger,#dc2626);}",
    ".cns-ed-node-card[data-state='stuck']{border-inline-start-color:var(--warn,#d97706);}",
    ".cns-ed-node-title{font-weight:650;word-break:break-word;}",
    ".cns-ed-meta{display:flex;flex-wrap:wrap;gap:5px;align-items:center;font-size:11px;color:var(--text-secondary,#475569);}",
    ".cns-ed-mono{font-family:var(--font-mono,ui-monospace,SFMono-Regular,Menlo,Consolas,monospace);direction:ltr;unicode-bidi:isolate;font-size:11px;}",
    ".cns-ed-badge{display:inline-flex;align-items:center;gap:3px;border-radius:999px;padding:1px 7px;font-size:10.5px;font-weight:650;background:var(--bg-subtle,#eef2f7);color:var(--text-primary,#0f172a);border:1px solid var(--border,#dce3ee);}",
    ".cns-ed-badge-keep,.cns-ed-badge-solved,.cns-ed-badge-supports,.cns-ed-badge-kernel,.cns-ed-badge-act-answer{background:color-mix(in srgb,var(--ok,#16a34a) 14%,transparent);border-color:color-mix(in srgb,var(--ok,#16a34a) 35%,transparent);color:var(--ok,#15803d);}",
    ".cns-ed-badge-beam_keep,.cns-ed-badge-roundtrip,.cns-ed-badge-act-lemma,.cns-ed-badge-act-finding{background:color-mix(in srgb,var(--claimed,#0284c7) 14%,transparent);border-color:color-mix(in srgb,var(--claimed,#0284c7) 35%,transparent);color:var(--claimed,#0369a1);}",
    ".cns-ed-badge-backtracked,.cns-ed-badge-disputes,.cns-ed-badge-refutes,.cns-ed-badge-act-refutation{background:color-mix(in srgb,var(--danger,#dc2626) 14%,transparent);border-color:color-mix(in srgb,var(--danger,#dc2626) 35%,transparent);color:var(--danger,#b91c1c);}",
    ".cns-ed-badge-stuck,.cns-ed-badge-contradicts,.cns-ed-badge-act-stuck{background:color-mix(in srgb,var(--warn,#d97706) 14%,transparent);border-color:color-mix(in srgb,var(--warn,#d97706) 35%,transparent);color:var(--warn,#b45309);}",
    ".cns-ed-badge-agreement,.cns-ed-badge-supersedes,.cns-ed-badge-act-synthesis{background:color-mix(in srgb,var(--purple,#7c3aed) 14%,transparent);border-color:color-mix(in srgb,var(--purple,#7c3aed) 35%,transparent);color:var(--purple,#6d28d9);}",
    ".cns-ed-badge-act-question,.cns-ed-badge-act-plan{background:color-mix(in srgb,var(--accent,#2563eb) 14%,transparent);border-color:color-mix(in srgb,var(--accent,#2563eb) 35%,transparent);color:var(--accent,#1d4ed8);}",
    ".cns-ed-inspector{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-radius:8px;padding:12px;display:flex;flex-direction:column;gap:8px;min-width:0;}",
    ".cns-ed-inspector-title{margin:0;font-size:12.5px;font-weight:700;color:var(--text-primary,#0f172a);}",
    ".cns-ed-kv{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;font-size:12px;align-items:baseline;}",
    ".cns-ed-kv-k{color:var(--text-secondary,#475569);font-weight:600;white-space:nowrap;}",
    ".cns-ed-kv-v{color:var(--text-primary,#0f172a);word-break:break-word;}",
    ".cns-ed-note{padding:8px 10px;border-radius:6px;background:color-mix(in srgb,var(--danger,#dc2626) 8%,transparent);border-inline-start:3px solid var(--danger,#dc2626);font-size:11.5px;color:var(--text-primary,#0f172a);}",
    ".cns-ed-actions{display:flex;flex-wrap:wrap;gap:6px;padding-top:4px;}",
    ".cns-ed-lanes{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px;}",
    ".cns-ed-rel-list{display:flex;flex-direction:column;gap:4px;}",
    ".cns-ed-rel-item{display:flex;flex-wrap:wrap;align-items:center;gap:5px;font-size:11.5px;}",
    ".cns-ed-feed-list{display:flex;flex-direction:column;gap:10px;}",
    ".cns-ed-feed-card{background:var(--bg-elevated,#f8fafc);border:1px solid var(--border,#dce3ee);border-inline-start:3px solid var(--border-strong,#cbd5e1);border-radius:9px;padding:11px 13px;display:flex;flex-direction:column;gap:6px;}",
    ".cns-ed-feed-card.is-highlighted{border-color:var(--accent,#2563eb);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent,#2563eb) 20%,transparent);}",
    ".cns-ed-feed-card[data-act='refutation']{border-inline-start-color:var(--danger,#dc2626);}",
    ".cns-ed-feed-card[data-act='stuck']{border-inline-start-color:var(--warn,#d97706);}",
    ".cns-ed-feed-card[data-act='lemma'],.cns-ed-feed-card[data-act='finding']{border-inline-start-color:var(--claimed,#0284c7);}",
    ".cns-ed-feed-card[data-act='synthesis']{border-inline-start-color:var(--purple,#7c3aed);}",
    ".cns-ed-feed-card[data-act='answer']{border-inline-start-color:var(--ok,#16a34a);}",
    ".cns-ed-feed-card[data-act='question'],.cns-ed-feed-card[data-act='plan']{border-inline-start-color:var(--accent,#2563eb);}",
    ".cns-ed-feed-title{font-size:13px;font-weight:650;color:var(--text-primary,#0f172a);}",
    ".cns-ed-feed-body{font-size:12.5px;color:var(--text-primary,#0f172a);}",
    ".cns-ed-replies{display:flex;flex-direction:column;gap:4px;padding-inline-start:10px;border-inline-start:2px solid var(--border,#dce3ee);}",
    ".cns-ed-reply{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px;font-size:11.5px;color:var(--text-secondary,#475569);}",
    ".cns-ed-cite-pill{border:1px solid var(--border,#dce3ee);background:var(--bg-surface,#ffffff);color:var(--accent,#2563eb);border-radius:999px;padding:1px 7px;font-size:11px;cursor:pointer;}",
    ".cns-ed-cite-pill:hover,.cns-ed-cite-pill:focus-visible{border-color:var(--accent,#2563eb);outline:none;}"
  ].join("\n");

  function sanitizeText(value) {
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function safeUrl(raw, widget) {
    if (widget && typeof widget.safeUrl === "function") {
      return widget.safeUrl(raw);
    }
    if (typeof raw !== "string") return "";
    var s = raw.trim();
    if (!s) return "";
    if (s.indexOf("\x00") !== -1 || /[\r\n\t]/.test(s)) return "";
    if (s.charAt(0) === "#" || s.charAt(0) === "/") {
      if (s.indexOf("//") === 0) return "";
      return s;
    }
    if (s.indexOf("./") === 0 || s.indexOf("../") === 0) return s;
    if (/^https?:\/\//i.test(s)) return s;
    return "";
  }

  function localize(tFn, key, vars) {
    if (typeof tFn === "function") {
      var res = vars ? tFn(key, vars) : tFn(key);
      if (typeof res === "string" && res !== "" && res !== key) {
        return res;
      }
    }
    var template = Object.prototype.hasOwnProperty.call(FALLBACK_I18N, key)
      ? FALLBACK_I18N[key]
      : key;
    if (!vars || typeof vars !== "object") return template;
    return String(template).replace(/\{([a-zA-Z0-9_]+)\}/g, function (match, name) {
      if (Object.prototype.hasOwnProperty.call(vars, name) && vars[name] !== undefined && vars[name] !== null) {
        return String(vars[name]);
      }
      return match;
    });
  }

  function finiteNum(val) {
    if (val === null || val === undefined || val === "" || typeof val === "boolean") return null;
    var n = Number(val);
    return Number.isFinite(n) ? n : null;
  }

  function fmtNum(val) {
    var n = finiteNum(val);
    if (n === null) return "—";
    if (Math.abs(n) >= 1000) return n.toFixed(1);
    if (Math.abs(n) >= 1) return Number(n.toFixed(3)).toString();
    return Number(n.toPrecision(4)).toString();
  }

  function el(doc, tag, className, text) {
    var node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = sanitizeText(text);
    return node;
  }

  function svgEl(doc, tag, attrs) {
    var node = doc.createElementNS(SVG_NS, tag);
    if (attrs) {
      var keys = Object.keys(attrs);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        if (attrs[k] !== undefined && attrs[k] !== null) {
          node.setAttribute(k, String(attrs[k]));
        }
      }
    }
    return node;
  }

  function clearNode(node) {
    while (node && node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function ensureStyles(doc) {
    if (!doc || !doc.head || typeof doc.createElement !== "function") return;
    if (doc.querySelector && doc.querySelector("style[data-cns-exp-dialectic-styles]")) return;
    var styleNode = doc.createElement("style");
    styleNode.setAttribute("data-cns-exp-dialectic-styles", VERSION);
    styleNode.textContent = STYLE_TEXT;
    doc.head.appendChild(styleNode);
  }

  function makeEpistemicBadge(doc, tFn, mark) {
    var key = sanitizeText(mark || "claim").trim().toLowerCase();
    var info = EPISTEMIC_STAMPS[key] || EPISTEMIC_STAMPS.claim;
    var labelText = localize(tFn, "mission.dialectic.stamp_" + info.label);
    var span = el(doc, "span", "cns-ed-badge cns-ed-badge-" + info.label);
    span.setAttribute("data-epistemic-mark", info.label);
    span.setAttribute("title", labelText);
    span.textContent = info.label === "claim" ? labelText : info.glyph + " " + labelText;
    return span;
  }

  function makeLink(doc, href, text, widget) {
    var safe = safeUrl(href, widget);
    if (!safe) return null;
    var a = el(doc, "a", "cns-ed-link", text);
    a.setAttribute("href", safe);
    if (/^https?:\/\//i.test(safe)) {
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
    }
    return a;
  }

  function makeOpenCardButton(doc, tFn, epic, cardId, ctx, labelKey) {
    var cid = sanitizeText(cardId).trim();
    if (!cid) return null;
    var ref = epic ? sanitizeText(epic).trim() + "/" + cid : cid;
    var btn = el(doc, "button", "cns-ed-btn cns-ed-btn-primary", localize(tFn, labelKey));
    btn.type = "button";
    btn.setAttribute("data-open-item", ref);
    btn.addEventListener("click", function () {
      if (ctx && typeof ctx.onOpenCard === "function") ctx.onOpenCard(ref, epic, cid);
    });
    return btn;
  }

  function makeOpenDecisionButton(doc, tFn, epic, decId, ctx) {
    var did = sanitizeText(decId).trim();
    if (!did) return null;
    var ref = epic ? sanitizeText(epic).trim() + "/" + did : did;
    var btn = el(doc, "button", "cns-ed-btn cns-ed-btn-primary", localize(tFn, "mission.dialectic.open_decision"));
    btn.type = "button";
    btn.setAttribute("data-open-decision", ref);
    btn.addEventListener("click", function () {
      if (ctx && typeof ctx.onOpenDecision === "function") ctx.onOpenDecision(ref, epic, did);
    });
    return btn;
  }

  function addKvRow(doc, grid, label, value, valueClass) {
    grid.appendChild(el(doc, "div", "cns-ed-kv-k", label));
    grid.appendChild(el(doc, "div", valueClass ? "cns-ed-kv-v " + valueClass : "cns-ed-kv-v", value));
  }

  function normalizeOutcome(node) {
    var kd = node && node.metric && node.metric.keep_decision
      ? sanitizeText(node.metric.keep_decision).trim().toLowerCase()
      : "";
    if (kd === "keep" || kd === "beam_keep" || kd === "discard" || kd === "backtracked") {
      return kd;
    }
    var st = sanitizeText((node && node.state) || "ready").trim().toLowerCase();
    if (st === "backtracked") return "backtracked";
    if (st === "solved") return "keep";
    if (st === "testing" || st === "ready" || st === "stuck" || st === "blocked") return st;
    return "ready";
  }

  function parseNodeMetric(node) {
    var m = node && node.metric && typeof node.metric === "object" ? node.metric : {};
    var direction = sanitizeText(m.metric_direction || "min").trim().toLowerCase() === "max" ? "max" : "min";
    var candidate = finiteNum(m.candidate_value !== undefined ? m.candidate_value : m.value);
    var baseline = finiteNum(m.baseline_value);
    var delta = finiteNum(m.delta);
    if (delta === null && candidate !== null && baseline !== null) {
      delta = candidate - baseline;
    }
    var waveRaw = m.wave !== undefined && m.wave !== null ? m.wave : (node ? node.depth : 0);
    var wave = finiteNum(waveRaw);
    if (wave === null) wave = 0;
    return {
      name: sanitizeText(m.metric_name || ""),
      direction: direction,
      baseline: baseline,
      candidate: candidate,
      delta: delta,
      wave: Math.max(0, Math.floor(wave)),
      platform: sanitizeText(m.platform || ""),
      keepDecision: normalizeOutcome(node)
    };
  }

  function isBetter(a, b, direction) {
    return direction === "max" ? a > b : a < b;
  }

  function buildAttemptHonestyText(tFn, attempts) {
    var a = attempts && typeof attempts === "object" ? attempts : {};
    var passed = finiteNum(a.passed) || 0;
    var failed = finiteNum(a.failed) || 0;
    var discarded = finiteNum(a.discarded) || 0;
    var total = finiteNum(a.total);
    if (total === null || total < passed + failed) total = passed + failed;
    return localize(tFn, "mission.exp.field_honesty", {
      passed: passed,
      total: total,
      failed: failed,
      discarded: discarded
    });
  }

  function extractInlineOrFrontierData(ctx, lensId) {
    if (!ctx || typeof ctx !== "object") return null;
    if (ctx.lensData && typeof ctx.lensData === "object") return ctx.lensData;
    if (ctx.data && typeof ctx.data === "object") return ctx.data;
    if (ctx.payload && typeof ctx.payload === "object") return ctx.payload;
    if (ctx.frontier && typeof ctx.frontier === "object" && Array.isArray(ctx.frontier.nodes)) {
      if (!ctx.frontier.lens_id || ctx.frontier.lens_id === lensId) {
        return ctx.frontier;
      }
    }
    return null;
  }

  function resolveLensApiUrl(ctx, lensId) {
    if (ctx && typeof ctx.lensApi === "string" && ctx.lensApi.trim()) {
      return ctx.lensApi.replace(/\/+$/, "") + "/" + encodeURIComponent(lensId);
    }
    var bootRt = rootScope && rootScope.__EOS_RUNTIME__;
    if (bootRt && typeof bootRt.lens_api === "string" && bootRt.lens_api.trim()) {
      return bootRt.lens_api.replace(/\/+$/, "") + "/" + encodeURIComponent(lensId);
    }
    if (rootScope && rootScope.RUNTIME && typeof rootScope.RUNTIME.lens_api === "string" && rootScope.RUNTIME.lens_api.trim()) {
      return rootScope.RUNTIME.lens_api.replace(/\/+$/, "") + "/" + encodeURIComponent(lensId);
    }
    return "/api/lens/" + encodeURIComponent(lensId);
  }

  function isTrialNodeLive(node) {
    if (!node || typeof node !== "object") return false;
    var st = sanitizeText(node.state || "").trim().toLowerCase();
    if (st === "testing") return true;
    if (node.attempts && finiteNum(node.attempts.active_races) > 0) return true;
    if (finiteNum(node.active_races) > 0) return true;
    return false;
  }

  function isArgumentNodeLive(node) {
    if (!node || typeof node !== "object") return false;
    if (isTrialNodeLive(node)) return true;
    var nMeta = node.meta && typeof node.meta === "object" ? node.meta : {};
    var derived = sanitizeText(nMeta.derived_state || "").trim().toLowerCase();
    var kindStr = sanitizeText(nMeta.kind || "").trim().toLowerCase();
    if (derived === "testing") return true;
    if (derived === "open" && (kindStr === "question" || kindStr === "decision")) return true;
    return false;
  }

  function renderAsyncShell(container, ctx, lensId, loadingKey, errorKey, retryKey, renderBodyFn) {
    var doc = container.ownerDocument || (rootScope && rootScope.document);
    if (!doc) return null;
    ensureStyles(doc);
    clearNode(container);
    var tFn = ctx && typeof ctx.t === "function" ? ctx.t : null;
    var dir = (ctx && ctx.dir) || (doc.documentElement && doc.documentElement.dir) || "ltr";
    var root = el(doc, "div", "cns-ed-root");
    root.setAttribute("data-mission-lens", lensId);
    if (dir === "rtl" || dir === "ltr") root.setAttribute("dir", dir);
    container.appendChild(root);

    var inlineData = extractInlineOrFrontierData(ctx, lensId);
    if (inlineData) {
      renderBodyFn(doc, root, inlineData, ctx, tFn);
      return root;
    }

    function loadNow() {
      clearNode(root);
      root.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, loadingKey)));
      var fetcher = null;
      if (ctx && typeof ctx.fetchLens === "function") {
        fetcher = Promise.resolve().then(function () { return ctx.fetchLens(lensId); });
      } else if (typeof fetch === "function") {
        fetcher = fetch(resolveLensApiUrl(ctx, lensId), { credentials: "same-origin" }).then(function (res) {
          if (!res.ok) throw new Error("HTTP " + res.status);
          return res.json();
        });
      } else {
        clearNode(root);
        renderBodyFn(doc, root, { nodes: [], edges: [] }, ctx, tFn);
        return;
      }
      fetcher.then(function (payload) {
        clearNode(root);
        renderBodyFn(doc, root, payload && typeof payload === "object" ? payload : { nodes: [], edges: [] }, ctx, tFn);
      }).catch(function (err) {
        clearNode(root);
        var box = el(doc, "div", "cns-ed-error");
        box.appendChild(el(doc, "span", "", localize(tFn, errorKey, {
          err: err && err.message ? sanitizeText(err.message) : "error"
        })));
        var retry = el(doc, "button", "cns-ed-btn", localize(tFn, retryKey));
        retry.type = "button";
        retry.addEventListener("click", loadNow);
        box.appendChild(retry);
        root.appendChild(box);
      });
    }

    loadNow();
    return root;
  }

  /* -------------------------------------------------------------------------
   * Lens 1: Experiments & Optimization Trajectory (experiments-search)
   * ----------------------------------------------------------------------- */

  function renderExperimentsBody(doc, root, data, ctx, tFn) {
    var widget = ctx && ctx.widget ? ctx.widget : null;
    var nodes = Array.isArray(data.nodes) ? data.nodes.filter(function (n) { return n && typeof n === "object"; }) : [];
    var edges = Array.isArray(data.edges) ? data.edges.filter(function (e) { return e && typeof e === "object"; }) : [];

    var head = el(doc, "div", "cns-ed-header");
    var headLeft = el(doc, "div", "");
    headLeft.appendChild(el(doc, "h2", "cns-ed-title", localize(tFn, "mission.exp.title")));
    headLeft.appendChild(el(doc, "p", "cns-ed-subtitle", localize(tFn, "mission.exp.subtitle")));
    head.appendChild(headLeft);
    root.appendChild(head);

    if (!nodes.length) {
      var emptySec = el(doc, "section", "cns-ed-section");
      emptySec.setAttribute("data-empty-state", "true");
      emptySec.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.exp.empty")));
      root.appendChild(emptySec);
      return;
    }

    var enriched = nodes.map(function (node) {
      var m = parseNodeMetric(node);
      return {
        id: sanitizeText(node.node_id || node.id || ""),
        node: node,
        metric: m,
        outcome: m.keepDecision
      };
    });

    var direction = "min";
    var metricName = "";
    for (var i = 0; i < enriched.length; i++) {
      if (enriched[i].metric.name && !metricName) metricName = enriched[i].metric.name;
      if (enriched[i].node.metric && enriched[i].node.metric.metric_direction) {
        direction = enriched[i].metric.direction;
        break;
      }
    }

    var ordered = enriched.slice().sort(function (a, b) {
      if (a.metric.wave !== b.metric.wave) return a.metric.wave - b.metric.wave;
      var ta = sanitizeText(a.node.updated_at || "");
      var tb = sanitizeText(b.node.updated_at || "");
      if (ta !== tb) return ta.localeCompare(tb);
      var sa = finiteNum(a.node.seq) || 0;
      var sb = finiteNum(b.node.seq) || 0;
      if (sa !== sb) return sa - sb;
      return a.id.localeCompare(b.id);
    });

    var byId = {};
    for (var bi = 0; bi < enriched.length; bi++) {
      byId[enriched[bi].id] = enriched[bi];
    }

    // Aggregate KPIs
    var keptCount = 0;
    var discCount = 0;
    var bestVal = null;
    var bestItem = null;
    var baseCandidates = [];
    var hasArmOverlay = false;
    var armSet = {};
    for (var k = 0; k < ordered.length; k++) {
      var it = ordered[k];
      if (it.outcome === "keep" || it.outcome === "beam_keep") keptCount += 1;
      else if (it.outcome === "discard" || it.outcome === "backtracked") discCount += 1;
      if (it.metric.baseline !== null) baseCandidates.push(it.metric.baseline);
      if (it.metric.candidate !== null) {
        if (bestVal === null || isBetter(it.metric.candidate, bestVal, direction)) {
          bestVal = it.metric.candidate;
          bestItem = it;
        }
      }
      if (it.node.control_arm) {
        hasArmOverlay = true;
        armSet[sanitizeText(it.node.control_arm)] = true;
      }
    }
    var explicitBaseline = finiteNum(data.baseline);
    var baselineVal = explicitBaseline !== null
      ? explicitBaseline
      : (baseCandidates.length ? baseCandidates[0] : null);
    var parSeries = Array.isArray(data.par_series) ? data.par_series : [];
    if (parSeries.length) hasArmOverlay = true;

    var honesty = data.attempt_honesty && typeof data.attempt_honesty === "object"
      ? data.attempt_honesty
      : null;
    var hPassed = honesty ? (finiteNum(honesty.passed_attempts !== undefined ? honesty.passed_attempts : honesty.passed) || 0) : keptCount;
    var hTotal = honesty ? (finiteNum(honesty.total_attempts !== undefined ? honesty.total_attempts : honesty.total) || 0) : ordered.length;

    var kpiRow = el(doc, "div", "cns-ed-kpis");
    function addKpi(label, val, sub) {
      var card = el(doc, "div", "cns-ed-kpi");
      card.appendChild(el(doc, "div", "cns-ed-kpi-label", label));
      card.appendChild(el(doc, "div", "cns-ed-kpi-val", val));
      if (sub) card.appendChild(el(doc, "div", "cns-ed-kpi-sub", sub));
      kpiRow.appendChild(card);
    }
    var bestSub = (metricName ? metricName + " · " : "") +
      localize(tFn, direction === "max" ? "mission.exp.dir_max" : "mission.exp.dir_min");
    addKpi(localize(tFn, "mission.exp.kpi_best"), bestVal !== null ? fmtNum(bestVal) : "—", bestSub);
    addKpi(localize(tFn, "mission.exp.kpi_kept"), String(keptCount), bestItem ? bestItem.node.title || bestItem.id : "");
    addKpi(localize(tFn, "mission.exp.kpi_discarded"), String(discCount), "");
    addKpi(localize(tFn, "mission.exp.kpi_honesty"), hPassed + " / " + hTotal, "");
    root.appendChild(kpiRow);

    var state = {
      selectedId: ordered[0].id,
      outcomeFilter: "all",
      showOverlay: hasArmOverlay,
      chartZoom: 1,
      treeZoom: 1
    };

    var inspectorBox = el(doc, "aside", "cns-ed-inspector");
    inspectorBox.setAttribute("aria-live", "polite");
    var nodeCardsById = {};

    function updateInspector(itemId) {
      var item = byId[itemId];
      if (!item) {
        clearNode(inspectorBox);
        inspectorBox.appendChild(el(doc, "h3", "cns-ed-inspector-title", localize(tFn, "mission.exp.inspector_title")));
        inspectorBox.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.exp.inspector_empty")));
        return;
      }
      state.selectedId = item.id;
      var cardKeys = Object.keys(nodeCardsById);
      for (var c = 0; c < cardKeys.length; c++) {
        var cid = cardKeys[c];
        nodeCardsById[cid].classList.toggle("is-selected", cid === item.id);
      }

      clearNode(inspectorBox);
      inspectorBox.appendChild(el(doc, "h3", "cns-ed-inspector-title", localize(tFn, "mission.exp.inspector_title")));
      var topMeta = el(doc, "div", "cns-ed-meta");
      var outBadge = el(doc, "span", "cns-ed-badge cns-ed-badge-" + item.outcome, localize(tFn, "mission.exp.outcome_" + item.outcome));
      topMeta.appendChild(outBadge);
      topMeta.appendChild(makeEpistemicBadge(doc, tFn, item.node.epistemic_mark || "claim"));
      topMeta.appendChild(el(doc, "span", "cns-ed-badge", localize(tFn, "mission.exp.wave_label", { wave: item.metric.wave })));
      inspectorBox.appendChild(topMeta);

      inspectorBox.appendChild(el(doc, "div", "cns-ed-node-title", item.node.title || item.id));
      inspectorBox.appendChild(el(doc, "div", "cns-ed-mono", item.id));

      var kv = el(doc, "div", "cns-ed-kv");
      if (item.metric.baseline !== null) addKvRow(doc, kv, localize(tFn, "mission.exp.field_baseline"), fmtNum(item.metric.baseline), "cns-ed-mono");
      if (item.metric.candidate !== null) addKvRow(doc, kv, localize(tFn, "mission.exp.field_candidate"), fmtNum(item.metric.candidate), "cns-ed-mono");
      if (item.metric.delta !== null) {
        var deltaSign = item.metric.delta > 0 ? "+" : "";
        addKvRow(doc, kv, localize(tFn, "mission.exp.field_delta"), deltaSign + fmtNum(item.metric.delta), "cns-ed-mono");
      }
      if (item.metric.platform) addKvRow(doc, kv, localize(tFn, "mission.exp.field_platform"), item.metric.platform, "cns-ed-mono");
      addKvRow(doc, kv, localize(tFn, "mission.exp.field_attempts"), buildAttemptHonestyText(tFn, item.node.attempts));
      if (Array.isArray(item.node.models_tried) && item.node.models_tried.length) {
        addKvRow(doc, kv, localize(tFn, "mission.exp.field_models"), item.node.models_tried.map(sanitizeText).join(", "));
      }
      if (item.node.control_arm) {
        addKvRow(doc, kv, localize(tFn, "mission.exp.field_arm"), localize(tFn, "mission.exp.arm_" + sanitizeText(item.node.control_arm).toLowerCase()));
      }
      inspectorBox.appendChild(kv);

      var failNotes = [];
      if (item.node.error_signature) failNotes.push(sanitizeText(item.node.error_signature));
      if (Array.isArray(item.node.negative_memory)) {
        for (var nm = 0; nm < item.node.negative_memory.length; nm++) {
          var noteTxt = sanitizeText(item.node.negative_memory[nm]);
          if (noteTxt && failNotes.indexOf(noteTxt) === -1) failNotes.push(noteTxt);
        }
      }
      if (failNotes.length) {
        var noteBox = el(doc, "div", "cns-ed-note");
        noteBox.appendChild(el(doc, "strong", "", localize(tFn, "mission.exp.field_failure") + ": "));
        noteBox.appendChild(doc.createTextNode(failNotes.join(" · ")));
        inspectorBox.appendChild(noteBox);
      }

      var actions = el(doc, "div", "cns-ed-actions");
      var cardBtn = makeOpenCardButton(doc, tFn, item.node.epic, item.node.card_id, ctx, "mission.exp.open_card");
      if (cardBtn) actions.appendChild(cardBtn);
      var runHref = item.node.href || (item.node.meta && item.node.meta.run_url) || "";
      var runLnk = makeLink(doc, runHref, localize(tFn, "mission.exp.open_run"), widget);
      if (runLnk) actions.appendChild(runLnk);
      if (actions.childNodes.length) inspectorBox.appendChild(actions);
    }

    // Section 1: Frontier Metric-Climb Chart (uses compact trajectory_envelope when available)
    var env = data.trajectory_envelope && typeof data.trajectory_envelope === "object" && Array.isArray(data.trajectory_envelope.points) && data.trajectory_envelope.points.length
      ? data.trajectory_envelope
      : null;
    if (env) {
      if (env.direction === "max" || env.direction === "min") direction = env.direction;
      if (finiteNum(env.baseline) !== null && baselineVal === null) baselineVal = finiteNum(env.baseline);
    }

    var chartSec = el(doc, "section", "cns-ed-section");
    var chartHead = el(doc, "div", "cns-ed-section-head");
    chartHead.appendChild(el(doc, "h3", "cns-ed-section-title", localize(tFn, "mission.exp.chart_title")));
    var chartCtrls = el(doc, "div", "cns-ed-controls");
    if (hasArmOverlay) {
      var overlayBtn = el(doc, "button", "cns-ed-chip", localize(tFn, "mission.exp.chart_overlay_toggle"));
      overlayBtn.type = "button";
      overlayBtn.setAttribute("aria-pressed", state.showOverlay ? "true" : "false");
      overlayBtn.addEventListener("click", function () {
        state.showOverlay = !state.showOverlay;
        overlayBtn.setAttribute("aria-pressed", state.showOverlay ? "true" : "false");
        drawChart();
      });
      chartCtrls.appendChild(overlayBtn);
    }
    var czOut = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_out"));
    czOut.type = "button";
    var czFit = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_fit"));
    czFit.type = "button";
    var czIn = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_in"));
    czIn.type = "button";
    czOut.addEventListener("click", function () { state.chartZoom = Math.max(1, Number((state.chartZoom / 1.35).toFixed(2))); drawChart(); });
    czFit.addEventListener("click", function () { state.chartZoom = 1; drawChart(); });
    czIn.addEventListener("click", function () { state.chartZoom = Math.min(4, Number((state.chartZoom * 1.35).toFixed(2))); drawChart(); });
    chartCtrls.appendChild(czOut);
    chartCtrls.appendChild(czFit);
    chartCtrls.appendChild(czIn);
    chartHead.appendChild(chartCtrls);
    chartSec.appendChild(chartHead);
    if (env && finiteNum(env.total_trials) > ordered.length) {
      chartSec.appendChild(el(doc, "div", "cns-ed-subtitle", localize(tFn, "mission.exp.envelope_note", {
        shown: env.points.length,
        total: finiteNum(env.total_trials)
      })));
    }
    var chartHost = el(doc, "div", "cns-ed-tree-wrap");
    chartSec.appendChild(chartHost);

    var chartPoints = env
      ? env.points.map(function (pt, idx) {
          var pid = sanitizeText(pt.node_id || ("env-" + idx));
          return {
            id: pid,
            node: byId[pid] ? byId[pid].node : {
              node_id: pid,
              title: sanitizeText(pt.title || ("Wave " + pt.wave)),
              epistemic_mark: pt.epistemic_mark || "claim",
              metric: { candidate_value: pt.value, wave: pt.wave, keep_decision: pt.status }
            },
            metric: {
              candidate: finiteNum(pt.value),
              wave: finiteNum(pt.wave) || 0,
              keepDecision: sanitizeText(pt.status || "keep")
            },
            outcome: sanitizeText(pt.status || "keep")
          };
        }).filter(function (it) { return it.metric.candidate !== null; })
      : ordered.filter(function (it) { return it.metric.candidate !== null; });

    function drawChart() {
      clearNode(chartHost);
      if (!chartPoints.length) {
        chartHost.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.exp.chart_empty")));
        return;
      }
      var width = 760;
      var height = 240;
      var padL = 56;
      var padR = 24;
      var padT = 22;
      var padB = 34;
      var allVals = [];
      for (var i = 0; i < chartPoints.length; i++) allVals.push(chartPoints[i].metric.candidate);
      if (baselineVal !== null) allVals.push(baselineVal);
      if (state.showOverlay && parSeries.length) {
        for (var p = 0; p < parSeries.length; p++) {
          var pv = finiteNum(typeof parSeries[p] === "number" ? parSeries[p] : parSeries[p].value);
          if (pv !== null) allVals.push(pv);
        }
      }
      var minV = Math.min.apply(null, allVals);
      var maxV = Math.max.apply(null, allVals);
      var span = maxV - minV || 1;
      function mapX(idx, len) {
        return len <= 1 ? width / 2 : padL + (idx / (len - 1)) * (width - padL - padR);
      }
      function mapY(v) {
        return height - padB - ((v - minV) / span) * (height - padT - padB);
      }

      var svg = svgEl(doc, "svg", {
        viewBox: "0 0 " + width + " " + height,
        "class": "cns-ed-chart-svg",
        role: "img",
        "aria-label": localize(tFn, "mission.exp.chart_title")
      });
      if (state.chartZoom > 1) {
        svg.style.width = Math.round(state.chartZoom * 100) + "%";
        svg.style.minWidth = Math.round(width * state.chartZoom) + "px";
      }

      // Horizontal guide gridlines (3 lines: max, mid, min)
      var gridVals = [maxV, (minV + maxV) / 2, minV];
      for (var g = 0; g < gridVals.length; g++) {
        var gy = mapY(gridVals[g]);
        svg.appendChild(svgEl(doc, "line", {
          x1: padL,
          y1: gy.toFixed(1),
          x2: width - padR,
          y2: gy.toFixed(1),
          stroke: "var(--border, #dce3ee)",
          "stroke-width": "1"
        }));
        var glbl = svgEl(doc, "text", {
          x: padL - 6,
          y: (gy + 3).toFixed(1),
          "text-anchor": "end",
          fill: "var(--text-muted, #64748b)",
          "font-size": "10"
        });
        glbl.textContent = fmtNum(gridVals[g]);
        svg.appendChild(glbl);
      }

      // Axis caption
      var axisTxt = svgEl(doc, "text", {
        x: ((padL + width - padR) / 2).toFixed(1),
        y: height - 8,
        "text-anchor": "middle",
        fill: "var(--text-muted, #64748b)",
        "font-size": "10.5"
      });
      axisTxt.textContent = localize(tFn, "mission.exp.chart_axis_step");
      svg.appendChild(axisTxt);

      // Baseline horizontal line
      if (baselineVal !== null) {
        var by = mapY(baselineVal);
        svg.appendChild(svgEl(doc, "line", {
          x1: padL,
          y1: by.toFixed(1),
          x2: width - padR,
          y2: by.toFixed(1),
          stroke: "var(--text-muted, #64748b)",
          "stroke-dasharray": "5,4",
          "stroke-width": "1.3"
        }));
      }

      // Optional Par Bot series overlay
      if (state.showOverlay && parSeries.length >= 2) {
        var parPts = [];
        for (var ps = 0; ps < parSeries.length; ps++) {
          var pp = finiteNum(typeof parSeries[ps] === "number" ? parSeries[ps] : parSeries[ps].value);
          if (pp !== null) {
            parPts.push(mapX(ps, parSeries.length).toFixed(1) + "," + mapY(pp).toFixed(1));
          }
        }
        if (parPts.length >= 2) {
          svg.appendChild(svgEl(doc, "polyline", {
            points: parPts.join(" "),
            fill: "none",
            stroke: "var(--purple, #7c3aed)",
            "stroke-dasharray": "4,3",
            "stroke-width": "1.8",
            "data-series": "par-bot"
          }));
        }
      }

      // Optional Control-Arm per-node trend overlays
      if (state.showOverlay) {
        var armNames = Object.keys(armSet);
        for (var ai = 0; ai < armNames.length; ai++) {
          var armName = armNames[ai];
          var armPts = [];
          for (var ap = 0; ap < chartPoints.length; ap++) {
            if (sanitizeText(chartPoints[ap].node.control_arm) === armName) {
              armPts.push(mapX(ap, chartPoints.length).toFixed(1) + "," + mapY(chartPoints[ap].metric.candidate).toFixed(1));
            }
          }
          if (armPts.length >= 2) {
            svg.appendChild(svgEl(doc, "polyline", {
              points: armPts.join(" "),
              fill: "none",
              stroke: ARM_COLORS[armName] || "var(--purple, #7c3aed)",
              "stroke-dasharray": "3,3",
              "stroke-width": "1.5",
              "data-control-arm": armName
            }));
          }
        }
      }

      // Best-so-far frontier progression polyline + area
      var bestSoFar = chartPoints[0].metric.candidate;
      var frontierPts = [];
      var newBestIndices = {};
      newBestIndices[0] = (chartPoints[0].outcome === "keep" || chartPoints[0].outcome === "beam_keep");
      for (var j = 0; j < chartPoints.length; j++) {
        var cv = chartPoints[j].metric.candidate;
        if (j === 0 || isBetter(cv, bestSoFar, direction)) {
          bestSoFar = cv;
          if (chartPoints[j].outcome === "keep" || chartPoints[j].outcome === "beam_keep") {
            newBestIndices[j] = true;
          }
        }
        frontierPts.push(mapX(j, chartPoints.length).toFixed(1) + "," + mapY(bestSoFar).toFixed(1));
      }
      if (frontierPts.length >= 2) {
        var areaPts = frontierPts.slice();
        areaPts.push(mapX(chartPoints.length - 1, chartPoints.length).toFixed(1) + "," + (height - padB).toFixed(1));
        areaPts.push(mapX(0, chartPoints.length).toFixed(1) + "," + (height - padB).toFixed(1));
        svg.appendChild(svgEl(doc, "polygon", {
          points: areaPts.join(" "),
          fill: "var(--accent, #2563eb)",
          "fill-opacity": "0.10"
        }));
        svg.appendChild(svgEl(doc, "polyline", {
          points: frontierPts.join(" "),
          fill: "none",
          stroke: "var(--accent, #2563eb)",
          "stroke-width": "2.4",
          "stroke-linejoin": "round",
          "data-series": "frontier"
        }));
      }

      // Individual candidate dots with hover & click inspector updates
      for (var ptIdx = 0; ptIdx < chartPoints.length; ptIdx++) {
        (function (item, idx) {
          var cx = mapX(idx, chartPoints.length);
          var cy = mapY(item.metric.candidate);
          var isKeptBest = Boolean(newBestIndices[idx]);
          if (isKeptBest) {
            svg.appendChild(svgEl(doc, "circle", {
              cx: cx.toFixed(1),
              cy: cy.toFixed(1),
              r: "8",
              fill: "none",
              stroke: OUTCOME_COLORS[item.outcome] || "var(--ok, #16a34a)",
              "stroke-width": "1.6",
              "data-marker": "kept-baseline"
            }));
          }
          var circ = svgEl(doc, "circle", {
            cx: cx.toFixed(1),
            cy: cy.toFixed(1),
            r: isKeptBest ? "4.8" : "4",
            fill: OUTCOME_COLORS[item.outcome] || "var(--accent, #2563eb)",
            stroke: "var(--bg-surface, #ffffff)",
            "stroke-width": "1.2",
            "class": "cns-ed-chart-point",
            "data-node-id": item.id,
            "data-outcome": item.outcome,
            tabindex: "0",
            role: "button"
          });
          var tip = svgEl(doc, "title", {});
          tip.textContent = (item.node.title || item.id) + " · " + fmtNum(item.metric.candidate) + " (" + item.outcome + ")";
          circ.appendChild(tip);
          circ.addEventListener("mouseenter", function () { updateInspector(item.id); });
          circ.addEventListener("focus", function () { updateInspector(item.id); });
          circ.addEventListener("click", function () { updateInspector(item.id); });
          svg.appendChild(circ);
        })(chartPoints[ptIdx], ptIdx);
      }

      chartHost.appendChild(svg);

      var legend = el(doc, "div", "cns-ed-legend");
      var frontItem = el(doc, "span", "cns-ed-legend-item");
      var fDot = el(doc, "span", "cns-ed-dot");
      fDot.style.backgroundColor = "var(--accent, #2563eb)";
      frontItem.appendChild(fDot);
      frontItem.appendChild(el(doc, "span", "", localize(tFn, "mission.exp.chart_frontier")));
      legend.appendChild(frontItem);
      if (baselineVal !== null) {
        legend.appendChild(el(doc, "span", "cns-ed-mono", localize(tFn, "mission.exp.chart_baseline") + ": " + fmtNum(baselineVal)));
      }
      if (state.showOverlay && parSeries.length) {
        legend.appendChild(el(doc, "span", "", localize(tFn, "mission.exp.chart_overlay_par")));
      }
      for (var oc = 0; oc < OUTCOME_ORDER.length; oc++) {
        var oKey = OUTCOME_ORDER[oc];
        var oi = el(doc, "span", "cns-ed-legend-item");
        var odot = el(doc, "span", "cns-ed-dot");
        odot.style.backgroundColor = OUTCOME_COLORS[oKey];
        oi.appendChild(odot);
        oi.appendChild(el(doc, "span", "", localize(tFn, "mission.exp.outcome_" + oKey)));
        legend.appendChild(oi);
      }
      chartHost.appendChild(legend);
    }

    chartSec.appendChild(el(doc, "p", "cns-ed-subtitle", localize(tFn, "mission.exp.tree_hint")));
    root.appendChild(chartSec);

    // Section 2: Branching Mutation Search Tree + Inspector
    var treeSec = el(doc, "section", "cns-ed-section");
    var treeHead = el(doc, "div", "cns-ed-section-head");
    treeHead.appendChild(el(doc, "h3", "cns-ed-section-title", localize(tFn, "mission.exp.tree_title")));

    var filterBar = el(doc, "div", "cns-ed-controls");
    var filterOptions = ["all"].concat(OUTCOME_ORDER);
    var filterBtns = [];
    for (var fo = 0; fo < filterOptions.length; fo++) {
      (function (optKey) {
        var btn = el(
          doc,
          "button",
          "cns-ed-chip",
          optKey === "all" ? localize(tFn, "mission.exp.filter_all") : localize(tFn, "mission.exp.outcome_" + optKey)
        );
        btn.type = "button";
        btn.setAttribute("data-outcome-filter", optKey);
        btn.setAttribute("aria-pressed", optKey === state.outcomeFilter ? "true" : "false");
        btn.addEventListener("click", function () {
          state.outcomeFilter = optKey;
          for (var x = 0; x < filterBtns.length; x++) {
            filterBtns[x].btn.setAttribute("aria-pressed", filterBtns[x].key === optKey ? "true" : "false");
          }
          drawTree();
        });
        filterBtns.push({ key: optKey, btn: btn });
        filterBar.appendChild(btn);
      })(filterOptions[fo]);
    }
    var tzOut = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_out"));
    tzOut.type = "button";
    var tzFit = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_fit"));
    tzFit.type = "button";
    var tzIn = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.exp.zoom_in"));
    tzIn.type = "button";
    tzOut.addEventListener("click", function () { state.treeZoom = Math.max(0.6, Number((state.treeZoom / 1.25).toFixed(2))); drawTree(); });
    tzFit.addEventListener("click", function () { state.treeZoom = 1; drawTree(); });
    tzIn.addEventListener("click", function () { state.treeZoom = Math.min(3.5, Number((state.treeZoom * 1.25).toFixed(2))); drawTree(); });
    filterBar.appendChild(tzOut);
    filterBar.appendChild(tzFit);
    filterBar.appendChild(tzIn);
    treeHead.appendChild(filterBar);
    treeSec.appendChild(treeHead);

    var split = el(doc, "div", "cns-ed-split");
    var treeHost = el(doc, "div", "cns-ed-tree-wrap");
    split.appendChild(treeHost);
    split.appendChild(inspectorBox);
    treeSec.appendChild(split);
    root.appendChild(treeSec);

    // Collect parent -> child mutation edges safely
    var branchEdges = [];
    var seenEdge = {};
    function pushBranchEdge(fromId, toId) {
      if (!fromId || !toId || fromId === toId || !byId[fromId] || !byId[toId]) return;
      var ek = fromId + "->" + toId;
      if (seenEdge[ek]) return;
      seenEdge[ek] = true;
      branchEdges.push({ from: fromId, to: toId, outcome: byId[toId].outcome });
    }
    for (var ni = 0; ni < ordered.length; ni++) {
      var nd = ordered[ni];
      var parents = Array.isArray(nd.node.parents) ? nd.node.parents : [];
      for (var pi = 0; pi < parents.length; pi++) pushBranchEdge(sanitizeText(parents[pi]), nd.id);
    }
    for (var ei = 0; ei < edges.length; ei++) {
      pushBranchEdge(sanitizeText(edges[ei].from), sanitizeText(edges[ei].to));
    }

    function drawTree() {
      clearNode(treeHost);
      nodeCardsById = {};
      var visible = ordered.filter(function (it) {
        return state.outcomeFilter === "all" || it.outcome === state.outcomeFilter;
      });
      if (!visible.length) {
        treeHost.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.exp.tree_empty")));
        return;
      }

      // Group visible nodes by wave / depth
      var waveMap = {};
      var visibleSet = {};
      for (var v = 0; v < visible.length; v++) {
        var vi = visible[v];
        visibleSet[vi.id] = true;
        var w = vi.metric.wave;
        if (!waveMap[w]) waveMap[w] = [];
        waveMap[w].push(vi);
      }
      var waveKeys = Object.keys(waveMap).map(Number).sort(function (a, b) { return a - b; });

      // Compact SVG branch topology preview
      var svgW = Math.max(560, waveKeys.length * 150);
      var maxRows = 1;
      for (var wk = 0; wk < waveKeys.length; wk++) {
        if (waveMap[waveKeys[wk]].length > maxRows) maxRows = waveMap[waveKeys[wk]].length;
      }
      var svgH = Math.max(150, Math.min(340, maxRows * 46 + 44));
      var posById = {};
      var svg = svgEl(doc, "svg", {
        viewBox: "0 0 " + svgW + " " + svgH,
        "class": "cns-ed-tree-svg",
        role: "img",
        "aria-label": localize(tFn, "mission.exp.tree_title")
      });
      if (state.treeZoom !== 1) {
        svg.style.minWidth = Math.round(svgW * state.treeZoom) + "px";
        svg.style.height = Math.round(svgH * state.treeZoom) + "px";
      }
      for (var col = 0; col < waveKeys.length; col++) {
        var grp = waveMap[waveKeys[col]];
        var cx = waveKeys.length === 1 ? svgW / 2 : 72 + (col / (waveKeys.length - 1)) * (svgW - 144);
        var wlbl = svgEl(doc, "text", {
          x: cx.toFixed(1),
          y: 16,
          "text-anchor": "middle",
          fill: "var(--text-muted, #64748b)",
          "font-size": "10.5",
          "font-weight": "600"
        });
        wlbl.textContent = localize(tFn, "mission.exp.wave_label", { wave: waveKeys[col] });
        svg.appendChild(wlbl);
        for (var r = 0; r < grp.length; r++) {
          var cy = grp.length === 1 ? (svgH + 18) / 2 : 38 + (r / (grp.length - 1)) * (svgH - 64);
          posById[grp[r].id] = { x: cx, y: cy, item: grp[r] };
        }
      }
      for (var be = 0; be < branchEdges.length; be++) {
        var ed = branchEdges[be];
        if (!visibleSet[ed.from] || !visibleSet[ed.to]) continue;
        var p1 = posById[ed.from];
        var p2 = posById[ed.to];
        if (!p1 || !p2) continue;
        var midX = ((p1.x + p2.x) / 2).toFixed(1);
        svg.appendChild(svgEl(doc, "path", {
          d: "M " + p1.x.toFixed(1) + " " + p1.y.toFixed(1) + " C " + midX + " " + p1.y.toFixed(1) + ", " + midX + " " + p2.y.toFixed(1) + ", " + p2.x.toFixed(1) + " " + p2.y.toFixed(1),
          fill: "none",
          stroke: OUTCOME_COLORS[ed.outcome] || "var(--border-strong, #cbd5e1)",
          "stroke-width": ed.outcome === "keep" || ed.outcome === "beam_keep" ? "2.2" : "1.5",
          "stroke-dasharray": ed.outcome === "discard" ? "4,3" : "",
          "data-branch-outcome": ed.outcome
        }));
      }
      var pKeys = Object.keys(posById);
      for (var pk = 0; pk < pKeys.length; pk++) {
        (function (entry) {
          var colStr = OUTCOME_COLORS[entry.item.outcome] || "var(--accent, #2563eb)";
          if (isTrialNodeLive(entry.item.node)) {
            svg.appendChild(svgEl(doc, "circle", {
              cx: entry.x.toFixed(1),
              cy: entry.y.toFixed(1),
              r: "7",
              "class": "cns-ed-live-ring",
              "aria-hidden": "true"
            }));
          }
          var nodeDot = svgEl(doc, "circle", {
            cx: entry.x.toFixed(1),
            cy: entry.y.toFixed(1),
            r: entry.item.outcome === "keep" ? "7" : "5.5",
            fill: colStr,
            stroke: "var(--bg-surface, #ffffff)",
            "stroke-width": "1.5",
            "class": "cns-ed-chart-point",
            "data-tree-node": entry.item.id
          });
          var tip = svgEl(doc, "title", {});
          tip.textContent = (entry.item.node.title || entry.item.id) + " (" + entry.item.outcome + ")";
          nodeDot.appendChild(tip);
          nodeDot.addEventListener("mouseenter", function () { updateInspector(entry.item.id); });
          nodeDot.addEventListener("click", function () { updateInspector(entry.item.id); });
          svg.appendChild(nodeDot);
        })(posById[pKeys[pk]]);
      }
      treeHost.appendChild(svg);

      // Accessible wave columns of interactive mutation cards
      var waveGrid = el(doc, "div", "cns-ed-wave-grid");
      waveGrid.style.marginTop = "10px";
      for (var wg = 0; wg < waveKeys.length; wg++) {
        var wkVal = waveKeys[wg];
        var colBox = el(doc, "div", "cns-ed-wave-col");
        colBox.appendChild(el(doc, "div", "cns-ed-wave-hdr", localize(tFn, "mission.exp.wave_label", { wave: wkVal })));
        var groupItems = waveMap[wkVal];
        for (var gi = 0; gi < groupItems.length; gi++) {
          (function (item) {
            var isTrialLive = isTrialNodeLive(item.node);
            var btn = el(doc, "button", "cns-ed-node-card" + (isTrialLive ? " is-live" : ""));
            btn.type = "button";
            btn.setAttribute("data-node-id", item.id);
            btn.setAttribute("data-outcome", item.outcome);
            if (isTrialLive) btn.setAttribute("data-live-active", "true");
            btn.classList.toggle("is-selected", item.id === state.selectedId);
            var titleWrap = el(doc, "div", isTrialLive ? "cns-ed-node-title cns-ed-live-title" : "cns-ed-node-title");
            if (isTrialLive) {
              var tLiveDot = el(doc, "span", "cns-ed-live-dot");
              tLiveDot.setAttribute("aria-hidden", "true");
              titleWrap.appendChild(tLiveDot);
            }
            titleWrap.appendChild(doc.createTextNode(sanitizeText(item.node.title || item.id)));
            btn.appendChild(titleWrap);
            var mRow = el(doc, "div", "cns-ed-meta");
            mRow.appendChild(el(doc, "span", "cns-ed-badge cns-ed-badge-" + item.outcome, localize(tFn, "mission.exp.outcome_" + item.outcome)));
            if (item.metric.delta !== null) {
              var sign = item.metric.delta > 0 ? "+" : "";
              mRow.appendChild(el(doc, "span", "cns-ed-mono", sign + fmtNum(item.metric.delta)));
            }
            if (item.metric.platform) {
              mRow.appendChild(el(doc, "span", "cns-ed-mono", item.metric.platform));
            }
            btn.appendChild(mRow);
            btn.addEventListener("mouseenter", function () { updateInspector(item.id); });
            btn.addEventListener("focus", function () { updateInspector(item.id); });
            btn.addEventListener("click", function () { updateInspector(item.id); });
            nodeCardsById[item.id] = btn;
            colBox.appendChild(btn);
          })(groupItems[gi]);
        }
        waveGrid.appendChild(colBox);
      }
      treeHost.appendChild(waveGrid);
    }

    drawChart();
    drawTree();
    updateInspector(state.selectedId);
  }

  function renderExperimentsLens(container, ctx) {
    return renderAsyncShell(
      container,
      ctx,
      EXP_LENS_ID,
      "mission.exp.loading",
      "mission.exp.load_error",
      "mission.exp.retry",
      renderExperimentsBody
    );
  }

  /* -------------------------------------------------------------------------
   * Lens 2: Dialectical Reasoning & Strategy Tree + Epistemic Feed
   * ----------------------------------------------------------------------- */

  function classifyDialecticLane(node, supersededTargets) {
    var meta = node && node.meta && typeof node.meta === "object" ? node.meta : {};
    var kind = sanitizeText(meta.kind || "").trim().toLowerCase();
    var act = sanitizeText(meta.act || "").trim().toLowerCase();
    var derived = sanitizeText(meta.derived_state || "").trim().toLowerCase();
    var nid = sanitizeText((node && (node.node_id || node.id)) || "");
    var title = sanitizeText((node && node.title) || "");
    if (derived === "superseded" || supersededTargets[nid]) return "superseded";
    if (kind === "decision" || node.domain === "dialectic" || /(?:^|[/:])(?:DEC-|D-\d{8})/i.test(nid) || /^DEC-\d+/i.test(title)) {
      return "decisions";
    }
    if (kind === "question" || act === "question" || /\?\s*$/.test(title)) return "questions";
    if (kind === "card" || kind === "lemma" || kind === "finding" || kind === "refutation" || kind === "evidence") {
      return "evidence";
    }
    return "hypotheses";
  }

  function inferReasoningAct(node) {
    var meta = node && node.meta && typeof node.meta === "object" ? node.meta : {};
    var raw = sanitizeText(meta.act || meta.reasoning_act || "").trim().toLowerCase();
    if (REASONING_ACTS.indexOf(raw) !== -1) return raw;
    var kind = sanitizeText(meta.kind || "").trim().toLowerCase();
    var derived = sanitizeText(meta.derived_state || "").trim().toLowerCase();
    var st = sanitizeText((node && node.state) || "").trim().toLowerCase();
    var title = sanitizeText((node && node.title) || "");
    if (derived === "refuted" || kind === "refutation") return "refutation";
    if (kind === "question" || /\?\s*$/.test(title)) return "question";
    if (st === "stuck" || kind === "stuck") return "stuck";
    if (kind === "lemma") return "lemma";
    if (kind === "synthesis") return "synthesis";
    if (kind === "plan") return "plan";
    if (kind === "decision" || kind === "answer" || st === "solved") return "answer";
    return "finding";
  }

  function parseTimestampScore(raw, seq) {
    if (raw) {
      var parsed = Date.parse(String(raw));
      if (Number.isFinite(parsed)) return parsed;
    }
    return finiteNum(seq) || 0;
  }

  function renderDialecticalBody(doc, root, data, ctx, tFn) {
    var widget = ctx && ctx.widget ? ctx.widget : null;
    var nodes = Array.isArray(data.nodes) ? data.nodes.filter(function (n) { return n && typeof n === "object"; }) : [];
    var rawEdges = Array.isArray(data.edges) ? data.edges.filter(function (e) { return e && typeof e === "object"; }) : [];
    var rawFeed = Array.isArray(data.feed)
      ? data.feed
      : (Array.isArray(data.entries) ? data.entries : (Array.isArray(data.panel_entries) ? data.panel_entries : null));

    var head = el(doc, "div", "cns-ed-header");
    var headLeft = el(doc, "div", "");
    headLeft.appendChild(el(doc, "h2", "cns-ed-title", localize(tFn, "mission.dialectic.title")));
    headLeft.appendChild(el(doc, "p", "cns-ed-subtitle", localize(tFn, "mission.dialectic.subtitle")));
    head.appendChild(headLeft);
    root.appendChild(head);

    if (!nodes.length && (!rawFeed || !rawFeed.length)) {
      var emptySec = el(doc, "section", "cns-ed-section");
      emptySec.setAttribute("data-empty-state", "true");
      emptySec.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.dialectic.empty")));
      root.appendChild(emptySec);
      return;
    }

    var nodeById = {};
    for (var i = 0; i < nodes.length; i++) {
      var nid = sanitizeText(nodes[i].node_id || nodes[i].id || "");
      if (nid) nodeById[nid] = nodes[i];
    }

    // Deduplicate edges from both data.edges and node.relations
    var edges = [];
    var seenEdge = {};
    function pushEdge(fromId, toId, rel) {
      var f = sanitizeText(fromId).trim();
      var t = sanitizeText(toId).trim();
      var r = sanitizeText(rel || "supports").trim().toLowerCase();
      if (!f || !t || f === t) return;
      var k = f + "|" + r + "|" + t;
      if (seenEdge[k]) return;
      seenEdge[k] = true;
      edges.push({ from: f, to: t, rel: r });
    }
    for (var ei = 0; ei < rawEdges.length; ei++) {
      pushEdge(rawEdges[ei].from, rawEdges[ei].to, rawEdges[ei].rel || rawEdges[ei].type);
    }
    for (var ni = 0; ni < nodes.length; ni++) {
      var srcId = sanitizeText(nodes[ni].node_id || nodes[ni].id || "");
      var rels = Array.isArray(nodes[ni].relations) ? nodes[ni].relations : [];
      for (var ri = 0; ri < rels.length; ri++) {
        if (rels[ri]) pushEdge(srcId, rels[ri].target || rels[ri].to, rels[ri].type || rels[ri].rel);
      }
    }

    var supersededTargets = {};
    var incomingByNode = {};
    var outgoingByNode = {};
    for (var eIdx = 0; eIdx < edges.length; eIdx++) {
      var ed = edges[eIdx];
      if (!incomingByNode[ed.to]) incomingByNode[ed.to] = [];
      incomingByNode[ed.to].push(ed);
      if (!outgoingByNode[ed.from]) outgoingByNode[ed.from] = [];
      outgoingByNode[ed.from].push(ed);
      if (ed.rel === "supersedes") supersededTargets[ed.to] = true;
    }

    var laneOrder = ["questions", "hypotheses", "evidence", "superseded", "decisions"];
    var laneBuckets = { questions: [], hypotheses: [], evidence: [], superseded: [], decisions: [] };
    var contestedCount = 0;
    for (var lIdx = 0; lIdx < nodes.length; lIdx++) {
      var curNode = nodes[lIdx];
      var lane = classifyDialecticLane(curNode, supersededTargets);
      laneBuckets[lane].push(curNode);
      var meta = curNode.meta && typeof curNode.meta === "object" ? curNode.meta : {};
      var dst = sanitizeText(meta.derived_state || "").toLowerCase();
      if (dst === "refuted" || dst === "contested" || curNode.state === "backtracked") contestedCount += 1;
    }

    // Build normalized Epistemic Feed entries
    var feedEntries = [];
    if (rawFeed && rawFeed.length) {
      for (var fi = 0; fi < rawFeed.length; fi++) {
        var fe = rawFeed[fi] || {};
        var feAct = sanitizeText(fe.act || fe.kind || "finding").trim().toLowerCase();
        if (REASONING_ACTS.indexOf(feAct) === -1) feAct = "finding";
        feedEntries.push({
          id: sanitizeText(fe.id || fe.node_id || ("feed-" + fi)),
          act: feAct,
          title: sanitizeText(fe.title || fe.id || ""),
          body: sanitizeText(fe.body || fe.summary || ""),
          author: sanitizeText(fe.author || ""),
          created_at: sanitizeText(fe.created_at || fe.updated_at || ""),
          seq: finiteNum(fe.seq) || fi,
          epistemic_mark: sanitizeText(fe.epistemic_mark || "claim").toLowerCase(),
          stance: sanitizeText(fe.stance || "").toLowerCase(),
          cites: Array.isArray(fe.cites) ? fe.cites.map(sanitizeText).filter(Boolean) : [],
          cited_by_count: finiteNum(fe.cited_by_count),
          replies: Array.isArray(fe.replies) ? fe.replies : [],
          epic: sanitizeText(fe.epic || ""),
          card_id: sanitizeText(fe.card_id || ""),
          decision_id: sanitizeText(fe.decision_id || ""),
          href: sanitizeText(fe.href || "")
        });
      }
    } else {
      for (var sn = 0; sn < nodes.length; sn++) {
        var sNode = nodes[sn];
        var sId = sanitizeText(sNode.node_id || sNode.id || "");
        var sMeta = sNode.meta && typeof sNode.meta === "object" ? sNode.meta : {};
        var sKind = sanitizeText(sMeta.kind || "").toLowerCase();
        var sOut = outgoingByNode[sId] || [];
        var sIn = incomingByNode[sId] || [];
        var cites = [];
        var stance = "";
        for (var so = 0; so < sOut.length; so++) {
          if (cites.indexOf(sOut[so].to) === -1) cites.push(sOut[so].to);
          if (!stance && (sOut[so].rel === "refutes" || sOut[so].rel === "contradicts")) stance = "disputes";
          else if (!stance && (sOut[so].rel === "supports" || sOut[so].rel === "derives_from")) stance = "supports";
        }
        var replies = [];
        for (var si = 0; si < sIn.length; si++) {
          var inEdge = sIn[si];
          var srcNode = nodeById[inEdge.from];
          if (inEdge.rel === "supports" || inEdge.rel === "refutes" || inEdge.rel === "contradicts") {
            replies.push({
              author: (srcNode && srcNode.models_tried && srcNode.models_tried[0]) || inEdge.from,
              stance: inEdge.rel === "supports" ? "supports" : "disputes",
              text: srcNode ? sanitizeText(srcNode.title || inEdge.from) : inEdge.from
            });
          }
        }
        feedEntries.push({
          id: sId,
          act: inferReasoningAct(sNode),
          title: sanitizeText(sNode.title || sId),
          body: sanitizeText(sMeta.summary || sNode.error_signature || (Array.isArray(sNode.negative_memory) && sNode.negative_memory[0]) || ""),
          author: Array.isArray(sNode.models_tried) && sNode.models_tried[0] ? sanitizeText(sNode.models_tried[0]) : sanitizeText(sMeta.author || ""),
          created_at: sanitizeText(sNode.updated_at || ""),
          seq: finiteNum(sNode.seq) || sn,
          epistemic_mark: sanitizeText(sNode.epistemic_mark || "claim").toLowerCase(),
          stance: stance,
          cites: cites,
          cited_by_count: sIn.length,
          replies: replies,
          epic: sanitizeText(sNode.epic || ""),
          card_id: sKind === "decision" ? "" : sanitizeText(sNode.card_id || ""),
          decision_id: sKind === "decision" ? sanitizeText((sMeta.id || sNode.card_id || sId.split("/").pop())) : "",
          href: sanitizeText(sNode.href || "")
        });
      }
    }

    // Compute citation backlink counts when omitted
    var citeCounts = {};
    for (var cc = 0; cc < feedEntries.length; cc++) {
      var cList = feedEntries[cc].cites;
      for (var cl = 0; cl < cList.length; cl++) {
        citeCounts[cList[cl]] = (citeCounts[cList[cl]] || 0) + 1;
      }
    }
    for (var cu = 0; cu < feedEntries.length; cu++) {
      if (feedEntries[cu].cited_by_count === null) {
        feedEntries[cu].cited_by_count = citeCounts[feedEntries[cu].id] || 0;
      }
    }

    // KPI Summary Strip
    var kpiRow = el(doc, "div", "cns-ed-kpis");
    function addKpi(label, val) {
      var c = el(doc, "div", "cns-ed-kpi");
      c.appendChild(el(doc, "div", "cns-ed-kpi-label", label));
      c.appendChild(el(doc, "div", "cns-ed-kpi-val", String(val)));
      kpiRow.appendChild(c);
    }
    addKpi(localize(tFn, "mission.dialectic.kpi_nodes"), nodes.length);
    addKpi(localize(tFn, "mission.dialectic.kpi_links"), edges.length);
    addKpi(localize(tFn, "mission.dialectic.kpi_questions"), laneBuckets.questions.length);
    addKpi(localize(tFn, "mission.dialectic.kpi_decisions"), laneBuckets.decisions.length);
    addKpi(localize(tFn, "mission.dialectic.kpi_contested"), contestedCount);
    root.appendChild(kpiRow);

    var feedMetaPag = data.feed_pagination && typeof data.feed_pagination === "object"
      ? data.feed_pagination
      : (data.pagination && typeof data.pagination === "object" ? data.pagination : null);
    var state = {
      selectedId: nodes.length ? sanitizeText(nodes[0].node_id || nodes[0].id || "") : "",
      relFilter: "all",
      actFilter: (feedMetaPag && feedMetaPag.act) ? sanitizeText(feedMetaPag.act) : "all",
      sortMode: (feedMetaPag && feedMetaPag.sort) ? sanitizeText(feedMetaPag.sort) : "newest",
      highlightedFeedId: "",
      graphZoom: 1,
      feedOffset: feedEntries.length,
      feedTotal: feedMetaPag ? (finiteNum(feedMetaPag.total_filtered !== undefined ? feedMetaPag.total_filtered : feedMetaPag.total) || feedEntries.length) : feedEntries.length,
      feedHasMore: Boolean(feedMetaPag && feedMetaPag.has_more),
      feedLoadingMore: false
    };

    // Section 1: Interactive Hypothesis & Argument Graph
    var graphSec = el(doc, "section", "cns-ed-section");
    var graphHead = el(doc, "div", "cns-ed-section-head");
    graphHead.appendChild(el(doc, "h3", "cns-ed-section-title", localize(tFn, "mission.dialectic.graph_title")));

    var relBar = el(doc, "div", "cns-ed-controls");
    var relOpts = ["all", "supports", "refutes", "contradicts", "supersedes"];
    var relBtns = [];
    for (var ro = 0; ro < relOpts.length; ro++) {
      (function (rKey) {
        var rBtn = el(
          doc,
          "button",
          "cns-ed-chip",
          rKey === "all" ? localize(tFn, "mission.dialectic.rel_all") : localize(tFn, "mission.dialectic.rel_" + rKey)
        );
        rBtn.type = "button";
        rBtn.setAttribute("data-rel-filter", rKey);
        rBtn.setAttribute("aria-pressed", rKey === state.relFilter ? "true" : "false");
        rBtn.addEventListener("click", function () {
          state.relFilter = rKey;
          for (var x = 0; x < relBtns.length; x++) {
            relBtns[x].btn.setAttribute("aria-pressed", relBtns[x].key === rKey ? "true" : "false");
          }
          drawGraphSvg();
          updateArgInspector(state.selectedId);
        });
        relBtns.push({ key: rKey, btn: rBtn });
        relBar.appendChild(rBtn);
      })(relOpts[ro]);
    }
    var gzOut = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.dialectic.zoom_out"));
    gzOut.type = "button";
    var gzFit = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.dialectic.zoom_fit"));
    gzFit.type = "button";
    var gzIn = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.dialectic.zoom_in"));
    gzIn.type = "button";
    gzOut.addEventListener("click", function () { state.graphZoom = Math.max(0.6, Number((state.graphZoom / 1.25).toFixed(2))); drawGraphSvg(); });
    gzFit.addEventListener("click", function () { state.graphZoom = 1; drawGraphSvg(); });
    gzIn.addEventListener("click", function () { state.graphZoom = Math.min(3.5, Number((state.graphZoom * 1.25).toFixed(2))); drawGraphSvg(); });
    relBar.appendChild(gzOut);
    relBar.appendChild(gzFit);
    relBar.appendChild(gzIn);
    graphHead.appendChild(relBar);
    graphSec.appendChild(graphHead);

    var graphSplit = el(doc, "div", "cns-ed-split");
    var graphHost = el(doc, "div", "cns-ed-tree-wrap");
    var argInspector = el(doc, "aside", "cns-ed-inspector");
    argInspector.setAttribute("aria-live", "polite");
    var argCards = {};

    function drawGraphSvg() {
      clearNode(graphHost);
      argCards = {};
      if (!nodes.length) {
        graphHost.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.dialectic.graph_empty")));
        return;
      }

      var nonEmptyLanes = laneOrder.filter(function (ln) { return laneBuckets[ln].length > 0; });
      if (!nonEmptyLanes.length) {
        graphHost.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.dialectic.graph_empty")));
        return;
      }

      var svgW = Math.max(640, nonEmptyLanes.length * 165);
      var maxLane = 1;
      for (var ml = 0; ml < nonEmptyLanes.length; ml++) {
        if (laneBuckets[nonEmptyLanes[ml]].length > maxLane) maxLane = laneBuckets[nonEmptyLanes[ml]].length;
      }
      var svgH = Math.max(170, Math.min(340, maxLane * 52 + 48));
      var svg = svgEl(doc, "svg", {
        viewBox: "0 0 " + svgW + " " + svgH,
        "class": "cns-ed-tree-svg",
        role: "img",
        "aria-label": localize(tFn, "mission.dialectic.graph_title")
      });
      if (state.graphZoom !== 1) {
        svg.style.minWidth = Math.round(svgW * state.graphZoom) + "px";
        svg.style.height = Math.round(svgH * state.graphZoom) + "px";
      }

      var pos = {};
      for (var c = 0; c < nonEmptyLanes.length; c++) {
        var lnKey = nonEmptyLanes[c];
        var items = laneBuckets[lnKey];
        var cx = nonEmptyLanes.length === 1 ? svgW / 2 : 82 + (c / (nonEmptyLanes.length - 1)) * (svgW - 164);
        var lbl = svgEl(doc, "text", {
          x: cx.toFixed(1),
          y: 18,
          "text-anchor": "middle",
          fill: "var(--text-muted, #64748b)",
          "font-size": "10.5",
          "font-weight": "700"
        });
        lbl.textContent = localize(tFn, "mission.dialectic.lane_" + lnKey);
        svg.appendChild(lbl);
        for (var r = 0; r < items.length; r++) {
          var cy = items.length === 1 ? (svgH + 22) / 2 : 44 + (r / (items.length - 1)) * (svgH - 70);
          var idStr = sanitizeText(items[r].node_id || items[r].id || "");
          pos[idStr] = { x: cx, y: cy, node: items[r], lane: lnKey };
        }
      }

      for (var ge = 0; ge < edges.length; ge++) {
        var edge = edges[ge];
        if (state.relFilter !== "all" && edge.rel !== state.relFilter) continue;
        var pFrom = pos[edge.from];
        var pTo = pos[edge.to];
        if (!pFrom || !pTo) continue;
        var focused = !state.selectedId || edge.from === state.selectedId || edge.to === state.selectedId;
        var mx = ((pFrom.x + pTo.x) / 2).toFixed(1);
        var pathAttrs = {
          d: "M " + pFrom.x.toFixed(1) + " " + pFrom.y.toFixed(1) + " C " + mx + " " + pFrom.y.toFixed(1) + ", " + mx + " " + pTo.y.toFixed(1) + ", " + pTo.x.toFixed(1) + " " + pTo.y.toFixed(1),
          fill: "none",
          stroke: REL_COLORS[edge.rel] || "var(--border-strong, #cbd5e1)",
          "stroke-width": focused ? "2.1" : "1.1",
          "stroke-opacity": focused ? "0.95" : "0.28",
          "data-edge-rel": edge.rel
        };
        if (REL_DASH[edge.rel]) pathAttrs["stroke-dasharray"] = REL_DASH[edge.rel];
        svg.appendChild(svgEl(doc, "path", pathAttrs));
      }

      var posKeys = Object.keys(pos);
      for (var pk = 0; pk < posKeys.length; pk++) {
        (function (idStr, entry) {
          var st = sanitizeText(entry.node.state || "ready");
          var isSel = idStr === state.selectedId;
          if (isArgumentNodeLive(entry.node)) {
            svg.appendChild(svgEl(doc, "circle", {
              cx: entry.x.toFixed(1),
              cy: entry.y.toFixed(1),
              r: "7.5",
              "class": "cns-ed-live-ring",
              "aria-hidden": "true"
            }));
          }
          var dot = svgEl(doc, "circle", {
            cx: entry.x.toFixed(1),
            cy: entry.y.toFixed(1),
            r: isSel ? "8.5" : (entry.lane === "decisions" ? "7.5" : "6"),
            fill: OUTCOME_COLORS[st] || "var(--accent, #2563eb)",
            stroke: isSel ? "var(--text-primary, #0f172a)" : "var(--bg-surface, #ffffff)",
            "stroke-width": isSel ? "2.2" : "1.5",
            "class": "cns-ed-chart-point",
            "data-arg-node": idStr
          });
          var tip = svgEl(doc, "title", {});
          tip.textContent = sanitizeText(entry.node.title || idStr);
          dot.appendChild(tip);
          dot.addEventListener("click", function () {
            selectArgNode(idStr);
          });
          svg.appendChild(dot);
        })(posKeys[pk], pos[posKeys[pk]]);
      }
      graphHost.appendChild(svg);

      // Legend for edge relation types
      var relLegend = el(doc, "div", "cns-ed-legend");
      relLegend.style.marginTop = "6px";
      for (var rl = 0; rl < RELATION_TYPES.length; rl++) {
        var rType = RELATION_TYPES[rl];
        var item = el(doc, "span", "cns-ed-legend-item");
        var swatch = el(doc, "span", "cns-ed-dot");
        swatch.style.backgroundColor = REL_COLORS[rType];
        item.appendChild(swatch);
        item.appendChild(el(doc, "span", "", localize(tFn, "mission.dialectic.rel_" + rType)));
        relLegend.appendChild(item);
      }
      graphHost.appendChild(relLegend);

      // Structured lanes with clickable argument cards
      var lanesEl = el(doc, "div", "cns-ed-lanes");
      lanesEl.style.marginTop = "10px";
      for (var li = 0; li < nonEmptyLanes.length; li++) {
        var laneKey = nonEmptyLanes[li];
        var laneCol = el(doc, "div", "cns-ed-wave-col");
        laneCol.setAttribute("data-lane", laneKey);
        laneCol.appendChild(el(doc, "div", "cns-ed-wave-hdr", localize(tFn, "mission.dialectic.lane_" + laneKey)));
        var laneNodes = laneBuckets[laneKey];
        for (var ln = 0; ln < laneNodes.length; ln++) {
          (function (nObj) {
            var idStr = sanitizeText(nObj.node_id || nObj.id || "");
            var isArgLive = isArgumentNodeLive(nObj);
            var btn = el(doc, "button", "cns-ed-node-card" + (isArgLive ? " is-live" : ""));
            btn.type = "button";
            btn.setAttribute("data-node-id", idStr);
            btn.setAttribute("data-state", sanitizeText(nObj.state || "ready"));
            if (isArgLive) btn.setAttribute("data-live-active", "true");
            btn.classList.toggle("is-selected", idStr === state.selectedId);
            var argTitleWrap = el(doc, "div", isArgLive ? "cns-ed-node-title cns-ed-live-title" : "cns-ed-node-title");
            if (isArgLive) {
              var aLiveDot = el(doc, "span", "cns-ed-live-dot");
              aLiveDot.setAttribute("aria-hidden", "true");
              argTitleWrap.appendChild(aLiveDot);
            }
            argTitleWrap.appendChild(doc.createTextNode(sanitizeText(nObj.title || idStr)));
            btn.appendChild(argTitleWrap);
            var metaRow = el(doc, "div", "cns-ed-meta");
            metaRow.appendChild(makeEpistemicBadge(doc, tFn, nObj.epistemic_mark || "claim"));
            var nMeta = nObj.meta && typeof nObj.meta === "object" ? nObj.meta : {};
            if (nMeta.derived_state) {
              metaRow.appendChild(el(doc, "span", "cns-ed-badge", sanitizeText(nMeta.derived_state)));
            }
            btn.appendChild(metaRow);
            btn.addEventListener("click", function () { selectArgNode(idStr); });
            argCards[idStr] = btn;
            laneCol.appendChild(btn);
          })(laneNodes[ln]);
        }
        lanesEl.appendChild(laneCol);
      }
      graphHost.appendChild(lanesEl);
    }

    function selectArgNode(idStr) {
      state.selectedId = idStr;
      drawGraphSvg();
      updateArgInspector(idStr);
    }

    function renderRelList(list) {
      if (!list.length) return el(doc, "div", "cns-ed-subtitle", localize(tFn, "mission.dialectic.field_none"));
      var wrap = el(doc, "div", "cns-ed-rel-list");
      for (var i = 0; i < list.length; i++) {
        (function (ed) {
          var row = el(doc, "div", "cns-ed-rel-item");
          var badge = el(doc, "span", "cns-ed-badge cns-ed-badge-" + ed.rel, localize(tFn, "mission.dialectic.rel_" + ed.rel));
          row.appendChild(badge);
          var otherId = ed.targetId;
          var otherNode = nodeById[otherId];
          if (otherNode) {
            var jump = el(doc, "button", "cns-ed-cite-pill", otherNode.title || otherId);
            jump.type = "button";
            jump.addEventListener("click", function () { selectArgNode(otherId); });
            row.appendChild(jump);
          } else {
            row.appendChild(el(doc, "span", "cns-ed-mono", otherId));
          }
          wrap.appendChild(row);
        })(list[i]);
      }
      return wrap;
    }

    function updateArgInspector(idStr) {
      clearNode(argInspector);
      argInspector.appendChild(el(doc, "h3", "cns-ed-inspector-title", localize(tFn, "mission.dialectic.inspector_title")));
      var node = nodeById[idStr];
      if (!node) {
        argInspector.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.dialectic.inspector_empty")));
        return;
      }
      var nMeta = node.meta && typeof node.meta === "object" ? node.meta : {};
      var top = el(doc, "div", "cns-ed-meta");
      top.appendChild(makeEpistemicBadge(doc, tFn, node.epistemic_mark || "claim"));
      if (nMeta.kind) top.appendChild(el(doc, "span", "cns-ed-badge", sanitizeText(nMeta.kind)));
      argInspector.appendChild(top);
      argInspector.appendChild(el(doc, "div", "cns-ed-node-title", node.title || idStr));
      argInspector.appendChild(el(doc, "div", "cns-ed-mono", idStr));

      var kv = el(doc, "div", "cns-ed-kv");
      addKvRow(doc, kv, localize(tFn, "mission.dialectic.field_state"), sanitizeText(nMeta.derived_state || node.state || "ready"));
      if (nMeta.verdict) addKvRow(doc, kv, localize(tFn, "mission.dialectic.field_verdict"), sanitizeText(nMeta.verdict));
      argInspector.appendChild(kv);

      var outList = (outgoingByNode[idStr] || []).filter(function (e) {
        return state.relFilter === "all" || e.rel === state.relFilter;
      }).map(function (e) { return { rel: e.rel, targetId: e.to }; });
      var inList = (incomingByNode[idStr] || []).filter(function (e) {
        return state.relFilter === "all" || e.rel === state.relFilter;
      }).map(function (e) { return { rel: e.rel, targetId: e.from }; });

      argInspector.appendChild(el(doc, "div", "cns-ed-kv-k", localize(tFn, "mission.dialectic.field_outgoing")));
      argInspector.appendChild(renderRelList(outList));
      argInspector.appendChild(el(doc, "div", "cns-ed-kv-k", localize(tFn, "mission.dialectic.field_incoming")));
      argInspector.appendChild(renderRelList(inList));

      var actions = el(doc, "div", "cns-ed-actions");
      var kindStr = sanitizeText(nMeta.kind || "").toLowerCase();
      if (kindStr === "decision" || node.domain === "dialectic") {
        var decId = sanitizeText(nMeta.id || node.card_id || idStr.split("/").pop());
        var decBtn = makeOpenDecisionButton(doc, tFn, node.epic, decId, ctx);
        if (decBtn) actions.appendChild(decBtn);
      } else if (node.card_id) {
        var cardBtn = makeOpenCardButton(doc, tFn, node.epic, node.card_id, ctx, "mission.dialectic.open_card");
        if (cardBtn) actions.appendChild(cardBtn);
      }
      var lnk = makeLink(doc, node.href || (nMeta && nMeta.href) || "", localize(tFn, "mission.dialectic.open_link"), widget);
      if (lnk) actions.appendChild(lnk);
      if (actions.childNodes.length) argInspector.appendChild(actions);
    }

    graphSplit.appendChild(graphHost);
    graphSplit.appendChild(argInspector);
    graphSec.appendChild(graphSplit);
    graphSec.appendChild(el(doc, "p", "cns-ed-subtitle", localize(tFn, "mission.dialectic.graph_hint")));
    root.appendChild(graphSec);

    // Section 2: Tactile Epistemic Reasoning Feed
    var feedSec = el(doc, "section", "cns-ed-section");
    var feedHead = el(doc, "div", "cns-ed-section-head");
    feedHead.appendChild(el(doc, "h3", "cns-ed-section-title", localize(tFn, "mission.dialectic.feed_title")));

    var canFetchFeed = Boolean((ctx && typeof ctx.fetchLens === "function") || typeof fetch === "function");
    var serverFeedPaginated = Boolean(
      feedMetaPag &&
      typeof feedMetaPag === "object" &&
      (state.feedHasMore || (finiteNum(feedMetaPag.total_filtered) || 0) > feedEntries.length)
    );
    var feedReqSeq = 0;

    function normalizeFeedItem(nf, idxFallback) {
      var obj = nf || {};
      var nId = sanitizeText(obj.id || obj.node_id || ("feed-item-" + idxFallback));
      var nAct = sanitizeText(obj.act || obj.kind || "finding").trim().toLowerCase();
      if (REASONING_ACTS.indexOf(nAct) === -1) nAct = "finding";
      return {
        id: nId,
        act: nAct,
        title: sanitizeText(obj.title || nId),
        body: sanitizeText(obj.body || obj.summary || ""),
        author: sanitizeText(obj.author || ""),
        created_at: sanitizeText(obj.created_at || obj.updated_at || ""),
        seq: finiteNum(obj.seq) || idxFallback,
        epistemic_mark: sanitizeText(obj.epistemic_mark || "claim").toLowerCase(),
        stance: sanitizeText(obj.stance || "").toLowerCase(),
        cites: Array.isArray(obj.cites) ? obj.cites.map(sanitizeText).filter(Boolean) : [],
        cited_by_count: finiteNum(obj.cited_by_count) || 0,
        replies: Array.isArray(obj.replies) ? obj.replies : [],
        epic: sanitizeText(obj.epic || ""),
        card_id: sanitizeText(obj.card_id || ""),
        decision_id: sanitizeText(obj.decision_id || ""),
        href: sanitizeText(obj.href || "")
      };
    }

    function requestFeedPage(offsetVal, replaceAll) {
      if (!canFetchFeed) return Promise.resolve();
      var reqId = ++feedReqSeq;
      var lim = (feedMetaPag && finiteNum(feedMetaPag.limit)) || 80;
      var qs = "limit=" + encodeURIComponent(String(lim)) +
        "&offset=" + encodeURIComponent(String(offsetVal)) +
        "&sort=" + encodeURIComponent(state.sortMode) +
        (state.actFilter && state.actFilter !== "all" ? "&act=" + encodeURIComponent(state.actFilter) : "");
      state.feedLoadingMore = true;
      renderLoadMoreBtn();
      var req = (ctx && typeof ctx.fetchLens === "function")
        ? Promise.resolve(ctx.fetchLens(DIALECTIC_LENS_ID, { limit: lim, offset: offsetVal, act: state.actFilter, sort: state.sortMode }, qs))
        : fetch(resolveLensApiUrl(ctx, DIALECTIC_LENS_ID) + "?" + qs, { credentials: "same-origin" }).then(function (res) {
            if (!res.ok) throw new Error("HTTP " + res.status);
            return res.json();
          });
      return req.then(function (nextPayload) {
        if (reqId !== feedReqSeq) return;
        state.feedLoadingMore = false;
        var nextArr = nextPayload && Array.isArray(nextPayload.feed) ? nextPayload.feed : [];
        if (replaceAll) {
          feedEntries = [];
          var seenReset = {};
          for (var ri = 0; ri < nextArr.length; ri++) {
            var itemR = normalizeFeedItem(nextArr[ri], ri);
            if (seenReset[itemR.id]) continue;
            seenReset[itemR.id] = true;
            feedEntries.push(itemR);
          }
          state.feedOffset = nextArr.length;
        } else {
          var seenIds = {};
          for (var s = 0; s < feedEntries.length; s++) seenIds[feedEntries[s].id] = true;
          for (var ni = 0; ni < nextArr.length; ni++) {
            var itemM = normalizeFeedItem(nextArr[ni], state.feedOffset + ni);
            if (seenIds[itemM.id]) continue;
            seenIds[itemM.id] = true;
            feedEntries.push(itemM);
          }
          state.feedOffset += nextArr.length;
        }
        var nPag = nextPayload && nextPayload.feed_pagination;
        if (nPag && typeof nPag === "object") {
          state.feedHasMore = Boolean(nPag.has_more);
          state.feedTotal = finiteNum(nPag.total_filtered) !== null ? finiteNum(nPag.total_filtered) : state.feedTotal;
        } else {
          state.feedHasMore = false;
          if (replaceAll) state.feedTotal = feedEntries.length;
        }
        drawFeed();
        renderLoadMoreBtn();
      }).catch(function () {
        if (reqId !== feedReqSeq) return;
        state.feedLoadingMore = false;
        renderLoadMoreBtn();
      });
    }

    function reloadFeedFromServer() {
      state.feedOffset = 0;
      return requestFeedPage(0, true);
    }

    var sortBtn = el(doc, "button", "cns-ed-btn", localize(tFn, "mission.dialectic.feed_sort_label") + ": " + localize(tFn, "mission.dialectic.feed_sort_newest"));
    sortBtn.type = "button";
    sortBtn.setAttribute("data-feed-sort", state.sortMode);
    sortBtn.addEventListener("click", function () {
      state.sortMode = state.sortMode === "newest" ? "most_cited" : "newest";
      sortBtn.setAttribute("data-feed-sort", state.sortMode);
      sortBtn.textContent = localize(tFn, "mission.dialectic.feed_sort_label") + ": " + localize(
        tFn,
        state.sortMode === "newest" ? "mission.dialectic.feed_sort_newest" : "mission.dialectic.feed_sort_cited"
      );
      if (serverFeedPaginated && canFetchFeed) {
        reloadFeedFromServer();
      } else {
        drawFeed();
      }
    });
    feedHead.appendChild(sortBtn);
    feedSec.appendChild(feedHead);

    var actBar = el(doc, "div", "cns-ed-controls");
    var actOptions = ["all"].concat(REASONING_ACTS);
    var actBtns = [];
    for (var ao = 0; ao < actOptions.length; ao++) {
      (function (actKey) {
        var btn = el(
          doc,
          "button",
          "cns-ed-chip",
          actKey === "all" ? localize(tFn, "mission.dialectic.feed_filter_all") : localize(tFn, "mission.dialectic.act_" + actKey)
        );
        btn.type = "button";
        btn.setAttribute("data-act-filter", actKey);
        btn.setAttribute("aria-pressed", actKey === state.actFilter ? "true" : "false");
        btn.addEventListener("click", function () {
          state.actFilter = actKey;
          for (var x = 0; x < actBtns.length; x++) {
            actBtns[x].btn.setAttribute("aria-pressed", actBtns[x].key === actKey ? "true" : "false");
          }
          if (serverFeedPaginated && canFetchFeed) {
            reloadFeedFromServer();
          } else {
            drawFeed();
          }
        });
        actBtns.push({ key: actKey, btn: btn });
        actBar.appendChild(btn);
      })(actOptions[ao]);
    }
    feedSec.appendChild(actBar);

    var feedList = el(doc, "div", "cns-ed-feed-list");
    var feedMoreWrap = el(doc, "div", "cns-ed-actions");
    feedSec.appendChild(feedList);
    feedSec.appendChild(feedMoreWrap);
    root.appendChild(feedSec);

    function loadMoreFeed() {
      if (state.feedLoadingMore || !state.feedHasMore) return;
      return requestFeedPage(state.feedOffset, false);
    }

    function renderLoadMoreBtn() {
      clearNode(feedMoreWrap);
      if (!state.feedHasMore) return;
      var rem = Math.max(0, state.feedTotal - state.feedOffset);
      var btn = el(
        doc,
        "button",
        "cns-ed-btn cns-ed-btn-primary",
        state.feedLoadingMore
          ? localize(tFn, "mission.dialectic.feed_loading_more")
          : localize(tFn, "mission.dialectic.feed_load_more", { remaining: rem })
      );
      btn.type = "button";
      btn.setAttribute("data-feed-load-more", "true");
      btn.disabled = state.feedLoadingMore;
      btn.addEventListener("click", loadMoreFeed);
      feedMoreWrap.appendChild(btn);
    }

    function drawFeed() {
      clearNode(feedList);
      var rows = feedEntries.filter(function (fe) {
        return state.actFilter === "all" || fe.act === state.actFilter;
      });
      if (state.sortMode === "most_cited") {
        rows = rows.slice().sort(function (a, b) {
          var diff = (b.cited_by_count || 0) - (a.cited_by_count || 0);
          if (diff !== 0) return diff;
          return parseTimestampScore(b.created_at, b.seq) - parseTimestampScore(a.created_at, a.seq);
        });
      } else {
        rows = rows.slice().sort(function (a, b) {
          return parseTimestampScore(b.created_at, b.seq) - parseTimestampScore(a.created_at, a.seq);
        });
      }

      if (!rows.length) {
        feedList.appendChild(el(doc, "div", "cns-ed-empty", localize(tFn, "mission.dialectic.feed_empty")));
        return;
      }

      for (var r = 0; r < rows.length; r++) {
        (function (entry) {
          var card = el(doc, "article", "cns-ed-feed-card");
          card.setAttribute("data-feed-id", entry.id);
          card.setAttribute("data-act", entry.act);
          if (state.highlightedFeedId === entry.id) card.classList.add("is-highlighted");

          var meta = el(doc, "div", "cns-ed-meta");
          meta.appendChild(el(doc, "span", "cns-ed-badge cns-ed-badge-act-" + entry.act, localize(tFn, "mission.dialectic.act_" + entry.act)));
          meta.appendChild(makeEpistemicBadge(doc, tFn, entry.epistemic_mark));
          if (entry.stance === "supports" || entry.stance === "disputes") {
            meta.appendChild(el(
              doc,
              "span",
              "cns-ed-badge cns-ed-badge-" + entry.stance,
              localize(tFn, "mission.dialectic.stance_" + entry.stance)
            ));
          }
          if ((entry.cited_by_count || 0) > 0) {
            meta.appendChild(el(
              doc,
              "span",
              "cns-ed-badge",
              localize(tFn, "mission.dialectic.feed_cited_by", { count: entry.cited_by_count })
            ));
          }
          if (entry.author) meta.appendChild(el(doc, "span", "", entry.author));
          if (entry.created_at) meta.appendChild(el(doc, "span", "cns-ed-mono", entry.created_at));
          card.appendChild(meta);

          if (entry.title) card.appendChild(el(doc, "div", "cns-ed-feed-title", entry.title));
          if (entry.body) card.appendChild(el(doc, "div", "cns-ed-feed-body", entry.body));

          if (entry.cites.length) {
            var citeRow = el(doc, "div", "cns-ed-meta");
            citeRow.appendChild(el(doc, "strong", "", localize(tFn, "mission.dialectic.feed_cites") + ":"));
            for (var c = 0; c < entry.cites.length; c++) {
              (function (targetId) {
                var cBtn = el(doc, "button", "cns-ed-cite-pill", targetId);
                cBtn.type = "button";
                cBtn.setAttribute("data-cite-target", targetId);
                cBtn.addEventListener("click", function () {
                  state.highlightedFeedId = targetId;
                  if (nodeById[targetId]) selectArgNode(targetId);
                  drawFeed();
                });
                citeRow.appendChild(cBtn);
              })(entry.cites[c]);
            }
            card.appendChild(citeRow);
          }

          if (entry.replies.length) {
            var repBox = el(doc, "div", "cns-ed-replies");
            for (var rp = 0; rp < entry.replies.length; rp++) {
              var rep = entry.replies[rp] || {};
              var rStance = sanitizeText(rep.stance || "supports").toLowerCase() === "disputes" ? "disputes" : "supports";
              var rRow = el(doc, "div", "cns-ed-reply");
              rRow.appendChild(el(
                doc,
                "span",
                "cns-ed-badge cns-ed-badge-" + rStance,
                localize(tFn, "mission.dialectic.stance_" + rStance)
              ));
              if (rep.author) rRow.appendChild(el(doc, "strong", "", sanitizeText(rep.author)));
              if (rep.text || rep.body) rRow.appendChild(el(doc, "span", "", sanitizeText(rep.text || rep.body)));
              repBox.appendChild(rRow);
            }
            card.appendChild(repBox);
          }

          var actions = el(doc, "div", "cns-ed-actions");
          if (entry.decision_id) {
            var dBtn = makeOpenDecisionButton(doc, tFn, entry.epic, entry.decision_id, ctx);
            if (dBtn) actions.appendChild(dBtn);
          }
          if (entry.card_id) {
            var cBtnOpen = makeOpenCardButton(doc, tFn, entry.epic, entry.card_id, ctx, "mission.dialectic.open_card");
            if (cBtnOpen) actions.appendChild(cBtnOpen);
          }
          var lnk = makeLink(doc, entry.href, localize(tFn, "mission.dialectic.open_link"), widget);
          if (lnk) actions.appendChild(lnk);
          if (actions.childNodes.length) card.appendChild(actions);

          feedList.appendChild(card);
        })(rows[r]);
      }
    }

    drawGraphSvg();
    updateArgInspector(state.selectedId);
    drawFeed();
    renderLoadMoreBtn();
  }

  function renderDialecticalLens(container, ctx) {
    return renderAsyncShell(
      container,
      ctx,
      DIALECTIC_LENS_ID,
      "mission.dialectic.loading",
      "mission.dialectic.load_error",
      "mission.dialectic.retry",
      renderDialecticalBody
    );
  }

  function matchesLens(frontier, lensId) {
    if (!frontier || typeof frontier !== "object") return false;
    if (frontier.lens_filter === lensId) return true;
    var lenses = Array.isArray(frontier.lenses) ? frontier.lenses : [];
    for (var i = 0; i < lenses.length; i++) {
      if (lenses[i] && lenses[i].lens_id === lensId) return true;
    }
    return false;
  }

  var api = {
    VERSION: VERSION,
    EXP_LENS_ID: EXP_LENS_ID,
    DIALECTIC_LENS_ID: DIALECTIC_LENS_ID,
    REASONING_ACTS: REASONING_ACTS,
    I18N_KEYS: Object.freeze(Object.keys(FALLBACK_I18N)),
    FALLBACK_I18N: FALLBACK_I18N,
    renderExperimentsLens: renderExperimentsLens,
    renderDialecticalLens: renderDialecticalLens,
    register: function (registry) {
      if (!registry || typeof registry.register !== "function") return false;
      registry.register({
        id: EXP_LENS_ID,
        label: FALLBACK_I18N["mission.exp.tab_label"],
        labelKey: "mission.exp.tab_label",
        order: 20,
        match: function (frontier) { return matchesLens(frontier, EXP_LENS_ID); },
        render: renderExperimentsLens
      });
      registry.register({
        id: DIALECTIC_LENS_ID,
        label: FALLBACK_I18N["mission.dialectic.tab_label"],
        labelKey: "mission.dialectic.tab_label",
        order: 30,
        match: function (frontier) { return matchesLens(frontier, DIALECTIC_LENS_ID); },
        render: renderDialecticalLens
      });
      return true;
    }
  };

  if (rootScope) {
    rootScope.CnsLensExpDialectic = api;
    if (rootScope.CnsMissionLenses) {
      api.register(rootScope.CnsMissionLenses);
    }
  }
  if (typeof module === "object" && module && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
